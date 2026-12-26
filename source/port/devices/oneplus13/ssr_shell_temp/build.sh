#!/bin/bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
port_dir="$(cd -- "$script_dir/../../.." && pwd -P)"
# shellcheck source=../../../tools/toolchain.sh
# shellcheck disable=SC1091
source "$port_dir/tools/toolchain.sh"
toolchain_resolve_ndk
ndk_prebuilt="$PORT_TOOL_NDK/toolchains/llvm/prebuilt/linux-x86_64"
export LD_LIBRARY_PATH="$ndk_prebuilt/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
compiler="$ndk_prebuilt/bin/aarch64-linux-android33-clang"
mkdir -p -- "$script_dir/prebuilt/vendor/bin"
"$compiler" -std=c11 -O2 -Wall -Wextra -Werror -fPIE -pie \
    -mbranch-protection=standard \
    -Wl,-z,max-page-size=16384 -Wl,-z,relro,-z,now -s \
    "$script_dir/src/op13_shell_tempd.c" \
    -o "$script_dir/prebuilt/vendor/bin/op13_shell_tempd"
chmod 0755 -- "$script_dir/prebuilt/vendor/bin/op13_shell_tempd"
printf 'ARM64 op13_shell_tempd compiled (%s bytes)\n' "$(stat -c %s "$script_dir/prebuilt/vendor/bin/op13_shell_tempd")"
