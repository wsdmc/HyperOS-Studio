#include "expert_color.h"
#include <errno.h>
#include <math.h>
#include <string.h>

namespace expert {
int validate(int cookie,int value) {
    static constexpr int lo[9]={0,50,50,50,-180,-50,-255,-100,170};
    static constexpr int hi[9]={3,255,255,255,180,50,255,100,270};
    if(cookie<0 || cookie>11) return -EINVAL;
    if(cookie>=9) return 0;
    if(value<lo[cookie] || value>hi[cookie]) return -ERANGE;
    // Xiaomi automatic gamut needs framework/SF color management integration.
    if(cookie==0 && value==1) return -EOPNOTSUPP;
    return 0;
}
int generate_gc(int gamma,const LutMode& cap,Lut* out) {
    if(!out) return -EINVAL;
    if(gamma<170 || gamma>270) return -ERANGE;
    // Only the linear 1024-entry, 10-bit table is proven here. High precision
    // mode uses nonuniform extra entries and must not be guessed.
    if(cap.count!=1024 || cap.bits!=10 || strncmp(cap.name,"LegacyGcMode",256)!=0)
        return -EOPNOTSUPP;
    *out=Lut{};out->count=1024;
    for(unsigned i=0;i<1024;++i) {
        const auto v=static_cast<uint32_t>(pow(double(i)/1023.0,100.0/gamma)*1023.0+0.5);
        out->red[i]=out->green[i]=out->blue[i]=v;
    }
    return 0;
}
// Permanent protocol/capability failures wait for a new request. Only transient
// failures are polled; never turn unsupported controls into an endless retry.
int Controller::finish(int s) {
    status_=s>0?-EIO:s;
    pending_=status_ && status_!=-EINVAL && status_!=-ERANGE &&
             status_!=-EOPNOTSUPP && status_!=-EPROTO;
    return status_;
}
int Controller::restore() {
    if(!captured_) return 0;
    stage_=Restore;
    const int a=backend_.pa(backend_.context,baseline_.pa_enabled,&baseline_.pa);
    const int b=backend_.gc(backend_.context,baseline_.gc_enabled,&baseline_.gc);
    const int c=backend_.pcc(backend_.context,baseline_.pcc_enabled,&baseline_.pcc);
    return a?a:(b?b:c);
}
int Controller::set(int cookie,int value) {
    int s=validate(cookie,value);if(s) return s;
    if(cookie==11) return leave();
    if(cookie==9) {desired_=Values{};return leave();}
    // Do not recapture a partially restored override as factory calibration.
    if(leaving_) {pending_=true;s=apply();if(s)return s;}
    if(cookie<9) desired_.v[cookie]=value;
    active_=true;pending_=true;
    return apply();
}
void Controller::backend_lost() {
    // Only call after confirmed composer death, never after an ordinary error.
    captured_=false;gamut_=-1;leaving_=false;pending_=active_;
}
int Controller::leave() {
    active_=false;leaving_=true;pending_=true;return apply();
}
int Controller::apply() {
    if(!pending_) return status_;
    if(leaving_) {
        int s=restore();if(s)return finish(s);
        captured_=false;gamut_=-1;leaving_=false;stage_=Idle;return finish(0);
    }
    if(!active_) return finish(0);
    const int gamut=desired_.v[0];
    if(gamut_!=gamut) {
        // Remove overrides while the old mode is still active, then establish
        // the new mode. Never capture a baseline containing our own edits.
        int s=restore();if(s)return finish(s);
        captured_=false;
        stage_=ColorMode;
        s=backend_.color_mode(backend_.context,gamut==0?0:(gamut==2?9:7),
                            gamut==0?0:(gamut==2?302:301));
        if(s)return finish(s);
        gamut_=gamut;
    }
    if(!captured_) {
        stage_=Capture;
        Snapshot b{};Caps c{};PaRange r{};
        int s=backend_.capture(backend_.context,&b,&c,&r);if(s)return finish(s);
        if((b.pcc_enabled!=0 && b.pcc_enabled!=1) ||
           (b.pa_enabled!=0 && b.pa_enabled!=1) ||
           (b.gc_enabled!=0 && b.gc_enabled!=1)) return finish(-EPROTO);
        baseline_=b;caps_=c;range_=r;captured_=true;
    }
    Lut gc{};
    const LutMode* mode=nullptr;
    for(const auto& m:caps_.gc)
        if(m.count==1024 && m.bits==10 && strncmp(m.name,"LegacyGcMode",256)==0)mode=&m;
    if(!mode)return finish(-EOPNOTSUPP);
    int s=generate_gc(desired_.v[8],*mode,&gc);if(s)return finish(s);
    Pa pa{};
    pa.hue=desired_.v[4];pa.saturation=desired_.v[5]/100.0f;
    pa.value=static_cast<float>(desired_.v[6]);
    pa.contrast=desired_.v[7]>0?desired_.v[7]/100.0f:0.0f;
    const auto fits=[](float x,const FloatRange& r) {
        return isfinite(r.min)&&isfinite(r.max)&&r.min<=r.max&&x>=r.min&&x<=r.max;
    };
    if(pa.hue<range_.hue.min || pa.hue>range_.hue.max ||
       !fits(pa.saturation,range_.saturation) || !fits(pa.value,range_.value) ||
       !fits(pa.contrast,range_.contrast) || !fits(0,range_.threshold))return finish(-ERANGE);
    stage_=PictureAdjustment;
    // Expert PA is an absolute setting, not an addition to another UI writer.
    s=backend_.pa(backend_.context,1,&pa);if(s)return finish(s);
    stage_=Gamma;
    s=backend_.gc(backend_.context,1,&gc);if(s)return finish(s);
    Pcc pcc{};pcc.flags=1;
    const double contrast=desired_.v[7]<0?1.0+0.006*desired_.v[7]:1.0;
    for(int row=0;row<3;++row) {
        const double gain=desired_.v[1+row]/255.0*contrast;
        if(baseline_.pcc_enabled) {
            for(int col=0;col<11;++col)pcc.c[row][col]=baseline_.pcc.c[row][col]*gain;
        } else pcc.c[row][row+1]=gain;
    }
    stage_=Rgb;
    s=backend_.pcc(backend_.context,1,&pcc);if(s)return finish(s);
    stage_=Idle;return finish(0);
}
}
