#include "cwb_worker_api.h"
#include "cwb_worker.h"
#include <cerrno>
#include <new>
#include <atomic>
namespace {
pthread_mutex_t control=PTHREAD_MUTEX_INITIALIZER;
std::atomic<cwb::SamplingWorker*> worker{nullptr};
struct TryLock {
 bool held=pthread_mutex_trylock(&control)==0;
 ~TryLock(){if(held)pthread_mutex_unlock(&control);}
};
}
extern "C" {
__attribute__((visibility("default")))
int op13_cwb_sampler_start_v1(const Op13CwbSamplingLeaseV1* wire){
 if(!wire||wire->size!=sizeof(*wire)||wire->version!=1)return -EINVAL;
 if((wire->verified_flags&~0x7ffU)||(wire->verified_flags&0x3ffU)!=0x3ffU)return -EOPNOTSUPP;
 cwb::SamplingLease lease;
 lease.epoch=wire->epoch;lease.lifecycle_generation=wire->lifecycle_generation;
 lease.start_boottime_ns=wire->start_boottime_ns;lease.raw_handle=wire->raw_handle;
 lease.exact_profile=lease.raw_stream=lease.clock_verified=lease.subscribed=
 lease.display_on=lease.pwm=lease.main_panel=lease.no_factory_fod_flash=
 lease.exclusive_screenshot_owner=true;
 lease.cct_subscribed=(wire->verified_flags&0x400U)!=0;
 TryLock held;if(!held.held)return -EAGAIN;
 auto* instance=worker.load(std::memory_order_acquire);
 if(!instance){
  instance=new(std::nothrow)cwb::SamplingWorker;
  if(!instance)return -ENOMEM;
  // Retained for process lifetime: cancel never races destruction/unload.
  worker.store(instance,std::memory_order_release);
 }
 return instance->start(lease);
}
__attribute__((visibility("default")))
void op13_cwb_sampler_cancel_v1(){
 if(auto* instance=worker.load(std::memory_order_acquire))instance->cancel();
}
__attribute__((visibility("default")))
int op13_cwb_sampler_join_v1(){
 TryLock held;if(!held.held)return -EAGAIN;
 auto* instance=worker.load(std::memory_order_acquire);
 return instance?instance->join():0;
}
__attribute__((visibility("default")))
int op13_cwb_sampler_result_v1(){
 auto* instance=worker.load(std::memory_order_acquire);
 return instance?instance->result():-ENODEV;
}
}
