#include "cwb_sensor_feature.h"
#include "third_party/cjson/cJSON.h"
#include <errno.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace cwb {
namespace {
bool calibration_number(const cJSON* item,double* out){
 if(cJSON_IsNumber(item)){*out=item->valuedouble;return isfinite(*out)&&*out>0;}
 if(!cJSON_IsString(item)||!item->valuestring)return false;
 const char* text=item->valuestring;const size_t size=strlen(text);
 if(!size||size>64)return false;
 const char* p=text;
 if(*p<'0'||*p>'9')return false;
 if(*p=='0'){++p;if(*p>='0'&&*p<='9')return false;}
 else while(*p>='0'&&*p<='9')++p;
 if(*p=='.'){++p;if(*p<'0'||*p>'9')return false;while(*p>='0'&&*p<='9')++p;}
 if(*p=='e'||*p=='E'){
  ++p;if(*p=='+'||*p=='-')++p;
  if(*p<'0'||*p>'9')return false;
  while(*p>='0'&&*p<='9')++p;
 }
 if(*p)return false;
 errno=0;char* end=nullptr;*out=strtod(text,&end);
 return !errno&&end==p&&isfinite(*out)&&*out>0;
}
}
int parse_calibration_reply(const char* text, size_t length, Calibration* out) {
    if (!out) return -EINVAL;
    *out = Calibration{};
    if (!text || !length) return -ENODATA;
    if (length >= kCalibrationTextCapacity) return -E2BIG;
    if (memchr(text, '\0', length)) return -EPROTO;
    char buffer[kCalibrationTextCapacity];
    memcpy(buffer, text, length);
    buffer[length] = '\0';
    const char* end = nullptr;
    cJSON* root = cJSON_ParseWithLengthOpts(buffer, length + 1, &end, 1);
    if (!root) return -EPROTO;
    if (!cJSON_IsObject(root)) { cJSON_Delete(root); return -EPROTO; }
    Calibration result{};
    constexpr char channels[] = "RGBC";
    uint64_t seen = 0;
    int rc = 0;
    for (const cJSON* item = root->child; item; item = item->next) {
        const char* key = item->string;
        // The HAL also returns older R/G/B_VIEW_* and W_VIEW_*_MAX fields.
        if (!key || strlen(key) != 10 || strncmp(key, "W_VIEW_", 7) != 0 ||
            key[8] != '_' || key[9] < '0' || key[9] > '8') continue;
        const char* channel = strchr(channels, key[7]);
        if (!channel) continue;
        const size_t level = static_cast<size_t>(key[9] - '0');
        const size_t ch = static_cast<size_t>(channel - channels);
        const uint64_t bit = UINT64_C(1) << (level * 4 + ch);
        if (seen & bit) { rc = -EPROTO; break; }
        double value=0;
        if (!calibration_number(item,&value)) { rc = -ERANGE; break; }
        result.white[level][ch] = value;
        seen |= bit;
    }
    cJSON_Delete(root);
    if (rc) return rc;
    if (seen != (UINT64_C(1) << 36) - 1) return -ENODATA;
    result.valid = true;
    *out = result;
    return 0;
}

int format_screenshot_feedback(const Sample& sample, uint16_t sequence,
                               char* text, size_t capacity, size_t* length) {
    if (!text || !length) return -EINVAL;
    *length = 0;
    if (capacity) text[0] = '\0';
    if (!sequence || sequence == UINT16_MAX || sample.start_ns <= 0 ||
        sample.end_ns <= sample.start_ns) return -ERANGE;
    // Do not round to ms or convert to wall time; qsh consumes BOOTTIME ns.
    char buffer[64];
    const int count = snprintf(buffer, sizeof(buffer), "%" PRId64 ",%" PRId64 ",%u,0",
                               sample.start_ns, sample.end_ns, unsigned(sequence));
    if (count < 0 || static_cast<size_t>(count) >= sizeof(buffer)) return -EOVERFLOW;
    if (static_cast<size_t>(count) >= capacity) return -ENOSPC;
    memcpy(text, buffer, static_cast<size_t>(count) + 1);
    *length = static_cast<size_t>(count);
    return 0;
}

int check_screenshot_write_count(int32_t written, size_t expected) {
    if (!expected || expected > 4096) return -EINVAL;
    if (written < 0) return -EIO;
    return static_cast<size_t>(written) == expected ? 0 : -EPROTO;
}
}
