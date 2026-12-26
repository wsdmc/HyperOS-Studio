#include "runtime.h"
#include "diagnostics.h"
#include "core/cwb_aidl_batch.h"
#include <cstdio>
extern "C" void op13_cwb_after_aidl_v3(void*,size_t,const void*);
#ifdef OP13_CWB_FAKE_CLOCK
extern int64_t op13_cwb_test_clock();
#endif
#include "core/cwb_hook_api.h"
#include "core/cwb_raw_event.h"
#include <pthread.h>
#include <atomic>
#include <cerrno>
#include <cstring>
#include <time.h>

namespace {
constexpr int64_t kHostLifetime=1500000000LL,kRawLifetime=1000000000LL;
pthread_mutex_t state_lock=PTHREAD_MUTEX_INITIALIZER,control_lock=PTHREAD_MUTEX_INITIALIZER;
struct Lock { pthread_mutex_t* m; bool held;
 explicit Lock(pthread_mutex_t* v,bool wait=false):m(v),held((wait?pthread_mutex_lock(v):pthread_mutex_trylock(v))==0){}
 ~Lock(){if(held)pthread_mutex_unlock(m);}
};
struct Activation { int32_t handle=-1,enabled=0; bool pending=false; };
struct State {
 uint64_t binding_revision=0,host_instance=0,host_revision=0,epoch=0;
 uint64_t input_revision=1,worker_revision=0,failed_revision=0;
 uint64_t retired_host=0;
 bool profile=false,source=false,worker=false;
 uint64_t connection=0;int available=CWB_UNKNOWN;bool registered=false,connection_lost=true;
 uintptr_t wrapper=0;
 Activation calls[32]{};
 // HIDL is below SensorDevice's per-client merge. These are actual hardware
 // activation states, not client reference counts, and raw/alias conflict.
 int32_t enabled_handles[32]{}; unsigned enabled_count=0;
 bool aidl_managed=false,aidl_pending=false;
 int32_t raw_handle=-1; bool raw_safe=false;
 int64_t cadence_last=0,cadence_interval=0,raw_lifetime=kRawLifetime,stream_cutoff=0;
 unsigned cadence_stable=0;
 int64_t raw_time=0,host_time=0;
 uint64_t display_id=0;
 int display=CWB_UNKNOWN,fod=CWB_UNKNOWN,flash=CWB_UNKNOWN,owner=CWB_UNKNOWN;
 bool cct=false; int last_result=0;
} state;
std::atomic<bool> lost_events{false};
std::atomic<bool> dropped_raw{false};
int64_t now(){
#ifdef OP13_CWB_FAKE_CLOCK
 return op13_cwb_test_clock();
#else
 timespec t{};if(clock_gettime(CLOCK_BOOTTIME,&t))return 0;return int64_t(t.tv_sec)*1000000000+t.tv_nsec;
#endif
}
bool fact(int v){return v>=CWB_UNKNOWN&&v<=CWB_TRUE;}
void revoke(){op13_cwb_revoke_at_v1(op13_cwb_lifecycle_generation_v1());}
void invalidate_raw(){state.raw_safe=false;state.raw_time=0;
 state.cadence_last=state.cadence_interval=0;state.cadence_stable=0;state.raw_lifetime=kRawLifetime;
}
void observe_cadence(int64_t timestamp){
 if(state.cadence_last&&timestamp>state.cadence_last){
  const int64_t gap=timestamp-state.cadence_last;
  // Three consecutive same-source intervals, agreeing within10%, are needed.
  // One late/outlier sample resets the estimate. The extra250ms is one worker
  // poll interval, not a profile coefficient; every lease remains <=1.5s.
  if(gap>0&&gap<=1250000000LL){
   if(state.cadence_interval&&gap*10>=state.cadence_interval*9&&gap*10<=state.cadence_interval*11){
    if(state.cadence_stable<3)++state.cadence_stable;
   }else{state.cadence_stable=1;state.raw_lifetime=kRawLifetime;}
   state.cadence_interval=gap;
   if(state.cadence_stable>=3){
    const int64_t proposed=gap+250000000LL;
    state.raw_lifetime=proposed>kRawLifetime?proposed:kRawLifetime;
    if(state.raw_lifetime>1500000000LL)state.raw_lifetime=1500000000LL;
   }
  }else{state.cadence_stable=0;state.cadence_interval=0;state.raw_lifetime=kRawLifetime;}
 }
 state.cadence_last=timestamp;
}
bool enabled(int32_t h){for(unsigned i=0;i<state.enabled_count;++i)if(state.enabled_handles[i]==h)return true;return false;}
void set_enabled(int32_t h,bool on){
 for(unsigned i=0;i<state.enabled_count;++i)if(state.enabled_handles[i]==h){
  if(!on){state.enabled_handles[i]=state.enabled_handles[--state.enabled_count];} return;
 }
 if(on){if(state.enabled_count<32)state.enabled_handles[state.enabled_count++]=h;else lost_events=true;}
}
void reset_stream(){state.aidl_managed=false;state.aidl_pending=false;state.wrapper=0;state.enabled_count=0;state.raw_handle=-1;invalidate_raw();for(auto& c:state.calls)c=Activation{};}
uint32_t blocked(int64_t t){
 uint32_t b=0;
 if(!state.profile||!state.source)b|=CWB_BLOCK_BINDING;
 bool busy=false;for(const auto& c:state.calls)busy|=c.pending;
 // An independently active raw client and alias client target one qsh handle.
 // Current wrapper does not merge ownership. Refuse that ambiguous case.
 bool raw=state.raw_handle>=0&&enabled(state.raw_handle);
 bool alias=state.raw_handle>=0&&enabled(state.raw_handle+65536);
 if(!state.wrapper||busy||state.aidl_pending||(state.aidl_managed?(!raw&&!alias):(raw==alias)))b|=CWB_BLOCK_SUBSCRIPTION;
 if(!state.raw_safe||state.raw_time<=0||t<state.raw_time||t-state.raw_time>state.raw_lifetime)b|=CWB_BLOCK_RAW;
 if(!state.host_instance||state.host_time<=0||t<state.host_time||t-state.host_time>kHostLifetime)b|=CWB_BLOCK_HOST;
 if(state.display!=CWB_TRUE||(state.display_id!=4630946756802996883ULL&&state.display_id!=4630946983774026899ULL))b|=CWB_BLOCK_DISPLAY;
 // Stock CwbService gates FOD layers through onAvailableStatusChanged.
 // Biometric scheduler IDLE is not an optical completion prerequisite.
 if(state.flash!=CWB_TRUE)b|=CWB_BLOCK_FLASH;
 // Stock clients share this service; a process-wide worker claim is sufficient
 // for the audited disabled legacy qsh screenshot path. No invented lease.
 if(!state.registered||state.available!=CWB_TRUE)b|=CWB_BLOCK_SERVICE;
 if(dropped_raw.load(std::memory_order_acquire))b|=CWB_BLOCK_RAW;
 if(lost_events.load(std::memory_order_acquire))b|=CWB_BLOCK_SUBSCRIPTION;
 if(state.failed_revision==state.input_revision)b|=CWB_BLOCK_WORKER;
 return b;
}
}
#define API extern "C" __attribute__((visibility("default")))
API uint64_t op13_cwb_runtime_service_connect_v2(){
 Lock l(&state_lock,true);revoke();++state.input_revision;invalidate_raw();
 state.available=CWB_UNKNOWN;state.registered=false;state.connection_lost=false;return ++state.connection;
}
API void op13_cwb_runtime_service_available_v2(uint64_t id,int available){
 if(!id||!fact(available))return;
 Lock l(&state_lock,true);if(id!=state.connection||state.connection_lost)return;
 if(available!=state.available){revoke();++state.input_revision;invalidate_raw();}
 state.available=available;if(available==CWB_UNKNOWN){state.registered=false;state.connection_lost=true;}
}
API void op13_cwb_runtime_service_registered_v2(uint64_t id){
 Lock l(&state_lock,true);if(id==state.connection&&!state.connection_lost&&!state.registered){
  revoke();++state.input_revision;invalidate_raw();state.registered=true;
 }
}
API int op13_cwb_runtime_bind_v2(const Op13CwbSourceBindingV2* b){
 if(!b||b->size!=sizeof(*b)||b->version!=2||!b->revision||!fact(b->exact_profile)||!fact(b->raw_source_boottime))return -EINVAL;
 Lock l(&state_lock,true);if(b->revision<=state.binding_revision)return -ESTALE;
 revoke();++state.input_revision;state.binding_revision=b->revision;state.profile=b->exact_profile==CWB_TRUE;state.source=b->raw_source_boottime==CWB_TRUE;invalidate_raw();return 0;
}
API int op13_cwb_runtime_host_v2(const Op13CwbHostObservationV2* h){
 if(!h||h->size!=sizeof(*h)||h->version!=2||!h->host_instance||!h->revision||h->reserved||
    !fact(h->display_on)||!fact(h->fod_clear)||!fact(h->flash_clear)||!fact(h->screenshot_exclusive)||
    (h->cct_subscribed!=0&&h->cct_subscribed!=1))return -EINVAL;
 const int64_t t=now();if(h->observed_boottime_ns<=0||h->observed_boottime_ns>t||t-h->observed_boottime_ns>kHostLifetime)return -ESTALE;
 Lock l(&state_lock,true);
 if(h->host_instance<=state.retired_host)return -ESTALE;
 if(state.host_instance&&state.host_instance!=h->host_instance)return -EBUSY;
 if(h->host_instance==state.host_instance&&h->revision<=state.host_revision)return -ESTALE;
 const bool changed=state.host_instance!=h->host_instance||state.display_id!=h->display_id||state.display!=h->display_on||
  state.flash!=h->flash_clear||state.cct!=bool(h->cct_subscribed)||state.host_time<=0||
  t<state.host_time||t-state.host_time>kHostLifetime;
 if(changed){revoke();++state.input_revision;invalidate_raw();}
 state.host_instance=h->host_instance;state.host_revision=h->revision;state.host_time=h->observed_boottime_ns;
 state.display_id=h->display_id;state.display=h->display_on;state.fod=h->fod_clear;state.flash=h->flash_clear;
 state.owner=h->screenshot_exclusive;state.cct=h->cct_subscribed;return 0;
}
API void op13_cwb_runtime_host_lost_v2(uint64_t id){
 Lock l(&state_lock,true);if(!id||state.host_instance!=id)return;
 revoke();++state.input_revision;state.retired_host=id;state.host_instance=0;state.host_revision=0;state.host_time=0;
 state.display=state.fod=state.flash=state.owner=CWB_UNKNOWN;invalidate_raw();
}
API void op13_cwb_runtime_lifecycle_v2(uintptr_t w,int32_t h,int32_t on,int32_t status,uint32_t phase){
 cwb_diag_add(CWB_D_LIFECYCLE_CALLS);
 if(phase>2)return;
 // Before acquiring state: stream changes can revoke an in-flight capture.
 revoke();Lock l(&state_lock);
 if(!l.held){lost_events=true;return;}
 ++state.input_revision;invalidate_raw();state.stream_cutoff=now();
 if(phase==2){reset_stream();lost_events=false;return;}
 if(!w||h<0||h>=131072||(on!=0&&on!=1)){lost_events=true;return;}
 if(!state.wrapper)state.wrapper=w;
 if(state.wrapper!=w){lost_events=true;return;}
 if(phase==0){
  for(auto& c:state.calls)if(c.pending&&c.handle==h){lost_events=true;return;}
  for(auto& c:state.calls)if(!c.pending){c={h,on,true};return;}
  lost_events=true;return;
 }
 for(auto& c:state.calls)if(c.pending&&c.handle==h&&c.enabled==on){
  c.pending=false;if(status==0)set_enabled(h,on);else set_enabled(h,false);return;
 }
 lost_events=true; // Missing phase0: do not authorize from a return alone.
}
API void op13_cwb_runtime_aidl_managed_v3(uintptr_t w,int raw_on,int alias_on,int status,uint32_t phase){
 cwb_diag_add(CWB_D_LIFECYCLE_CALLS);revoke();Lock l(&state_lock);
 if(!l.held){lost_events=true;return;}
 ++state.input_revision;invalidate_raw();state.stream_cutoff=now();
 if(phase==2){reset_stream();lost_events=false;return;}
 if(!w||(raw_on!=0&&raw_on!=1)||(alias_on!=0&&alias_on!=1)||phase>1){lost_events=true;return;}
 if(state.wrapper&&state.wrapper!=w){lost_events=true;return;}
 state.wrapper=w;
 if(phase==0){if(state.aidl_pending){lost_events=true;return;}state.aidl_pending=true;return;}
 if(!state.aidl_pending){lost_events=true;return;}
 state.aidl_pending=false;
 set_enabled(0x6a5,status==0&&raw_on);set_enabled(0x106a5,status==0&&alias_on);
 state.aidl_managed=status==0;
 if(status)cwb_diag_error(1,status);
}
static void after_source(void* events,size_t count,const void* source,bool aidl){
 if(!events||!source||!count||count>256)return;
 if(aidl)cwb_diag_add(CWB_D_AIDL_BATCHES);
 bool permit=false;
 {
  Lock l(&state_lock);if(!l.held){revoke();dropped_raw=true;return;}
  if(dropped_raw.exchange(false)){++state.input_revision;invalidate_raw();}
  const auto* p=static_cast<const unsigned char*>(events);
  const auto* h=static_cast<const unsigned char*>(source);const int64_t t=now();bool bad=false;
  for(size_t i=0;i<count;++i){
   int32_t type;std::memcpy(&type,p+i*104+8,4);
   if(type==5){int32_t handle;std::memcpy(&handle,p+i*104+4,4);if(handle==0x106a5)cwb_diag_add(CWB_D_ALIAS_SEEN);}
   if(type!=cwb::kRawLightType)continue;
   cwb_diag_add(CWB_D_RAW_SEEN);
   cwb::RawLightMetadata raw;int rc=cwb::decode_raw_light(p+i*104,104,&raw);
   // HIDL Event timestamp, handle, type are at 0,8,12. Identity comes from
   // the retained source bytes, not a LIGHT conversion with discarded RGBC.
   const auto* source_event=h+i*(aidl?96:80);
   int64_t ht;int32_t hh,ty;std::memcpy(&ht,source_event,8);std::memcpy(&hh,source_event+8,4);std::memcpy(&ty,source_event+12,4);
   if(aidl){
    std::array<unsigned char,104> expected;
    const int layout=cwb::aidl_converted_event(source_event,false,&expected);
    if(layout||std::memcmp(expected.data(),p+i*104,104)){
     rc=layout?layout:-EPROTO;cwb_diag_add(CWB_D_LAYOUT_REJECTED);
    }
   }
   if(rc||raw.handle<0||raw.handle>=65536||raw.handle!=hh||raw.timestamp_ns!=ht||ty!=type||
      raw.timestamp_ns<state.stream_cutoff||raw.timestamp_ns>t||t-raw.timestamp_ns>kRawLifetime||raw.dc||raw.factory||raw.hall!=0||raw.brightness<2){
    cwb_diag_add(CWB_D_RAW_REJECTED);cwb_diag_error(2,rc?rc:-ESTALE);revoke();invalidate_raw();bad=true;continue;
   }
   if(state.raw_handle>=0&&state.raw_handle!=raw.handle){revoke();lost_events=true;invalidate_raw();bad=true;continue;}
   if(state.raw_time&&raw.timestamp_ns<state.raw_time){cwb_diag_add(CWB_D_RAW_REJECTED);cwb_diag_error(2,rc?rc:-ESTALE);revoke();invalidate_raw();bad=true;continue;}
   if(!state.raw_safe||!state.raw_time||t-state.raw_time>state.raw_lifetime)++state.input_revision;
   if(state.cadence_last&&raw.timestamp_ns<state.cadence_last){
    cwb_diag_add(CWB_D_RAW_REJECTED);invalidate_raw();bad=true;continue;
   }
   if((!aidl||state.aidl_managed)&&!state.aidl_pending&&raw.timestamp_ns!=state.cadence_last)observe_cadence(raw.timestamp_ns);
   cwb_diag_add(CWB_D_RAW_VALID);
   cwb_diag_add(raw.sequence?CWB_D_RAW_SEQUENCE_NONZERO:CWB_D_RAW_SEQUENCE_ZERO);
   if(raw.latest)cwb_diag_add(CWB_D_RAW_LATEST);
   if(raw.force_report)cwb_diag_add(CWB_D_RAW_FORCE);
   state.raw_handle=raw.handle;state.raw_time=raw.timestamp_ns;state.raw_safe=true;
  }
  if(bad)invalidate_raw();
  permit=blocked(t)==0;
  if(!permit)revoke();
 }
 if(permit){if(aidl)op13_cwb_after_aidl_v3(events,count,source);else op13_cwb_after_hidl_v1(events,count,source);}
}
API void op13_cwb_runtime_after_hidl_v2(void* events,size_t count,const void* source){after_source(events,count,source,false);}
API void op13_cwb_runtime_after_aidl_v3(void* events,size_t count,const void* source){after_source(events,count,source,true);}

API int op13_cwb_runtime_pump_v2(){
 Lock c(&control_lock);if(!c.held)return -EAGAIN;
 // Never join a running synchronous Binder call. Cancellation returns at once;
 // a subsequent pump reaps it only after the worker has published completion.
 Op13CwbSamplingLeaseV1 lease{};bool start=false;
 {
  Lock l(&state_lock,true);uint32_t b=blocked(now());
  if(state.worker){
   const int r=op13_cwb_sampler_result_v1();
   if(b){op13_cwb_sampler_cancel_v1();if(r==-EINPROGRESS)return -EAGAIN;}
   else if(r==-EINPROGRESS)return 0;
   if(r!=-EINPROGRESS){
    int j=op13_cwb_sampler_join_v1();if(j)return j;state.worker=false;state.last_result=r;
    if(r&&state.worker_revision==state.input_revision){state.failed_revision=state.input_revision;b|=CWB_BLOCK_WORKER;}
   }
  }
  if(b)return -EHOSTDOWN;
  lease={sizeof(lease),1,++state.epoch,op13_cwb_lifecycle_generation_v1(),now(),state.raw_handle,0x3ffU|(state.cct?0x400U:0)};
  state.worker_revision=state.input_revision;
  // The assembled flags are derived only after each independently observed
  // condition passes. There is no command/property that sets this word.
  start=true;
 }
 if(start){const int rc=op13_cwb_sampler_start_v1(&lease);Lock l(&state_lock,true);state.last_result=rc;state.worker=rc==0;return rc;}
 return 0;
}
API int op13_cwb_runtime_guard_v2(){
 Lock l(&state_lock);if(!l.held)return -EAGAIN;
 if(blocked(now())){revoke();return -EHOSTDOWN;}return 0;
}
API int op13_cwb_runtime_status_v2(Op13CwbRuntimeStatusV2* s){
 if(!s||s->size!=sizeof(*s)||s->version!=2)return -EINVAL;
 Lock l(&state_lock,true);s->blocked=blocked(now());s->subscribed=state.raw_handle>=0&&(enabled(state.raw_handle)||enabled(state.raw_handle+65536));
 s->host_instance=state.host_instance;s->host_revision=state.host_revision;s->epoch=state.epoch;
 s->lifecycle=op13_cwb_lifecycle_generation_v1();s->raw_handle=state.raw_handle;s->last_start_result=state.last_result;return 0;
}

API int op13_cwb_runtime_diagnostic_v3(char* out,size_t size){
 if(!out||size<256)return -EINVAL;
 {Lock l(&state_lock,true);const auto t=now();
  std::snprintf(out,size,"v=3 blocked=%u profile=%d source=%d service=%d registered=%d subscribed=%d managed=%d pending=%d raw_handle=%d raw_age_ms=%lld raw_limit_ms=%lld cadence_n=%u host_age_ms=%lld display=%d display_id=%llu epoch=%llu worker=%d last_start=%d lifecycle=%llu activation_lost=%d raw_dropped=%d",
   blocked(t),int(state.profile),int(state.source),state.available,int(state.registered),
   int(state.raw_handle>=0&&(enabled(state.raw_handle)||enabled(state.raw_handle+65536))),
   int(state.aidl_managed),int(state.aidl_pending),state.raw_handle,
   (long long)(state.raw_time>0?(t-state.raw_time)/1000000:-1),(long long)(state.raw_lifetime/1000000),state.cadence_stable,
   (long long)(state.host_time>0?(t-state.host_time)/1000000:-1),state.display,(unsigned long long)state.display_id,
   (unsigned long long)state.epoch,int(state.worker),state.last_result,
   (unsigned long long)op13_cwb_lifecycle_generation_v1(),int(lost_events.load()),int(dropped_raw.load()));}
 const size_t used=std::strlen(out);if(used<size)cwb_diag_append(out+used,size-used);return 0;
}
