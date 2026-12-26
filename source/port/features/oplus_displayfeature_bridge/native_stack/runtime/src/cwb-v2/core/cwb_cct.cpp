#include "cwb_cct.h"
#include "cwb_screenoff.h"
#include <cerrno>
#include <cmath>
#include <cstdint>
namespace cwb {
namespace {
#include "cct_profile.inc"
#include "cct_windows.inc"
#include "profile.inc"
}
int estimate_cct_v21(const long double c[4],long double ir,int level,CctEstimate* out){
    if(!out)return -EINVAL;
    *out={};if(!c||!std::isfinite(ir)||ir<0)return -EINVAL;
    for(unsigned i=0;i<4;++i)if(!std::isfinite(c[i])||c[i]<0)return -ERANGE;
    // SuperHIR is absent in this profile: ir >= 0.3 still uses HIR.
    const int band=ir<static_cast<long double>(0.065)?0:1;
    if(level<0||level>=3)level=0; // original index fallback
    long double xyz[3]{};
    for(unsigned row=0;row<3;++row)for(unsigned channel=0;channel<4;++channel)
        xyz[row]+=c[channel]*kCctCoeff[band][level][row][channel];
    const long double sum=xyz[0]+xyz[1]+xyz[2];
    if(!std::isfinite(sum)||sum<1e-9L)return -ENODATA;
    const long double x=xyz[0]/sum,y=xyz[1]/sum;
    // C17 constants are binary64 values extended to binary128 (see evidence),
    // so preserve their binary64 rounding rather than decimal long literals.
    const long double denom=y-static_cast<long double>(0.1858);
    if(!std::isfinite(denom)||std::abs(denom*10000000.0L)>=0x1p63L)return -ERANGE;
    if(static_cast<int64_t>(denom*10000000.0L)==0)return -ENODATA;
    const long double n=(x-static_cast<long double>(0.332))/denom;
    const long double kelvin=-449.0L*std::pow(n,3.0L)+3525.0L*n*n-
                             static_cast<long double>(6823.3)*n+static_cast<long double>(5520.33);
    if(!std::isfinite(kelvin)||!std::isfinite(double(kelvin)))return -ERANGE;
    *out={double(kelvin),band,level};return 0;
}
int accept_cct_v21(const CctGateInput& in,bool* accepted,int* segment){
    if(!accepted||!segment)return -EINVAL;
    *accepted=false;*segment=-1;
    if(!std::isfinite(in.lux)||in.lux<0||double(in.lux)>INT32_MAX||
       !std::isfinite(in.reference_lux_to_corrected_lux)||!std::isfinite(in.leak_rgb_to_corrected_rgb)||
       in.reference_lux_to_corrected_lux<0||in.leak_rgb_to_corrected_rgb<0)return -ERANGE;
    for(int x:in.rgb)if(x<0||x>255)return -ERANGE;
    const auto quant=[](double x){return static_cast<int64_t>(x*10000000.0);};
    if(in.reference_lux_to_corrected_lux*10000000.0>=0x1p63 ||
       in.leak_rgb_to_corrected_rgb*10000000.0>=0x1p63)return -ERANGE;
    int index=0;const int lux=static_cast<int>(in.lux);
    for(unsigned i=0;i<5;++i)if(lux>=kCctWindows[i].low&&lux<=kCctWindows[i].high)index=i;
    *segment=index;const auto& w=kCctWindows[index];
    // Original function RETURNS true when either outer threshold is not met.
    // These thresholds decide when extra screen-color rejection is necessary.
    if(quant(in.reference_lux_to_corrected_lux)<quant(w.ratio)||
       quant(in.leak_rgb_to_corrected_rgb)<=quant(w.leak)){*accepted=true;return 0;}
    const int r=in.rgb[0],g=in.rgb[1],b=in.rgb[2];const double leak=in.leak_rgb_to_corrected_rgb;
    const bool gray=std::abs(r-g)<w.gray_delta&&std::abs(r-b)<w.gray_delta&&
                    std::abs(b-g)<w.gray_delta&&leak>w.gray_low&&leak<w.gray_high;
    const bool low=r<w.low_r&&g<w.low_g&&b<w.low_b&&leak>w.low_min&&leak<w.low_max;
    const bool special=r>w.special_rlo&&r<w.special_rhi&&g>w.special_glo&&g<w.special_ghi&&
                       b>w.special_blo&&b<w.special_bhi&&leak>w.special_min&&leak<w.special_max;
    // CWBPureColorNoinfluence=1 enters full checks for all screenshot classes.
    // RED/GREEN/BLUE/YELLOW/PURPLE/CYAN windows have strict min=max=0 here.
    *accepted=gray||low||special;return 0;
}
int make_cct_gate_v21(int brightness,const Sample& sample,const Calibration& cal,
                     const Result& result,CctGateInput* out){
    if(!out)return -EINVAL;
    *out={};if(brightness<0||brightness>4094||!cal.valid)return -EINVAL;
    if(!std::isfinite(result.lux)||result.lux<=0)return -ENODATA;
    long double reference[4],leak_sum=0,corrected_sum=0;
    for(unsigned i=0;i<4;++i){
        if(!std::isfinite(result.linearity[i])||!std::isfinite(cal.white[3][i])||
           cal.white[3][i]<=0||!std::isfinite(result.leak[i])||result.leak[i]<0||
           !std::isfinite(result.corrected[i])||result.corrected[i]<0)return -ERANGE;
        // config+0x950 = the HAL W_VIEW_* calibration matrix, NOT profile
        // LinearityCompensation. Caller copies it then selects row3 (+9 words).
        reference[i]=result.linearity[i]*cal.white[3][i];
        if(i<3){leak_sum+=result.leak[i];corrected_sum+=result.corrected[i];}
    }
    if(corrected_sum<=0)return -ENODATA;
    long double ir=reference[3]>=1e-7L?
        (reference[0]+reference[1]+reference[2]-reference[3])/reference[3]*.5L:0;
    if(ir<0)ir=0;
    const int band=ir<static_cast<long double>(.065)?0:(ir<static_cast<long double>(.3)?1:2);
    const int level=brightness<=1193?0:(brightness<=3515?1:2);
    double reference_lux=0;
    // brightness0 takes screen-off coefficients even with count-policy=false.
    if(brightness==0){
        ScreenOffLux off;const int rc=screenoff_lux_v21(reference,ir,&off);if(rc)return rc;
        reference_lux=off.unbounded_lux;
    }else{
        // calculate_lux_V2_1(..., false): regular kLux, no kCountLux.
        for(unsigned i=0;i<4;++i)reference_lux+=double(kLux[band][level][i]*reference[i]);
    }
    out->lux=static_cast<float>(result.lux);
    out->reference_lux_to_corrected_lux=reference_lux/result.lux;
    out->leak_rgb_to_corrected_rgb=double(leak_sum/corrected_sum);
    for(unsigned i=0;i<3;++i)out->rgb[i]=sample.rgb[i];
    if(!std::isfinite(out->reference_lux_to_corrected_lux)||
       !std::isfinite(out->leak_rgb_to_corrected_rgb))return -ERANGE;
    return 0;
}
int CctHistory::choose(bool enabled,double lux,bool gate,double estimate,CctOutput* out){
    if(!out)return -EINVAL;
    *out={};if(!std::isfinite(lux)||lux<0)return -ERANGE;
    if(!enabled){previous_=-1;return 0;}
    if(lux<30){previous_=5300;*out={previous_,2};return 0;}
    if(lux<=1500&&!gate){
        if(previous_==-1){previous_=5300;*out={previous_,2};}
        else *out={previous_,0};
        return 0;
    }
    if(!std::isfinite(estimate))return -ERANGE;
    // Estimator -1 follows the original clamp to 2500 with confidence5.
    previous_=static_cast<float>(estimate<2500?2500:(estimate>10000?10000:estimate));
    *out={previous_,5};return 0;
}

int update_cct_v21(bool enabled,int brightness,const Sample& sample,const Calibration& cal,
                   const Result& result,CctHistory* history,CctOutput* out){
    if(!history||!out)return -EINVAL;
    if(!enabled||result.lux<30)return history->choose(enabled,result.lux,false,-1,out);
    bool gate=true;
    if(result.lux<=1500){
        CctGateInput input;int segment=-1;
        int rc=make_cct_gate_v21(brightness,sample,cal,result,&input);if(rc)return rc;
        rc=accept_cct_v21(input,&gate,&segment);if(rc)return rc;
    }
    CctEstimate estimate;
    if(gate){
        // Preserve binary128 IR arithmetic for the coefficient-band decision.
        const auto* c=result.corrected;
        long double ir=c[3]>=1e-7L?(c[0]+c[1]+c[2]-c[3])/c[3]*.5L:0;
        if(ir<0)ir=0;
        const int level=brightness<=1193?0:(brightness<=3515?1:2);
        const int rc=estimate_cct_v21(c,ir,level,&estimate);
        if(rc&&rc!=-ENODATA)return rc;
    }
    return history->choose(enabled,result.lux,gate,estimate.kelvin,out);
}

}
