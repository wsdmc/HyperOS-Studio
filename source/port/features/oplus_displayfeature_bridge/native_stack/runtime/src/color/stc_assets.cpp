#include "stc_assets.h"
#include <cmath>
#include <cerrno>
#include <cstring>
namespace stcfix {
using namespace snapdragoncolor;
int validate(const Values& value) {
    static constexpr int32_t lo[]={0,50,50,50,-180,-50,-255,-100,170};
    static constexpr int32_t hi[]={3,255,255,255,180,50,255,100,270};
    for(unsigned i=0;i<9;++i) if(value.v[i]<lo[i] || value.v[i]>hi[i]) return -ERANGE;
    // Automatic and native gamut have not been connected to a safe SDR selector.
    if(value.v[0]!=2 && value.v[0]!=3) return -EOPNOTSUPP;
    return 0;
}
namespace {
template<class T> int asset(const HwConfigPayload& a,const T** out) {
    if(a.version!=sizeof(HwConfigPayload) || a.hw_payload_len!=sizeof(T) || !a.hw_payload)
        return -EPROTO;
    auto* p=static_cast<const T*>(a.hw_payload.get());
    if(p->version!=sizeof(T)) return -EPROTO;
    *out=p;return 0;
}
int pcc(const Values& v,const HwConfigPayload& src,HwConfigPayload* dst) {
    const PccConfig* p=nullptr;int rc=asset(src,&p);if(rc)return rc;
    if(p->enabled>1) return -EPROTO;
    auto q=std::make_shared<PccConfig>(*p);
    if(p->enabled) {
        // ApplyPccFeature gates on outer enabled; inner flags are opaque here.
        for(const auto& row:p->data.c) for(double x:row)
            if(!std::isfinite(x)) return -ERANGE;
    } else {
        q->data={};q->data.flags=1;
        for(unsigned r=0;r<3;++r) q->data.c[r][r+1]=1;
    }
    for(unsigned r=0;r<3;++r) {
        const double contrast=v.v[7]<0?1+0.006*v.v[7]:1;
        const double gain=v.v[r+1]/255.0*contrast;
        for(double& x:q->data.c[r]) x*=gain;
    }
    q->enabled=1;dst->hw_payload=q;return 0;
}
int pa(const Values& v,const HwConfigPayload& src,HwConfigPayload* dst) {
    const PaConfig* p=nullptr;int rc=asset(src,&p);if(rc)return rc;
    if(p->enabled>1) return -EPROTO;
    auto q=std::make_shared<PaConfig>(*p);
    // Enabling an entirely disabled block must not enable stale six-zone flags.
    if(!p->enabled) q->flags=0;
    if(!(q->flags&1)) q->global={};
    auto& g=q->global;
    if(!std::isfinite(g.saturation)||!std::isfinite(g.value)||
       !std::isfinite(g.contrast)||!std::isfinite(g.threshold)||g.threshold<0||g.threshold>1) return -ERANGE;
    // Add user adjustments to this frame's factory global HSIC values.
    // Preserve global flags, saturation threshold and all other PA blocks.
    const int64_t hue=int64_t(g.hue)+v.v[4];
    const float sat=g.saturation+v.v[5]/100.0f;
    const float val=g.value+v.v[6];
    const float con=g.contrast+(v.v[7]>0?v.v[7]/100.0f:0);
    if(hue< -180 || hue>180 || sat< -1 || sat>1 || val< -255 || val>255 ||
       con< -1 || con>1) return -ERANGE;
    g.hue=static_cast<int32_t>(hue);g.saturation=sat;g.value=val;g.contrast=con;
    q->enabled=1;q->flags|=1;dst->hw_payload=q;return 0;
}
int gc(const Values& v,const HwConfigPayload& src,HwConfigPayload* dst,
       const PostBlendGammaHwConfig* caps) {
    const GammaPostBlendConfig* p=nullptr;int rc=asset(src,&p);if(rc)return rc;
    auto q=std::make_shared<GammaPostBlendConfig>(*p);
    if(!p->enabled) {
        if(!caps||caps->gamma_version!=sizeof(*p))return -EOPNOTSUPP;
        // A disabled block is mathematically bypass. Activate an identity LUT
        // only for an explicitly advertised C17 capability; do not infer caps.
        const ScHwCapsType* selected=nullptr;
        for(const auto& cap:caps->hw_caps) {
            const auto count=std::get<2>(cap).first;
            if(std::get<1>(cap)&&std::get<2>(cap).second==10&&
               ((std::get<0>(cap)=="LegacyMode"&&count==1024)||
                (std::get<0>(cap)=="HighPrecMode"&&count==1280)))selected=&cap;
        }
        if(!selected)return -EOPNOTSUPP;
        q->config_type=*selected;const auto count=std::get<2>(*selected).first;
        q->r.clear();q->g.clear();q->b.clear();
        for(int64_t i=0;i<count;++i) {
            // Stock setCustomPgc identity values for the 256-entry dark table.
            const uint32_t x=static_cast<uint32_t>(i<1024?i:(i-1024+32)/64);
            q->r.push_back(x);q->g.push_back(x);q->b.push_back(x);
        }
        q->enabled=true;
    }
    const auto& type=q->config_type;
    const auto n=std::get<2>(type).first;
    if(!std::get<1>(type)||std::get<2>(type).second!=10 ||
       !((std::get<0>(type)=="LegacyMode" && n==1024) ||
         (std::get<0>(type)=="HighPrecMode" && n==1280))) return -EOPNOTSUPP;
    if(q->r.size()!=size_t(n)||q->g.size()!=size_t(n)||q->b.size()!=size_t(n)) return -EPROTO;
    // Relative adjustment: gamma=220 is identity. Transform OUTPUT values,
    // including extended dark samples; never pretend extended entries are x/1279.
    const double exponent=220.0/v.v[8];
    for(auto* channel:{&q->r,&q->g,&q->b}) for(auto& x:*channel) {
        if(x>1023) return -ERANGE;
        x=static_cast<uint32_t>(std::lround(1023*std::pow(x/1023.0,exponent)));
    }
    dst->hw_payload=q;return 0;
}
}
int compose(const Values& v,const ModeRenderInputParams& in,HwConfigOutputParams* out,
            uint32_t* changed,const PostBlendGammaHwConfig* caps) {
    if(!out||!changed) return -EINVAL;
    *changed=0;int rc=validate(v);if(rc)return rc;
    if(in.version!=sizeof(in)||out->version!=sizeof(*out)) return -EPROTO;
    const auto& mode=in.color_mode;
    if(in.valid_meta_data || mode.gamma!=Transfer_sRGB ||
       mode.intent!=(v.v[0]==2?302:301) ||
       mode.gamut!=(v.v[0]==2?ColorPrimaries_DCIP3:ColorPrimaries_BT709_5)) return -EAGAIN;
    for(const auto& name:mode.hw_assets) if(name=="PostBlendHdrBlob")return -EAGAIN;
    for(const auto& a:out->payload) if(a.hw_asset=="PostBlendHdrBlob")return -EAGAIN;
    const bool want_pcc=v.v[1]!=255||v.v[2]!=255||v.v[3]!=255||v.v[7]<0;
    const bool want_pa=v.v[4]||v.v[5]||v.v[6]||v.v[7]>0;
    const bool want_gc=v.v[8]!=220;
    auto next=out->payload;unsigned seen_pcc=0,seen_pa=0,seen_gc=0;
    for(size_t i=0;i<next.size();++i) {
        const auto& a=out->payload[i];auto& b=next[i];
        if(a.hw_asset=="PostBlendPCC" && want_pcc) {++seen_pcc;rc=pcc(v,a,&b);}
        else if(a.hw_asset=="PostBlendPa" && want_pa) {++seen_pa;rc=pa(v,a,&b);}
        else if(a.hw_asset=="PostBlendGC" && want_gc) {++seen_gc;rc=gc(v,a,&b,caps);}
        else continue;
        if(rc)return rc;
    }
    if(seen_pcc!=unsigned(want_pcc)||seen_pa!=unsigned(want_pa)||seen_gc!=unsigned(want_gc))
        return -ENODATA;
    // Single publication: no partially modified frame after a bad later asset.
    out->payload.swap(next);*changed=(want_pcc?1:0)|(want_pa?2:0)|(want_gc?4:0);return 0;
}
}
