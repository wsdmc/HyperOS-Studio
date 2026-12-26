#include "cwb_worker.h"
#include "cwb_hook_api.h"
#include "cwb_log.h"
#include "../diagnostics.h"
#include <cerrno>
#include <cmath>
#include <time.h>
namespace cwb {
namespace {
std::atomic<bool> claimed{false};
int validate(const SamplingLease& l){
 if(!l.epoch||!l.lifecycle_generation||l.raw_handle<0||l.raw_handle>=65536||l.start_boottime_ns<=0)return -EINVAL;
 return l.exact_profile&&l.raw_stream&&l.clock_verified&&l.subscribed&&
        l.display_on&&l.pwm&&l.main_panel&&l.no_factory_fod_flash&&
        l.exclusive_screenshot_owner?0:-EOPNOTSUPP;
}
void words(const Sample& s,int32_t out[9]){
 for(unsigned i=0;i<3;++i)out[i]=s.rgb[i];
 out[3]=static_cast<int32_t>(s.flags);
 out[4]=static_cast<int32_t>(uint64_t(s.start_ns)>>32);out[5]=static_cast<int32_t>(s.start_ns);
 out[6]=static_cast<int32_t>(uint64_t(s.end_ns)>>32);out[7]=static_cast<int32_t>(s.end_ns);
 out[8]=s.loading;
}
}
SamplingWorker::SamplingWorker():SamplingWorker(WorkerTransport{}){
 transport_.context=this;
 transport_.calibration=[](void* p,Calibration* c){return static_cast<SamplingWorker*>(p)->feature_.read_calibration(c);};
 transport_.capture=[](void* p,Sample* s){return static_cast<SamplingWorker*>(p)->cwb_.capture(s);};
 transport_.feedback=[](void* p,const Sample& s,uint16_t n){return static_cast<SamplingWorker*>(p)->feature_.send_screenshot(s,n);};
 transport_.disconnect=[](void* p){auto* w=static_cast<SamplingWorker*>(p);w->cwb_.disconnect();w->feature_.disconnect();};
}
SamplingWorker::SamplingWorker(const WorkerTransport& t):transport_(t){
 pthread_condattr_t attr;
 if(pthread_condattr_init(&attr)==0){
  if(pthread_condattr_setclock(&attr,CLOCK_MONOTONIC)==0)
   cond_ready_=pthread_cond_init(&wake_cond_,&attr)==0;
  pthread_condattr_destroy(&attr);
 }
}
SamplingWorker::~SamplingWorker(){
 cancel();join();
 if(cond_ready_)pthread_cond_destroy(&wake_cond_);
 pthread_mutex_destroy(&wake_mutex_);
}
int SamplingWorker::start(const SamplingLease& lease){
 const int rc=validate(lease);if(rc)return rc;
 if(lease.lifecycle_generation!=op13_cwb_lifecycle_generation_v1())return -ESTALE;
 if(joinable_)return -EBUSY;
 if(!cond_ready_||!transport_.calibration||!transport_.capture||!transport_.feedback||!transport_.disconnect)return -EINVAL;
 bool expected=false;
 if(!claimed.compare_exchange_strong(expected,true))return -EBUSY;
 lease_=lease;cancelled_=false;launched_=true;feedback_count_=0;result_=-EINPROGRESS;
 const int error=pthread_create(&thread_,nullptr,entry,this);
 if(error){launched_=false;claimed=false;result_=-error;return -error;}
 joinable_=true;return 0;
}
void SamplingWorker::cancel(){
 // Cancellation is safe from a death callback even while capture is blocked.
 // No Binder or pipeline mutex wait. Signalling without holding the mutex may
 // miss a wake; bounded250ms timed waits make that only a shutdown latency.
 if(launched_.load(std::memory_order_acquire)&&!cancelled_.exchange(true,std::memory_order_acq_rel)){
  op13_cwb_revoke_at_v1(lease_.lifecycle_generation);
  if(cond_ready_)pthread_cond_broadcast(&wake_cond_);
 }
}
int SamplingWorker::join(){
 if(!joinable_)return 0;
 const int rc=pthread_join(thread_,nullptr);if(rc)return -rc;
 joinable_=false;launched_=false;claimed.store(false,std::memory_order_release);return 0;
}
void* SamplingWorker::entry(void* p){static_cast<SamplingWorker*>(p)->run();return nullptr;}
bool SamplingWorker::wait_interval(){
 timespec deadline{};clock_gettime(CLOCK_MONOTONIC,&deadline);
 deadline.tv_nsec+=250000000;
 if(deadline.tv_nsec>=1000000000){++deadline.tv_sec;deadline.tv_nsec-=1000000000;}
 pthread_mutex_lock(&wake_mutex_);
 while(!cancelled_.load(std::memory_order_acquire)){
  const int rc=pthread_cond_timedwait(&wake_cond_,&wake_mutex_,&deadline);
  if(rc==ETIMEDOUT)break;
  if(rc){cancelled_=true;break;}
 }
 pthread_mutex_unlock(&wake_mutex_);
 return !cancelled_.load(std::memory_order_acquire);
}
void SamplingWorker::run(){
 CWB_LOG_RATE("Sampling worker started epoch=%llu",(unsigned long long)lease_.epoch);
 cwb_.set_death_watch(lease_.lifecycle_generation,op13_cwb_revoke_at_v1);
 feature_.set_death_watch(lease_.lifecycle_generation,op13_cwb_revoke_at_v1);
 Calibration cal;int rc=transport_.calibration(transport_.context,&cal);
 CWB_LOG_RATE("Calibration read/parse rc=%d valid=%d",rc,int(cal.valid));
 bool began=false;
 if(!rc&&!cancelled_.load(std::memory_order_acquire)){
  double values[36];
  for(unsigned i=0;i<36;++i)values[i]=double(cal.white[i/4][i%4]);
  rc=cal.valid?op13_cwb_begin_at_v1(lease_.epoch,lease_.raw_handle,values,36,lease_.cct_subscribed,lease_.lifecycle_generation):-ENODATA;
  began=rc==0;
 }
 uint32_t sequence=1;int64_t last_end=lease_.start_boottime_ns;
 while(!rc&&began&&!cancelled_.load(std::memory_order_acquire)){
  rc=op13_cwb_capture_allowed_v1(lease_.epoch);
  if(rc==-EAGAIN){rc=0;if(!wait_interval())break;continue;}
  if(rc)break;
  cwb_diag_add(CWB_D_CAPTURE_REQUESTED);
  Sample sample;rc=transport_.capture(transport_.context,&sample);
  if(!rc)cwb_diag_add(CWB_D_CAPTURE_OK);else cwb_diag_error(3,rc);
  if(cancelled_.load(std::memory_order_acquire))break;
  if(rc==-ENODATA){rc=0;if(!wait_interval())break;continue;}
  if(rc)break;
  int32_t payload[9];words(sample,payload);Sample decoded;
  rc=decode_sample(0,payload,9,&decoded);
  if(!rc&&(sample.flags&~kKnownSampleFlags))rc=-EOPNOTSUPP;
  if(rc)break;
  // No feedback for stale/duplicate compositor captures or pre-lease frames.
  if(sample.start_ns<lease_.start_boottime_ns||sample.end_ns<=last_end){
   if(!wait_interval())break;
   continue;
  }
  if(sequence>=65535){rc=-EOVERFLOW;break;}
  if(cancelled_.load(std::memory_order_acquire))break;
  rc=op13_cwb_capture_allowed_v1(lease_.epoch);
  if(rc==-EAGAIN){rc=0;if(!wait_interval())break;continue;}
  if(rc)break;
  CWB_LOG_RATE("SensorFeature tx8 feedback requested; no SSC acknowledgement implied");
  cwb_diag_add(CWB_D_CAPTURE_ACCEPTED);cwb_diag_add(CWB_D_TX8_REQUESTED);
  rc=transport_.feedback(transport_.context,sample,static_cast<uint16_t>(sequence));
  if(!rc)cwb_diag_add(CWB_D_TX8_OK);else cwb_diag_error(4,rc);
  CWB_LOG_RATE("SensorFeature tx8 write-count validation rc=%d; no SSC acknowledgement implied",rc);
  if(rc||cancelled_.load(std::memory_order_acquire))break;
  ++feedback_count_;
  rc=op13_cwb_record_written_v1(lease_.epoch,static_cast<uint16_t>(sequence),payload,9);
  if(!rc)cwb_diag_add(CWB_D_RECORD_OK);else cwb_diag_error(6,rc);
  ++sequence;last_end=sample.end_ns;
  // A trylock miss drops this screenshot after successful tx8. Never resend it
  // under another sequence, and never treat the write count as SSC confirmation.
  if(rc==-EAGAIN)rc=0;
  if(rc||!wait_interval())break;
 }
 if(began){
  // Revoke only our captured generation. A late exit after external
  // revocation must not invalidate a newer hook session; end also checks epoch.
  op13_cwb_revoke_at_v1(lease_.lifecycle_generation);
  op13_cwb_end_v1(lease_.epoch);
 }
 transport_.disconnect(transport_.context);
 result_.store(cancelled_.load()? -ECANCELED:rc,std::memory_order_release);
}
}
