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
class BnAONListener : public ::ndk::BnCInterface<IAONListener> {
public:
  BnAONListener();
  virtual ~BnAONListener();
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) final;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) final;
protected:
  ::ndk::SpAIBinder createBinder() override;
private:
};
class IAONListenerDelegator : public BnAONListener {
public:
  explicit IAONListenerDelegator(const std::shared_ptr<IAONListener> &impl) : _impl(impl) {
     int32_t _impl_ver = 0;
     if (!impl->getInterfaceVersion(&_impl_ver).isOk()) {;
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Delegator failed to get version of the implementation.");
     }
     if (_impl_ver != IAONListener::version) {
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Mismatched versions of delegator and implementation is not allowed.");
     }
  }

  ::ndk::ScopedAStatus onCallbackListener(int32_t in_type, const std::vector<int32_t>& in_data) override {
    return _impl->onCallbackListener(in_type, in_data);
  }
  ::ndk::ScopedAStatus onImageAvailiable(int32_t in_type) override {
    return _impl->onImageAvailiable(in_type);
  }
protected:
private:
  std::shared_ptr<IAONListener> _impl;
};

}  // namespace aidlaonservice
}  // namespace hardware
}  // namespace xiaomi
}  // namespace vendor
}  // namespace aidl
