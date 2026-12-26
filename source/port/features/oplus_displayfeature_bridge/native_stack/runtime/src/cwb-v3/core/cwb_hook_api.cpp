#include "cwb_hook_api.h"
#include "cwb_batch.h"
#include "cwb_hidl_batch.h"
#include "cwb_aidl_batch.h"
#include "../diagnostics.h"
#include <cerrno>
#include <cmath>
#include <pthread.h>
#include <atomic>
#include <cstring>
extern "C" int op13_cwb_runtime_guard_v2(void);
namespace {
pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
cwb::EventPipeline pipeline;
cwb::HidlBatchState hidl_batch;
cwb::AidlBatchState aidl_batch;
unsigned batch_route=0;
uint64_t active_epoch=0,largest_epoch=0;
int32_t active_handle=0;
std::atomic<uint64_t> lifecycle_generation{1};
uint64_t session_lifecycle=0;
void invalidate_locked(){aidl_batch.invalidate();hidl_batch.invalidate();batch_route=0;pipeline.invalidate();active_epoch=0;active_handle=0;session_lifecycle=0;}
bool lifecycle_current_locked(){
 if(active_epoch&&session_lifecycle!=lifecycle_generation.load(std::memory_order_acquire))
  invalidate_locked();
 return active_epoch!=0;
}
class TryLock {
public:
 TryLock():held_(pthread_mutex_trylock(&lock)==0){}
 ~TryLock(){if(held_)pthread_mutex_unlock(&lock);}
 explicit operator bool()const{return held_;}
private:bool held_;
};
}
extern "C" {
__attribute__((visibility("default")))
int op13_cwb_begin_at_v1(uint64_t epoch,int32_t handle,const double* white,size_t count,int cct_enabled,uint64_t expected_lifecycle){
 if(!epoch||handle<0||handle>=65536||!white||count!=36||(cct_enabled!=0&&cct_enabled!=1))return -EINVAL;
 cwb::Calibration cal;cal.valid=true;
 for(size_t i=0;i<36;++i){if(!std::isfinite(white[i])||white[i]<=0)return -ERANGE;cal.white[i/4][i%4]=white[i];}
 TryLock held;if(!held)return -EAGAIN;
 lifecycle_current_locked();
 if(active_epoch)return -EBUSY;
 if(epoch<=largest_epoch)return -ESTALE;
 const auto observed=lifecycle_generation.load(std::memory_order_acquire);
 if(!expected_lifecycle||observed!=expected_lifecycle)return -ESTALE;
 const int rc=pipeline.reset(epoch,handle,cal,cct_enabled);if(rc)return rc;
 active_epoch=largest_epoch=epoch;active_handle=handle;session_lifecycle=observed;
 hidl_batch.reset(epoch,handle);aidl_batch.reset(epoch,handle);batch_route=0;
 if(!lifecycle_current_locked())return -ESTALE;
 return 0;
}
__attribute__((visibility("default")))
uint64_t op13_cwb_lifecycle_generation_v1(){return lifecycle_generation.load(std::memory_order_acquire);}
__attribute__((visibility("default")))
void op13_cwb_revoke_at_v1(uint64_t observed){
 if(!observed||observed==UINT64_MAX)return;
 lifecycle_generation.compare_exchange_strong(observed,observed+1,std::memory_order_acq_rel);
}
__attribute__((visibility("default")))
int op13_cwb_begin_v1(uint64_t epoch,int32_t handle,const double* white,size_t count,int cct_enabled){
 return op13_cwb_begin_at_v1(epoch,handle,white,count,cct_enabled,op13_cwb_lifecycle_generation_v1());
}
__attribute__((visibility("default")))
int op13_cwb_end_v1(uint64_t epoch){
 TryLock held;if(!held)return -EAGAIN;
 if(!lifecycle_current_locked()||!epoch||epoch!=active_epoch)return -ESTALE;
 invalidate_locked();return 0;
}
__attribute__((visibility("default")))
int op13_cwb_capture_allowed_v1(uint64_t epoch){
 const int guard=op13_cwb_runtime_guard_v2();if(guard)return guard;
 TryLock held;if(!held)return -EAGAIN;
 if(!lifecycle_current_locked()||!epoch||epoch!=active_epoch)return -ESTALE;
 return pipeline.capture_allowed()?0:-EHOSTDOWN;
}
__attribute__((visibility("default")))
int op13_cwb_record_written_v1(uint64_t epoch,uint16_t sequence,const int32_t* words,size_t count){
 const int guard=op13_cwb_runtime_guard_v2();if(guard)return guard;
 cwb::Sample sample;int rc=cwb::decode_sample(0,words,count,&sample);if(rc)return rc;
 TryLock held;if(!held)return -EAGAIN;
 if(!lifecycle_current_locked()||epoch!=active_epoch)return -ESTALE;
 return pipeline.record_written(epoch,sequence,sample);
}
__attribute__((visibility("default")))
void op13_cwb_lifecycle_v1(uintptr_t wrapper,int32_t handle,int32_t enabled,int32_t status,uint32_t phase){
 (void)wrapper;(void)handle;(void)enabled;(void)status;
 // Do not infer ownership from HAL success. Invalidate before a call so even
 // a failed disable cannot leave old capture data trusted. Completion also
 // invalidates: a begin concurrent with that call cannot inherit old state.
 if(phase<=2)lifecycle_generation.fetch_add(1,std::memory_order_acq_rel);
}
__attribute__((visibility("default")))
void op13_cwb_after_fmq_v1(void* events,size_t count){
 if(!events||!count||count>256)return;
 TryLock held;if(!held||!lifecycle_current_locked())return;
 if(batch_route&&batch_route!=1){invalidate_locked();return;}batch_route=1;
 // Stage the batch: a lifecycle callback must be able to revoke a frame
 // without waiting for the FMQ mutex. Commit is linearized at the final
 // generation check; a concurrent later callback applies to the next batch.
 std::array<unsigned char,104*256> staged;
 std::memcpy(staged.data(),events,count*104);
 cwb::BatchStats stats;
 cwb::process_fmq_batch(pipeline,active_epoch,active_handle,active_handle+65536,staged.data(),count,&stats);
#ifdef OP13_CWB_HOST_TEST
 extern void op13_cwb_test_before_commit();
 op13_cwb_test_before_commit();
#endif
 if(lifecycle_current_locked())std::memcpy(events,staged.data(),count*104);
}
__attribute__((visibility("default")))
void op13_cwb_after_hidl_v1(void* events,size_t count,const void* source){
 if(!events||!source||!count||count>256)return;
 TryLock held;if(!held||!lifecycle_current_locked())return;
 if(batch_route&&batch_route!=2){invalidate_locked();return;}batch_route=2;
 std::array<unsigned char,104*256> staged;
 std::memcpy(staged.data(),events,count*104);
 cwb::HidlBatchStats stats;
 const int rc=hidl_batch.process(pipeline,active_epoch,active_handle,staged.data(),source,count,&stats);
 if(rc){invalidate_locked();return;}
#ifdef OP13_CWB_HOST_TEST
 extern void op13_cwb_test_before_commit();
 op13_cwb_test_before_commit();
#endif
 if(lifecycle_current_locked())std::memcpy(events,staged.data(),count*104);
}

}

extern "C" __attribute__((visibility("default")))
void op13_cwb_after_aidl_v3(void* events,size_t count,const void* source){
 if(!events||!source||!count||count>256)return;
 TryLock held;if(!held||!lifecycle_current_locked())return;
 if(batch_route&&batch_route!=3){invalidate_locked();return;}batch_route=3;
 std::array<unsigned char,104*256> staged;std::memcpy(staged.data(),events,count*104);
 cwb::AidlBatchStats stats;
 const int rc=aidl_batch.process(pipeline,active_epoch,active_handle,staged.data(),source,count,&stats);
 cwb_diag_add(CWB_D_PIPELINE_COMPUTED,stats.computed);
 cwb_diag_add(CWB_D_ALIAS_MISSING_RAW,stats.missing_raw);
 cwb_diag_add(CWB_D_CONFLICT,stats.conflicts);cwb_diag_add(CWB_D_LAYOUT_REJECTED,stats.layout_rejected);
 cwb_diag_error(5,stats.last_error);
 if(rc){invalidate_locked();return;}
#ifdef OP13_CWB_HOST_TEST
 extern void op13_cwb_test_before_commit();op13_cwb_test_before_commit();
#endif
 if(lifecycle_current_locked()){
  std::memcpy(events,staged.data(),count*104);
  cwb_diag_add(CWB_D_RAW_COMMITTED,stats.raw_updated);cwb_diag_add(CWB_D_ALIAS_COMMITTED,stats.alias_updated);
 }
}
