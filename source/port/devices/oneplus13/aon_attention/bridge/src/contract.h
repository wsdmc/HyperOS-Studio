#pragma once

#include <array>
#include <chrono>
#include <cstdint>
#include <optional>

#include "gaze.h"

namespace mio::aon {

constexpr int kEarlyDim = 1;
constexpr int kKeepAwake = 4;
constexpr int32_t kExplicitResult = 0x4d494f01;

enum class Intent { Dim, Recover, KeepAwake };

inline std::optional<Intent> requestIntent(int type, float mode, bool explicitResultSupported) {
    if (type == kKeepAwake && mode == 0.0f) return Intent::KeepAwake;
    if (type == kEarlyDim && explicitResultSupported) {
        if (mode == 10.0f) return Intent::Dim;
        if (mode == -10.0f) return Intent::Recover;
    }
    return std::nullopt;
}

// AONAoc forwards zero in place of the original Java timeout. Restore the
// normal 2 s MIUI screen-off window and bound an abandoned attention request.
inline std::chrono::milliseconds requestBudget(Intent intent) {
    using namespace std::chrono_literals;
    switch (intent) {
        case Intent::Dim: return 2000ms;
        case Intent::Recover: return 20000ms;
        case Intent::KeepAwake: return 18000ms;
    }
    return 0ms;
}

inline std::optional<std::array<int32_t, 18>> aocPayload(Intent intent, Observation o) {
    std::array<int32_t, 18> raw{};
    raw[16] = kExplicitResult; // AONAoc copies this to app[9].
    if (intent == Intent::Dim && o == Observation::NotLooking) {
        // AONAoc sets app[4] from raw[7]/raw[15] and app[5] from raw[14] > 50.
        // Both must be zero for Xiaomi to dim. Returning a positive on this
        // channel would also inject a user activity event in MiuiAttentionDetector.
        return raw;
    }
    if (intent != Intent::Dim && o == Observation::Looking) {
        raw[14] = 100; // AONAoc makes app[5] == 1, as AonAttentionService expects.
        return raw;
    }
    return std::nullopt;
}

} // namespace mio::aon
