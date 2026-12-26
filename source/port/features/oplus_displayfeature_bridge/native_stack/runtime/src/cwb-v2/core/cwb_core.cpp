#include "cwb_core.h"
#include <errno.h>
#include <limits.h>
#include <math.h>
namespace cwb {
#include "profile.inc"
static long double nonnegative(long double x) { return x<0?0:x; }
int decode_sample(int error,const int32_t* v,size_t n,Sample* out) {
    if(!out || !v) return -EINVAL;
    if(error) return error==3?-ENODATA:-EIO;
    if(n!=9) return -EPROTO;
    Sample s{};
    for(int i=0;i<3;++i) {if(v[i]<0 || v[i]>255)return -ERANGE;s.rgb[i]=v[i];}
    if(v[3]<0 || v[3]>65535 || v[4]<0 || v[6]<0 || v[8]<0)return -ERANGE;
    s.flags=uint32_t(v[3]);
    s.start_ns=int64_t((uint64_t(uint32_t(v[4]))<<32)|uint32_t(v[5]));
    s.end_ns=int64_t((uint64_t(uint32_t(v[6]))<<32)|uint32_t(v[7]));
    s.loading=v[8];
    if(s.start_ns<=0 || s.end_ns<=s.start_ns)return -EPROTO;
    *out=s;return 0;
}
Rect profile_rect() {
    // Original FloatRect multiplies by 100000 and marks bit 31, not pixel scaling.
    const auto encode=[](float p,float extent) {
        return int32_t(uint32_t(int32_t((p/extent)*100000.0f))|0x80000000U);
    };
    return {encode(1010,1440),encode(148,3168),encode(1048,1440),encode(190,3168)};
}
int overlap(const Sample& s,int64_t als,int64_t exposure,int64_t delay,double* ratio) {
    if(!ratio || als<0 || exposure<=0 || s.start_ns<=0 || s.end_ns<=s.start_ns)return -EINVAL;
    // Use widened arithmetic for untrusted timestamp/delay combinations.
    __int128 start=__int128(s.start_ns)+delay,end=__int128(s.end_ns)+delay;
    __int128 stop=__int128(als)+exposure;
    if(start<0 || end>INT64_MAX || stop>INT64_MAX)return -ERANGE;
    const __int128 lo=start>als?start:als,hi=end<stop?end:stop;
    *ratio=hi>lo?double(hi-lo)/double(exposure):0;return 0;
}
long double polynomial35(const long double* a,long double x,int ri,int gi,int bi) {
    long double r=ri,g=gi,b=bi;
    const long double t[35]={1,x,r,g,b,x*x,x*r,x*g,x*b,r*r,r*g,r*b,g*g,g*b,b*b,
        x*x*x,x*x*r,x*x*g,x*x*b,x*r*r,x*r*g,x*r*b,x*g*g,x*g*b,x*b*b,
        r*r*r,r*r*g,r*r*b,r*g*g,r*g*b,r*b*b,g*g*g,g*g*b,g*b*b,b*b*b};
    long double sum=0;for(int i=0;i<35;++i)sum+=a[i]*t[i];return sum;
}
long double polynomial20(const long double* a,int ri,int gi,int bi) {
    long double r=ri,g=gi,b=bi;
    const long double t[20]={1,r,g,b,r*r,r*g,r*b,g*g,g*b,b*b,r*r*r,r*r*g,r*r*b,
        r*g*g,r*g*b,r*b*b,g*g*g,g*g*b,g*b*b,b*b*b};
    long double sum=0;for(int i=0;i<20;++i)sum+=a[i]*t[i];return sum;
}
int compensate(int brightness,const Sample& s,const Calibration& cal,const long double raw[4],Result* out) {
    if(!raw || !out)return -EINVAL;
    // This entry point handles screen-on raw RGBC only. Off/FOD/flash and already
    // compensated events must be routed by the integration layer, never inferred.
    if(brightness<1 || brightness>4094)return -ERANGE;
    if(!cal.valid)return -ENODATA;
    if(s.start_ns<=0 || s.end_ns<=s.start_ns || s.loading<0)return -EPROTO;
    // In the recovered V2_1 path these two classifications participate in
    // cache identity and CCT selection; they do not change the lux polynomial.
    // This candidate produces lux/IR only, not the original CCT event output.
    if(s.flags & ~kKnownSampleFlags)return -EOPNOTSUPP;
    for(int c:s.rgb)if(c<0 || c>255)return -ERANGE;
    Result result{};int level=0;
    while(level<8 && brightness>kBrightnessMax[level])++level;
    result.level=level;
    long double loading=s.loading>100000000?static_cast<long double>(s.loading)/100000000.0L:1.0L;
    for(int ch=0;ch<4;++ch) {
        if(!isfinite(raw[ch]) || raw[ch]<0 || !isfinite(cal.white[level][ch]) || cal.white[level][ch]<=0)return -ERANGE;
        const auto* a=kLinearity[ch][level];long double x=brightness;
        result.linearity[ch]=a[0]*x*x*x+a[1]*x*x+a[2]*x+a[3];
        long double parameter=polynomial35(kLeak[ch][level],result.linearity[ch],s.rgb[0],s.rgb[1],s.rgb[2]);
        long double global=polynomial20(kRatio[ch][level],s.rgb[0],s.rgb[1],s.rgb[2]);
        result.leak[ch]=nonnegative(parameter*global*cal.white[level][ch]/kGolden[level][ch])*loading;
        result.corrected[ch]=nonnegative(raw[ch]-result.leak[ch]);
        if(!isfinite(result.linearity[ch]) || !isfinite(result.leak[ch]))return -ERANGE;
    }
    // IRRatioFormulaType defaults to 0 in OplusFusionLightConfig C1; module=3
    // does not take the abs() branch (mask 0x970). Clamp negative results to 0.
    const auto* c=result.corrected;
    const long double ir=c[3]>=0.0000001L?nonnegative((c[0]+c[1]+c[2]-c[3])/c[3]*0.5L):0;
    result.ir=double(ir);
    const int irLevel=ir<static_cast<long double>(0.065)?0:(ir<static_cast<long double>(0.3)?1:2);
    const int briLevel=brightness<=1193?0:(brightness<=3515?1:2);
    const long double* coeff=c[3]<2400?kCountLux[irLevel]:kLux[irLevel][briLevel];
    double lux=0;for(int i=0;i<4;++i)lux+=double(coeff[i]*c[i]);
    if(!isfinite(lux))return -ERANGE;
    result.lux=lux>=1?lux:0; // CommonConfig LowLightAccuracy=1
    *out=result;return 0;
}
}
