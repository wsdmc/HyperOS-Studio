#pragma once
#include "cwb_event_pipeline.h"
namespace cwb {
struct BatchStats {
    size_t raw_seen=0,raw_updated=0,alias_updated=0,ambiguous=0,unpaired_alias=0;
    int last_error=0;
};
// Operates on a completed normal FMQ receive batch (max256), BEFORE dispatch.
// No Binder, waits, allocation, activation, subscription or cross-batch alias hold.
// Owner serializes this with pipeline reset/record_written. A pair is based on
// trusted handle mapping and exact timestamp, never event adjacency.
int process_fmq_batch(EventPipeline&,uint64_t epoch,int32_t raw_handle,int32_t alias_handle,
                      void* events,size_t count,BatchStats*);
}
