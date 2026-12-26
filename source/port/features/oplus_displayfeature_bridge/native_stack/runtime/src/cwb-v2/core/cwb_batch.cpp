#include "cwb_batch.h"
#include <cerrno>
#include <cstring>
#include <algorithm>
namespace cwb {
namespace {
template<class T>T get(const unsigned char* p,size_t at){T x;std::memcpy(&x,p+at,sizeof(x));return x;}
struct RawSlot {size_t index=0;int64_t timestamp=0;bool duplicate=false,updated=false;};
}
int process_fmq_batch(EventPipeline& pipeline,uint64_t epoch,int32_t raw_handle,int32_t alias_handle,
                      void* events,size_t count,BatchStats* stats){
    if(!stats)return -EINVAL;
    *stats={};
    if((!events&&count)||count>256||!epoch||raw_handle<0||raw_handle>=65536||
       alias_handle!=raw_handle+65536)return -EINVAL;
    auto* bytes=static_cast<unsigned char*>(events);
    std::array<RawSlot,256> slots{};size_t raws=0;
    for(size_t i=0;i<count;++i){
        const auto* e=bytes+i*104;
        if(get<int32_t>(e,0)!=104||get<int32_t>(e,4)!=raw_handle||
           get<int32_t>(e,8)!=kRawLightType)continue;
        slots[raws++]={i,get<int64_t>(e,0x10),false,false};
    }
    stats->raw_seen=raws;
    // Sorting indices preserves the original FMQ order and other sensor bytes.
    std::sort(slots.begin(),slots.begin()+raws,[](const RawSlot& a,const RawSlot& b){
        return a.timestamp<b.timestamp;
    });
    for(size_t i=1;i<raws;++i)if(slots[i].timestamp==slots[i-1].timestamp){
        slots[i].duplicate=true;slots[i-1].duplicate=true;
    }
    for(size_t i=0;i<raws;++i){
        auto& s=slots[i];if(s.duplicate){++stats->ambiguous;continue;}
        PipelineOutput output;const int rc=pipeline.process(epoch,bytes+s.index*104,104,&output);
        if(rc){stats->last_error=rc;continue;}
        std::memcpy(bytes+s.index*104,output.event.data(),104);
        s.updated=true;++stats->raw_updated;
    }
    for(size_t i=0;i<count;++i){
        auto* e=bytes+i*104;
        if(get<int32_t>(e,0)!=104||get<int32_t>(e,4)!=alias_handle||get<int32_t>(e,8)!=5)continue;
        const int64_t ts=get<int64_t>(e,0x10);bool updated=false;
        for(size_t j=0;j<raws;++j)if(slots[j].timestamp==ts&&slots[j].updated){
            // Android standard LIGHT owns only data[0]; preserve all other bytes.
            std::memcpy(e+0x18,bytes+slots[j].index*104+0x18,4);
            updated=true;++stats->alias_updated;break;
        }
        if(!updated)++stats->unpaired_alias;
    }
    return 0;
}
}
