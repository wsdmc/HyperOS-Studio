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
class FrameInfo {
public:
  typedef std::false_type fixed_size;
  static const char* descriptor;

  int32_t frameWidth = 0;
  int32_t frameHeight = 0;
  std::vector<int32_t> frameRates;

  binder_status_t readFromParcel(const AParcel* parcel);
  binder_status_t writeToParcel(AParcel* parcel) const;

  inline bool operator==(const FrameInfo& _rhs) const {
    return std::tie(frameWidth, frameHeight, frameRates) == std::tie(_rhs.frameWidth, _rhs.frameHeight, _rhs.frameRates);
  }
  inline bool operator<(const FrameInfo& _rhs) const {
    return std::tie(frameWidth, frameHeight, frameRates) < std::tie(_rhs.frameWidth, _rhs.frameHeight, _rhs.frameRates);
  }
  inline bool operator!=(const FrameInfo& _rhs) const {
    return !(*this == _rhs);
  }
  inline bool operator>(const FrameInfo& _rhs) const {
    return _rhs < *this;
  }
  inline bool operator>=(const FrameInfo& _rhs) const {
    return !(*this < _rhs);
  }
  inline bool operator<=(const FrameInfo& _rhs) const {
    return !(_rhs < *this);
  }

  static const ::ndk::parcelable_stability_t _aidl_stability = ::ndk::STABILITY_VINTF;
  inline std::string toString() const {
    std::ostringstream _aidl_os;
    _aidl_os << "FrameInfo{";
    _aidl_os << "frameWidth: " << ::android::internal::ToString(frameWidth);
    _aidl_os << ", frameHeight: " << ::android::internal::ToString(frameHeight);
    _aidl_os << ", frameRates: " << ::android::internal::ToString(frameRates);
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
