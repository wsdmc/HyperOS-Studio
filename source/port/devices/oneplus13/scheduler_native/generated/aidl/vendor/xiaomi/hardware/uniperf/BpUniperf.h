#pragma once

#include "aidl/vendor/xiaomi/hardware/uniperf/IUniperf.h"

#include <android/binder_ibinder.h>

namespace aidl {
namespace vendor {
namespace xiaomi {
namespace hardware {
namespace uniperf {
class BpUniperf : public ::ndk::BpCInterface<IUniperf> {
public:
  explicit BpUniperf(const ::ndk::SpAIBinder& binder);
  virtual ~BpUniperf();

  ::ndk::ScopedAStatus perfLockAcquireAsync(int64_t in_handle, int32_t in_duration, const std::vector<int32_t>& in_resources, const std::vector<int32_t>& in_reserved) override;
  ::ndk::ScopedAStatus perfLockAcquireUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_duration, const std::vector<int32_t>& in_resources, const std::vector<int32_t>& in_reserved) override;
  ::ndk::ScopedAStatus perfHintAsync(int64_t in_handle, int32_t in_hint, int32_t in_type, int32_t in_duration, const std::string& in_userData, const std::vector<int32_t>& in_reserved) override;
  ::ndk::ScopedAStatus perfHintUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_hint, int32_t in_type, int32_t in_duration, const std::string& in_userData, const std::vector<int32_t>& in_reserved) override;
  ::ndk::ScopedAStatus perfReleaseAsync(int64_t in_handle, const std::vector<int32_t>& in_reserved) override;
  ::ndk::ScopedAStatus perfSetTidQos(int32_t in_tid, int32_t in_level, bool in_bind, bool* _aidl_return) override;
  ::ndk::ScopedAStatus perfSetTidQosLevel(int32_t in_tid, int32_t in_level, int32_t in_schedType, bool* _aidl_return) override;
  ::ndk::ScopedAStatus perfGetPidQos(int32_t in_pid, int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus perfGetTidQos(int32_t in_tid, int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus perfSetTaskRtg(int32_t in_tid, int32_t in_group, bool* _aidl_return) override;
  ::ndk::ScopedAStatus perfResetTaskRtg(int32_t in_tid, bool* _aidl_return) override;
  ::ndk::ScopedAStatus perfEnableAsyncBinderFlag(int32_t in_tid, bool* _aidl_return) override;
  ::ndk::ScopedAStatus perfSetMiSchedRelaxed(int32_t in_value) override;
  ::ndk::ScopedAStatus perfSetMiSchedSync(int32_t in_value) override;
  ::ndk::ScopedAStatus perfSetFreqlevel(int64_t in_handle, int32_t in_duration, const std::vector<int32_t>& in_levels, const std::vector<int32_t>& in_reserved) override;
  ::ndk::ScopedAStatus perfSetFreqlevelUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_duration, const std::vector<int32_t>& in_levels, const std::vector<int32_t>& in_reserved) override;
  ::ndk::ScopedAStatus perfGetFeedback(int32_t in_request, const std::string& in_userData, int32_t in_type, const std::vector<int32_t>& in_reserved, int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus perfGetProp(const std::string& in_name, const std::string& in_fallback, std::string* _aidl_return) override;
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) override;
  int32_t _aidl_cached_version = -1;
  std::string _aidl_cached_hash = "-1";
  std::mutex _aidl_cached_hash_mutex;
};
}  // namespace uniperf
}  // namespace hardware
}  // namespace xiaomi
}  // namespace vendor
}  // namespace aidl
