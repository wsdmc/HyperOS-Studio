/*
 * This file is auto-generated.  DO NOT MODIFY.
 * Using: cmd not shown due to `--omit_invocation`
 *
 * DO NOT CHECK THIS FILE INTO A CODE TREE (e.g. git, etc..).
 * ALWAYS GENERATE THIS FILE FROM UPDATED AIDL COMPILER
 * AS A BUILD INTERMEDIATE ONLY. THIS IS NOT SOURCE CODE.
 */
#pragma once

#include <array>
#include <cassert>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <type_traits>
#include <utility>
#include <variant>
#include <vector>
#include <android/binder_enums.h>
#include <android/binder_interface_utils.h>
#include <android/binder_parcelable_utils.h>
#include <android/binder_to_string.h>
#ifdef BINDER_STABILITY_SUPPORT
#include <android/binder_stability.h>
#endif  // BINDER_STABILITY_SUPPORT

#ifndef __BIONIC__
#define __assert2(a,b,c,d) ((void)0)
#endif

namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
class ResultData {
public:
  typedef std::false_type fixed_size;
  static const char* descriptor;

  enum class Tag : int32_t {
    byteData = 0,
    byteArrayData = 1,
    intData = 2,
    intArrayData = 3,
    stringData = 4,
    floatData = 5,
    floatArrayData = 6,
    doubleData = 7,
    doubleArrayData = 8,
    boolData = 9,
  };

  // Expose tag symbols for legacy code
  static const inline Tag byteData = Tag::byteData;
  static const inline Tag byteArrayData = Tag::byteArrayData;
  static const inline Tag intData = Tag::intData;
  static const inline Tag intArrayData = Tag::intArrayData;
  static const inline Tag stringData = Tag::stringData;
  static const inline Tag floatData = Tag::floatData;
  static const inline Tag floatArrayData = Tag::floatArrayData;
  static const inline Tag doubleData = Tag::doubleData;
  static const inline Tag doubleArrayData = Tag::doubleArrayData;
  static const inline Tag boolData = Tag::boolData;

  template<typename _Tp>
  static constexpr bool _not_self = !std::is_same_v<std::remove_cv_t<std::remove_reference_t<_Tp>>, ResultData>;

  ResultData() : _value(std::in_place_index<static_cast<size_t>(byteData)>, int8_t(0)) { }

  template <typename _Tp, typename = std::enable_if_t<
      _not_self<_Tp> &&
      std::is_constructible_v<std::variant<int8_t, std::vector<uint8_t>, int32_t, std::vector<int32_t>, std::string, float, std::vector<float>, double, std::vector<double>, bool>, _Tp>
    >>
  // NOLINTNEXTLINE(google-explicit-constructor)
  constexpr ResultData(_Tp&& _arg)
      : _value(std::forward<_Tp>(_arg)) {}

  template <size_t _Np, typename... _Tp>
  constexpr explicit ResultData(std::in_place_index_t<_Np>, _Tp&&... _args)
      : _value(std::in_place_index<_Np>, std::forward<_Tp>(_args)...) {}

  template <Tag _tag, typename... _Tp>
  static ResultData make(_Tp&&... _args) {
    return ResultData(std::in_place_index<static_cast<size_t>(_tag)>, std::forward<_Tp>(_args)...);
  }

  template <Tag _tag, typename _Tp, typename... _Up>
  static ResultData make(std::initializer_list<_Tp> _il, _Up&&... _args) {
    return ResultData(std::in_place_index<static_cast<size_t>(_tag)>, std::move(_il), std::forward<_Up>(_args)...);
  }

  Tag getTag() const {
    return static_cast<Tag>(_value.index());
  }

  template <Tag _tag>
  const auto& get() const {
    if (getTag() != _tag) { __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "bad access: a wrong tag"); }
    return std::get<static_cast<size_t>(_tag)>(_value);
  }

  template <Tag _tag>
  auto& get() {
    if (getTag() != _tag) { __assert2(__FILE__, __LINE__, __PRETTY_FUNCTION__, "bad access: a wrong tag"); }
    return std::get<static_cast<size_t>(_tag)>(_value);
  }

  template <Tag _tag, typename... _Tp>
  void set(_Tp&&... _args) {
    _value.emplace<static_cast<size_t>(_tag)>(std::forward<_Tp>(_args)...);
  }

  binder_status_t readFromParcel(const AParcel* _parcel);
  binder_status_t writeToParcel(AParcel* _parcel) const;

  inline bool operator==(const ResultData& _rhs) const {
    return _value == _rhs._value;
  }
  inline bool operator<(const ResultData& _rhs) const {
    return _value < _rhs._value;
  }
  inline bool operator!=(const ResultData& _rhs) const {
    return !(*this == _rhs);
  }
  inline bool operator>(const ResultData& _rhs) const {
    return _rhs < *this;
  }
  inline bool operator>=(const ResultData& _rhs) const {
    return !(*this < _rhs);
  }
  inline bool operator<=(const ResultData& _rhs) const {
    return !(_rhs < *this);
  }

  static const ::ndk::parcelable_stability_t _aidl_stability = ::ndk::STABILITY_VINTF;
  inline std::string toString() const {
    std::ostringstream os;
    os << "ResultData{";
    switch (getTag()) {
    case byteData: os << "byteData: " << ::android::internal::ToString(get<byteData>()); break;
    case byteArrayData: os << "byteArrayData: " << ::android::internal::ToString(get<byteArrayData>()); break;
    case intData: os << "intData: " << ::android::internal::ToString(get<intData>()); break;
    case intArrayData: os << "intArrayData: " << ::android::internal::ToString(get<intArrayData>()); break;
    case stringData: os << "stringData: " << ::android::internal::ToString(get<stringData>()); break;
    case floatData: os << "floatData: " << ::android::internal::ToString(get<floatData>()); break;
    case floatArrayData: os << "floatArrayData: " << ::android::internal::ToString(get<floatArrayData>()); break;
    case doubleData: os << "doubleData: " << ::android::internal::ToString(get<doubleData>()); break;
    case doubleArrayData: os << "doubleArrayData: " << ::android::internal::ToString(get<doubleArrayData>()); break;
    case boolData: os << "boolData: " << ::android::internal::ToString(get<boolData>()); break;
    }
    os << "}";
    return os.str();
  }
private:
  std::variant<int8_t, std::vector<uint8_t>, int32_t, std::vector<int32_t>, std::string, float, std::vector<float>, double, std::vector<double>, bool> _value;
};
}  // namespace aon
}  // namespace camera
}  // namespace hardware
}  // namespace oplus
}  // namespace vendor
}  // namespace aidl
namespace aidl {
namespace vendor {
namespace oplus {
namespace hardware {
namespace camera {
namespace aon {
[[nodiscard]] static inline std::string toString(ResultData::Tag val) {
  switch(val) {
  case ResultData::Tag::byteData:
    return "byteData";
  case ResultData::Tag::byteArrayData:
    return "byteArrayData";
  case ResultData::Tag::intData:
    return "intData";
  case ResultData::Tag::intArrayData:
    return "intArrayData";
  case ResultData::Tag::stringData:
    return "stringData";
  case ResultData::Tag::floatData:
    return "floatData";
  case ResultData::Tag::floatArrayData:
    return "floatArrayData";
  case ResultData::Tag::doubleData:
    return "doubleData";
  case ResultData::Tag::doubleArrayData:
    return "doubleArrayData";
  case ResultData::Tag::boolData:
    return "boolData";
  default:
    return std::to_string(static_cast<int32_t>(val));
  }
}
}  // namespace aon
}  // namespace camera
}  // namespace hardware
}  // namespace oplus
}  // namespace vendor
}  // namespace aidl
namespace ndk {
namespace internal {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wc++17-extensions"
template <>
constexpr inline std::array<aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag, 10> enum_values<aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag> = {
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::byteData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::byteArrayData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::intData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::intArrayData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::stringData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::floatData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::floatArrayData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::doubleData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::doubleArrayData,
  aidl::vendor::oplus::hardware::camera::aon::ResultData::Tag::boolData,
};
#pragma clang diagnostic pop
}  // namespace internal
}  // namespace ndk
