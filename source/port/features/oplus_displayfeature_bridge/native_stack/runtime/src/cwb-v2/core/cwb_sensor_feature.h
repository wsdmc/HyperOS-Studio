#pragma once
#include "cwb_binder_death.h"
#include "cwb_core.h"

namespace cwb {
// SensorFeature returns a flattened JSON object, NOT the persist registry tree.
// The C17 service limits its text buffer to 4096 bytes including terminator.
constexpr size_t kCalibrationTextCapacity = 4096;
int parse_calibration_reply(const char* text, size_t length, Calibration* out);
int format_screenshot_feedback(const Sample&, uint16_t sequence,
                               char* text, size_t capacity, size_t* length);
int check_screenshot_write_count(int32_t written, size_t expected);

// Worker-thread API; caller serializes access. A missing lazy service is started
// through waitForService, which has no timeout. No sensor activation, automatic
// transaction retry or sequence allocation is performed by this class.
class SensorFeatureClient {
public:
    SensorFeatureClient() = default;
    ~SensorFeatureClient();
    SensorFeatureClient(const SensorFeatureClient&) = delete;
    SensorFeatureClient& operator=(const SensorFeatureClient&) = delete;
    // Failure invalidates out; never retain a stale calibration after reconnect.
    int read_calibration(Calibration* out);
    // 0 means the service reported the exact byte count. A later raw sensor event
    // must still confirm sequence; the kernel may return count when FIFO is full.
    int send_screenshot(const Sample&, uint16_t sequence);
    void disconnect();
    void set_death_watch(uint64_t generation,DeathNotify notify){death_generation_=generation;death_notify_=notify;}
private:
    int connect();
    void* binder_ = nullptr;void* death_=nullptr;
    uint64_t death_generation_=0;DeathNotify death_notify_=nullptr;
};
}
