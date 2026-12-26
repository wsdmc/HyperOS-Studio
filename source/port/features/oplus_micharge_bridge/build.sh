#!/bin/bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
port_dir="$(cd -- "$script_dir/../.." && pwd -P)"
# shellcheck source=../../tools/toolchain.sh
# shellcheck disable=SC1091
source "$port_dir/tools/toolchain.sh"
toolchain_resolve_ndk
compiler="$PORT_TOOL_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android33-clang++"
objdump="$PORT_TOOL_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-objdump"
record="${MICHARGE_RECORD_DIR:-$script_dir/build-record}"
mkdir -p -- "$record" "$script_dir/prebuilt/odm/bin/hw"
python3 "$script_dir/generate_contract.py" --objdump "$objdump" \
  --mi "$script_dir/sources/vendor.xiaomi.hardware.micharge-V2-ndk.so" \
  --oplus "$script_dir/sources/vendor.oplus.hardware.charger-V12-ndk.so" \
  --out "$script_dir/include/charge_contract.h" --record "$record/aidl-contract.json"
"$compiler" -std=c++17 -O2 -Wall -Wextra -Werror -fPIE -pie -static-libstdc++ \
  -fno-exceptions -fno-rtti -mbranch-protection=standard \
  -Wl,-z,max-page-size=16384 -Wl,-z,relro,-z,now \
  -I"$script_dir/include" "$script_dir/src/micharge_bridge.cpp" \
  "$script_dir/sources/libbinder_ndk.so" -llog -o "$script_dir/prebuilt/odm/bin/hw/vendor.oplus.micharge-bridge"
printf 'ARM64 MiCharge bridge compiled\n'
