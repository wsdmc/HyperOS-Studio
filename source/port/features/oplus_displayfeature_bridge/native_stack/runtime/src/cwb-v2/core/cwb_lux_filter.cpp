#include "cwb_lux_filter.h"
#include <errno.h>
#include <stdint.h>
#include <math.h>

namespace cwb {
namespace {
constexpr size_t kRawQueueLimit = 20;
int validate(const PendingLuxEvent* events, size_t count) {
    if (!events || !count || count > kRawQueueLimit) return -EINVAL;
    for (size_t i = 0; i < count; ++i) {
        if (!isfinite(events[i].match_ratio) || events[i].match_ratio < 0 ||
            events[i].match_ratio > 1 || !isfinite(events[i].raw_clear) ||
            events[i].raw_clear < 0) return -ERANGE;
        // Conservative arithmetic guard only, not an asserted sensor range.
        if (double(events[i].raw_clear) * 10000.0 >= 0x1p61) return -ERANGE;
    }
    return 0;
}
int64_t truncate_4(float value) { return static_cast<int64_t>(double(value) * 10000.0); }
int64_t round_clear(float value) { return llround(double(value) * 10000.0); }
}
int select_pending_lux(const PendingLuxEvent* events, size_t count, size_t* selected) {
    if (!selected) return -EINVAL;
    int rc = validate(events, count);
    if (rc) return rc;
    for (size_t i = 0; i + 1 < count; ++i) {
        // C17 ELF 0x8cb38/0x8cb3c: FCVTZS (truncate toward zero).
        if (truncate_4(events[i + 1].match_ratio) < truncate_4(events[i].match_ratio)) {
            *selected = i;
            return 0;
        }
    }
    *selected = count - 1;
    return 0;
}
int filter_pending_lux(const PendingLuxEvent* events, size_t count, size_t selected,
                       float proposed_lux, bool has_previous, float previous_lux,
                       LuxFilterDecision* out) {
    if (!out) return -EINVAL;
    *out = LuxFilterDecision{};
    size_t expected = 0;
    int rc = select_pending_lux(events, count, &expected);
    if (rc) return rc;
    if (selected != expected) return -EINVAL;
    if (!isfinite(proposed_lux) || proposed_lux < 0 ||
        (has_previous && (!isfinite(previous_lux) || previous_lux < 0))) return -ERANGE;
    if (!has_previous) { out->accepted = true; return 0; }
    const float base = fabsf(previous_lux) < 0.001f ? 1.0f : previous_lux;
    if (double(base) * 10000.0 >= 0x1p61) return -ERANGE;
    const int64_t scaled_base = truncate_4(base);
    float upper;
    if (scaled_base >= 10001 && scaled_base <= 339999) {
        upper = powf(base - 0.9f, -0.128f) * 2.0385f;
    } else {
        upper = scaled_base < 10001 ? 5.0f : 1.3f;
    }
    const float change = proposed_lux / base;
    if (!isfinite(change) || double(change) * 10000.0 >= 0x1p61) return -ERANGE;
    out->upper_change_ratio = upper;
    const int64_t scaled_change = truncate_4(change);
    if (scaled_change < truncate_4(upper) && scaled_change > truncate_4(2.0f - upper)) {
        out->accepted = true;
        return 0;
    }
    if (count < 2) return 0;
    out->checked_neighbors = true;
    const size_t before = selected > 1 ? selected - 1 : 0;
    const size_t after = selected + 1 < count ? selected + 1 : selected;
    // C17 ELF 0x8cecc/0x8ced0/0x8cf00: FCVTAS, nearest, ties away.
    // Ghidra renders these as casts; that would lose boundary behavior.
    const int64_t target = round_clear(events[selected].raw_clear);
    const int64_t low = target / 2, high = target * 2;
    const int64_t left = round_clear(events[before].raw_clear);
    const int64_t right = round_clear(events[after].raw_clear);
    out->accepted = left >= low && left <= high && right >= low && right <= high;
    return 0;
}
}
