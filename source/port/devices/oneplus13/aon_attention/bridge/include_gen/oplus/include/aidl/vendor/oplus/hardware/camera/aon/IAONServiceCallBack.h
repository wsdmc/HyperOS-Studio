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
#include <aidl/vendor/oplus/hardware/camera/aon/AONCallBackInfo.h>
#include <aidl/vendor/oplus/hardware/camera/aon/AONSensorStateInfo.h>
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

namespace aidl::vendor::oplus::hardware::camera::aon {
class AONCallBackInfo;
class AONSensorStateInfo;
}  // namespace aidl::vendor::oplus::hardware::camera::aon
namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class IAONServiceCallBackDelegator;

class IAONServiceCallBack : public ::ndk::ICInterface {
public:
  typedef IAONServiceCallBackDelegator DefaultDelegator;
  static const char* descriptor;
  IAONServiceCallBack();
  virtual ~IAONServiceCallBack();

  static inline const int32_t version = 1;
  static inline const std::string hash = "8d0c8f312ebf7c4e6a50ebba9432d2bde93c09c2";
  static constexpr uint32_t TRANSACTION_onAONEvent = FIRST_CALL_TRANSACTION + 0;
  static constexpr uint32_t TRANSACTION_onAONSensorEvent = FIRST_CALL_TRANSACTION + 1;

  static std::shared_ptr<IAONServiceCallBack> fromBinder(const ::ndk::SpAIBinder& binder);
  static binder_status_t writeToParcel(AParcel* parcel, const std::shared_ptr<IAONServiceCallBack>& instance);
  static binder_status_t readFromParcel(const AParcel* parcel, std::shared_ptr<IAONServiceCallBack>* instance);
  virtual ::ndk::ScopedAStatus onAONEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONCallBackInfo& in_aonCallBackInfo) = 0;
  virtual ::ndk::ScopedAStatus onAONSensorEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONSensorStateInfo& in_aonSensorStateInfo) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) = 0;
};
class IAONServiceCallBackDefault : public IAONServiceCallBack {
public:
  ::ndk::ScopedAStatus onAONEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONCallBackInfo& in_aonCallBackInfo) override;
  ::ndk::ScopedAStatus onAONSensorEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONSensorStateInfo& in_aonSensorStateInfo) override;
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) override;
  ::ndk::SpAIBinder asBinder() override;
  bool isRemote() override;
};
}  // namespace aon
}  // namespace camera
}  // namespace hardware
}  // namespace oplus
}  // namespace vendor
}  // namespace aidl
