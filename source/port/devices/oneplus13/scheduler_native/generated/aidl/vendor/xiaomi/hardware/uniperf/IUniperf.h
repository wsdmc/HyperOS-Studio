#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>
#include <android/binder_interface_utils.h>
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

namespace aidl {
namespace vendor {
namespace xiaomi {
namespace hardware {
namespace uniperf {
class IUniperf : public ::ndk::ICInterface {
public:
  static const char* descriptor;
  IUniperf();
  virtual ~IUniperf();

  static const int32_t version = 1;
  static inline const std::string hash = "922848bd0e763afabb4f81545353f9b828e2f36e";
  static constexpr uint32_t TRANSACTION_perfLockAcquireAsync = FIRST_CALL_TRANSACTION + 0;
  static constexpr uint32_t TRANSACTION_perfLockAcquireUpdate = FIRST_CALL_TRANSACTION + 1;
  static constexpr uint32_t TRANSACTION_perfHintAsync = FIRST_CALL_TRANSACTION + 2;
  static constexpr uint32_t TRANSACTION_perfHintUpdate = FIRST_CALL_TRANSACTION + 3;
  static constexpr uint32_t TRANSACTION_perfReleaseAsync = FIRST_CALL_TRANSACTION + 4;
  static constexpr uint32_t TRANSACTION_perfSetTidQos = FIRST_CALL_TRANSACTION + 5;
  static constexpr uint32_t TRANSACTION_perfSetTidQosLevel = FIRST_CALL_TRANSACTION + 6;
  static constexpr uint32_t TRANSACTION_perfGetPidQos = FIRST_CALL_TRANSACTION + 7;
  static constexpr uint32_t TRANSACTION_perfGetTidQos = FIRST_CALL_TRANSACTION + 8;
  static constexpr uint32_t TRANSACTION_perfSetTaskRtg = FIRST_CALL_TRANSACTION + 9;
  static constexpr uint32_t TRANSACTION_perfResetTaskRtg = FIRST_CALL_TRANSACTION + 10;
  static constexpr uint32_t TRANSACTION_perfEnableAsyncBinderFlag = FIRST_CALL_TRANSACTION + 11;
  static constexpr uint32_t TRANSACTION_perfSetMiSchedRelaxed = FIRST_CALL_TRANSACTION + 12;
  static constexpr uint32_t TRANSACTION_perfSetMiSchedSync = FIRST_CALL_TRANSACTION + 13;
  static constexpr uint32_t TRANSACTION_perfSetFreqlevel = FIRST_CALL_TRANSACTION + 14;
  static constexpr uint32_t TRANSACTION_perfSetFreqlevelUpdate = FIRST_CALL_TRANSACTION + 15;
  static constexpr uint32_t TRANSACTION_perfGetFeedback = FIRST_CALL_TRANSACTION + 16;
  static constexpr uint32_t TRANSACTION_perfGetProp = FIRST_CALL_TRANSACTION + 17;

  static std::shared_ptr<IUniperf> fromBinder(const ::ndk::SpAIBinder& binder);
  static binder_status_t writeToParcel(AParcel* parcel, const std::shared_ptr<IUniperf>& instance);
  static binder_status_t readFromParcel(const AParcel* parcel, std::shared_ptr<IUniperf>* instance);
  static bool setDefaultImpl(const std::shared_ptr<IUniperf>& impl);
  static const std::shared_ptr<IUniperf>& getDefaultImpl();
  virtual ::ndk::ScopedAStatus perfLockAcquireAsync(int64_t in_handle, int32_t in_duration, const std::vector<int32_t>& in_resources, const std::vector<int32_t>& in_reserved) = 0;
  virtual ::ndk::ScopedAStatus perfLockAcquireUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_duration, const std::vector<int32_t>& in_resources, const std::vector<int32_t>& in_reserved) = 0;
  virtual ::ndk::ScopedAStatus perfHintAsync(int64_t in_handle, int32_t in_hint, int32_t in_type, int32_t in_duration, const std::string& in_userData, const std::vector<int32_t>& in_reserved) = 0;
  virtual ::ndk::ScopedAStatus perfHintUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_hint, int32_t in_type, int32_t in_duration, const std::string& in_userData, const std::vector<int32_t>& in_reserved) = 0;
  virtual ::ndk::ScopedAStatus perfReleaseAsync(int64_t in_handle, const std::vector<int32_t>& in_reserved) = 0;
  virtual ::ndk::ScopedAStatus perfSetTidQos(int32_t in_tid, int32_t in_level, bool in_bind, bool* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfSetTidQosLevel(int32_t in_tid, int32_t in_level, int32_t in_schedType, bool* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfGetPidQos(int32_t in_pid, int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfGetTidQos(int32_t in_tid, int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfSetTaskRtg(int32_t in_tid, int32_t in_group, bool* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfResetTaskRtg(int32_t in_tid, bool* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfEnableAsyncBinderFlag(int32_t in_tid, bool* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfSetMiSchedRelaxed(int32_t in_value) = 0;
  virtual ::ndk::ScopedAStatus perfSetMiSchedSync(int32_t in_value) = 0;
  virtual ::ndk::ScopedAStatus perfSetFreqlevel(int64_t in_handle, int32_t in_duration, const std::vector<int32_t>& in_levels, const std::vector<int32_t>& in_reserved) = 0;
  virtual ::ndk::ScopedAStatus perfSetFreqlevelUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_duration, const std::vector<int32_t>& in_levels, const std::vector<int32_t>& in_reserved) = 0;
  virtual ::ndk::ScopedAStatus perfGetFeedback(int32_t in_request, const std::string& in_userData, int32_t in_type, const std::vector<int32_t>& in_reserved, int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus perfGetProp(const std::string& in_name, const std::string& in_fallback, std::string* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) = 0;
private:
  static std::shared_ptr<IUniperf> default_impl;
};
class IUniperfDefault : public IUniperf {
public:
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
  ::ndk::SpAIBinder asBinder() override;
  bool isRemote() override;
};
}  // namespace uniperf
}  // namespace hardware
}  // namespace xiaomi
}  // namespace vendor
}  // namespace aidl
