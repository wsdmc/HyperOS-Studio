#include "core/cwb_aidl_batch.h"
#include <cassert>
#include <cerrno>
#include <cstring>
#include <iostream>
using namespace cwb;
using Bytes=std::array<unsigned char,104>;
template<class T>void put(Bytes& b,size_t at,T v){std::memcpy(b.data()+at,&v,sizeof(v));}
template<class T>T get(const Bytes& b,size_t at){T v;std::memcpy(&v,b.data()+at,sizeof(v));return v;}
static Calibration calibration(){Calibration c;c.valid=true;for(auto& row:c.white)for(auto& v:row)v=1;return c;}
static Sample shot(int64_t t){Sample s;s.start_ns=t+7146450;s.end_ns=t+15146450;s.loading=100000000;return s;}
static Bytes raw(int64_t t,int seq){
 Bytes b{};put(b,0,int32_t(104));put(b,4,int32_t(27));put(b,8,kRawLightType);put(b,16,t);
 put(b,24,123.f);put(b,28,10.f);put(b,32,1.f);put(b,36,1000.f);
 for(int i=0;i<4;++i){put(b,40+4*i,10000.f);}
 put(b,84,float(seq));return b;
}
using Aidl=std::array<unsigned char,96>;
static Aidl event(int64_t t,int seq,bool alias=false){
 auto r=raw(t,seq);Aidl a{};std::memcpy(a.data(),r.data()+16,8);std::memcpy(a.data()+8,r.data()+4,8);
 std::memcpy(a.data()+24,r.data()+24,alias?4:64);a[16]=alias?4:10;
 int32_t h=alias?65563:27,ty=alias?5:kRawLightType;std::memcpy(a.data()+8,&h,4);std::memcpy(a.data()+12,&ty,4);
 if(alias){float lux=123.01f;std::memcpy(a.data()+24,&lux,4);}return a;
}
static Bytes convert(const Aidl& a){Bytes out{};assert(!aidl_converted_event(a.data(),a[16]==4,&out));return out;}
int main(){
 constexpr int64_t t=1000000000;EventPipeline pipeline;AidlBatchState state;AidlBatchStats stats;
 auto reset=[&](uint64_t epoch){assert(!pipeline.reset(epoch,27,calibration(),false));state.reset(epoch,27);assert(!pipeline.record_written(epoch,1,shot(t)));};
 auto a=event(t,0x10001,true),r=event(t,0x10001);reset(1);
 // RAW first in one read and alias in another use the exact cached output.
 auto ro=convert(r),ao=convert(a);assert(!state.process(pipeline,1,27,ro.data(),r.data(),1,&stats));assert(stats.raw_updated==1);
 assert(!state.process(pipeline,1,27,ao.data(),a.data(),1,&stats));assert(stats.alias_updated==1&&get<float>(ro,24)==get<float>(ao,24));
 // Full RAW payload collision invalidates the session; no output is published.
 auto collision=r;collision[40]^=1;auto co=convert(collision),original=co;
 assert(state.process(pipeline,1,27,co.data(),collision.data(),1,&stats)==-EPROTO&&stats.conflicts==1&&co==original&&!pipeline.capture_allowed());
 // Same-batch conflict is caught before either copy is evaluated.
 reset(2);std::array<Aidl,3> sources={a,r,collision};std::array<Bytes,3> dest={convert(a),convert(r),convert(collision)};const auto keep=dest;
 assert(state.process(pipeline,2,27,dest.data(),sources.data(),3,&stats)==-EPROTO&&stats.computed==0&&dest==keep);
 // A malformed converted tail or discriminant is not trusted as real source.
 reset(3);ro=convert(r);ro[100]=1;original=ro;
 assert(state.process(pipeline,3,27,ro.data(),r.data(),1,&stats)==-EPROTO&&stats.layout_rejected==1&&ro==original);
 reset(4);auto tag=r;tag[16]=4;ro=convert(r);original=ro;
 assert(state.process(pipeline,4,27,ro.data(),tag.data(),1,&stats)==-EPROTO&&ro==original);
 // Cached pending RAW remains pending even if its screenshot arrives later.
 assert(!pipeline.reset(5,27,calibration(),false));state.reset(5,27);ro=convert(r);ao=convert(a);
 assert(!state.process(pipeline,5,27,ro.data(),r.data(),1,&stats)&&stats.raw_updated==0);
 assert(!pipeline.record_written(5,1,shot(t)));assert(!state.process(pipeline,5,27,ao.data(),a.data(),1,&stats)&&stats.alias_updated==0);
 // Bounded eviction and old-epoch rejection cannot rerun compensation.
 reset(6);for(int i=0;i<514;++i){auto e=event(t+i*1000000,1);auto n=convert(e);assert(!state.process(pipeline,6,27,n.data(),e.data(),1,&stats));}
 ro=convert(r);assert(!state.process(pipeline,6,27,ro.data(),r.data(),1,&stats)&&stats.expired==1);
 state.reset(7,27);assert(state.process(pipeline,6,27,ro.data(),r.data(),1,&stats)==-ESTALE);
 assert(!state.process(pipeline,7,27,nullptr,nullptr,0,&stats));assert(state.process(pipeline,7,27,ro.data(),r.data(),257,&stats)==-EINVAL);
 std::cout<<"AIDL adapter: RAW-first split, asymmetric alias lux, whole-RAW collision, converter/tag rejection, pending cache and bounded eviction passed\n";
}
