#!/usr/bin/env bash
set -euo pipefail
if (( $# != 4 )); then
    printf 'usage: build_candidate.sh CURRENT_INPUT OUTPUT NDK SCRATCH\n' >&2
    exit 2
fi
charger_module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
charger_input=$1
charger_output=$2
charger_ndk=$3
charger_scratch=$4
mkdir -p -- "$charger_scratch" "$(dirname -- "$charger_output")"
case "${OSTYPE:-}" in
    msys*|cygwin*|win32*)
        charger_cc="$charger_ndk/toolchains/llvm/prebuilt/windows-x86_64/bin/aarch64-linux-android33-clang.exe"
        [[ -x "$charger_cc" ]] || charger_cc="$charger_ndk/toolchains/llvm/prebuilt/windows-x86_64/bin/aarch64-linux-android33-clang.cmd"
        ;;
    *)
        charger_cc="$charger_ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android33-clang"
        ;;
esac
PYTHONDONTWRITEBYTECODE=1 python3 "$charger_module_dir/patch.py" \
    --input "$charger_input" --output "$charger_output" \
    --compiler "$charger_cc" \
    --work "$charger_scratch" --report "${charger_output}.json"
