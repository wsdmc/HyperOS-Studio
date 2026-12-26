#include "runtime.h"
#include "diagnostics.h"
#include "core/cwb_aidl_batch.h"
#include "core/cwb_sensor_feature.h"
#include "hook/aidl_ownership.h"
#include <atomic>
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <unistd.h>
extern "C" void op13_cwb_runtime_after_aidl_v3(void*,size_t,const void*);
static std::atomic<int> feedbacks{0},capture_calls{0};
static std::atomic<int64_t> source_time{0};
static std::atomic<int> sent_sequence{0};
static int64_t now(){timespec t{};assert(!clock_gettime(CLOCK_BOOTTIME,&t));return int64_t(t.tv_sec)*1000000000+t.tv_nsec;}
namespace cwb {
Client::~Client(){}void Client::disconnect(){}
int Client::capture(Sample* s){
 if(capture_calls.fetch_add(1))return -ENODATA;
 // The capture precedes an emitted RAW with matching BOOTTIME overlap.
 const int64_t t=now();source_time=t;*s={};s->start_ns=t+7146450;s->end_ns=t+15146450;s->loading=100000000;
 return 0;
}
SensorFeatureClient::~SensorFeatureClient(){}void SensorFeatureClient::disconnect(){}
int SensorFeatureClient::read_calibration(Calibration* c){c->valid=true;for(auto& row:c->white)for(auto& v:row)v=1;return 0;}
int SensorFeatureClient::send_screenshot(const Sample& s,uint16_t sequence){
 // Actual formatter and write-count contract run, only Binder transport mocked.
 char payload[64];size_t length=0;assert(!format_screenshot_feedback(s,sequence,payload,sizeof(payload),&length));
 assert(!check_screenshot_write_count(int32_t(length),length));sent_sequence=sequence;++feedbacks;return 0;
}
}
template<class T,class A>void put(A& a,size_t n,T v){std::memcpy(a.data()+n,&v,sizeof(v));}
template<class T,class A>T get(const A& a,size_t n){T v;std::memcpy(&v,a.data()+n,sizeof(v));return v;}
using Aidl=std::array<unsigned char,96>;using Native=std::array<unsigned char,104>;
static Aidl raw(int64_t t,int sequence,bool alias=false){
 Aidl a{};put(a,0,t);put(a,8,int32_t(alias?0x106a5:0x6a5));put(a,12,int32_t(alias?5:0x1fa267e));a[16]=alias?4:10;put(a,24,alias?123.01f:123.f);
 if(!alias){put(a,28,10.f);put(a,32,0.f);put(a,36,715.f);for(int i=0;i<4;++i){put(a,40+4*i,10000.f);}put(a,84,float(sequence));}
 return a;
}
static Native convert(const Aidl& a){Native n{};assert(!cwb::aidl_converted_event(a.data(),a[16]==4,&n));return n;}
static int act(void*,int h,bool){assert(h==0x6a5);return 0;}
static int batch(void*,int h,int64_t,int64_t){assert(h==0x6a5);return 0;}
int main(){
 Op13CwbSourceBindingV2 b{sizeof(b),2,1,1,1};assert(!op13_cwb_runtime_bind_v2(&b));
 Op13CwbHostObservationV2 host{sizeof(host),2,100,1,4630946756802996883ULL,now(),1,-1,1,-1,0,0};assert(!op13_cwb_runtime_host_v2(&host));
 const auto service=op13_cwb_runtime_service_connect_v2();op13_cwb_runtime_service_available_v2(service,1);op13_cwb_runtime_service_registered_v2(service);
 void* wrapper=reinterpret_cast<void*>(0x123);
 for(int handle:{0x6a5,0x106a5}){assert(!op13_cwb_runtime_control_aidl_v3(wrapper,1,handle,200000000,0,act,batch));assert(!op13_cwb_runtime_control_aidl_v3(wrapper,0,handle,1,0,act,batch));}
 auto initial=raw(now(),0x20000);auto native=convert(initial);op13_cwb_runtime_after_aidl_v3(native.data(),1,initial.data());
 assert(!op13_cwb_runtime_pump_v2());
 // Wait on the real worker's record operation, not merely its Binder success.
 for(int i=0;i<2000&&cwb_diag_get(CWB_D_RECORD_OK)==0;++i)usleep(1000);
 assert(feedbacks==1&&sent_sequence==1&&cwb_diag_get(CWB_D_RECORD_OK)==1);
 assert(cwb_diag_get(CWB_D_CAPTURE_ACCEPTED)==1&&cwb_diag_get(CWB_D_TX8_OK)==1);
 const int64_t t=source_time.load();std::array<Aidl,2> events={raw(t,0x10000|sent_sequence,true),raw(t,0x10000|sent_sequence)};
 std::array<Native,2> outputs={convert(events[0]),convert(events[1])};
 op13_cwb_runtime_after_aidl_v3(outputs.data(),2,events.data());
 assert(cwb_diag_get(CWB_D_SEQUENCE_MATCH)==1&&cwb_diag_get(CWB_D_COMPENSATED)==1);
 assert(cwb_diag_get(CWB_D_RAW_COMMITTED)==1&&cwb_diag_get(CWB_D_ALIAS_COMMITTED)==1);
 assert(get<float>(outputs[0],24)==get<float>(outputs[1],24)&&get<float>(outputs[0],24)!=123.01f&&get<float>(outputs[1],28)==-1.f);
 op13_cwb_runtime_service_available_v2(service,0);op13_cwb_runtime_pump_v2();
 for(int i=0;i<2000&&op13_cwb_sampler_result_v1()==-EINPROGRESS;++i)usleep(1000);
 assert(op13_cwb_sampler_result_v1()!=-EINPROGRESS);assert(op13_cwb_runtime_pump_v2()==-EHOSTDOWN);
 std::puts("Positive full AIDL session passed: real runtime+managed ownership+worker+feedback format/write count+record+sequence match+compensation+RAW/alias commit; only Binder transports replaced");
}
