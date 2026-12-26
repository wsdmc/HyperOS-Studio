#pragma once
#include "cwb_event_pipeline.h"
#include <array>
namespace cwb {
struct HidlBatchStats {
 size_t candidates=0,computed=0,replayed=0,raw_updated=0,alias_updated=0;
 size_t rejected_layout=0,conflicts=0,expired=0;
 int last_error=0;
};
// Exact old qsh_wrapper duplicates all80 bytes before changing handle/type.
// Caller must prove that wrapper/normal HIDL conversion and serialize access.
// Fixed recent cache, keyed by epoch + full normalized80-byte event, not time
// alone. It never waits for another batch or registers a sensor.
class HidlBatchState {
public:
 void reset(uint64_t epoch,int32_t raw_handle);
 void invalidate();
 int process(EventPipeline&,uint64_t epoch,int32_t raw_handle,void* converted,
             const void* hidl_events,size_t count,HidlBatchStats*);
private:
 struct Entry {
  std::array<unsigned char,80> source{};
  PipelineOutput output{};
  int64_t timestamp=0;
  int status=0;
  bool valid=false;
 };
 static constexpr size_t kCacheSize=512;
 std::array<Entry,kCacheSize> cache_{};
 size_t cursor_=0;
 uint64_t epoch_=0;
 int32_t raw_handle_=-1;
 int64_t newest_=0;
};
}
