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
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

namespace aidl {
namespace vendor {
namespace xiaomi {
namespace hardware {
namespace aidlaonservice {
class IAONListenerDelegator;

class IAONListener : public ::ndk::ICInterface {
public:
  typedef IAONListenerDelegator DefaultDelegator;
  static const char* descriptor;
  IAONListener();
  virtual ~IAONListener();

  static inline const int32_t version = 1;
  static inline const std::string hash = "fe35e8f971f52214af16de790c91068d4c3adf92";
  static constexpr uint32_t TRANSACTION_onCallbackListener = FIRST_CALL_TRANSACTION + 0;
  static constexpr uint32_t TRANSACTION_onImageAvailiable = FIRST_CALL_TRANSACTION + 1;

  static std::shared_ptr<IAONListener> fromBinder(const ::ndk::SpAIBinder& binder);
  static binder_status_t writeToParcel(AParcel* parcel, const std::shared_ptr<IAONListener>& instance);
  static binder_status_t readFromParcel(const AParcel* parcel, std::shared_ptr<IAONListener>* instance);
  virtual ::ndk::ScopedAStatus onCallbackListener(int32_t in_type, const std::vector<int32_t>& in_data) = 0;
  virtual ::ndk::ScopedAStatus onImageAvailiable(int32_t in_type) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceVersion(int32_t* _aidl_return) = 0;
  virtual ::ndk::ScopedAStatus getInterfaceHash(std::string* _aidl_return) = 0;
};
class IAONListenerDefault : public IAONListener {
public:
  ::ndk::ScopedAStatus onCallbackListener(int32_t in_type, const std::vector<int32_t>& in_data) override;
  ::ndk::ScopedAStatus onImageAvailiable(int32_t in_type) override;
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
