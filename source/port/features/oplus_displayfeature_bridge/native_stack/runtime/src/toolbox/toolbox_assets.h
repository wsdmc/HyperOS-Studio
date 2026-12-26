#pragma once
#include "stc_assets.h"
#include "video-lut/video_lut.h"
namespace toolbox {
struct Selection { int game=0,video=0; };
int validate(Selection);
// Fresh preceding STC output only. No panel calibration table is replaced.
int compose(Selection,const snapdragoncolor::ModeRenderInputParams&,
            snapdragoncolor::HwConfigOutputParams*,uint32_t* changed,
            const video_lut::GamutCaps* caps=nullptr,
            video_lut::SkipReason* reason=nullptr);
}
