#pragma once
#include "cwb_core.h"
namespace cwb {
struct ScreenOffLux {double unbounded_lux=0;int clear_level=-1,ir_band=-1;};
// Pure calculate_lux_V2_1 brightness==0 branch. Channels are the caller's
// already prepared compensation vector, not necessarily untouched raw RGBC.
// No CCT, leak polynomial, LowLightAccuracy clamp or lifecycle is included.
int screenoff_lux_v21(const long double rgbc[4],long double ir,ScreenOffLux*);
// Full brightness==0 RGBC compensation, fixed black screenshot/loading0.
// Caller separately owns CCT, input eligibility and screenshot shutdown.
int compensate_screenoff_v21(const Calibration&,const long double raw[4],Result*);
}
