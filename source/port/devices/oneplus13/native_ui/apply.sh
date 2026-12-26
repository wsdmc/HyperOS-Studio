#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
ui_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
: "${OP13_NATIVE_UI_RECORD:?缺少本次作业的外部记录目录}"
: "${OP13_XIAOMI_ROOT:?缺少本次选用的小米原包路径}"
std_print '正在核对时钟遮挡 APK 签名并适配设置入口'
signed_args=()
if [[ "${OP13_NATIVE_UI_REQUIRE_READY:-0}" == 1 ]]; then
    signed_args+=(--require-ready)
fi
if [[ -n "${OP13_NATIVE_UI_APK_MODE:-}" ]]; then
    signed_args+=(--apk-mode "$OP13_NATIVE_UI_APK_MODE")
fi
if [[ -n "${OP13_NATIVE_UI_SIGNED_DIR:-}" ]]; then
    signed_args+=(--signed-dir "$OP13_NATIVE_UI_SIGNED_DIR")
fi
# init_port_env supplies both canonical paths.
# shellcheck disable=SC2154
python3 -B "$ui_dir/apply_current.py" --project "$project_dir" --port "$port_dir" \
    --reference "$OP13_XIAOMI_ROOT" --record "$OP13_NATIVE_UI_RECORD" "${signed_args[@]}"
