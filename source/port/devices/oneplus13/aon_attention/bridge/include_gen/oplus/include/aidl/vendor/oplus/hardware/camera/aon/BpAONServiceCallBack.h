/*
 * This file is auto-generated.  DO NOT MODIFY.
 * Using: cmd not shown due to `--omit_invocation`
 *
 * DO NOT CHECK THIS FILE INTO A CODE TREE (e.g. git, etc..).
 * ALWAYS GENERATE THIS FILE FROM UPDATED AIDL COMPILER
 * AS A BUILD INTERMEDIATE ONLY. THIS IS NOT SOURCE CODE.
 */
#pragma once

#include "aidl/vendor/oplus/hardware/camera/aon/IAONServiceCallBack.h"

#include <android/binder_ibinder.h>

namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class BpAONServiceCallBack : public ::ndk::BpCInterface<IAONServiceCallBack> {
public:
  explicit BpAONServiceCallBack(const ::ndk::SpAIBinder& binder);
  virtual ~BpAONServiceCallBack();

  ::ndk::ScopedAStatus onAONEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONCallBackInfo& in_aonCallBackInfo) override;
  ::ndk::ScopedAStatus onAONSensorEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONSensorStateInfo& in_aonSensorStateInfo) override;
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
