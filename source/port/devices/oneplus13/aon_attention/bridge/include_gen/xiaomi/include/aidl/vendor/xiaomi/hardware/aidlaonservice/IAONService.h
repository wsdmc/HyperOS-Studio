/*
 * This file is auto-generated.  DO NOT MODIFY.
 * Using: cmd not shown due to `--omit_invocation`
 *
 * DO NOT CHECK THIS FILE INTO A CODE TREE (e.g. git, etc..).
 * ALWAYS GENERATE THIS FILE FROM UPDATED AIDL COMPILER
 * AS A BUILD INTERMEDIATE ONLY. THIS IS NOT SOURCE CODE.
 */
#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>
#include <android/binder_interface_utils.h>
#include <aidl/vendor/xiaomi/hardware/aidlaonservice/IAONListener.h>
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

namespace aidl::vendor::xiaomi::hardware::aidlaonservice {
class IAONListener;
}  // namespace aidl::vendor::xiaomi::hardware::aidlaonservice
namespace aidl {
namespace vendor {
namespace xiaomi {
namespace hardware {
namespace aidlaonservice {
class IAONServiceDelegator;

class IAONService : public ::ndk::ICInterface {
public:
  typedef IAONServiceDelegator DefaultDelegator;
  static const char* descriptor;
  IAONService();
  virtual ~IAONService();

  static inline const int32_t version = 1;
  static inline const std::string hash = "fe35e8f971f52214af16de790c91068d4c3adf92";
  static constexpr uint32_t TRANSACTION_getCapability = FIRST_CALL_TRANSACTION + 0;
  static constexpr uint32_t TRANSACTION_registerListener = FIRST_CALL_TRANSACTION + 1;
  static constexpr uint32_t TRANSACTION_unregisterListener = FIRST_CALL_TRANSACTION + 2;
  static constexpr uint32_t TRANSACTION_aonEventUpdate = FIRST_CALL_TRANSACTION + 3;

  static std::shared_ptr<IAONService> fromBinder(const ::ndk::SpAIBinder& binder);
  static binder_status_t writeToParcel(AParcel* parcel, const std::shared_ptr<IAONService>& instance);
  static binder_status_t readFromParcel(const AParcel* parcel, std::shared_ptr<IAONService>* instance);
  virtual ::ndk::ScopedAStatus getCapability(int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus registerListener(int32_t in_type, float in_mode, int32_t in_reserved, const std::shared_ptr<::aidl::vendor::xiaomi::hardware::aidlaonservice::IAONListener>& in_listener, int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus unregisterListener(int32_t in_type, int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus aonEventUpdate(int32_t in_type, int32_t in_value, int32_t in_timeout) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) = 0;
};
class IAONServiceDefault : public IAONService {
public:
  ::ndk::ScopedAStatus getCapability(int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus registerListener(int32_t in_type, float in_mode, int32_t in_reserved, const std::shared_ptr<::aidl::vendor::xiaomi::hardware::aidlaonservice::IAONListener>& in_listener, int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus unregisterListener(int32_t in_type, int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus aonEventUpdate(int32_t in_type, int32_t in_value, int32_t in_timeout) override;
  ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) override;
  ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) override;
  ::ndk::SpAIBinder asBinder() override;
  bool isRemote() override;
};
}  // namespace aidlaonservice
}  // namespace hardware
}  // namespace xiaomi
}  // namespace vendor
}  // namespace aidl
