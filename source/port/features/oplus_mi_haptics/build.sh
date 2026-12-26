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
rtp="${OPLUS_MI_HAPTICS_RTP_DIR:?Set OPLUS_MI_HAPTICS_RTP_DIR to the approved source RTP directory}"
python3 "$script_dir/generate_contract.py" --objdump "$objdump" --rtp "$rtp"
"$compiler" -std=c++17 -O2 -Wall -Wextra -Werror -fPIC -shared -static-libstdc++ \
  -fno-exceptions -fno-rtti -fvisibility=hidden -fvisibility-inlines-hidden -mbranch-protection=standard \
  -Wl,--exclude-libs,ALL -Wl,-z,max-page-size=16384 -Wl,-z,relro,-z,now -Wl,-soname,liboplus_mi_haptics.so \
  -I"$script_dir/include" "$script_dir/src/haptic_shim.cpp" \
  "$script_dir/sources/libbinder_ndk.so" -llog -ldl \
  -o "$script_dir/prebuilt/odm/lib64/liboplus_mi_haptics.so"
printf 'ARM64 Xiaomi/Oplus haptic shim compiled\n'
