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
#include <aidl/vendor/oplus/hardware/camera/aon/AONSensorInfo.h>
#include <aidl/vendor/oplus/hardware/camera/aon/IAONServiceCallBack.h>
#include <aidl/vendor/oplus/hardware/camera/aon/SensorConfigInfo.h>
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

namespace aidl::vendor::oplus::hardware::camera::aon {
class AONSensorInfo;
class IAONServiceCallBack;
class SensorConfigInfo;
}  // namespace aidl::vendor::oplus::hardware::camera::aon
namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class IAONServiceDelegator;

class IAONService : public ::ndk::ICInterface {
public:
  typedef IAONServiceDelegator DefaultDelegator;
  static const char* descriptor;
  IAONService();
  virtual ~IAONService();

  static inline const int32_t version = 1;
  static inline const std::string hash = "8d0c8f312ebf7c4e6a50ebba9432d2bde93c09c2";
  static constexpr uint32_t TRANSACTION_registerClient = FIRST_CALL_TRANSACTION + 0;
  static constexpr uint32_t TRANSACTION_getAonSensorInfoList = FIRST_CALL_TRANSACTION + 1;
  static constexpr uint32_t TRANSACTION_subscribeSensor = FIRST_CALL_TRANSACTION + 2;
  static constexpr uint32_t TRANSACTION_startService = FIRST_CALL_TRANSACTION + 3;
  static constexpr uint32_t TRANSACTION_stopService = FIRST_CALL_TRANSACTION + 4;
  static constexpr uint32_t TRANSACTION_unsubscribeSensor = FIRST_CALL_TRANSACTION + 5;
  static constexpr uint32_t TRANSACTION_unregisterClient = FIRST_CALL_TRANSACTION + 6;

  static std::shared_ptr<IAONService> fromBinder(const ::ndk::SpAIBinder& binder);
  static binder_status_t writeToParcel(AParcel* parcel, const std::shared_ptr<IAONService>& instance);
  static binder_status_t readFromParcel(const AParcel* parcel, std::shared_ptr<IAONService>* instance);
  virtual ::ndk::ScopedAStatus registerClient(const std::shared_ptr<::aidl::vendor::oplus::hardware::camera::aon::IAONServiceCallBack>& in_callback, int32_t in_serviceType, int64_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus getAonSensorInfoList(std::vector<::aidl::vendor::oplus::hardware::camera::aon::AONSensorInfo>* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus subscribeSensor(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::SensorConfigInfo& in_sensorConfigInfo) = 0;
  virtual ::ndk::ScopedAStatus startService(int64_t in_clientHandle, int32_t in_serviceType) = 0;
  virtual ::ndk::ScopedAStatus stopService(int64_t in_clientHandle, int32_t in_serviceType) = 0;
  virtual ::ndk::ScopedAStatus unsubscribeSensor(int64_t in_clientHandle) = 0;
  virtual ::ndk::ScopedAStatus unregisterClient(int64_t in_clientHandle) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) = 0;
};
class IAONServiceDefault : public IAONService {
public:
  ::ndk::ScopedAStatus registerClient(const std::shared_ptr<::aidl::vendor::oplus::hardware::camera::aon::IAONServiceCallBack>& in_callback, int32_t in_serviceType, int64_t* _aidl_return) override;
  ::ndk::ScopedAStatus getAonSensorInfoList(std::vector<::aidl::vendor::oplus::hardware::camera::aon::AONSensorInfo>* _aidl_return) override;
  ::ndk::ScopedAStatus subscribeSensor(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::SensorConfigInfo& in_sensorConfigInfo) override;
  ::ndk::ScopedAStatus startService(int64_t in_clientHandle, int32_t in_serviceType) override;
  ::ndk::ScopedAStatus stopService(int64_t in_clientHandle, int32_t in_serviceType) override;
  ::ndk::ScopedAStatus unsubscribeSensor(int64_t in_clientHandle) override;
  ::ndk::ScopedAStatus unregisterClient(int64_t in_clientHandle) override;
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
