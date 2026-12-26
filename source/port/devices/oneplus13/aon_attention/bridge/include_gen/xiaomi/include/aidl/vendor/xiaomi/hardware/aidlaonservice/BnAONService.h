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
namespace aidlaonservice {
class BnAONService : public ::ndk::BnCInterface<IAONService> {
public:
  BnAONService();
  virtual ~BnAONService();
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) final;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) final;
protected:
  ::ndk::SpAIBinder createBinder() override;
private:
};
class IAONServiceDelegator : public BnAONService {
public:
  explicit IAONServiceDelegator(const std::shared_ptr<IAONService> &impl) : _impl(impl) {
     int32_t _impl_ver = 0;
     if (!impl->getInterfaceVersion(&_impl_ver).isOk()) {;
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Delegator failed to get version of the implementation.");
     }
     if (_impl_ver != IAONService::version) {
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Mismatched versions of delegator and implementation is not allowed.");
     }
  }

  ::ndk::ScopedAStatus getCapability(int32_t* _aidl_return) override {
    return _impl->getCapability(_aidl_return);
  }
  ::ndk::ScopedAStatus registerListener(int32_t in_type, float in_mode, int32_t in_reserved, const std::shared_ptr<::aidl::vendor::xiaomi::hardware::aidlaonservice::IAONListener>& in_listener, int32_t* _aidl_return) override {
    return _impl->registerListener(in_type, in_mode, in_reserved, in_listener, _aidl_return);
  }
  ::ndk::ScopedAStatus unregisterListener(int32_t in_type, int32_t* _aidl_return) override {
    return _impl->unregisterListener(in_type, _aidl_return);
  }
  ::ndk::ScopedAStatus aonEventUpdate(int32_t in_type, int32_t in_value, int32_t in_timeout) override {
    return _impl->aonEventUpdate(in_type, in_value, in_timeout);
  }
protected:
private:
  std::shared_ptr<IAONService> _impl;
};

}  // namespace aidlaonservice
}  // namespace hardware
}  // namespace xiaomi
}  // namespace vendor
}  // namespace aidl
