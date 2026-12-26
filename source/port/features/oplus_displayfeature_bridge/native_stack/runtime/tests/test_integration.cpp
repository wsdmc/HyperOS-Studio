#include "runtime.h"
#include "core/cwb_hook_api.h"
#include "core/cwb_core.h"
#include "core/cwb_sensor_feature.h"
#include <atomic>
#include <cassert>
#include <cerrno>
#include <cstring>
#include <cstdio>
#include <ctime>
#include <unistd.h>

static std::atomic<int> captures{0},feedbacks{0};
static std::atomic<bool> release_capture{false},inside_capture{false};
static std::atomic<bool> release_calibration{false},inside_calibration{false};
static int64_t now(){timespec t{};assert(clock_gettime(CLOCK_BOOTTIME,&t)==0);return int64_t(t.tv_sec)*1000000000+t.tv_nsec;}
// Only actual transport calls are replaced; runtime, worker, hook, calibration
// dispatch, lifecycle generation and batch pipeline are the production source.
namespace cwb {
Client::~Client(){} void Client::disconnect(){}
int Client::capture(Sample* s){
 ++captures;inside_capture=true;while(!release_capture.load())usleep(1000);
 s->start_ns=now();s->end_ns=s->start_ns+8000000;s->loading=100000000;return 0;
}
SensorFeatureClient::~SensorFeatureClient(){} void SensorFeatureClient::disconnect(){}
int SensorFeatureClient::read_calibration(Calibration* c){inside_calibration=true;while(!release_calibration.load())usleep(1000);c->valid=true;for(auto& r:c->white)for(auto& v:r)v=1000;return 0;}
int SensorFeatureClient::send_screenshot(const Sample&,uint16_t){++feedbacks;return 0;}
}
template<class T>static void put(unsigned char* p,int at,T v){std::memcpy(p+at,&v,sizeof(v));}
static void raw(){
 unsigned char e[104]{},h[80]{};auto t=now();
 put(e,0,104);put(e,4,27);put(e,8,0x1fa267e);put(e,16,t);put(e,24,100.f);put(e,28,200.f);put(e,32,1.f);put(e,36,1000.f);
 for(int i=0;i<4;++i)put(e,40+4*i,10000.f);
 put(h,0,t);put(h,8,27);put(h,12,0x1fa267e);std::memcpy(h+16,e+24,64);
 op13_cwb_runtime_after_hidl_v2(e,1,h);
}
static void wait_capture(){for(int i=0;i<2000&&!inside_capture;++i)usleep(1000);assert(inside_capture);}
static void wait_exit(){for(int i=0;i<2000&&op13_cwb_sampler_result_v1()==-EINPROGRESS;++i)usleep(1000);assert(op13_cwb_sampler_result_v1()!=-EINPROGRESS);}
int main(){
 Op13CwbSourceBindingV2 b{sizeof(b),2,1,1,1};assert(op13_cwb_runtime_bind_v2(&b)==0);
 Op13CwbHostObservationV2 h{sizeof(h),2,100,1,4630946756802996883ULL,now(),1,1,1,1,0,0};
 assert(op13_cwb_runtime_host_v2(&h)==0);
 uint64_t service=op13_cwb_runtime_service_connect_v2();
 op13_cwb_runtime_service_available_v2(service,CWB_TRUE);op13_cwb_runtime_service_registered_v2(service);
 op13_cwb_runtime_lifecycle_v2(123,65563,1,0,0);op13_cwb_runtime_lifecycle_v2(123,65563,1,0,1);raw();
 assert(op13_cwb_runtime_pump_v2()==0);
 for(int i=0;i<2000&&!inside_calibration;++i){usleep(1000);}
 assert(inside_calibration);
 // A missing lazy service can block worker calibration indefinitely. Host
 // shutdown/revocation must return without joining that worker; when the
 // service finally appears, the cancelled epoch must never capture/feedback.
 auto lost_at=now();op13_cwb_runtime_host_lost_v2(h.host_instance);
 assert(now()-lost_at<100000000&&op13_cwb_runtime_pump_v2()==-EAGAIN);
 assert(captures==0&&feedbacks==0);release_calibration=true;wait_exit();
 assert(op13_cwb_runtime_pump_v2()==-EHOSTDOWN&&captures==0&&feedbacks==0);
 ++h.host_instance;++h.revision;h.observed_boottime_ns=now();assert(op13_cwb_runtime_host_v2(&h)==0);raw();
 assert(op13_cwb_runtime_pump_v2()==0);wait_capture();
 // A display callback while a synchronous capture is blocked must be atomic
 // invalidation only: it neither waits for Binder nor lets late tx8 happen.
 ++h.revision;h.display_on=0;h.observed_boottime_ns=now();auto t=now();
 assert(op13_cwb_runtime_host_v2(&h)==0);assert(now()-t<100000000);
 assert(op13_cwb_runtime_pump_v2()==-EAGAIN);
 release_capture=true;wait_exit();assert(feedbacks==0);
 assert(op13_cwb_runtime_pump_v2()==-EHOSTDOWN);
 // Restored real observation + new raw frame starts a fresh calibrated epoch.
 ++h.revision;h.display_on=1;h.observed_boottime_ns=now();assert(op13_cwb_runtime_host_v2(&h)==0);raw();
 inside_capture=false;release_capture=false;assert(op13_cwb_runtime_pump_v2()==0);wait_capture();
 // Java observer dying cannot keep a lease alive merely because the sampler
 // has not received another pump. capture_allowed performs its own expiry gate.
 usleep(1550000);release_capture=true;wait_exit();assert(feedbacks==0);
 assert(op13_cwb_runtime_pump_v2()==-EHOSTDOWN);
 // CWB availability includes FOD layers. False and Binder death must also
 // revoke a capture already blocked in tx11 before any sensor tx8 feedback.
 for(int reason=0;reason<2;++reason){
  ++h.revision;h.observed_boottime_ns=now();assert(op13_cwb_runtime_host_v2(&h)==0);
  op13_cwb_runtime_service_available_v2(service,CWB_TRUE);raw();
  inside_capture=false;release_capture=false;assert(op13_cwb_runtime_pump_v2()==0);wait_capture();
  auto began=now();op13_cwb_runtime_service_available_v2(service,reason?CWB_UNKNOWN:CWB_FALSE);
  assert(now()-began<100000000&&op13_cwb_runtime_pump_v2()==-EAGAIN);
  release_capture=true;wait_exit();assert(feedbacks==0&&op13_cwb_runtime_pump_v2()==-EHOSTDOWN);
 }
 op13_cwb_runtime_service_available_v2(service,CWB_TRUE);op13_cwb_runtime_service_registered_v2(service);raw();
 assert(op13_cwb_runtime_pump_v2()==-EHOSTDOWN);
 assert(captures==4);
 std::puts("CWB runtime + worker + hook: lazy calibration wait permits nonblocking host loss; blocked tx11 display/availability/death and host expiry prevent tx8 feedback");
}
