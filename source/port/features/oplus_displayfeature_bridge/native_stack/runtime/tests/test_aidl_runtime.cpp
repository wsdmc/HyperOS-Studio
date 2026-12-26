#include "runtime.h"
#include "diagnostics.h"
#include "core/cwb_aidl_batch.h"
#include "core/cwb_hook_api.h"
#include "hook/aidl_ownership.h"
#include <array>
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstring>
extern "C" void op13_cwb_runtime_after_aidl_v3(void*,size_t,const void*);
static int64_t clock_ns=10000000000LL;
int64_t op13_cwb_test_clock(){return clock_ns;}
static int worker_result=-ENODEV,starts=0;
static uint64_t worker_epoch=0;
extern "C" int op13_cwb_sampler_start_v1(const Op13CwbSamplingLeaseV1* l){
 double cal[36];for(auto& v:cal)v=1;
 int rc=op13_cwb_begin_at_v1(l->epoch,l->raw_handle,cal,36,0,l->lifecycle_generation);
 if(!rc){++starts;worker_epoch=l->epoch;worker_result=-EINPROGRESS;}return rc;
}
extern "C" void op13_cwb_sampler_cancel_v1(){worker_result=-ECANCELED;}
extern "C" int op13_cwb_sampler_join_v1(){assert(worker_result!=-EINPROGRESS);return 0;}
extern "C" int op13_cwb_sampler_result_v1(){return worker_result;}
using Aidl=std::array<unsigned char,96>;
using Native=std::array<unsigned char,104>;
template<class T,class A>void put(A& out,size_t offset,T v){std::memcpy(out.data()+offset,&v,sizeof(v));}
template<class T,class A>T get(const A& in,size_t offset){T v;std::memcpy(&v,in.data()+offset,sizeof(v));return v;}
static Aidl sample(int64_t timestamp,int seq=0x20000,bool alias=false){
 Aidl a{};put(a,0,timestamp);put(a,8,int32_t(alias?0x106a5:0x6a5));put(a,12,int32_t(alias?5:0x1fa267e));a[16]=alias?4:10;
 put(a,24,alias?123.01f:123.f);
 if(!alias){put(a,28,10.f);put(a,32,0.f);put(a,36,715.f);for(int i=0;i<4;++i)put(a,40+4*i,10000.f);put(a,84,float(seq));}
 return a;
}
static Native converted(const Aidl& a){Native n{};assert(cwb::aidl_converted_event(a.data(),get<int32_t>(a,12)==5,&n)==0);return n;}
static void input(int64_t timestamp,int seq=0x20000){auto a=sample(timestamp,seq);auto n=converted(a);op13_cwb_runtime_after_aidl_v3(n.data(),1,a.data());}
static Op13CwbRuntimeStatusV2 status(){Op13CwbRuntimeStatusV2 s{};s.size=sizeof(s);s.version=2;assert(!op13_cwb_runtime_status_v2(&s));return s;}
static Op13CwbHostObservationV2 host{sizeof(host),2,100,1,4630946756802996883ULL,clock_ns,1,-1,1,-1,0,0};
static void publish(){++host.revision;host.observed_boottime_ns=clock_ns;assert(!op13_cwb_runtime_host_v2(&host));}
static int physical_on=0,activations=0,batches=0;
static int act(void*,int h,bool on){assert(h==0x6a5);physical_on=on;++activations;return 0;}
static int batch(void*,int h,int64_t,int64_t){assert(h==0x6a5);++batches;return 0;}
static int control(int op,int h,int64_t a=0,int64_t b=0){return op13_cwb_runtime_control_aidl_v3(reinterpret_cast<void*>(0x123),op,h,a,b,act,batch);}
static void setup_pair(){assert(!control(2,0));assert(!control(1,0x6a5,200000000));assert(!control(1,0x106a5,250000000));assert(!control(0,0x6a5,1));assert(!control(0,0x106a5,1));}
static void record(int64_t t,int sequence){
 int64_t begin=t+7146450,end=t+15146450;
 int32_t words[9]={0,0,0,0,int32_t(uint64_t(begin)>>32),int32_t(begin),int32_t(uint64_t(end)>>32),int32_t(end),100000000};
 assert(!op13_cwb_record_written_v1(worker_epoch,uint16_t(sequence),words,9));
}
static void finish_worker(){worker_result=-ECANCELED;op13_cwb_runtime_pump_v2();}
int main(){
 Op13CwbSourceBindingV2 binding{sizeof(binding),2,1,1,1};assert(!op13_cwb_runtime_bind_v2(&binding));publish();
 auto service=op13_cwb_runtime_service_connect_v2();op13_cwb_runtime_service_available_v2(service,1);op13_cwb_runtime_service_registered_v2(service);
 setup_pair();input(clock_ns);assert(status().blocked==0);assert(physical_on&&activations==1);
 // Actual merge publishes both logical subscriptions while issuing one enable.
 assert(!op13_cwb_runtime_pump_v2());assert(starts==1);record(clock_ns,1);
 std::array<Aidl,2> wire={sample(clock_ns,0x10001,true),sample(clock_ns,0x10001,false)};
 std::array<Native,2> native={converted(wire[0]),converted(wire[1])};auto original=native;
 op13_cwb_runtime_after_aidl_v3(native.data(),2,wire.data());
 assert(get<float>(native[0],24)==get<float>(native[1],24));assert(get<float>(native[0],24)!=123.01f);assert(get<float>(native[1],28)==-1);
 for(size_t i=0;i<104;++i)if(i<24||i>=28)assert(native[0][i]==original[0][i]);
 assert(cwb_diag_get(CWB_D_SEQUENCE_MATCH)==1&&cwb_diag_get(CWB_D_RAW_COMMITTED)==1&&cwb_diag_get(CWB_D_ALIAS_COMMITTED)==1);
 // Full runtime->adapter replay at identical timestamp does not revoke or recompute.
 const auto life=op13_cwb_lifecycle_generation_v1();native=original;
 op13_cwb_runtime_after_aidl_v3(native.data(),2,wire.data());assert(status().blocked==0&&op13_cwb_lifecycle_generation_v1()==life);
 assert(cwb_diag_get(CWB_D_SEQUENCE_MATCH)==1&&cwb_diag_get(CWB_D_RAW_COMMITTED)==2);
 // An alias has no RGBC. Split alias-first must leave both copies unchanged.
 clock_ns+=20000000;publish();auto alias=sample(clock_ns,0x10002,true),raw=sample(clock_ns,0x10002);auto ao=converted(alias),ro=converted(raw);const auto old_a=ao,old_r=ro;
 op13_cwb_runtime_after_aidl_v3(ao.data(),1,alias.data());op13_cwb_runtime_after_aidl_v3(ro.data(),1,raw.data());
 assert(ao==old_a&&ro==old_r&&cwb_diag_get(CWB_D_ALIAS_MISSING_RAW)==1);
 // A same-time changed RAW ends the active pipeline before publishing changes.
 auto conflict=wire[1];put(conflict,40,9999.f);auto co=converted(conflict);auto before=co;
 // New source timestamp is needed because runtime rejects truly backwards RAW.
 put(conflict,0,clock_ns);co=converted(conflict);before=co;
 op13_cwb_runtime_after_aidl_v3(co.data(),1,conflict.data());assert(co==before);
 // Disable one leg keeps hardware on; a new frame is required after control.
 finish_worker();assert(!control(0,0x6a5,0));assert(physical_on==1&&activations==1);input(clock_ns);assert(status().blocked==0);
 // Same-pointer reconnect and new activation never trust a queued older RAW.
 clock_ns+=100000000;setup_pair();input(clock_ns-10000000);assert(status().blocked&CWB_BLOCK_RAW);
 input(clock_ns);assert(status().blocked==0);
 // Four arrivals yield3 stable intervals at the observed~1.0629sec cadence.
 for(int i=0;i<3;++i){clock_ns+=1062900000;publish();input(clock_ns);assert(status().blocked==0);}
 char diagnostic[2048]{};assert(!op13_cwb_runtime_diagnostic_v3(diagnostic,sizeof(diagnostic)));
 assert(std::strstr(diagnostic,"raw_limit_ms=1312")&&std::strstr(diagnostic,"cadence_n=3"));
 clock_ns+=1100000000;publish();assert(op13_cwb_runtime_guard_v2()==0);
 clock_ns+=220000000;publish();assert(op13_cwb_runtime_guard_v2()==-EHOSTDOWN);assert(status().blocked&CWB_BLOCK_RAW);
 // An outlier/future/backwards/unsafe frame cannot expand the limit.
 input(clock_ns);clock_ns+=1600000000;publish();input(clock_ns);
 assert(!op13_cwb_runtime_diagnostic_v3(diagnostic,sizeof(diagnostic)));assert(std::strstr(diagnostic,"raw_limit_ms=1000"));
 input(clock_ns+1);assert(status().blocked&CWB_BLOCK_RAW);input(clock_ns);assert(status().blocked==0);
 auto unsafe=sample(clock_ns+1);put(unsafe,32,2.f);auto un=converted(unsafe);++clock_ns;op13_cwb_runtime_after_aidl_v3(un.data(),1,unsafe.data());assert(status().blocked&CWB_BLOCK_RAW);
 input(clock_ns);assert(status().blocked==0);input(clock_ns-1);assert(status().blocked&CWB_BLOCK_RAW);
 input(clock_ns);host.display_on=0;publish();host.display_on=1;publish();assert(status().blocked&CWB_BLOCK_RAW);input(clock_ns);
 assert(!op13_cwb_runtime_diagnostic_v3(diagnostic,sizeof(diagnostic)));assert(std::strstr(diagnostic,"raw_limit_ms=1000")&&std::strstr(diagnostic,"cadence_n=0"));
 // Wrong AIDL tag/native converter layout is rejected without any event write.
 auto malformed=sample(clock_ns+1);auto mn=converted(malformed);malformed[16]=4;before=mn;++clock_ns;
 op13_cwb_runtime_after_aidl_v3(mn.data(),1,malformed.data());assert(mn==before&&(status().blocked&CWB_BLOCK_RAW));
 // Final leg disable reaches actual hardware and removes authorization.
 assert(!control(0,0x6a5,0));assert(!control(0,0x106a5,0));assert(!physical_on);input(clock_ns);assert(status().blocked&CWB_BLOCK_SUBSCRIPTION);
 std::puts("AIDL runtime+ownership+pipeline: real96-byte conversion, alias-first paired rewrite, exact replay, missing-RAW split, managed dual ownership, stale reconnect,3-interval bounded cadence, stopped/outlier/invalid stream and display re-entry passed");
}
