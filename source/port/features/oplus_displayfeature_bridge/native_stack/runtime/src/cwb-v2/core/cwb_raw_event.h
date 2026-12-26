#pragma once
#include <stddef.h>
#include <stdint.h>
#include <array>

namespace cwb {
constexpr int32_t kRawLightType = 0x1fa267e;
struct RawLightMetadata {
    // Immutable decoder snapshot, needed to preserve opaque event bytes.
    std::array<unsigned char,104> original{};
    bool has_original=false;
    int32_t handle = 0;
    int64_t timestamp_ns = 0;
    float reported_lux = 0, period_ms = 0;
    uint32_t mode = 0, brightness = 0;
    float channel[4]{};
    float algorithm = 0, hall = 0;
    uint16_t sequence = 0;
    bool latest = false, force_report = false, factory = false;
    bool pwm_turbo = false, dc = false;
};
// Decode the 104-byte little-endian sensors_event_t at the system receive side.
// Reject a standard LIGHT alias: Android conversion discards its extra fields.
// This checks the layout, not source authenticity, BOOTTIME provenance, or
// whether compensation has already occurred. It does not set Session guards.
int decode_raw_light(const void* bytes, size_t size, RawLightMetadata* output);
}
