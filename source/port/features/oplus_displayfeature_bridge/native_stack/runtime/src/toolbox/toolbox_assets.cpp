#include "toolbox_assets.h"
#include <cerrno>
#include <cmath>
namespace toolbox {
using namespace snapdragoncolor;
using namespace stcfix;
int validate(Selection s) {
    if(s.game<0||s.game>4||s.video<0||s.video>11)return -EINVAL;
    // 1/2/3 use the original ColorOS factory LUTs; 4 is adapted monochrome.
    // The UI's other profiles have no proven asset and remain unsupported.
    if(s.video>4)return -EOPNOTSUPP;
    return 0;
}
namespace {
bool safe(const ModeRenderInputParams& in,const HwConfigOutputParams& out) {
    const auto& m=in.color_mode;
    if(in.valid_meta_data||m.gamma!=Transfer_sRGB)return false;
    const int i=m.intent;
    if(!((m.gamut==ColorPrimaries_BT709_5&&(i==301||i==303||i==307))||
         (m.gamut==ColorPrimaries_DCIP3&&(i==302||i==304||i==308))))return false;
    for(const auto& n:in.hw_assets_for_mode)if(n=="PostBlendHdrBlob")return false;
    for(const auto& n:m.hw_assets)if(n=="PostBlendHdrBlob")return false;
    for(const auto& p:out.payload)if(p.hw_asset=="PostBlendHdrBlob")return false;
    return true;
}
template<class T> int read(const HwConfigPayload& a,const T** out) {
    if(a.version!=sizeof(a)||a.hw_payload_len!=sizeof(T)||!a.hw_payload)return -EPROTO;
    const auto* p=static_cast<const T*>(a.hw_payload.get());
    if(p->version!=sizeof(T)||p->enabled>1)return -EPROTO;
    *out=p;return 0;
}
int game(int style,const HwConfigPayload& a,HwConfigPayload* b) {
    const PaConfig* p=nullptr;int rc=read(a,&p);if(rc)return rc;
    auto q=std::make_shared<PaConfig>(*p);
    if(!p->enabled)q->flags=0;
    if(!(q->flags&1))q->global={};
    auto& g=q->global;
    if(!std::isfinite(g.saturation)||!std::isfinite(g.value)||
       !std::isfinite(g.contrast)||!std::isfinite(g.threshold)||
       g.threshold<0||g.threshold>1)return -ERANGE;
    // Exact Madrid PRIMARY GM1/GM2/GM3 global PA values. GM1 and GM3
    // intentionally remain equal: the primary factory assets are equal.
    // Adding to the fresh OnePlus factory block preserves its calibration.
    g.saturation+=style==2?0.0f:0.20000004768371582f;
    g.value+=style==2?30.600000381469727f:0.0f;
    if(g.hue< -180||g.hue>180||g.saturation< -1||g.saturation>1||
       g.value< -255||g.value>255||g.contrast< -1||g.contrast>1)return -ERANGE;
    q->flags|=1;q->enabled=1;b->hw_payload=q;return 0;
}
int mono(const HwConfigPayload& a,HwConfigPayload* b) {
    const PccConfig* p=nullptr;int rc=read(a,&p);if(rc)return rc;
    auto q=std::make_shared<PccConfig>(*p);
    if(!p->enabled){q->data={};q->data.flags=1;for(int r=0;r<3;r++)q->data.c[r][r+1]=1;}
    // Weighted grayscale after the fresh factory polynomial, including its
    // nonlinear terms. The fixed weights are the BT709 adaptation for both
    // accepted SDR modes; this is not P3-specific luminance colorimetry.
    // This is a monochrome adaptation, not a claim to reproduce a Xiaomi LUT.
    constexpr double w[]={0.2126,0.7152,0.0722};
    double gray[11]{};
    for(int j=0;j<11;j++)for(int r=0;r<3;r++){
        if(!std::isfinite(q->data.c[r][j]))return -ERANGE;
        gray[j]+=w[r]*q->data.c[r][j];
    }
    for(auto& row:q->data.c)for(int j=0;j<11;j++)row[j]=gray[j];
    q->enabled=1;b->hw_payload=q;return 0;
}
}
int compose(Selection s,const ModeRenderInputParams& in,HwConfigOutputParams* out,uint32_t* changed,
            const video_lut::GamutCaps* caps,video_lut::SkipReason* reason) {
    if(reason)*reason=video_lut::SkipReason::none;
    if(!out||!changed)return -EINVAL;*changed=0;
    int rc=validate(s);if(rc)return rc;
    if(in.version!=sizeof(in)||out->version!=sizeof(*out))return -EPROTO;
    if(!s.game&&!s.video)return 0;
    // Foreground video takes precedence over retained game selection.
    if(s.video>=1&&s.video<=3)return video_lut::compose(s.video,in,out,changed,caps,reason);
    if(!s.video&&s.game==4)return video_lut::compose(2,in,out,changed,caps,reason);
    if(!safe(in,*out))return -EAGAIN;
    // Video is explicit foreground video ownership. It takes precedence if
    // stale game state coexists; original/exit restores the other selection.
    const bool video=s.video!=0;auto next=out->payload;unsigned count=0;
    for(size_t i=0;i<next.size();i++){
        const auto& a=out->payload[i];
        if(a.hw_asset!=(video?"PostBlendPCC":"PostBlendPa"))continue;
        ++count;rc=video?mono(a,&next[i]):game(s.game,a,&next[i]);if(rc)return rc;
    }
    if(count!=1)return -ENODATA;
    out->payload.swap(next);*changed=video?1:2;return 0;
}
}
