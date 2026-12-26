#pragma once
#include "cwb_event_pipeline.h"
#include <array>
namespace cwb {
// Proven v04 AIDL Event ABI: stride96; timestamp0/handle8/type12/tag16/payload24.
// RAW tag10 owns all64 payload bytes. LIGHT tag4 owns just its scalar.
int aidl_converted_event(const void* aidl,bool alias,std::array<unsigned char,104>*);
struct AidlBatchStats {
 size_t computed=0,raw_updated=0,alias_updated=0,missing_raw=0;
 size_t conflicts=0,layout_rejected=0,expired=0;
 int last_error=0;
};
class AidlBatchState {
public:
 void reset(uint64_t,int32_t);
 void invalidate();
 int process(EventPipeline&,uint64_t,int32_t,void*,const void*,size_t,AidlBatchStats*);
private:
 struct Entry {
  std::array<unsigned char,104> raw{};
  PipelineOutput output{};
  int64_t timestamp=0;
  int status=0;
  bool valid=false,has_raw=false;
 };
 static constexpr size_t kCacheSize=512;
 std::array<Entry,kCacheSize> cache_{};
 uint64_t epoch_=0;
 int32_t raw_handle_=-1;
 size_t cursor_=0;
 int64_t newest_=0;
};
}
