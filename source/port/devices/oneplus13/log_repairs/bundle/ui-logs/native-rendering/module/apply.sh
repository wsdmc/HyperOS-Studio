#!/usr/bin/env bash
# Load through the existing port_main/tools environment; source path may be external.
set -euo pipefail
init_port_env "${1:-}"

wallpaper_apply() (
    local module_dir target tmp record
    module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
    # Both globals are set by the existing tools.sh init_port_env.
    # shellcheck disable=SC2154
    target="$project_dir/system_ext/lib64/libsurfaceflinger.so"
    if [[ ! -e "$target" && ! -L "$target" ]]; then
        warn_print "壁纸日志目标缺失，跳过：$target"
        return 0
    fi
    if [[ ! -f "$target" || -L "$target" ]]; then
        err_print "壁纸日志目标不是安全的普通文件：$target"
        return 1
    fi
    # OP13_UI_LOG_RECORD_DIR is supplied by the isolated coordinator when desired.
    # shellcheck disable=SC2154
    record="${OP13_UI_LOG_RECORD_DIR:-$port_dir/devices/oneplus13/records/ui-logs}"
    mkdir -p -- "$record"
    tmp="$(mktemp "${TMPDIR:-/tmp}/op13-wallpaper-logs.XXXXXX")"
    trap 'rm -f -- "$tmp"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM HUP
    # python chmod preserves the current input mode; the existing replacement helper
    # copies the candidate atomically. Preserve uid/gid explicitly before replacement.
    # shellcheck disable=SC2154
    if ! PYTHONDONTWRITEBYTECODE=1 python3 "$module_dir/patch_wallpaper_logs.py" \
        --port "$port_dir" --input "$target" --output "$tmp" \
        --report "$record/native-wallpaper.json"; then
        rm -f -- "$tmp"
        return 1
    fi
    if ! chown --reference="$target" -- "$tmp" || ! replace_file_if_different "$tmp" "$target"; then
        rm -f -- "$tmp"
        return 1
    fi
    rm -f -- "$tmp"
    std_print '壁纸逐帧 DEBUG 日志两处已处理；渲染与失败路径保留。'
)

wallpaper_apply
