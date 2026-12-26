#pragma once

#include <android/binder_auto_utils.h>
#include <android/binder_manager.h>
#include <android/binder_parcel.h>

#include <cstring>
#include <initializer_list>
#include <optional>

#ifndef MIO_TX_POWER_INTERACTIVE
#define MIO_TX_POWER_INTERACTIVE 23
#endif
#ifndef MIO_TX_PRIVACY_GLOBAL
#define MIO_TX_PRIVACY_GLOBAL 6
#endif
#ifndef MIO_TX_PRIVACY_TOGGLE
#define MIO_TX_PRIVACY_TOGGLE 8
#endif
#ifndef MIO_TX_PRIVACY_CAMERA
#define MIO_TX_PRIVACY_CAMERA 16
#endif
#ifndef MIO_TX_APPOPS_CHECK
#define MIO_TX_APPOPS_CHECK 1
#endif
#ifndef MIO_OP_CAMERA
#define MIO_OP_CAMERA 26
#endif

namespace mio::aon {
constexpr char kAttributionPackage[] = "com.xiaomi.aon";
constexpr int kSystemUid = 1000;

// Private platform transaction codes are dynamically resolved from the target
// ROM's framework.jar DEX Proxy bytecode at build time (with API 37 defaults
// for host unit tests). Never treat a missing service, a denied call, or
// malformed data as permission to start the front sensor.
class FrameworkGuard {
public:
    enum class State { Allowed, NonInteractive, Privacy, AppOp, Unavailable };

    State state() const {
        const auto interactive = call("power", power(), MIO_TX_POWER_INTERACTIVE);
        if (!boolean(interactive)) return State::Unavailable;
        if (*interactive == 0) return State::NonInteractive;

        const auto global = call("sensor_privacy", privacy(), MIO_TX_PRIVACY_GLOBAL);
        const auto software = call("sensor_privacy", privacy(), MIO_TX_PRIVACY_TOGGLE, {1, 2});
        const auto hardware = call("sensor_privacy", privacy(), MIO_TX_PRIVACY_TOGGLE, {2, 2});
        const auto package = call("sensor_privacy", privacy(), MIO_TX_PRIVACY_CAMERA, {}, kAttributionPackage);
        if (!boolean(global) || !boolean(software) || !boolean(hardware) || !boolean(package)) {
            return State::Unavailable;
        }
        if (*global || *software || *hardware || *package) return State::Privacy;

        const auto op = call("appops", appops(), MIO_TX_APPOPS_CHECK, {MIO_OP_CAMERA, kSystemUid}, kAttributionPackage);
        if (!op || *op < 0 || *op > 4) return State::Unavailable;
        return *op == 0 ? State::Allowed : State::AppOp;
    }

    static const char* name(State state) {
        switch (state) {
            case State::Allowed: return "allowed";
            case State::NonInteractive: return "screen not interactive";
            case State::Privacy: return "camera privacy";
            case State::AppOp: return "camera app-op";
            case State::Unavailable: return "framework state unavailable";
        }
        return "invalid";
    }

private:
    static bool boolean(const std::optional<int32_t>& v) {
        return v && (*v == 0 || *v == 1);
    }

    static AIBinder_Class* makeClass(const char* descriptor) {
        return AIBinder_Class_define(descriptor, [](void* p) { return p; }, [](void*) {},
                                     [](AIBinder*, transaction_code_t, const AParcel*, AParcel*) -> binder_status_t {
                                         return STATUS_UNKNOWN_TRANSACTION;
                                     });
    }
    static AIBinder_Class* privacy() {
        static auto* cls = makeClass("android.hardware.ISensorPrivacyManager");
        return cls;
    }
    static AIBinder_Class* power() {
        static auto* cls = makeClass("android.os.IPowerManager");
        return cls;
    }
    static AIBinder_Class* appops() {
        static auto* cls = makeClass("com.android.internal.app.IAppOpsService");
        return cls;
    }

    static std::optional<int32_t> call(const char* name, AIBinder_Class* cls, int32_t code,
                                       std::initializer_list<int32_t> arguments = {},
                                       const char* string = nullptr) {
        ndk::SpAIBinder binder(AServiceManager_checkService(name));
        if (!binder.get() || !AIBinder_associateClass(binder.get(), cls)) return {};
        ndk::ScopedAParcel data, reply;
        if (AIBinder_prepareTransaction(binder.get(), data.getR()) != STATUS_OK) return {};
        for (const int32_t argument : arguments) {
            if (AParcel_writeInt32(data.get(), argument) != STATUS_OK) return {};
        }
        if (string &&
            AParcel_writeString(data.get(), string, static_cast<int32_t>(std::strlen(string))) != STATUS_OK) {
            return {};
        }
        if (AIBinder_transact(binder.get(), code, data.getR(), reply.getR(), 0) != STATUS_OK) return {};
        ndk::ScopedAStatus status;
        if (AParcel_readStatusHeader(reply.get(), status.getR()) != STATUS_OK || !status.isOk()) return {};
        int32_t value;
        if (AParcel_readInt32(reply.get(), &value) != STATUS_OK) return {};
        return value;
    }
};
} // namespace mio::aon
