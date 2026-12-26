#include "video_lut.h"
#include <algorithm>
#include <cerrno>
namespace video_lut {
using namespace snapdragoncolor;
#include "factory_luts.inc"
const Lut* factory(int style){return style==1?&vivid:style==2?&cinema:style==3?&old_movie:nullptr;}
namespace {
int lerp(int a,int b,unsigned t){return a+(b-a)*static_cast<int>(t)/256;}
SkipReason safe(const ModeRenderInputParams& in,const HwConfigOutputParams& out){
    const auto& m=in.color_mode;const int i=m.intent;
    if(in.valid_meta_data)return SkipReason::hdr_metadata;
    if(m.gamma!=Transfer_sRGB)return SkipReason::unsupported_transfer;
    if(!((m.gamut==ColorPrimaries_BT709_5&&(i==301||i==303||i==307))||
         (m.gamut==ColorPrimaries_DCIP3&&(i==302||i==304||i==308))))return SkipReason::unsupported_mode;
    for(const auto& name:in.hw_assets_for_mode)if(name=="PostBlendHdrBlob")return SkipReason::hdr_asset;
    for(const auto& name:m.hw_assets)if(name=="PostBlendHdrBlob")return SkipReason::hdr_asset;
    for(const auto& a:out.payload)if(a.hw_asset=="PostBlendHdrBlob")return SkipReason::hdr_asset;
    return SkipReason::none;
}
SkipReason valid_base(const Lut& lut){
    if(lut.count!=4913)return SkipReason::base_count;
    if(lut.uniform!=1)return SkipReason::base_nonuniform;
    for(unsigned b=0;b<17;b++)for(unsigned g=0;g<17;g++)for(unsigned r=0;r<17;r++){
        const auto& e=lut.entries[r+17*g+289*b];
        // Original interpolation uses fixed index coordinates, not entries.in.
        // Accept the two original rounding conventions, never a guessed grid.
        auto axis=[](unsigned value,unsigned index){unsigned nominal=std::min(4095U,index*256);return value==nominal||(nominal&&value==nominal-1);};
        if(!axis(e.in.r,r)||!axis(e.in.g,g)||!axis(e.in.b,b))return SkipReason::base_grid;
        if(e.out.r>4095||e.out.g>4095||e.out.b>4095)return SkipReason::base_range;
    }
    return SkipReason::none;
}
}
Rgb interpolate(Rgb in,const Lut& lut){
    const unsigned x=in.r/256,y=in.g/256,z=in.b/256;
    const unsigned tx=in.r%256,ty=in.g%256,tz=in.b%256;
    auto sample=[&](unsigned a,unsigned b,unsigned c,unsigned channel){
        const Rgb& v=lut.entries[a+17*b+289*c].out;
        return static_cast<int>(channel==0?v.r:channel==1?v.g:v.b);
    };
    auto channel=[&](unsigned c){
        int a=lerp(sample(x,y,z,c),sample(x+1,y,z,c),tx);
        int b=lerp(sample(x,y+1,z,c),sample(x+1,y+1,z,c),tx);
        int d=lerp(sample(x,y,z+1,c),sample(x+1,y,z+1,c),tx);
        int e=lerp(sample(x,y+1,z+1,c),sample(x+1,y+1,z+1,c),tx);
        return static_cast<uint32_t>(lerp(lerp(a,b,ty),lerp(d,e,ty),tz));
    };
    return {channel(0),channel(1),channel(2)};
}
bool supported_caps(const GamutCaps* caps){
    // These fixed fields are the advertised default gamut grid, independent of
    // optional named caps. Do not activate an unknown/disabled hardware block.
    return caps&&caps->version==sizeof(GamutConfig)&&caps->grid==17&&caps->width==12;
}
const char* reason_name(SkipReason reason){
    static const char* const names[]={"none","invalid_argument","unsupported_style","envelope_version",
        "hdr_metadata","unsupported_transfer","unsupported_mode","hdr_asset","missing_gamut",
        "duplicate_gamut","gamut_payload","gamut_version","gamut_enabled","base_count",
        "base_nonuniform","base_grid","base_range","disabled_caps_missing","disabled_caps_version",
        "disabled_caps_grid","disabled_caps_width"};
    auto value=static_cast<uint32_t>(reason);return value<sizeof(names)/sizeof(*names)?names[value]:"unknown";
}
int compose(int style,const ModeRenderInputParams& in,HwConfigOutputParams* out,
            uint32_t* changed,const GamutCaps* caps,SkipReason* reason){
    if(reason)*reason=SkipReason::none;
    auto fail=[&](int error,SkipReason why){if(reason)*reason=why;return error;};
    if(changed)*changed=0;
    if(!out||!changed)return fail(-EINVAL,SkipReason::invalid_argument);
    const Lut* filter=factory(style);if(!filter)return fail(-EOPNOTSUPP,SkipReason::unsupported_style);
    if(in.version!=sizeof(in)||out->version!=sizeof(*out))return fail(-EPROTO,SkipReason::envelope_version);
    auto why=safe(in,*out);if(why!=SkipReason::none)return fail(-EAGAIN,why);
    size_t found=0;unsigned count=0;
    for(size_t i=0;i<out->payload.size();i++)if(out->payload[i].hw_asset=="PostBlendGamut"){found=i;++count;}
    if(count!=1)return fail(-ENODATA,count?SkipReason::duplicate_gamut:SkipReason::missing_gamut);
    const auto& a=out->payload[found];
    if(a.version!=sizeof(a)||a.hw_payload_len!=sizeof(GamutConfig)||!a.hw_payload)return fail(-EPROTO,SkipReason::gamut_payload);
    const auto* base=static_cast<const GamutConfig*>(a.hw_payload.get());
    if(base->version!=sizeof(*base))return fail(-EPROTO,SkipReason::gamut_version);
    if(base->enabled>1)return fail(-EPROTO,SkipReason::gamut_enabled);
    if(base->enabled){why=valid_base(base->lut);if(why!=SkipReason::none)return fail(-EOPNOTSUPP,why);}
    else {
        if(!caps)return fail(-EOPNOTSUPP,SkipReason::disabled_caps_missing);
        if(caps->version!=sizeof(*base))return fail(-EOPNOTSUPP,SkipReason::disabled_caps_version);
        if(caps->grid!=17)return fail(-EOPNOTSUPP,SkipReason::disabled_caps_grid);
        if(caps->width!=12)return fail(-EOPNOTSUPP,SkipReason::disabled_caps_width);
    }
    auto next=std::make_shared<GamutConfig>(*base);next->lut=*filter;
    // Match the native Vivid/OldMovie order: panelCalibration(filter(input)).
    // Use this invocation's preceding factory LUT, never a cached edited LUT.
    if(base->enabled)for(auto& e:next->lut.entries)e.out=interpolate(e.out,base->lut);
    next->enabled=1;
    auto payload=out->payload;payload[found].hw_payload=next;
    out->payload.swap(payload);*changed=8;return 0;
}
}
