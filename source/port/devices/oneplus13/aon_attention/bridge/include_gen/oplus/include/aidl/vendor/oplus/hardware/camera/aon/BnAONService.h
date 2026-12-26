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

  ::ndk::ScopedAStatus registerClient(const std::shared_ptr<::aidl::vendor::oplus::hardware::camera::aon::IAONServiceCallBack>& in_callback, int32_t in_serviceType, int64_t* _aidl_return) override {
    return _impl->registerClient(in_callback, in_serviceType, _aidl_return);
  }
  ::ndk::ScopedAStatus getAonSensorInfoList(std::vector<::aidl::vendor::oplus::hardware::camera::aon::AONSensorInfo>* _aidl_return) override {
    return _impl->getAonSensorInfoList(_aidl_return);
  }
  ::ndk::ScopedAStatus subscribeSensor(int64_t in_clientHandle, const ::aidl::vendor::oplus::hardware::camera::aon::SensorConfigInfo& in_sensorConfigInfo) override {
    return _impl->subscribeSensor(in_clientHandle, in_sensorConfigInfo);
  }
  ::ndk::ScopedAStatus startService(int64_t in_clientHandle, int32_t in_serviceType) override {
    return _impl->startService(in_clientHandle, in_serviceType);
  }
  ::ndk::ScopedAStatus stopService(int64_t in_clientHandle, int32_t in_serviceType) override {
    return _impl->stopService(in_clientHandle, in_serviceType);
  }
  ::ndk::ScopedAStatus unsubscribeSensor(int64_t in_clientHandle) override {
    return _impl->unsubscribeSensor(in_clientHandle);
  }
  ::ndk::ScopedAStatus unregisterClient(int64_t in_clientHandle) override {
    return _impl->unregisterClient(in_clientHandle);
  }
protected:
private:
  std::shared_ptr<IAONService> _impl;
};

}  // namespace aon
}  // namespace camera
}  // namespace hardware
}  // namespace oplus
}  // namespace vendor
}  // namespace aidl
