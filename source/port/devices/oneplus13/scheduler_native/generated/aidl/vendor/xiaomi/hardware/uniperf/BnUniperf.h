#pragma once

#include "aidl/vendor/xiaomi/hardware/uniperf/IUniperf.h"

#include <android/binder_ibinder.h>
#include <cassert>

#ifndef __BIONIC__
#ifndef __assert2
#define __assert2(a,b,c,d) ((void)0)
#endif
#endif

namespace aidl {
namespace vendor {
namespace xiaomi {
namespace hardware {
namespace uniperf {
class BnUniperf : public ::ndk::BnCInterface<IUniperf> {
public:
  BnUniperf();
  virtual ~BnUniperf();
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) final;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) final;
protected:
  ::ndk::SpAIBinder createBinder() override;
private:
};
class IUniperfDelegator : public BnUniperf {
public:
  explicit IUniperfDelegator(const std::shared_ptr<IUniperf> &impl) : _impl(impl) {
     int32_t _impl_ver = 0;
     if (!impl->getInterfaceVersion(&_impl_ver).isOk()) {;
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Delegator failed to get version of the implementation.");
     }
     if (_impl_ver != IUniperf::version) {
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Mismatched versions of delegator and implementation is not allowed.");
     }
  }

  ::ndk::ScopedAStatus perfLockAcquireAsync(int64_t in_handle, int32_t in_duration, const std::vector<int32_t>& in_resources, const std::vector<int32_t>& in_reserved) override {
    return _impl->perfLockAcquireAsync(in_handle, in_duration, in_resources, in_reserved);
  }
  ::ndk::ScopedAStatus perfLockAcquireUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_duration, const std::vector<int32_t>& in_resources, const std::vector<int32_t>& in_reserved) override {
    return _impl->perfLockAcquireUpdate(in_handle, in_oldHandle, in_duration, in_resources, in_reserved);
  }
  ::ndk::ScopedAStatus perfHintAsync(int64_t in_handle, int32_t in_hint, int32_t in_type, int32_t in_duration, const std::string& in_userData, const std::vector<int32_t>& in_reserved) override {
    return _impl->perfHintAsync(in_handle, in_hint, in_type, in_duration, in_userData, in_reserved);
  }
  ::ndk::ScopedAStatus perfHintUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_hint, int32_t in_type, int32_t in_duration, const std::string& in_userData, const std::vector<int32_t>& in_reserved) override {
    return _impl->perfHintUpdate(in_handle, in_oldHandle, in_hint, in_type, in_duration, in_userData, in_reserved);
  }
  ::ndk::ScopedAStatus perfReleaseAsync(int64_t in_handle, const std::vector<int32_t>& in_reserved) override {
    return _impl->perfReleaseAsync(in_handle, in_reserved);
  }
  ::ndk::ScopedAStatus perfSetTidQos(int32_t in_tid, int32_t in_level, bool in_bind, bool* _aidl_return) override {
    return _impl->perfSetTidQos(in_tid, in_level, in_bind, _aidl_return);
  }
  ::ndk::ScopedAStatus perfSetTidQosLevel(int32_t in_tid, int32_t in_level, int32_t in_schedType, bool* _aidl_return) override {
    return _impl->perfSetTidQosLevel(in_tid, in_level, in_schedType, _aidl_return);
  }
  ::ndk::ScopedAStatus perfGetPidQos(int32_t in_pid, int32_t* _aidl_return) override {
    return _impl->perfGetPidQos(in_pid, _aidl_return);
  }
  ::ndk::ScopedAStatus perfGetTidQos(int32_t in_tid, int32_t* _aidl_return) override {
    return _impl->perfGetTidQos(in_tid, _aidl_return);
  }
  ::ndk::ScopedAStatus perfSetTaskRtg(int32_t in_tid, int32_t in_group, bool* _aidl_return) override {
    return _impl->perfSetTaskRtg(in_tid, in_group, _aidl_return);
  }
  ::ndk::ScopedAStatus perfResetTaskRtg(int32_t in_tid, bool* _aidl_return) override {
    return _impl->perfResetTaskRtg(in_tid, _aidl_return);
  }
  ::ndk::ScopedAStatus perfEnableAsyncBinderFlag(int32_t in_tid, bool* _aidl_return) override {
    return _impl->perfEnableAsyncBinderFlag(in_tid, _aidl_return);
  }
  ::ndk::ScopedAStatus perfSetMiSchedRelaxed(int32_t in_value) override {
    return _impl->perfSetMiSchedRelaxed(in_value);
  }
  ::ndk::ScopedAStatus perfSetMiSchedSync(int32_t in_value) override {
    return _impl->perfSetMiSchedSync(in_value);
  }
  ::ndk::ScopedAStatus perfSetFreqlevel(int64_t in_handle, int32_t in_duration, const std::vector<int32_t>& in_levels, const std::vector<int32_t>& in_reserved) override {
    return _impl->perfSetFreqlevel(in_handle, in_duration, in_levels, in_reserved);
  }
  ::ndk::ScopedAStatus perfSetFreqlevelUpdate(int64_t in_handle, int64_t in_oldHandle, int32_t in_duration, const std::vector<int32_t>& in_levels, const std::vector<int32_t>& in_reserved) override {
    return _impl->perfSetFreqlevelUpdate(in_handle, in_oldHandle, in_duration, in_levels, in_reserved);
  }
  ::ndk::ScopedAStatus perfGetFeedback(int32_t in_request, const std::string& in_userData, int32_t in_type, const std::vector<int32_t>& in_reserved, int32_t* _aidl_return) override {
    return _impl->perfGetFeedback(in_request, in_userData, in_type, in_reserved, _aidl_return);
  }
  ::ndk::ScopedAStatus perfGetProp(const std::string& in_name, const std::string& in_fallback, std::string* _aidl_return) override {
    return _impl->perfGetProp(in_name, in_fallback, _aidl_return);
  }
protected:
private:
  std::shared_ptr<IUniperf> _impl;
};

}  // namespace uniperf
}  // namespace hardware
}  // namespace xiaomi
}  // namespace vendor
}  // namespace aidl
