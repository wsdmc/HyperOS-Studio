/*
 * This file is auto-generated.  DO NOT MODIFY.
 * Using: cmd not shown due to `--omit_invocation`
 *
 * DO NOT CHECK THIS FILE INTO A CODE TREE (e.g. git, etc..).
 * ALWAYS GENERATE THIS FILE FROM UPDATED AIDL COMPILER
 * AS A BUILD INTERMEDIATE ONLY. THIS IS NOT SOURCE CODE.
 */
#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>
#include <android/binder_interface_utils.h>
#include <android/binder_parcelable_utils.h>
#include <android/binder_to_string.h>
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class SensorConfigInfo {
public:
  typedef std::false_type fixed_size;
  static const char* descriptor;

  int32_t sensorId = 0;
  int32_t frameWidth = 0;
  int32_t frameHeight = 0;
  int32_t frameRate = 0;
  int32_t framesPerDelivery = 0;
  int32_t deliveryPeriodInMs = 0;
  int32_t serviceType = 0;
  int32_t deliveryMode = 0;

  binder_status_t readFromParcel(const AParcel* parcel);
  binder_status_t writeToParcel(AParcel* parcel) const;

  inline bool operator==(const SensorConfigInfo& _rhs) const {
    return std::tie(sensorId, frameWidth, frameHeight, frameRate, framesPerDelivery, deliveryPeriodInMs, serviceType, deliveryMode) == std::tie(_rhs.sensorId, _rhs.frameWidth, _rhs.frameHeight, _rhs.frameRate, _rhs.framesPerDelivery, _rhs.deliveryPeriodInMs, _rhs.serviceType, _rhs.deliveryMode);
  }
  inline bool operator<(const SensorConfigInfo& _rhs) const {
    return std::tie(sensorId, frameWidth, frameHeight, frameRate, framesPerDelivery, deliveryPeriodInMs, serviceType, deliveryMode) < std::tie(_rhs.sensorId, _rhs.frameWidth, _rhs.frameHeight, _rhs.frameRate, _rhs.framesPerDelivery, _rhs.deliveryPeriodInMs, _rhs.serviceType, _rhs.deliveryMode);
  }
  inline bool operator!=(const SensorConfigInfo& _rhs) const {
    return !(*this == _rhs);
  }
  inline bool operator>(const SensorConfigInfo& _rhs) const {
    return _rhs < *this;
  }
  inline bool operator>=(const SensorConfigInfo& _rhs) const {
    return !(*this < _rhs);
  }
  inline bool operator<=(const SensorConfigInfo& _rhs) const {
    return !(_rhs < *this);
  }

  static const ::ndk::parcelable_stability_t _aidl_stability = ::ndk::STABILITY_VINTF;
  inline std::string toString() const {
    std::ostringstream _aidl_os;
    _aidl_os << "SensorConfigInfo{";
    _aidl_os << "sensorId: " << ::android::internal::ToString(sensorId);
    _aidl_os << ", frameWidth: " << ::android::internal::ToString(frameWidth);
    _aidl_os << ", frameHeight: " << ::android::internal::ToString(frameHeight);
    _aidl_os << ", frameRate: " << ::android::internal::ToString(frameRate);
    _aidl_os << ", framesPerDelivery: " << ::android::internal::ToString(framesPerDelivery);
    _aidl_os << ", deliveryPeriodInMs: " << ::android::internal::ToString(deliveryPeriodInMs);
    _aidl_os << ", serviceType: " << ::android::internal::ToString(serviceType);
    _aidl_os << ", deliveryMode: " << ::android::internal::ToString(deliveryMode);
    _aidl_os << "}";
    return _aidl_os.str();
  }
};
}  // namespace aon
}  // namespace camera
}  // namespace hardware
}  // namespace oplus
}  // namespace vendor
}  // namespace aidl
