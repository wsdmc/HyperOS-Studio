#include "runtime.h"
#include "core/cwb_core.h"
#include "profile_identity.h"
#include "cwb_source_binding.inc"
#include "core/cwb_log.h"
#include <pthread.h>
#include <atomic>
#include <cerrno>
#include <unistd.h>

namespace {
std::atomic<uint64_t> active{0},dead{0};
pthread_mutex_t start_lock=PTHREAD_MUTEX_INITIALIZER;
bool started=false;
void died(uint64_t id){
 if(active.load(std::memory_order_acquire)!=id)return;
 dead.store(id,std::memory_order_release);
 CWB_LOG_RATE("CWB service death generation=%llu",(unsigned long long)id);
 op13_cwb_runtime_service_available_v2(id,CWB_UNKNOWN);
}
void available(uint64_t id,int value){
 if(active.load(std::memory_order_acquire)!=id||dead.load(std::memory_order_acquire)==id)return;
 static std::atomic<int> previous{-2};
 if(previous.exchange(value)!=value){CWB_LOG_RATE("CWB availability=%d generation=%llu",value,(unsigned long long)id);}
 op13_cwb_runtime_service_available_v2(id,value);
}
void* run(void*){
 uint64_t binding_revision=1;
 // Persistent observation is separate from worker epochs. A false callback
 // stops capture, while this connection stays alive to receive a later true.
 for(;;){
  Op13CwbSourceBindingV2 binding{sizeof(binding),2,++binding_revision,CWB_UNKNOWN,kCwbRawSourceBoottime};
  if(op13_cwb_runtime_bind_v2(&binding)){usleep(2000000);continue;}
  const int profile_rc=cwb_verify_live_profile();
  if(profile_rc){CWB_LOG_RATE("Profile unbound: live identity rc=%d",profile_rc);usleep(2000000);continue;}
  binding.revision=++binding_revision;binding.exact_profile=CWB_TRUE;
  if(op13_cwb_runtime_bind_v2(&binding)){usleep(2000000);continue;}
  CWB_LOG_RATE("Profile bound: project23821/sun/A0019/P_3 -> Main_1_3");
  const uint64_t id=op13_cwb_runtime_service_connect_v2();active=id;
  cwb::Client client;client.set_death_watch(id,died);
  int rc=client.observe_availability(id,available);
  CWB_LOG_RATE("CWB availability registration rc=%d generation=%llu",rc,(unsigned long long)id);
  if(!rc&&dead.load(std::memory_order_acquire)!=id){
   op13_cwb_runtime_service_registered_v2(id);
   while(dead.load(std::memory_order_acquire)!=id)usleep(500000);
  }
  active=0;op13_cwb_runtime_service_available_v2(id,CWB_UNKNOWN);
  // Unregister/death unlink may transact. Only this thread owns them.
  client.disconnect();usleep(2000000);
 }
 return nullptr;
}
}
extern "C" int op13_cwb_runtime_observer_start_v2(){
 pthread_mutex_lock(&start_lock);
 int rc=0;
 if(!started){pthread_t thread;rc=pthread_create(&thread,nullptr,run,nullptr);if(!rc){pthread_detach(thread);started=true;}}
 pthread_mutex_unlock(&start_lock);return -rc;
}
