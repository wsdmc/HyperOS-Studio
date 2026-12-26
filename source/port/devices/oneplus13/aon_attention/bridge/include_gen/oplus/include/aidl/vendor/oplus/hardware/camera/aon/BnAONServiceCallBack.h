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
#include <cassert>

#ifndef __BIONIC__
#ifndef __assert2
#define __assert2(a,b,c,d) ((void)0)
#endif
#endif

namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class BnAONServiceCallBack : public ::ndk::BnCInterface<IAONServiceCallBack> {
public:
  BnAONServiceCallBack();
  virtual ~BnAONServiceCallBack();
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) final;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) final;
protected:
  ::ndk::SpAIBinder createBinder() override;
private:
};
class IAONServiceCallBackDelegator : public BnAONServiceCallBack {
public:
  explicit IAONServiceCallBackDelegator(const std::shared_ptr<IAONServiceCallBack> &impl) : _impl(impl) {
     int32_t _impl_ver = 0;
     if (!impl->getInterfaceVersion(&_impl_ver).isOk()) {;
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Delegator failed to get version of the implementation.");
     }
     if (_impl_ver != IAONServiceCallBack::version) {
        __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "Mismatched versions of delegator and implementation is not allowed.");
     }
  }

  ::ndk::ScopedAStatus onAONEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONCallBackInfo& in_aonCallBackInfo) override {
    return _impl->onAONEvent(in_clientHandle, in_aonCallBackInfo);
  }
  ::ndk::ScopedAStatus onAONSensorEvent(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::AONSensorStateInfo& in_aonSensorStateInfo) override {
    return _impl->onAONSensorEvent(in_clientHandle, in_aonSensorStateInfo);
  }
protected:
private:
  std::shared_ptr<IAONServiceCallBack> _impl;
};

}  // namespace aon
}  // namespace camera
}  // namespace hardware
}  // namespace oplus
}  // namespace vendor
}  // namespace aidl
