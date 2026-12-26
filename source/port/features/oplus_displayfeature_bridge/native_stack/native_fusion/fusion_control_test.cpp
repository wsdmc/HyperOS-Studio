#include "fusion_control.h"
#include <cassert>
#include <cstdio>
using op13fusion::Controls;
struct Hardware {
 int batchCalls=0,activateCalls=0,batchError=0,activateError=0;
 int64_t period=0,timeout=0;bool on=false;
 int batch(int64_t p,int64_t t){++batchCalls;if(batchError)return batchError;period=p;timeout=t;return 0;}
 int activate(bool enabled){++activateCalls;if(activateError)return activateError;on=enabled;return 0;}
};
int main(){
 Controls c;Hardware h;void* a=reinterpret_cast<void*>(1);void* b=reinterpret_cast<void*>(2);void* inactive=reinterpret_cast<void*>(3);
 auto batch=[&](int64_t p,int64_t t){return h.batch(p,t);};auto activate=[&](bool on){return h.activate(on);};
 assert(!c.batch(a,100000000,500000000,batch));
 assert(!c.activate(a,true,batch,activate)&&h.on&&c.enabled());
 assert(!c.batch(b,50000000,100000000,batch)&&h.period==100000000);
 assert(!c.activate(b,true,batch,activate)&&h.period==50000000&&h.timeout==100000000&&h.activateCalls==1);
 int calls=h.batchCalls;assert(!c.batch(inactive,1000000,0,batch)&&h.batchCalls==calls);
 assert(!c.activate(b,false,batch,activate)&&h.on&&h.period==100000000&&h.timeout==500000000);
 h.activateError=-EIO;assert(c.activate(a,false,batch,activate)==-EIO&&c.enabled()&&h.on);
 h.activateError=0;assert(!c.activate(a,false,batch,activate)&&!c.enabled()&&!h.on);
 h.batchError=-EIO;calls=h.activateCalls;assert(c.activate(b,true,batch,activate)==-EIO&&h.activateCalls==calls&&!c.enabled());
 h.batchError=0;h.activateError=-EAGAIN;assert(c.activate(b,true,batch,activate)==-EAGAIN&&!c.enabled());
 h.activateError=0;assert(!c.activate(b,true,batch,activate)&&c.enabled()&&h.on);
 h.batchError=-EIO;assert(c.batch(b,30000000,0,batch)==-EIO&&h.period==200000000);
 h.batchError=0;assert(!c.batch(b,30000000,0,batch)&&h.period==30000000&&h.timeout==0);
 Controls capacity;Hardware many;auto mb=[&](int64_t p,int64_t t){return many.batch(p,t);};auto ma=[&](bool on){return many.activate(on);};
 for(uintptr_t i=1;i<=128;++i)assert(!capacity.activate(reinterpret_cast<void*>(i),true,mb,ma));
 assert(capacity.activate(reinterpret_cast<void*>(129),true,mb,ma)==-ENOSPC&&capacity.count()==128);
 for(uintptr_t i=1;i<=128;++i)assert(!capacity.batch(reinterpret_cast<void*>(i),200000000,0,mb));
 assert(capacity.batch(reinterpret_cast<void*>(129),200000000,0,mb)==-ENOSPC);
 assert(!capacity.activate(reinterpret_cast<void*>(1),false,mb,ma));
 assert(!capacity.batch(reinterpret_cast<void*>(129),100000000,0,mb));
 Controls policy;Hardware ph;auto pb=[&](int64_t p,int64_t t){return ph.batch(p,t);};auto pa=[&](bool on){return ph.activate(on);};
 assert(!policy.batch(a,100000000,900000000,pb));policy.setSuspended(a,true);
 assert(!policy.activate(a,true,pb,pa)&&!ph.on&&policy.count()==1);
 assert(!policy.suspend(a,false,pb,pa)&&ph.on&&ph.period==100000000&&ph.timeout==900000000);
 assert(!policy.batch(b,50000000,200000000,pb));assert(!policy.activate(b,true,pb,pa)&&ph.period==50000000);
 assert(!policy.suspend(b,true,pb,pa)&&ph.on&&ph.period==100000000);
 ph.activateError=-EIO;assert(policy.suspend(a,true,pb,pa)==-EIO&&ph.on);
 ph.activateError=0;assert(!policy.suspend(a,true,pb,pa)&&!ph.on&&policy.count()==2);
 assert(!policy.suspend(b,false,pb,pa)&&ph.on&&ph.period==50000000&&ph.timeout==200000000);
 assert(!policy.activate(b,false,pb,pa)&&!ph.on&&policy.count()==1);
 assert(!policy.suspend(a,false,pb,pa)&&ph.on&&ph.period==100000000);
 ph.activateError=-EIO;assert(policy.destroy(a,pb,pa)==-EIO&&policy.count()==0&&ph.on);
 ph.activateError=0;assert(!policy.reconcile(pb,pa)&&!ph.on);
 assert(!policy.activate(a,true,pb,pa)&&ph.period==200000000&&ph.timeout==0); // destroyed config was retired
 policy.forget(a);assert(!policy.batch(a,70000000,0,pb));assert(!policy.activate(a,true,pb,pa)&&ph.period==70000000); // reused address gets only new config
 std::puts("PASS: client aggregation, inactive batch, defaults, hardware error retry, disable retry, capacity errors");
}
