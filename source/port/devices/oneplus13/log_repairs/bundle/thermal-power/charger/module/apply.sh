#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
charger_module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# project_dir is the current framework's init_port_env project root.
# shellcheck disable=SC2154
charger_target="$project_dir/odm/bin/hw/vendor.oplus.hardware.charger-V12-service"
if [[ ! -e "$charger_target" && ! -L "$charger_target" ]]; then
    warn_print '充电 HAL 不存在，跳过 max_w_power 可选节点退避'
    exit 0
fi
toolchain_resolve_ndk
charger_temp="$(mktemp -d)"
trap 'rm -rf -- "$charger_temp"' EXIT
# PORT_TOOL_NDK is validated by toolchain_resolve_ndk.
# shellcheck disable=SC2154
bash "$charger_module_dir/build_candidate.sh" "$charger_target" \
    "$charger_temp/vendor.oplus.hardware.charger-V12-service" "$PORT_TOOL_NDK" "$charger_temp/build"
replace_file_if_different "$charger_temp/vendor.oplus.hardware.charger-V12-service" "$charger_target"
if [[ -n "${OP13_CHARGER_RECORD_DIR:-}" ]]; then
    mkdir -p -- "$OP13_CHARGER_RECORD_DIR"
    cp -- "$charger_temp/vendor.oplus.hardware.charger-V12-service.json" "$OP13_CHARGER_RECORD_DIR/build.json"
fi
std_print '充电 HAL max_w_power 缺节点采用一秒有期限退避（partial）'
