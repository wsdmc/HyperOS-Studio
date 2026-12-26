#include "cwb_raw_event.h"
#include <errno.h>
#include <math.h>
#include <string.h>

namespace cwb {
namespace {
template<class T> T at(const void* bytes, size_t offset) {
    T value;
    memcpy(&value, static_cast<const unsigned char*>(bytes) + offset, sizeof(value));
    return value;
}
int integer_field(float value, uint32_t maximum, uint32_t* output) {
    if (!isfinite(value) || value < 0 || value > maximum) return -ERANGE;
    if (floorf(value) != value) return -EPROTO;
    *output = static_cast<uint32_t>(value);
    return 0;
}
}
int decode_raw_light(const void* bytes, size_t size, RawLightMetadata* output) {
    static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__);
    static_assert(sizeof(float) == 4);
    if (!bytes || !output) return -EINVAL;
    if (size != 104 || at<int32_t>(bytes, 0) != 104) return -EPROTO;
    if (at<int32_t>(bytes, 8) != kRawLightType) return -EOPNOTSUPP;
    RawLightMetadata result{};
    result.handle = at<int32_t>(bytes, 4);
    result.timestamp_ns = at<int64_t>(bytes, 0x10);
    result.reported_lux = at<float>(bytes, 0x18);
    result.period_ms = at<float>(bytes, 0x1c);
    if (result.timestamp_ns <= 0 || !isfinite(result.reported_lux) ||
        !isfinite(result.period_ms) || result.period_ms <= 0) return -ERANGE;
    int rc = integer_field(at<float>(bytes, 0x20), 3, &result.mode);
    if (rc) return rc;
    rc = integer_field(at<float>(bytes, 0x24), 4094, &result.brightness);
    if (rc) return rc;
    for (size_t i = 0; i < 4; ++i) {
        result.channel[i] = at<float>(bytes, 0x28 + 4 * i);
        if (!isfinite(result.channel[i]) || result.channel[i] < 0) return -ERANGE;
    }
    result.algorithm = at<float>(bytes, 0x38);
    result.hall = at<float>(bytes, 0x3c);
    if (!isfinite(result.algorithm) || !isfinite(result.hall)) return -ERANGE;
    uint32_t sequence = 0;
    rc = integer_field(at<float>(bytes, 0x54), 0x7ffff, &sequence);
    if (rc) return rc;
    result.sequence = static_cast<uint16_t>(sequence & 0xffff);
    result.latest = (sequence & 0x10000) != 0;
    result.force_report = (sequence & 0x20000) != 0;
    result.factory = (sequence & 0x40000) != 0;
    result.pwm_turbo = (result.mode & 1) != 0;
    result.dc = (result.mode & 2) != 0;
    // Sequence 0/65535 is retained for the owner's state machine to handle.
    // Parsing alone never makes a frame eligible for compensation.
    memcpy(result.original.data(),bytes,104);result.has_original=true;
    *output = result;
    return 0;
}
}
