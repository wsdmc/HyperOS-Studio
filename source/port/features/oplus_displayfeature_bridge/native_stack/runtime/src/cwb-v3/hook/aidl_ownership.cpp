#include "aidl_ownership.h"
#include <cerrno>
#include <mutex>
#include <algorithm>
extern "C" void op13_cwb_runtime_aidl_managed_v3(uintptr_t,int,int,int,uint32_t);
namespace op13::aidl {
int Ownership::apply(void* wrapper,int op,int handle,int64_t p0,int64_t p1,
                     Activate activate,Batch batch) {
  const int index=handle==kRaw?0:handle==kAlias?1:-1;
  if(index<0) return op==0?activate(wrapper,handle,p0!=0):batch(wrapper,handle,p0,p1);
  if(op<0||op>1 || (op==0 && p0!=0 && p0!=1) ||
     (op==1 && (p0<0||p1<0))) return -EINVAL;
  Leg target[2]={legs[0],legs[1]};
  if(op==0) target[index].on=p0!=0;
  else { target[index].configured=true;target[index].period=p0;target[index].latency=p1; }
  bool on=target[0].on||target[1].on;
  bool have=false;int64_t sample=0,delay=0;
  // Include enabled legs only. A batch for a disabled leg is retained until
  // activate; it cannot slow down or reconfigure the other active subscriber.
  for(const auto& leg:target) if(leg.on) {
    if(!leg.configured) return -EINVAL;
    if(!have) { sample=leg.period;delay=leg.latency;have=true; }
    else { sample=std::min(sample,leg.period);delay=std::min(delay,leg.latency); }
  }
  // With no active owners, validate and install the supplied batch just as
  // Android's batch-before-activate contract requires. Never enable here.
  if(!on && op==1) {sample=p0;delay=p1;have=true;}
  int result=0;
  if(have && (!config_known||sample!=period||delay!=latency||!known)) {
    result=batch(wrapper,kRaw,sample,delay);
    if(result) { known=false;config_known=false;return result; }
    period=sample;latency=delay;config_known=true;
  }
  // Reconcile unknown hardware even when a logical transition is a no-op.
  // After a failed operation, no successful attempt is mistaken for rollback.
  if(op==0 || on) {
    if(!known||on!=physical_on) {
      result=activate(wrapper,kRaw,on);
      if(result) {known=false;config_known=false;return result;}
      known=true;physical_on=on;
    }
  }
  legs[0]=target[0];legs[1]=target[1];
  return 0;
}
}
namespace {
std::mutex control_mutex;
op13::aidl::Ownership ownership;
uintptr_t owner=0;
}
extern "C" __attribute__((visibility("default")))
int op13_cwb_runtime_control_aidl_v3(void* wrapper,int op,int handle,int64_t p0,int64_t p1,
                                   op13::aidl::Activate activate,op13::aidl::Batch batch) {
  if(!wrapper || !activate || !batch || op<0 || op>2) return -EINVAL;
  // Ordinary sensors keep their complete original call and return semantics.
  if(op!=2 && handle!=op13::aidl::kRaw && handle!=op13::aidl::kAlias)
    return op==0?activate(wrapper,handle,p0!=0):batch(wrapper,handle,p0,p1);
  std::lock_guard<std::mutex> lock(control_mutex);
  const auto id=reinterpret_cast<uintptr_t>(wrapper);
  if(op==2 || owner!=id) {
    ownership.reset();owner=id;
    op13_cwb_runtime_aidl_managed_v3(id,0,0,0,2);
    if(op==2) return 0;
  }
  op13_cwb_runtime_aidl_managed_v3(id,ownership.legs[0].on,ownership.legs[1].on,0,0);
  const int result=ownership.apply(wrapper,op,handle,p0,p1,activate,batch);
  op13_cwb_runtime_aidl_managed_v3(id,ownership.legs[0].on,ownership.legs[1].on,result,1);
  return result;
}
