#pragma once
#include <algorithm>
#include <cstdint>

struct Decimal { int digits = -1, rate = -1; };

// Oplus exposes centipercent endpoints; Xiaomi animates a ten-second delta.
// The integer base must be the displayed/UI SOC, never raw gauge SOC.
class DecimalCurve {
    int previous = -1;
    int64_t previousAt = 0;
public:
    void reset() { previous = -1; previousAt = 0; }
    Decimal sample(int initial, int end, int uiLevel, int64_t atMs) {
        if (initial < 0 || end <= 0 || end < initial || end > 10000 ||
            uiLevel < 0 || uiLevel >= 100) {
            reset();
            return {};
        }
        int digits = initial - uiLevel * 100;
        if (digits < 0 || digits > 99) digits = end - uiLevel * 100;
        if (digits < 0 || digits > 99) { reset(); return {}; }
        int rate = std::clamp((end - initial) * 10, 0, 500);
        const int64_t elapsed = atMs - previousAt;
        if (rate == 0 && previous >= 0 && end > previous &&
            elapsed >= 200 && elapsed <= 15000) {
            rate = static_cast<int>(std::clamp(
                ((end - previous) * 10000LL + elapsed / 2) / elapsed, 0LL, 500LL));
        }
        // Keep the time of the last changed sample. Repeated stationary
        // samples must not inflate the slope when the next point arrives.
        if (end != previous || elapsed > 15000 || elapsed < 0) {
            previous = end;
            previousAt = atMs;
        }
        return {digits, rate};
    }
};
