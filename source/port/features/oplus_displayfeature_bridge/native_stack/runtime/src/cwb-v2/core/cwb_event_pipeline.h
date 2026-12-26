#pragma once
#include "cwb_region_queue.h"
namespace cwb {
struct PipelineOutput {
    std::array<unsigned char,104> event{};
    int64_t sample_timestamp_ns=0;
    bool reused=false;
};
// Encoder takes an inner region result and the outer process input timestamp.
// Does not change type/handle or create a standard LIGHT alias.
int encode_region_event(const RegionOutput&,int64_t input_timestamp_ns,PipelineOutput*);
// Current Main_1_3 has no MedianFilteringSupported; ctor default is false.
// This pipeline therefore has no active median. It is not a generic profile API.
// Owner must serialize, prove raw source/clock, and track RGB subscription for CCT.
class EventPipeline {
public:
    bool capture_allowed()const{return ready_&&queue_.capture_allowed();}
    int reset(uint64_t epoch,int32_t raw_handle,const Calibration&,bool cct_enabled);
    void invalidate();
    int record_written(uint64_t epoch,uint16_t sequence,const Sample&);
    // Errors/pending leave output untouched. Caller retains original event.
    int process(uint64_t epoch,const void* raw_event,size_t size,PipelineOutput*);
private:
    int32_t handle_=0;
    bool ready_=false;
    RegionQueue queue_{};
};
}
