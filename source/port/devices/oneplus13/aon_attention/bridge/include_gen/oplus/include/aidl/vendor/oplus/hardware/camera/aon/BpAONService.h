/*
 * This file is auto-generated.  DO NOT MODIFY.
 * Using: cmd not shown due to `--omit_invocation`
 *
 * DO NOT CHECK THIS FILE INTO A CODE TREE (e.g. git, etc..).
 * ALWAYS GENERATE THIS FILE FROM UPDATED AIDL COMPILER
 * AS A BUILD INTERMEDIATE ONLY. THIS IS NOT SOURCE CODE.
 */
#pragma once

#include "aidl/vendor/oplus/hardware/camera/aon/IAONService.h"

#include <android/binder_ibinder.h>

namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class BpAONService : public ::ndk::BpCInterface<IAONService> {
public:
  explicit BpAONService(const ::ndk::SpAIBinder& binder);
  virtual ~BpAONService();

  ::ndk::ScopedAStatus registerClient(const std::shared_ptr<::aidl::vendor::oplus::hardware::camera::aon::IAONServiceCallBack>& in_callback, int32_t in_serviceType, int64_t* _aidl_return) override;
  ::ndk::ScopedAStatus getAonSensorInfoList(std::vector<::aidl::vendor::oplus::hardware::camera::aon::AONSensorInfo>* _aidl_return) override;
  ::ndk::ScopedAStatus subscribeSensor(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::SensorConfigInfo& in_sensorConfigInfo) override;
  ::ndk::ScopedAStatus startService(int64_t in_clientHandle, int32_t in_serviceType) override;
  ::ndk::ScopedAStatus stopService(int64_t in_clientHandle, int32_t in_serviceType) override;
  ::ndk::ScopedAStatus unsubscribeSensor(int64_t in_clientHandle) override;
  ::ndk::ScopedAStatus unregisterClient(int64_t in_clientHandle) override;
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) override;
  int32_t _aidl_cached_version = -1;
  std::string _aidl_cached_hash = "-1";
  std::mutex _aidl_cached_hash_mutex;
};
}  // namespace aon
}  // namespace camera
}  // namespace hardware
}  // namespace oplus
}  // namespace vendor
}  // namespace aidl
