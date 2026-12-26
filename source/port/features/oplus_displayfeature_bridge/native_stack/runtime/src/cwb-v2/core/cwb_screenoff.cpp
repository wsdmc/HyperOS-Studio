#include "cwb_screenoff.h"
#include <cerrno>
#include <cmath>
#include <cstdint>
namespace cwb {
namespace {
#include "screenoff_profile.inc"
#include "profile.inc"
}
int screenoff_lux_v21(const long double c[4],long double ir,ScreenOffLux* out){
 if(!out||!c)return -EINVAL;
 *out={};
 for(unsigned i=0;i<4;++i)if(!std::isfinite(c[i])||c[i]<0)return -ERANGE;
 if(!std::isfinite(ir)||ir<0||ir*10000000.0L>=0x1p63L)return -ERANGE;
 // This profile loads the 0/2400 scalar CZero thresholds, not the optional
 // 4-channel threshold vector. Exact >= comparison at C==2400.
 const int level=c[3]>=2400?1:0;
 const auto quant=[](long double x){return static_cast<int64_t>(x*10000000.0L);};
 const auto value=quant(ir);
 const auto low=quant(static_cast<long double>(0.065));
 const auto high=quant(static_cast<long double>(0.3));
 // Unlike screen-on's strict float comparisons: truncated IR <= low -> LIR;
 // low < IR <= high -> HIR, then > high -> SuperHIR. Preserve the original
 // lower-bound recheck: non-contiguous config would fall back to LIR.
 const int band=value<=low?0:(value<=high?1:2);
 double lux=0;for(unsigned i=0;i<4;++i)lux+=double(kOffLux[band][level][i]*c[i]);
 if(!std::isfinite(lux))return -ERANGE;
 *out={lux,level,band};return 0;
}
int compensate_screenoff_v21(const Calibration& cal,const long double raw[4],Result* out){
 if(!out||!raw)return -EINVAL;
 if(!cal.valid)return -ENODATA;
 Result result;result.level=0;
 for(unsigned ch=0;ch<4;++ch){
  if(!std::isfinite(raw[ch])||raw[ch]<0||!std::isfinite(cal.white[0][ch])||
     cal.white[0][ch]<=0)return -ERANGE;
  // V2_1 does not bypass the polynomial for brightness0. RGB is all zero,
  // but linearity and constant/cubic-in-linearity terms remain nonzero.
  const auto x=kLinearity[ch][0][3];result.linearity[ch]=x;
  const auto parameter=polynomial35(kLeak[ch][0],x,0,0,0);
  const auto global=polynomial20(kRatio[ch][0],0,0,0);
  const auto leak=parameter*global*cal.white[0][ch]/kGolden[0][ch];
  if(!std::isfinite(leak))return -ERANGE;
  result.leak[ch]=leak>0?leak:0;
  result.corrected[ch]=raw[ch]>result.leak[ch]?raw[ch]-result.leak[ch]:0;
 }
 const auto* c=result.corrected;
 long double ir=c[3]>=1e-7L?(c[0]+c[1]+c[2]-c[3])/c[3]*.5L:0;
 if(ir<0)ir=0;
 ScreenOffLux value;const int rc=screenoff_lux_v21(c,ir,&value);if(rc)return rc;
 result.ir=double(ir);
 // C17 compares quantized LowLightAccuracy; for nonnegative finite lux and
 // this profile's exact threshold1 that is equivalent to >=1.
 result.lux=value.unbounded_lux>=1?value.unbounded_lux:0;
 *out=result;return 0;
}

}
