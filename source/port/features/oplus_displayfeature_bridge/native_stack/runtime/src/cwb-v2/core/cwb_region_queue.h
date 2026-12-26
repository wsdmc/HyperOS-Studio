#pragma once
#include "cwb_core.h"
#include "cwb_raw_event.h"
#include "cwb_cct.h"
#include <array>
namespace cwb {
struct RegionOutput {
    RawLightMetadata raw{};
    Result corrected{};
    float match_ratio=0;
    uint16_t screenshot_sequence=0;
    bool reused=false;
    Sample screenshot{};
    CctOutput cct{};
    // First force-report does not write event+0x4c in the factory branch.
    bool preserve_match_bytes=false;
};
// Supported subset of C17 region sampling: main-panel, PWM, non-factory CWB.
// No sensor activation, worker, Binder call or FMQ publication here.
// Owner serializes access and provides a new nonzero epoch after lifecycle loss.
class RegionQueue {
public:
    int reset(uint64_t epoch,const Calibration&,bool cct_enabled=false);
    bool capture_allowed()const{return epoch_&&!screen_off_;}
    float cct_history()const{return cct_history_.previous();}
    void invalidate();
    // Call only after SensorFeature tx8 reported the exact written byte count.
    // This is NOT SSC confirmation: a matching raw sequence is still required.
    int record_written(uint64_t epoch,uint16_t sequence,const Sample&);
    int process(uint64_t epoch,const RawLightMetadata&,RegionOutput*);
    size_t raw_count()const{return raw_count_;}
    size_t screenshot_count()const{return shot_count_;}
private:
    struct Shot {uint16_t sequence=0;Sample value{};};
    int process_group(const Shot&,RegionOutput*);
    uint64_t epoch_=0;
    Calibration calibration_{};
    std::array<RawLightMetadata,20> raw_{};
    std::array<Shot,5> shots_{};
    size_t raw_count_=0,shot_count_=0;
    int64_t last_raw_ns_=0,last_shot_ns_=0;
    uint16_t last_written_=0;
    bool cct_enabled_=false;
    bool screen_off_=false;
    CctHistory cct_history_{};
    bool has_output_=false;
    RegionOutput output_{};
};
}
