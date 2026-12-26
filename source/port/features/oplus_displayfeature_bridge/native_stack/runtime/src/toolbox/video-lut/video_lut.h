#pragma once
#include "stc_assets.h"
namespace video_lut {
// Public Qualcomm lut3d_info / GamutConfig ABI, independently checked against
// C17 ConvertGamutToPPFeature and PanelChaplin's 0x1cca8-byte copy at offset 8.
struct Rgb { uint32_t r,g,b; };
struct Entry { Rgb in,out; };
struct Lut { uint32_t flags,id,uniform,count; Entry entries[17*17*17]; };
struct GamutConfig { uint32_t version;uint8_t enabled,reserved[3];Lut lut; };
struct GamutCaps {
    uint32_t version,grid,width;
    std::vector<snapdragoncolor::ScHwCapsType> hw_caps;
};
static_assert(sizeof(Rgb)==12&&sizeof(Entry)==24&&sizeof(Lut)==0x1cca8);
static_assert(sizeof(GamutConfig)==0x1ccb0&&offsetof(GamutConfig,lut)==8);
static_assert(sizeof(GamutCaps)==0x28);
// Exact original PanelChaplin fixed-256-grid interpolation for 12-bit inputs.
// Inputs to this internal helper must be <=4095 and table.count must be 4913.
Rgb interpolate(Rgb,const Lut&);
bool supported_caps(const GamutCaps*);
const Lut* factory(int style); // 1 Vivid, 2 SDR HighDynamicRange filter, 3 OldMovie
enum class SkipReason : uint32_t {
    none=0, invalid_argument, unsupported_style, envelope_version,
    hdr_metadata, unsupported_transfer, unsupported_mode, hdr_asset,
    missing_gamut, duplicate_gamut, gamut_payload, gamut_version,
    gamut_enabled, base_count, base_nonuniform, base_grid, base_range,
    disabled_caps_missing, disabled_caps_version, disabled_caps_grid,
    disabled_caps_width
};
const char* reason_name(SkipReason);
// Only modifies one fresh PostBlendGamut copy after complete validation.
// Disabled factory blocks require the actual property-6 capability payload.
// *changed uses bit 8 (Gamut); caller extends its reply validation accordingly.
int compose(int style,const snapdragoncolor::ModeRenderInputParams&,
            snapdragoncolor::HwConfigOutputParams*,uint32_t* changed,
            const GamutCaps* caps=nullptr,SkipReason* reason=nullptr);
}
