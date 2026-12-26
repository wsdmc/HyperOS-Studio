#include "cwb_event_pipeline.h"
#include <cerrno>
#include <cmath>
#include <cstring>
namespace cwb {
namespace {
template<class T>void put(std::array<unsigned char,104>& b,size_t offset,T value){
    std::memcpy(b.data()+offset,&value,sizeof(value));
}
}
int encode_region_event(const RegionOutput& r,int64_t timestamp,PipelineOutput* out){
    if(!out)return -EINVAL;
    if(!r.raw.has_original)return -ENODATA;
    RawLightMetadata source;int rc=decode_raw_light(r.raw.original.data(),104,&source);if(rc)return rc;
    if(timestamp<source.timestamp_ns||source.handle!=r.raw.handle||
       source.timestamp_ns!=r.raw.timestamp_ns||source.brightness!=r.raw.brightness||
       source.hall!=r.raw.hall||source.sequence!=r.raw.sequence)return -ESTALE;
    for(unsigned i=0;i<4;++i)if(source.channel[i]!=r.raw.channel[i])return -ESTALE;
    const auto finite_float=[](double x){return std::isfinite(x)&&std::isfinite(float(x));};
    if(!finite_float(r.corrected.lux)||r.corrected.lux<0||!finite_float(r.corrected.ir)||
       r.corrected.ir<0||!std::isfinite(r.match_ratio)||r.match_ratio<0||r.match_ratio>1||
       !std::isfinite(r.cct.kelvin)||
       (r.cct.kelvin!=-1&&(r.cct.kelvin<2500||r.cct.kelvin>10000))||
       (r.cct.confidence!=0&&r.cct.confidence!=2&&r.cct.confidence!=5))return -ERANGE;
    for(int rgb:r.screenshot.rgb)if(rgb<0||rgb>255)return -ERANGE;
    PipelineOutput next;next.event=source.original;
    put(next.event,0x10,timestamp);put(next.event,0x18,float(r.corrected.lux));
    put(next.event,0x1c,r.cct.kelvin);
    for(unsigned i=0;i<4;++i)put(next.event,0x20+4*i,source.channel[i]);
    put(next.event,0x30,float(source.brightness<2?0:source.brightness));
    for(unsigned i=0;i<3;++i)put(next.event,0x34+4*i,float(r.screenshot.rgb[i]));
    put(next.event,0x40,source.hall);put(next.event,0x44,float(r.corrected.ir));
    put(next.event,0x48,float(r.cct.confidence));
    if(!r.preserve_match_bytes)put(next.event,0x4c,r.match_ratio);
    next.sample_timestamp_ns=source.timestamp_ns;next.reused=r.reused;
    *out=next;return 0;
}
void EventPipeline::invalidate(){queue_.invalidate();ready_=false;handle_=0;}
int EventPipeline::reset(uint64_t epoch,int32_t handle,const Calibration& cal,bool cct_enabled){
    invalidate();const int rc=queue_.reset(epoch,cal,cct_enabled);if(rc)return rc;
    handle_=handle;ready_=true;return 0;
}
int EventPipeline::record_written(uint64_t epoch,uint16_t sequence,const Sample& sample){
    return queue_.record_written(epoch,sequence,sample);
}
int EventPipeline::process(uint64_t epoch,const void* bytes,size_t size,PipelineOutput* out){
    if(!out)return -EINVAL;
    if(!ready_)return -ESTALE;
    RawLightMetadata input;int rc=decode_raw_light(bytes,size,&input);if(rc)return rc;
    if(input.handle!=handle_)return -ESTALE;
    RegionOutput region;rc=queue_.process(epoch,input,&region);if(rc)return rc;
    return encode_region_event(region,input.timestamp_ns,out);
}
}
