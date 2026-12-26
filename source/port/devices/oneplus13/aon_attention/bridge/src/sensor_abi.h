#pragma once

#include <android/sensor.h>
#include <sys/types.h>

// The API 37 build's libsensor exports this C++ ABI. A normal Android
// platform build can use the upstream headers; this NDK build avoids
// libandroid's unrelated UI, media and APEX dependencies.
namespace android {
class String8 {
public:
    explicit String8(const char*);
    ~String8();
private:
    [[maybe_unused]] const char* value_;
};
class String16 {
public:
    explicit String16(const char*);
    ~String16();
private:
    [[maybe_unused]] const char16_t* value_;
};
class Sensor {
public:
    int32_t getMinDelay() const;
};
class SensorEventQueue {
public:
    ssize_t read(ASensorEvent*, size_t);
    int32_t enableSensor(const Sensor*, int32_t) const;
    int32_t disableSensor(const Sensor*) const;
    void sendAck(const ASensorEvent*, int);
};

// The shipped SensorEventQueue has RefBase at offset zero; its factory
// calls RefBase::incStrong on the same pointer it returns in android::sp.
extern "C" void sensorQueueRelease(const SensorEventQueue*, const void*)
        asm("_ZNK7android7RefBase9decStrongEPKv");
template<class T> class sp {
public:
    ~sp() { if (value_) sensorQueueRelease(value_, this); }
    sp(const sp&) = delete;
    sp& operator=(const sp&) = delete;
    T* get() const { return value_; }
private:
    T* value_;
};
static_assert(sizeof(sp<SensorEventQueue>) == sizeof(void*));
static_assert(sizeof(String8) == sizeof(void*) && sizeof(String16) == sizeof(void*));

class SensorManager {
public:
    static SensorManager& getInstanceForPackage(const String16&);
    const Sensor* getDefaultSensor(int);
    sp<SensorEventQueue> createEventQueue(String8, int, String16);
};
} // namespace android
