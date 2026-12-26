#include "cwb_aidl_batch.h"
#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstring>
namespace cwb {
namespace {
template<class T>T get(const unsigned char* p,size_t n){T v;std::memcpy(&v,p+n,sizeof(v));return v;}
template<class T>void put(unsigned char* p,size_t n,T v){std::memcpy(p+n,&v,sizeof(v));}
struct Slot {size_t index=0;int64_t timestamp=0;bool alias=false;};
}
int aidl_converted_event(const void* source,bool alias,std::array<unsigned char,104>* out){
 if(!source||!out)return -EINVAL;
 const auto* p=static_cast<const unsigned char*>(source);
 if(p[16]!=(alias?4:10))return -EPROTO;
 if(get<int32_t>(p,12)!=(alias?5:kRawLightType))return -EPROTO;
 if(get<int64_t>(p,0)<=0||!std::isfinite(get<float>(p,24)))return -ERANGE;
 std::array<unsigned char,104> next{};
 put(next.data(),0,int32_t(104));std::memcpy(next.data()+4,p+8,8);
 std::memcpy(next.data()+16,p,8);std::memcpy(next.data()+24,p+24,alias?4:64);
 *out=next;return 0;
}
void AidlBatchState::invalidate(){epoch_=0;raw_handle_=-1;cursor_=0;newest_=0;for(auto& e:cache_)e.valid=false;}
void AidlBatchState::reset(uint64_t epoch,int32_t handle){invalidate();epoch_=epoch;raw_handle_=handle;}
int AidlBatchState::process(EventPipeline& pipeline,uint64_t epoch,int32_t raw_handle,
                           void* converted,const void* source,size_t count,AidlBatchStats* stats){
 if(!stats)return -EINVAL;
 *stats={};
 if(!epoch||raw_handle<0||raw_handle>=65536||count>256||((!converted||!source)&&count))return -EINVAL;
 if(epoch_!=epoch||raw_handle_!=raw_handle)return -ESTALE;
 auto* output=static_cast<unsigned char*>(converted);const auto* input=static_cast<const unsigned char*>(source);
 std::array<Slot,256> slots{};size_t n=0;
 for(size_t i=0;i<count;++i){
  const auto* e=input+i*96;const auto handle=get<int32_t>(e,8),type=get<int32_t>(e,12);
  const bool alias=handle==raw_handle+65536&&type==5;
  if(!alias&&(handle!=raw_handle||type!=kRawLightType))continue;
  std::array<unsigned char,104> expected;int rc=aidl_converted_event(e,alias,&expected);
  if(rc||std::memcmp(expected.data(),output+i*104,104)){
   ++stats->layout_rejected;stats->last_error=rc?rc:-EPROTO;invalidate();pipeline.invalidate();return stats->last_error;
  }
  slots[n++]={i,get<int64_t>(e,0),alias};
 }
 std::sort(slots.begin(),slots.begin()+n,[](const Slot& a,const Slot& b){return a.timestamp<b.timestamp;});
 for(size_t first=0;first<n;){
  size_t end=first+1;while(end<n&&slots[end].timestamp==slots[first].timestamp)++end;
  const int64_t timestamp=slots[first].timestamp;
  std::array<unsigned char,104> raw{};bool has_raw=false;
  for(size_t k=first;k<end;++k)if(!slots[k].alias){
   std::array<unsigned char,104> value;aidl_converted_event(input+slots[k].index*96,false,&value);
   if(has_raw&&raw!=value){++stats->conflicts;stats->last_error=-EPROTO;invalidate();pipeline.invalidate();return -EPROTO;}
   raw=value;has_raw=true;
  }
  Entry* entry=nullptr;for(auto& e:cache_)if(e.valid&&e.timestamp==timestamp){entry=&e;break;}
  if(entry&&entry->has_raw&&has_raw&&entry->raw!=raw){
   ++stats->conflicts;stats->last_error=-EPROTO;invalidate();pipeline.invalidate();return -EPROTO;
  }
  if(!entry){
   if(timestamp<=newest_){++stats->expired;first=end;continue;}
   entry=&cache_[cursor_];cursor_=(cursor_+1)%cache_.size();*entry={};
   entry->timestamp=timestamp;entry->valid=true;entry->has_raw=has_raw;newest_=timestamp;
   if(has_raw){entry->raw=raw;entry->status=pipeline.process(epoch,raw.data(),104,&entry->output);++stats->computed;}
   else{
    // An alias can be split from its RAW at a FMQ boundary. It has no RGBC.
    // Record a tombstone: after publishing the original scalar, never later
    // compensate only the other copy of that timestamp.
    entry->status=-ENODATA;++stats->missing_raw;
   }
  }
  if(entry->status){stats->last_error=entry->status;first=end;continue;}
  for(size_t k=first;k<end;++k){
   auto* dest=output+slots[k].index*104;
   if(slots[k].alias){std::memcpy(dest+24,entry->output.event.data()+24,4);++stats->alias_updated;}
   else{std::memcpy(dest,entry->output.event.data(),104);++stats->raw_updated;}
  }
  first=end;
 }
 return 0;
}
}
