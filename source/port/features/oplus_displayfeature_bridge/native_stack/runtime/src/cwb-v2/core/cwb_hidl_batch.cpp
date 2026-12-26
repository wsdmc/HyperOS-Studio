#include "cwb_hidl_batch.h"
#include <algorithm>
#include <cerrno>
#include <cstring>
namespace cwb {
namespace {
template<class T>T get(const unsigned char* p,size_t at){T x;std::memcpy(&x,p+at,sizeof(x));return x;}
template<class T>void put(unsigned char* p,size_t at,T x){std::memcpy(p+at,&x,sizeof(x));}
struct Slot {size_t index=0;int64_t timestamp=0;bool alias=false;};
// Reproduce only the two known normal conversions; reject changed input/output
// correspondence. No replacement of Android's generic converter.
std::array<unsigned char,104> convert(const unsigned char* h,bool alias){
 std::array<unsigned char,104> r{};put(r.data(),0,int32_t(104));
 std::memcpy(r.data()+4,h+8,8);std::memcpy(r.data()+16,h,8);
 std::memcpy(r.data()+24,h+16,alias?4:64);return r;
}
bool same_payload(const unsigned char* a,const unsigned char* b){
 return std::memcmp(a,b,8)==0&&std::memcmp(a+16,b+16,64)==0;
}
}
void HidlBatchState::invalidate(){epoch_=0;raw_handle_=-1;cursor_=0;newest_=0;for(auto& e:cache_)e.valid=false;}
void HidlBatchState::reset(uint64_t epoch,int32_t handle){invalidate();epoch_=epoch;raw_handle_=handle;}
int HidlBatchState::process(EventPipeline& pipeline,uint64_t epoch,int32_t raw_handle,
                           void* converted,const void* hidl_events,size_t count,HidlBatchStats* stats){
 if(!stats)return -EINVAL;
 *stats={};
 if(!epoch||raw_handle<0||raw_handle>=65536||count>256||
    ((!converted||!hidl_events)&&count))return -EINVAL;
 if(epoch!=epoch_||raw_handle!=raw_handle_)return -ESTALE;
 auto* out=static_cast<unsigned char*>(converted);
 const auto* in=static_cast<const unsigned char*>(hidl_events);
 std::array<Slot,256> slots{};size_t n=0;
 for(size_t i=0;i<count;++i){
  const auto* h=in+i*80;const auto handle=get<int32_t>(h,8),type=get<int32_t>(h,12);
  const bool alias=handle==raw_handle+65536&&type==5;
  if(!alias&&(handle!=raw_handle||type!=kRawLightType))continue;
  ++stats->candidates;
  const auto expected=convert(h,alias);
  if(std::memcmp(expected.data(),out+i*104,104)!=0){
   // A conversion mismatch invalidates the claimed source/output pairing.
   // Do not compensate one copy while silently passing its other copy raw.
   ++stats->rejected_layout;stats->last_error=-EPROTO;
   invalidate();pipeline.invalidate();return -EPROTO;
  }
  slots[n++]={i,get<int64_t>(h,0),alias};
 }
 std::sort(slots.begin(),slots.begin()+n,[](const Slot& a,const Slot& b){return a.timestamp<b.timestamp;});
 // A same-time but different payload within this batch is ambiguous. Reject
 // the whole timestamp group before advancing the pipeline.
 for(size_t a=0;a<n;){
  size_t b=a+1;bool conflict=false;
  while(b<n&&slots[b].timestamp==slots[a].timestamp){
   conflict=conflict||!same_payload(in+slots[a].index*80,in+slots[b].index*80);++b;
  }
  if(conflict){
   stats->conflicts=b-a;stats->last_error=-EPROTO;
   invalidate();pipeline.invalidate();return -EPROTO;
  }
  a=b;
 }
 for(size_t i=0;i<n;++i){
  const auto& slot=slots[i];
  std::array<unsigned char,80> key;std::memcpy(key.data(),in+slot.index*80,80);
  put(key.data(),8,raw_handle);put(key.data(),12,kRawLightType);
  Entry* entry=nullptr;
  for(auto& e:cache_)if(e.valid&&e.timestamp==slot.timestamp){entry=&e;break;}
  if(entry){
   if(entry->source!=key){
    // Already-published older output cannot be recalled. End this session to
    // prevent either signature from being reused under ambiguous provenance.
    ++stats->conflicts;stats->last_error=-EPROTO;invalidate();pipeline.invalidate();return -EPROTO;
   }
   ++stats->replayed;
  }else{
   if(slot.timestamp<=newest_){++stats->expired;continue;}
   auto raw=convert(key.data(),false);
   auto& target=cache_[cursor_];target.valid=false;target.source=key;target.timestamp=slot.timestamp;
   target.status=pipeline.process(epoch,raw.data(),raw.size(),&target.output);
   target.valid=true;entry=&target;cursor_=(cursor_+1)%cache_.size();newest_=slot.timestamp;
   ++stats->computed;
  }
  if(entry->status){stats->last_error=entry->status;continue;}
  if(slot.alias){
   // Standard LIGHT owns data[0]. Keep its converted tail/metadata unchanged.
   std::memcpy(out+slot.index*104+24,entry->output.event.data()+24,4);++stats->alias_updated;
  }else{
   std::memcpy(out+slot.index*104,entry->output.event.data(),104);++stats->raw_updated;
  }
 }
 return 0;
}
}
