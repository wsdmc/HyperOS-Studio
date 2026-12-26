#pragma once
#include "stc_abi.h"
#include <cstdint>
namespace stcfix {
struct Values { int32_t v[9] = {3,255,255,255,0,0,0,0,220}; };
struct PccData { uint8_t flags; uint8_t reserved[7]; double c[3][11]; };
struct PccConfig { uint32_t version; uint8_t enabled; uint8_t reserved[3]; PccData data; };
// C17 ConvertPAToPPFeature copies this complete inline object. Only the global
// HSIC prefix is named; the remaining memory-color/six-zone payload is preserved.
struct GlobalPa { uint32_t flags; int32_t hue; float saturation,value,contrast,threshold; };
struct alignas(8) PaConfig {
    uint32_t version; uint8_t enabled; uint8_t reserved[3];
    uint32_t flags, mode; GlobalPa global;
    uint8_t remainder[0x3d88-0x28];
};
static_assert(sizeof(PccConfig)==0x118 && offsetof(PccConfig,data)==8);
static_assert(offsetof(PccConfig,data)+offsetof(PccData,c)==0x10);
static_assert(sizeof(PaConfig)==0x3d88 && offsetof(PaConfig,global)==0x10);
static_assert(offsetof(PaConfig,remainder)==0x28);
int validate(const Values&);
// Returns 0 for a completed CPU-side composition, -EAGAIN for a protected frame,
// other errno on an unsupported/malformed asset. Output is unchanged on failure.
// Input must be the fresh output of the preceding STC libraries for this call.
int compose(const Values&, const snapdragoncolor::ModeRenderInputParams&,
            snapdragoncolor::HwConfigOutputParams*, uint32_t* changed,
            const snapdragoncolor::PostBlendGammaHwConfig* caps=nullptr);
}
