#pragma once
#include <cstdint>
namespace op13::aidl {
using Activate = int (*)(void*, int, bool);
using Batch = int (*)(void*, int, int64_t, int64_t);
constexpr int kRaw = 0x6a5, kAlias = 0x106a5;
struct Leg { bool on=false, configured=false; int64_t period=0, latency=0; };
// SensorDevice has already merged clients within each logical handle.
// This additional state merges the exact two handles sharing one QSH stream.
struct Ownership {
  Leg legs[2]{};
  bool known=false, physical_on=false, config_known=false;
  int64_t period=0, latency=0;
  void reset() { *this=Ownership{}; }
  int apply(void*, int op, int handle, int64_t p0, int64_t p1, Activate, Batch);
};
}
extern "C" int op13_cwb_runtime_control_aidl_v3(void*,int,int,int64_t,int64_t,
                                               op13::aidl::Activate,op13::aidl::Batch);
