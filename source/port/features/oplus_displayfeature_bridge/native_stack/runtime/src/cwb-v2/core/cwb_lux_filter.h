#pragma once
#include <stddef.h>

namespace cwb {
// Input order must match the original pending deque for ONE screenshot sequence.
// This helper neither groups sequences nor calculates overlap/compensation.
struct PendingLuxEvent { float match_ratio; float raw_clear; };
struct LuxFilterDecision {
    bool accepted = false;
    bool checked_neighbors = false;
    float upper_change_ratio = 0;
};
int select_pending_lux(const PendingLuxEvent*, size_t count, size_t* selected);
// proposed_lux is the compensated float for the index selected above.
// previous_lux is the last accepted output, never the last raw reading.
int filter_pending_lux(const PendingLuxEvent*, size_t count, size_t selected,
                       float proposed_lux, bool has_previous, float previous_lux,
                       LuxFilterDecision* out);
}
