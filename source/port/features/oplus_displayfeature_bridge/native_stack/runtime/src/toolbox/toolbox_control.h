#pragma once
#include "toolbox_assets.h"
#include <mutex>
namespace toolbox {
struct Status {
    uint64_t epoch=0,owner=0,revision=0,generation=0,produced=0;
    Selection selection{};
    int error=0;uint32_t changed=0;
    bool initialized=false,dirty=false,hard_known=false,hard_blocked=true;
    video_lut::SkipReason skip_reason=video_lut::SkipReason::none;
    bool caps_known=false;
    uint32_t caps_version=0,caps_grid=0,caps_width=0;
    // 0 none, 1 calibration, 2 protection unknown, 3 protection blocked.
    uint32_t block_reason=0;
};
// Independent toolbox lease. Its owner is a server-assigned socket ticket,
// never a package string or a caller-selected token. All publication is locked.
class Control {
public:
    int attach(uint64_t);void detach();
    int replace(uint64_t epoch,uint64_t ticket,uint64_t revision,Selection);
    void disconnected(uint64_t ticket);
    void fence();
    void protection(bool known,bool blocked);
    void invalidate();
    int gamut_caps(const video_lut::GamutCaps&);
    Status status();
    int process(const snapdragoncolor::ModeRenderInputParams&,
                snapdragoncolor::HwConfigOutputParams*,bool calibration,bool* owns);
private:
    std::mutex mutex_;Status state_{};uint64_t high_=0,retired_=0;
    video_lut::GamutCaps caps_{};
    void clear();
};
}
