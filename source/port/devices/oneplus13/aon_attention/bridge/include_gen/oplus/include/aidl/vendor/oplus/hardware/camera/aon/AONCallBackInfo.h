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
#include <aidl/vendor/oplus/hardware/camera/aon/AONResult.h>
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

namespace aidl::vendor::oplus::hardware::camera::aon {
class AONResult;
}  // namespace aidl::vendor::oplus::hardware::camera::aon
namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class AONCallBackInfo {
public:
  typedef std::false_type fixed_size;
  static const char* descriptor;

  int32_t serviceType = 0;
  std::vector<::aidl::vendor::oplus::hardware::camera::aon::AONResult> results;

  binder_status_t readFromParcel(const AParcel* parcel);
  binder_status_t writeToParcel(AParcel* parcel) const;

  inline bool operator==(const AONCallBackInfo& _rhs) const {
    return std::tie(serviceType, results) == std::tie(_rhs.serviceType, _rhs.results);
  }
  inline bool operator<(const AONCallBackInfo& _rhs) const {
    return std::tie(serviceType, results) < std::tie(_rhs.serviceType, _rhs.results);
  }
  inline bool operator!=(const AONCallBackInfo& _rhs) const {
    return !(*this == _rhs);
  }
  inline bool operator>(const AONCallBackInfo& _rhs) const {
    return _rhs < *this;
  }
  inline bool operator>=(const AONCallBackInfo& _rhs) const {
    return !(*this < _rhs);
  }
  inline bool operator<=(const AONCallBackInfo& _rhs) const {
    return !(_rhs < *this);
  }

  static const ::ndk::parcelable_stability_t _aidl_stability = ::ndk::STABILITY_VINTF;
  inline std::string toString() const {
    std::ostringstream _aidl_os;
    _aidl_os << "AONCallBackInfo{";
    _aidl_os << "serviceType: " << ::android::internal::ToString(serviceType);
    _aidl_os << ", results: " << ::android::internal::ToString(results);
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
