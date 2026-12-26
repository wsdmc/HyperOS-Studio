#pragma once
// C17 arm64 ABI, independently compared with archived public headers/binaries.
// Public header copyright and licenses: stc_public_NOTICE.txt and metadata header.
#include "stc_public_metadata.h"
#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

namespace snapdragoncolor {
enum ScProperty : int32_t { kInvalid=0, kModeList=1, kNeedsUpdate=2,
 kModeRenderInputParams=3, kHwConfigPayloadParam=4, kCalibration=12 };
enum ScOps : int32_t { kScModeRenderIntent = 0, kScModeSwAssets = 1 };
enum RenderIntent : int32_t { kOemModulateHw = 0xfffe };
using ScHwCapsType = std::tuple<std::string, bool, std::pair<int64_t, int64_t>>;
struct ScPayload { uint32_t version, len; ScProperty prop; uint64_t payload; };
class ScPostBlendInterface {
public:
    virtual ~ScPostBlendInterface() {}
    virtual int Init(const std::string&) = 0;
    virtual int DeInit() = 0;
    virtual int SetProperty(const ScPayload&) = 0;
    virtual int GetProperty(ScPayload*) = 0;
    virtual int ProcessOps(ScOps, const ScPayload&, ScPayload*) = 0;
};
struct ColorMode {
    ColorPrimaries gamut; GammaTransfer gamma; RenderIntent intent;
    std::vector<std::string> hw_assets;
    std::string intent_name;
};
struct ModeRenderInputParams {
    uint32_t version;
    std::vector<std::string> hw_assets_for_mode;
    ColorMode color_mode;
    bool valid_meta_data;
    ColorMetaData meta_data;
    int32_t mode_id;
};
#if defined(__ANDROID__)
static_assert(sizeof(ModeRenderInputParams)==0xb60);
static_assert(offsetof(ModeRenderInputParams,color_mode)==0x20);
static_assert(offsetof(ModeRenderInputParams,valid_meta_data)==0x60);
static_assert(offsetof(ModeRenderInputParams,meta_data)==0x64);
static_assert(offsetof(ModeRenderInputParams,mode_id)==0xb58);
#endif
struct ColorModeList { uint32_t version; std::vector<ColorMode> list; };
struct GammaPostBlendConfig {
    uint32_t version; bool enabled;
    std::vector<uint32_t> r, g, b;
    bool dither_en; uint32_t dither_strength;
    ScHwCapsType config_type;
};
struct PostBlendGammaHwConfig {
    uint32_t gamma_version, num_of_entries, entries_width;
    std::vector<ScHwCapsType> hw_caps;
};
struct HwConfigPayload {
    uint32_t version; std::string hw_asset;
    std::shared_ptr<void> hw_payload; uint32_t hw_payload_len;
};
struct HwConfigOutputParams { uint32_t version; std::vector<HwConfigPayload> payload; };
#if defined(__ANDROID__)
static_assert(sizeof(ScPayload) == 0x18);
static_assert(offsetof(ScPayload, payload) == 0x10);
static_assert(sizeof(ColorMode) == 0x40);
static_assert(offsetof(ColorMode, hw_assets) == 0x10);
static_assert(offsetof(ColorMode, intent_name) == 0x28);
static_assert(sizeof(ColorModeList) == 0x20);
static_assert(sizeof(ColorModeList) + sizeof(ColorMode) == 0x60);
static_assert(sizeof(PostBlendGammaHwConfig) == 0x28);
static_assert(sizeof(GammaPostBlendConfig) == 0x88);
static_assert(offsetof(GammaPostBlendConfig, r) == 8);
static_assert(offsetof(GammaPostBlendConfig, g) == 0x20);
static_assert(offsetof(GammaPostBlendConfig, b) == 0x38);
static_assert(offsetof(GammaPostBlendConfig, config_type) == 0x58);
static_assert(sizeof(HwConfigPayload) == 0x38);
static_assert(offsetof(HwConfigPayload, hw_payload) == 0x20);
static_assert(offsetof(HwConfigPayload, hw_payload_len) == 0x30);
static_assert(sizeof(HwConfigOutputParams) == 0x20);
#endif

}
