/*
 * This file is auto-generated.  DO NOT MODIFY.
 * Using: cmd not shown due to `--omit_invocation`
 *
 * DO NOT CHECK THIS FILE INTO A CODE TREE (e.g. git, etc..).
 * ALWAYS GENERATE THIS FILE FROM UPDATED AIDL COMPILER
 * AS A BUILD INTERMEDIATE ONLY. THIS IS NOT SOURCE CODE.
 */
#pragma once

#include "aidl/vendor/xiaomi/hardware/aidlaonservice/IAONListener.h"

#include <android/binder_ibinder.h>

namespace aidl {
namespace vendor {
namespace xiaomi {
namespace hardware {
namespace aidlaonservice {
class BpAONListener : public ::ndk::BpCInterface<IAONListener> {
public:
  explicit BpAONListener(const ::ndk::SpAIBinder& binder);
  virtual ~BpAONListener();

  ::ndk::ScopedAStatus onCallbackListener(int32_t in_type, const std::vector<int32_t>& in_data) override;
  ::ndk::ScopedAStatus onImageAvailiable(int32_t in_type) override;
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
