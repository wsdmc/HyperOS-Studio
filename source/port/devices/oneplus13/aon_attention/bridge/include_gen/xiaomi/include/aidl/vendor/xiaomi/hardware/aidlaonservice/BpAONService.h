/*
 * This file is auto-generated.  DO NOT MODIFY.
 * Using: cmd not shown due to `--omit_invocation`
 *
 * DO NOT CHECK THIS FILE INTO A CODE TREE (e.g. git, etc..).
 * ALWAYS GENERATE THIS FILE FROM UPDATED AIDL COMPILER
 * AS A BUILD INTERMEDIATE ONLY. THIS IS NOT SOURCE CODE.
 */
#pragma once

#include "aidl/vendor/xiaomi/hardware/aidlaonservice/IAONService.h"

#include <android/binder_ibinder.h>

namespace aidl {
namespace vendor {
namespace xiaomi {
namespace hardware {
namespace aidlaonservice {
class BpAONService : public ::ndk::BpCInterface<IAONService> {
public:
  explicit BpAONService(const ::ndk::SpAIBinder& binder);
  virtual ~BpAONService();

  ::ndk::ScopedAStatus getCapability(int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus registerListener(int32_t in_type, float in_mode, int32_t in_reserved, const std::shared_ptr<::aidl::vendor::xiaomi::hardware::aidlaonservice::IAONListener>& in_listener, int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus unregisterListener(int32_t in_type, int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus aonEventUpdate(int32_t in_type, int32_t in_value, int32_t in_timeout) override;
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) override;
  int32_t _aidl_cached_version = -1;
  std::string _aidl_cached_hash = "-1";
  std::mutex _aidl_cached_hash_mutex;
};
}  // namespace aidlaonservice
}  // namespace hardware
}  // namespace xiaomi
}  // namespace vendor
}  // namespace aidl
