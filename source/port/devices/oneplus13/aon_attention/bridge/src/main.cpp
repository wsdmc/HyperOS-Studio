#include <aidl/vendor/oplus/hardware/camera/aon/BnAONServiceCallBack.h>
#include <aidl/vendor/oplus/hardware/camera/aon/IAONService.h>
#include <aidl/vendor/xiaomi/hardware/aidlaonservice/BnAONService.h>
#include <android/binder_ibinder_platform.h>
#include <android/binder_process.h>
#include <android/binder_stability.h>
#include <android/log.h>
#include <sys/system_properties.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <memory>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

#include "contract.h"
#include "framework.h"
#include "gesture.h"
#include "sensor_abi.h"

namespace mio::aon {
namespace op = aidl::vendor::oplus::hardware::camera::aon;
namespace mi = aidl::vendor::xiaomi::hardware::aidlaonservice;
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

constexpr char kTag[] = "MioAonBridge";
constexpr char kHandTag[] = "MioAonHand";
constexpr char kBackend[] = "vendor.oplus.hardware.camera.aon.IAONService/default";
constexpr char kService[] = "vendor.xiaomi.hardware.aidlaonservice.IAONService/default";
constexpr int kRegisterMask = 0x0f;
constexpr int kAnalysisMask = 0x05;
constexpr int kCameraServerUid = 1047;
constexpr int kSensorSuspend = 2;

// Stable Binder transactions are synchronous. If a provider or framework
// stops responding, terminate this daemon so the HAL's Binder death handler
// can release its client. The module's late service can restart the daemon.
class CallWatchdog {
public:
    class Lease {
    public:
        explicit Lease(CallWatchdog& owner) : owner_(owner) { owner_.arm(); }
        ~Lease() { owner_.disarm(); }
        Lease(const Lease&) = delete;
        Lease& operator=(const Lease&) = delete;
    private:
        CallWatchdog& owner_;
    };

    CallWatchdog() : thread_([this] {
        std::unique_lock lock(mutex_);
        for (;;) {
            if (closed_) return;
            if (!deadline_) {
                changed_.wait(lock);
                continue;
            }
            const auto until = *deadline_;
            const auto generation = generation_;
            if (!changed_.wait_until(lock, until, [&] { return generation_ != generation; })) {
                __android_log_write(ANDROID_LOG_ERROR, kTag, "Binder watchdog; releasing client by death");
                std::_Exit(75);
            }
        }
    }) {}
    ~CallWatchdog() {
        {
            std::lock_guard lock(mutex_);
            closed_ = true;
            ++generation_;
            changed_.notify_one();
        }
        thread_.join();
    }

private:
    void arm() {
        std::lock_guard lock(mutex_);
        deadline_ = Clock::now() + 3s;
        ++generation_;
        changed_.notify_one();
    }
    void disarm() {
        std::lock_guard lock(mutex_);
        deadline_.reset();
        ++generation_;
        changed_.notify_one();
    }
    std::mutex mutex_;
    std::condition_variable changed_;
    std::optional<Clock::time_point> deadline_;
    uint64_t generation_ = 0;
    bool closed_ = false;
    std::thread thread_;
};

bool caller(uid_t uid, const char* sid) {
    if (!AIBinder_getCallingSid || AIBinder_getCallingUid() != uid) return false;
    const char* actual = AIBinder_getCallingSid();
    return actual && std::strcmp(actual, sid) == 0;
}

using Status = ndk::ScopedAStatus;
Status denied() { return Status::fromExceptionCode(EX_SECURITY); }

class DeathLink {
public:
    explicit DeathLink(ndk::SpAIBinder target) : target_(std::move(target)) {
        if (!target_.get() || !AIBinder_isRemote(target_.get())) return;
        recipient_.set(AIBinder_DeathRecipient_new([](void* cookie) {
            static_cast<Cookie*>(cookie)->get()->store(false);
        }));
        if (!recipient_.get()) return;
        AIBinder_DeathRecipient_setOnUnlinked(recipient_.get(), [](void* cookie) {
            delete static_cast<Cookie*>(cookie);
        });
        // The NDK invokes onUnlinked even if linkToDeath returns an error.
        linked_ = AIBinder_linkToDeath(target_.get(), recipient_.get(), new Cookie(alive_)) == STATUS_OK;
    }

    bool alive() const {
        return linked_ && alive_->load() && AIBinder_isAlive(target_.get());
    }

private:
    using Cookie = std::shared_ptr<std::atomic<bool>>;
    ndk::SpAIBinder target_;
    ndk::ScopedAIBinder_DeathRecipient recipient_;
    Cookie alive_ = std::make_shared<std::atomic<bool>>(true);
    bool linked_ = false;
};

bool supportedDevice() {
    char project[PROP_VALUE_MAX]{}, sdk[PROP_VALUE_MAX]{};
    __system_property_get("ro.separate.soft", project);
    __system_property_get("ro.build.version.sdk", sdk);
    const long api = std::strtol(sdk, nullptr, 10);
    return std::strcmp(project, "23821") == 0 && api >= 35;
}

bool hasExplicitResultReceiver() {
    constexpr char path[] = "/system_ext/etc/mio_aon_explicit_result_v1";
    constexpr char expected[] = "mio-aon-explicit-result-v1\n";
    auto* file = std::fopen(path, "rb");
    if (!file) return false;
    char actual[sizeof expected]{};
    const auto n = std::fread(actual, 1, sizeof actual, file);
    const bool good = n == sizeof expected - 1 && std::feof(file) &&
                      std::memcmp(actual, expected, sizeof expected - 1) == 0;
    std::fclose(file);
    return good;
}

class Gravity {
public:
    ~Gravity() { stop(); }
    bool start() {
        auto& manager = android::SensorManager::getInstanceForPackage(
                android::String16(kAttributionPackage));
        sensor_ = manager.getDefaultSensor(ASENSOR_TYPE_GRAVITY);
        if (!sensor_) return false;
        owner_.reset(new android::sp<android::SensorEventQueue>(
                manager.createEventQueue(android::String8(kAttributionPackage), 0, android::String16(""))));
        queue_ = owner_->get();
        const int delay = std::max(50'000, sensor_->getMinDelay());
        if (!queue_ || queue_->enableSensor(sensor_, delay) != 0) {
            stop();
            return false;
        }
        return true;
    }

    int rotation() {
        ASensorEvent events[16];
        // Drain a bounded amount if the host has queued old gravity updates.
        for (int i = 0; queue_ && i < 8; ++i) {
            const ssize_t n = queue_->read(events, 16);
            if (n <= 0) break;
            queue_->sendAck(events, static_cast<int>(n));
            for (ssize_t j = 0; j < n; ++j) {
                if (events[j].type == ASENSOR_TYPE_GRAVITY) {
                    const auto& v = events[j].data;
                    if (std::isfinite(v[0]) && std::isfinite(v[1]) && std::isfinite(v[2]) &&
                        (v[0] != 0 || v[1] != 0 || v[2] != 0)) {
                        value_ = rotationFromGravity(v[0], v[1], v[2]);
                        last_ = Clock::now();
                    }
                }
            }
        }
        return Clock::now() - last_ <= 2s ? value_ : -1;
    }

    void stop() {
        if (queue_) queue_->disableSensor(sensor_);
        queue_ = nullptr;
        owner_.reset();
        value_ = -1;
        last_ = {};
    }

private:
    const android::Sensor* sensor_ = nullptr;
    android::SensorEventQueue* queue_ = nullptr;
    std::unique_ptr<android::sp<android::SensorEventQueue>> owner_;
    int value_ = -1;
    Clock::time_point last_{};
};

struct Sample {
    int64_t handle;
    Clock::time_point when;
    int rotation;
    Observation value;
    std::optional<Hands> hands;
    bool fusion;
};

struct Events {
    std::mutex mutex;
    std::condition_variable changed;
    uint64_t token = 0;
    uint64_t revision = 0;
    std::deque<Sample> samples;
    bool overflow = false;
    bool suspended = false;
    std::atomic<int> rotation{-1};
    std::atomic<int> sensor{-1};

    void notify() {
        ++revision; // Held by mutex.
        changed.notify_one();
    }
};

class HalCallback final : public op::BnAONServiceCallBack {
public:
    HalCallback(std::shared_ptr<Events> events, uint64_t token)
        : events_(std::move(events)), token_(token) {}

    Status onAONEvent(int64_t handle, const op::AONCallBackInfo& info) override {
        if (!caller(kCameraServerUid, "u:r:hal_camera_default:s0")) return denied();
        const auto when = Clock::now();
        const auto rotation = events_->rotation.load();
        auto value = decode(info, rotation < 0 ? 0 : rotation);
        if (rotation < 0 && value == Observation::NotLooking) value = Observation::Unknown;
        std::lock_guard lock(events_->mutex);
        if (events_->token != token_ || events_->suspended) return Status::ok();
        if (events_->samples.size() >= 32) {
            events_->samples.clear();
            events_->overflow = true;
        }
        events_->samples.push_back({handle, when, rotation, value, decodeHands(info), hasFusion(info)});
        events_->notify();
        return Status::ok();
    }

    Status onAONSensorEvent(int64_t, const op::AONSensorStateInfo& info) override {
        if (!caller(kCameraServerUid, "u:r:hal_camera_default:s0")) return denied();
        std::lock_guard lock(events_->mutex);
        // This backend can use logical sensor 0 in its state callbacks.
        if (events_->token == token_ && (info.sensorId == events_->sensor.load() || info.sensorId == 0) &&
            (info.state == kSensorSuspend || info.state < 0 || info.state > kSensorSuspend)) {
            // The shipping HAL signals AP camera ownership as SUSPEND. Discard
            // callbacks already queued; a new Xiaomi request gets a new session.
            events_->suspended = true;
            events_->samples.clear();
            events_->notify();
        }
        return Status::ok();
    }

protected:
    ndk::SpAIBinder createBinder() override {
        auto b = op::BnAONServiceCallBack::createBinder();
        AIBinder_setRequestingSid(b.get(), true);
        return b;
    }

private:
    std::shared_ptr<Events> events_;
    uint64_t token_;
};

class Connection {
public:
    ~Connection() { stop(); }

    static const char* stageFailure(const char* what, const Status& status) {
        __android_log_print(ANDROID_LOG_WARN, kTag, "%s: %s", what, status.getDescription().c_str());
        return what;
    }

    // Only this worker ever calls the HAL. Nobody holds the event mutex
    // across a transaction, including callbacks invoked synchronously by HAL.
    template <class StillNeeded>
    const char* start(const std::shared_ptr<Events>& events, uint64_t token, int mask, StillNeeded stillNeeded) {
        mask_ = mask;
        ndk::SpAIBinder b(AServiceManager_checkService(kBackend));
        if (!b.get() || !(service_ = op::IAONService::fromBinder(b))) return "HAL unavailable";
        death_ = std::make_unique<DeathLink>(b);
        if (!death_->alive()) return "HAL connection died";

        int32_t version = 0;
        std::string hash;
        if (!service_->getInterfaceVersion(&version).isOk() ||
            !service_->getInterfaceHash(&hash).isOk() ||
            version != op::IAONService::version || hash != op::IAONService::hash) {
            return "Oplus V1 ABI mismatch";
        }

        std::vector<op::AONSensorInfo> sensors;
        auto status = service_->getAonSensorInfoList(&sensors);
        if (!status.isOk()) return stageFailure("sensor capability", status);
        auto config = chooseConfig(sensors, mask);
        if (!config) return "front 320x240/10 fps and requested services not advertised";
        events->sensor.store(config->sensorId);
        if (!stillNeeded()) return "request ended before HAL registration";
        callback_ = ndk::SharedRefBase::make<HalCallback>(events, token);
        auto cb = callback_->asBinder(); // Keep the same SID-enabled object through unregister.
        binder_ = std::move(cb);
        status = service_->registerClient(callback_, kRegisterMask, &handle_);
        if (!status.isOk()) return stageFailure("registerClient", status);
        if (!handle_) return "HAL returned zero client handle";
        if (!stillNeeded()) return "request ended before subscribe";

        attemptedSubscribe_ = true;
        status = service_->subscribeSensor(handle_, *config);
        if (!status.isOk()) return stageFailure("subscribeSensor", status);
        if (!stillNeeded()) return "request ended before start";

        startAt_ = Clock::now();
        attemptedStart_ = true;
        status = service_->startService(handle_, mask_);
        if (!status.isOk()) return stageFailure("startService", status);
        __android_log_print(ANDROID_LOG_INFO, kTag, "HAL active sensor=%d mask=0x%02x 320x240@10",
                            config->sensorId, mask_);
        return nullptr;
    }

    bool alive() const { return death_ && death_->alive(); }
    int64_t handle() const { return handle_; }
    int mask() const { return mask_; }
    Clock::time_point startAt() const { return startAt_; }

    void stop() {
        if (service_ && handle_) {
            const bool wasStarted = attemptedStart_;
            if (attemptedStart_) service_->stopService(handle_, mask_);
            if (attemptedSubscribe_) service_->unsubscribeSensor(handle_);
            auto result = service_->unregisterClient(handle_);
            if (!result.isOk() && alive() && result.getStatus() != STATUS_DEAD_OBJECT) {
                // MiAON should reconnect; provider links death on the HAL
                // callback and reclaims resources even when cleanup RPC fails.
                stageFailure("unregisterClient; closing Binder process", result);
                std::_Exit(75);
            }
            if (wasStarted) __android_log_print(ANDROID_LOG_INFO, kTag, "HAL session closed");
        }
        attemptedSubscribe_ = attemptedStart_ = false;
        handle_ = 0;
        mask_ = 0;
        binder_.set(nullptr);
        callback_.reset();
        death_.reset();
        service_.reset();
    }

private:
    static std::optional<op::SensorConfigInfo> chooseConfig(const std::vector<op::AONSensorInfo>& sensors, int mask) {
        for (const auto& sensor : sensors) {
            if (sensor.sensorFacing != 1 || sensor.sensorId < 0 ||
                (sensor.availableServiceType & mask) != mask) continue;
            for (const auto& frame : sensor.frameInfo) {
                if (frame.frameWidth != 320 || frame.frameHeight != 240 ||
                    std::find(frame.frameRates.begin(), frame.frameRates.end(), 10) == frame.frameRates.end()) {
                    continue;
                }
                op::SensorConfigInfo config;
                config.sensorId = sensor.sensorId;
                config.frameWidth = 320;
                config.frameHeight = 240;
                config.frameRate = 10;
                // Same 10 Hz detector, with per-frame delivery so Xiaomi's
                // two-second first check can collect three independent results.
                config.framesPerDelivery = 1;
                config.deliveryPeriodInMs = 100;
                config.serviceType = mask;
                config.deliveryMode = 1;
                return config;
            }
        }
        return {};
    }

    std::shared_ptr<op::IAONService> service_;
    std::shared_ptr<HalCallback> callback_;
    ndk::SpAIBinder binder_;
    std::unique_ptr<DeathLink> death_;
    int64_t handle_ = 0;
    int mask_ = 0;
    bool attemptedSubscribe_ = false;
    bool attemptedStart_ = false;
    Clock::time_point startAt_{};
};

struct Request {
    uint64_t id;
    Clock::time_point since;
    Clock::time_point deadline;
    Intent intent;
    std::shared_ptr<mi::IAONListener> listener;
    std::unique_ptr<DeathLink> death;
    Window filter;
    Clock::time_point lastSample{};
    int rotation = -1;
    bool terminal = false;
};

struct GestureRequest {
    uint64_t id;
    Clock::time_point since, deadline;
    std::shared_ptr<mi::IAONListener> listener;
    std::unique_ptr<DeathLink> death;
};

class Bridge final : public mi::BnAONService {
public:
    explicit Bridge(bool explicitReceiver)
        : events_(std::make_shared<Events>()), explicitReceiver_(explicitReceiver),
          worker_(&Bridge::run, this) {}
    ~Bridge() override {
        {
            std::lock_guard lock(events_->mutex);
            closing_ = true;
            events_->notify();
        }
        worker_.join();
    }

    Status getCapability(int32_t* value) override {
        if (!trustedXiaomi()) return denied();
        *value = kKeepAwake | (explicitReceiver_ ? kEarlyDim : 0);
        return Status::ok();
    }

    Status registerListener(int32_t type, float mode, int32_t reserved,
                            const std::shared_ptr<mi::IAONListener>& listener, int32_t* result) override {
        if (!trustedXiaomi()) return denied();
        *result = -1;
        if (!listener || reserved != 0) return Status::ok();
        if (type == kGesture) {
            if (mode != 6.0f) return Status::ok();
            auto link = std::make_unique<DeathLink>(listener->asBinder());
            if (!link->alive()) return Status::ok();
            const auto now = Clock::now();
            std::lock_guard lock(events_->mutex);
            gesture_.emplace(GestureRequest{next_++, now, now + 10min, listener, std::move(link)});
            gestures_.reset();
            gestureSince_ = now;
            gestureRetry_ = {};
            events_->notify();
            *result = 0;
            __android_log_write(ANDROID_LOG_INFO, kTag, "type 258 registered");
            return Status::ok();
        }
        auto* slot = request(type);
        const auto intent = requestIntent(type, mode, explicitReceiver_);
        if (!slot || !intent) return Status::ok();
        auto link = std::make_unique<DeathLink>(listener->asBinder());
        if (!link->alive()) return Status::ok();
        const auto now = Clock::now();
        std::lock_guard lock(events_->mutex);
        slot->emplace(Request{next_++, now, now + requestBudget(*intent), *intent, listener, std::move(link), {}});
        events_->notify();
        *result = 0;
        return Status::ok();
    }

    Status unregisterListener(int32_t type, int32_t* result) override {
        if (!trustedXiaomi()) return denied();
        auto* slot = request(type);
        *result = -1;
        if (!slot && type != kGesture) return Status::ok();
        std::lock_guard lock(events_->mutex);
        if (slot) slot->reset();
        else {
            gesture_.reset();
            gestureContext_ = {};
            gestures_.reset();
            __android_log_write(ANDROID_LOG_INFO, kTag, "type 258 unregistered");
        }
        events_->notify();
        *result = 0;
        return Status::ok();
    }

    Status aonEventUpdate(int32_t type, int32_t scene, int32_t actions) override {
        if (!trustedXiaomi()) return denied();
        if (type == kGesture) {
            std::lock_guard lock(events_->mutex);
            const auto updated = gestureContext(scene, actions);
            if (updated != gestureContext_) {
                gestureContext_ = updated;
                gestures_.reset();
                gestureSince_ = Clock::now();
                events_->notify();
                __android_log_print(ANDROID_LOG_INFO, kTag, "type 258 scene rotation=%d fold=%d actions=0x%x",
                                    updated.rotation, updated.fold, updated.actions);
            }
        }
        return Status::ok();
    }

protected:
    ndk::SpAIBinder createBinder() override {
        auto b = mi::BnAONService::createBinder();
        AIBinder_setRequestingSid(b.get(), true);
        return b;
    }

private:
    static bool trustedXiaomi() { return caller(kSystemUid, "u:r:system_app:s0"); }

    std::optional<Request>* request(int type) {
        if (type == kEarlyDim) return &requests_[0];
        if (type == kKeepAwake) return &requests_[1];
        return nullptr;
    }

    void expireLocked(Clock::time_point now) {
        for (auto& r : requests_) {
            if (r && (r->terminal || now >= r->deadline || !r->death->alive())) r.reset();
        }
        if (gesture_ && (now >= gesture_->deadline || !gesture_->death->alive())) {
            gesture_.reset();
            gestureContext_ = {};
            gestures_.reset();
        }
    }

    int maskLocked(Clock::time_point now) const {
        const bool attention = std::any_of(requests_.begin(), requests_.end(),
                                          [](const auto& r) { return r && !r->terminal; });
        return (attention ? kAnalysisMask : 0) |
               (gesture_ && gestureContext_.allowsVertical() && now >= gestureRetry_ ? kFusionService : 0);
    }

    void retire(const char* reason) {
        int count = 0;
        std::lock_guard lock(events_->mutex);
        for (auto& r : requests_) {
            if (r && !r->terminal) {
                r->terminal = true;
                ++count;
            }
        }
        if (gesture_ && gestureContext_.allowsVertical()) {
            const auto now = Clock::now();
            const bool log = now >= gestureRetry_;
            gestureRetry_ = now + 2s;
            gestures_.reset();
            gestureSince_ = now;
            if (log) ++count;
        }
        if (count) __android_log_print(ANDROID_LOG_INFO, kTag, "request ended: %s", reason);
    }

    bool stillNeeded() {
        {
            std::lock_guard lock(events_->mutex);
            expireLocked(Clock::now());
            if (closing_ || events_->suspended || !maskLocked(Clock::now())) return false;
        }
        // This is called from the guarded start sequence itself.
        return guard_.state() == FrameworkGuard::State::Allowed;
    }

    void resetSession(bool maskOnly = false) {
        {
            std::lock_guard lock(events_->mutex);
            events_->token = 0;
            events_->suspended = false;
            events_->overflow = false;
            events_->samples.clear();
            for (auto& r : requests_) if (r) r->filter.reset();
            if (!maskOnly) gestures_.reset();
        }
        {
            CallWatchdog::Lease lease(watchdog_);
            connection_.stop();
            gravity_.stop();
        }
        events_->rotation.store(-1);
        events_->sensor.store(-1);
    }

    void process(const Sample& sample, int type) {
        uint64_t id = 0;
        std::optional<std::array<int32_t, 18>> payload;
        {
            std::lock_guard lock(events_->mutex);
            auto& r = *request(type);
            const auto now = Clock::now();
            if (!r || r->terminal || events_->suspended || sample.handle != connection_.handle() ||
                sample.when < r->since || sample.when < connection_.startAt() ||
                sample.when >= r->deadline || now >= r->deadline || now - sample.when > 750ms) return;
            if (sample.rotation != r->rotation || sample.when <= r->lastSample ||
                sample.when - r->lastSample > 500ms) r->filter.reset();
            r->rotation = sample.rotation;
            r->lastSample = sample.when;
            payload = aocPayload(r->intent, r->filter.push(sample.value));
            id = r->id;
        }
        if (!payload) return;
        CallWatchdog::Lease lease(watchdog_);
        auto state = guard_.state();
        if (state != FrameworkGuard::State::Allowed) {
            retire(FrameworkGuard::name(state));
            return;
        }

        std::shared_ptr<mi::IAONListener> listener;
        {
            std::lock_guard lock(events_->mutex);
            auto& r = *request(type);
            if (!r || r->id != id || r->terminal || !r->death->alive() || events_->suspended ||
                !connection_.alive() || Clock::now() >= r->deadline) return;
            r->terminal = true;
            listener = r->listener;
        }
        std::vector<int32_t> data(payload->begin(), payload->end());
        const auto result = listener->onCallbackListener(type, data);
        __android_log_print(result.isOk() ? ANDROID_LOG_INFO : ANDROID_LOG_WARN, kTag,
                            "type %d: %s", type, result.isOk()
                              ? (payload->at(14) ? "looking delivered" : "not-looking delivered")
                              : "callback transport failed");
    }

    void processGesture(const Sample& sample) {
        std::optional<GestureEvent> event;
        uint64_t id = 0;
        Clock::time_point scene;
        {
            std::lock_guard lock(events_->mutex);
            const auto now = Clock::now();
            if (!gesture_ || !gestureContext_.allowsVertical() || events_->suspended ||
                now < gestureRetry_ || sample.handle != connection_.handle() ||
                sample.when < gesture_->since || sample.when < gestureSince_ ||
                sample.when < connection_.startAt() || now >= gesture_->deadline ||
                now - sample.when > 420ms) return;
            if (sample.hands && sample.hands->single &&
                __android_log_is_loggable(ANDROID_LOG_DEBUG, kHandTag, ANDROID_LOG_INFO)) {
                const auto& hand = *sample.hands->single;
                __android_log_print(ANDROID_LOG_DEBUG, kHandTag,
                                    "pose=%d score=%.2f center=(%.1f,%.1f) size=%.1fx%.1f mask=0x%02x",
                                    hand.pose, hand.score, hand.x, hand.y, hand.width, hand.height,
                                    connection_.mask());
            }
            event = gestures_.push(sample.hands, sample.when);
            if (!event) return;
            id = gesture_->id;
            scene = gestureSince_;
        }
        CallWatchdog::Lease lease(watchdog_);
        const auto state = guard_.state();
        if (state != FrameworkGuard::State::Allowed) {
            retire(FrameworkGuard::name(state));
            return;
        }
        std::shared_ptr<mi::IAONListener> listener;
        {
            std::lock_guard lock(events_->mutex);
            if (!gesture_ || gesture_->id != id || scene != gestureSince_ ||
                !gesture_->death->alive() || events_->suspended || !connection_.alive() ||
                Clock::now() >= gesture_->deadline) return;
            listener = gesture_->listener;
        }
        const auto send = [&](const GestureEvent& e) {
            const auto payload = gesturePayload(e);
            const std::vector<int32_t> data(payload.begin(), payload.end());
            const auto result = listener->onCallbackListener(kGesture, data);
            __android_log_print(result.isOk() ? ANDROID_LOG_INFO : ANDROID_LOG_WARN, kTag,
                                "type 258 label=%d: %s%s", static_cast<int>(e.label),
                                result.isOk() ? "delivered" : result.getDescription().c_str(),
                                e.palmSwipe ? " (palm track)" : "");
            return result.isOk();
        };
        if (event->sendPreparation &&
            !send({startingLabel(true), startingPose(true), event->hand, true})) return;
        {
            std::lock_guard lock(events_->mutex);
            if (!gesture_ || gesture_->id != id || scene != gestureSince_ ||
                !gesture_->death->alive() || events_->suspended || Clock::now() >= gesture_->deadline) return;
        }
        send(*event);
    }

    void run() {
        bool active = false;
        uint64_t token = 0;
        Clock::time_point nextGuard{};
        for (;;) {
            std::deque<Sample> batch;
            uint64_t revision;
            int mask;
            bool suspended;
            {
                std::unique_lock lock(events_->mutex);
                expireLocked(Clock::now());
                if (closing_) break;
                mask = maskLocked(Clock::now());
                if (!active && !mask) {
                    const auto rev = events_->revision;
                    if (gesture_) {
                        events_->changed.wait_for(lock, 500ms,
                            [&] { return closing_ || events_->revision != rev; });
                    } else {
                        events_->changed.wait(lock, [&] { return closing_ || events_->revision != rev; });
                    }
                    continue;
                }
                suspended = events_->suspended;
                if (events_->overflow) {
                    for (auto& r : requests_) if (r) r->filter.reset();
                    gestures_.reset();
                    events_->overflow = false;
                }
                revision = events_->revision;
                batch.swap(events_->samples);
            }
            if (!mask || suspended || (active && !connection_.alive())) {
                if (mask && suspended) retire("AP camera owns sensor");
                else if (mask) retire("HAL Binder disconnected");
                resetSession();
                active = false;
                continue;
            }
            if (active && mask != connection_.mask()) {
                // The hand detector can tolerate a brief mask transition;
                // its timestamp and handle checks still discard stale data.
                resetSession(true);
                active = false;
                continue;
            }

            auto now = Clock::now();
            if (!active || now >= nextGuard) {
                FrameworkGuard::State state;
                {
                    CallWatchdog::Lease lease(watchdog_);
                    state = guard_.state();
                }
                if (state != FrameworkGuard::State::Allowed) {
                    retire(FrameworkGuard::name(state));
                    if (active) resetSession();
                    active = false;
                    continue;
                }
                nextGuard = Clock::now() + 150ms;
            }

            if (!active) {
                {
                    std::lock_guard lock(events_->mutex);
                    events_->token = ++token;
                }
                const char* error;
                {
                    CallWatchdog::Lease lease(watchdog_);
                    if ((mask & kAnalysisMask) == kAnalysisMask && !gravity_.start()) {
                        __android_log_print(ANDROID_LOG_WARN, kTag, "gravity unavailable; no negatives");
                    }
                    events_->rotation.store(gravity_.rotation());
                    error = connection_.start(events_, token, mask, [&] { return stillNeeded(); });
                }
                if (error) {
                    retire(error);
                    resetSession();
                    continue;
                }
                active = true;
                continue;
            }

            events_->rotation.store(gravity_.rotation());
            for (const auto& sample : batch) {
                if ((mask & kAnalysisMask) == kAnalysisMask) {
                    process(sample, kEarlyDim);
                    process(sample, kKeepAwake);
                }
                // Gaze-only messages may be interleaved with Fusion. Let
                // the gesture clock detect a gap without resetting on them.
                if (sample.fusion) processGesture(sample);
            }
            std::unique_lock lock(events_->mutex);
            events_->changed.wait_for(lock, 40ms, [&] {
                return closing_ || events_->revision != revision || maskLocked(Clock::now()) != mask;
            });
        }
        resetSession();
    }

    std::shared_ptr<Events> events_;
    std::array<std::optional<Request>, 2> requests_;
    std::optional<GestureRequest> gesture_;
    GestureContext gestureContext_;
    GestureWindow gestures_;
    Clock::time_point gestureRetry_{}, gestureSince_{};
    uint64_t next_ = 1;
    bool closing_ = false;
    const bool explicitReceiver_;
    FrameworkGuard guard_;
    Connection connection_;
    Gravity gravity_;
    CallWatchdog watchdog_;
    std::thread worker_;
};

} // namespace mio::aon

int main() {
    using namespace mio::aon;
    constexpr char context[] = "u:r:mio_aon_bridge:s0";
    char actual[sizeof context]{};
    auto* attr = std::fopen("/proc/self/attr/current", "rb");
    const auto len = attr ? std::fread(actual, 1, sizeof actual, attr) : 0;
    if (attr) std::fclose(attr);
    uid_t ruid, euid, suid;
    gid_t rgid, egid, sgid;
    if (len < sizeof context - 1 || std::memcmp(actual, context, sizeof context) ||
        getresuid(&ruid, &euid, &suid) || getresgid(&rgid, &egid, &sgid) ||
        ruid != kSystemUid || euid != kSystemUid || suid != kSystemUid ||
        rgid != kSystemUid || egid != kSystemUid || sgid != kSystemUid ||
        !supportedDevice() || !AIBinder_setRequestingSid || !AIBinder_getCallingSid ||
        !hasExplicitResultReceiver()) {
        __android_log_print(ANDROID_LOG_ERROR, kTag, "invalid launch identity, build, Binder ABI or receiver");
        return 78;
    }
    ABinderProcess_setThreadPoolMaxThreadCount(4);
    ABinderProcess_startThreadPool();
    auto bridge = ndk::SharedRefBase::make<Bridge>(true);
    auto binder = bridge->asBinder();
    // This facade has only system-side consumers. The vendor callback stays VINTF stable.
    AIBinder_forceDowngradeToLocalStability(binder.get());
    if (ndk::SpAIBinder(AServiceManager_checkService(kService)).get()) {
        __android_log_write(ANDROID_LOG_ERROR, kTag, "AOC facade already exists");
        return 78;
    }
    const auto result = AServiceManager_addService(binder.get(), kService);
    if (result != EX_NONE) {
        __android_log_print(ANDROID_LOG_ERROR, kTag, "cannot publish AOC instance: %d", result);
        return 1;
    }
    __android_log_print(ANDROID_LOG_INFO, kTag, "AOC facade registered; explicit-result receiver enabled");
    ABinderProcess_joinThreadPool();
    return 1;
}
