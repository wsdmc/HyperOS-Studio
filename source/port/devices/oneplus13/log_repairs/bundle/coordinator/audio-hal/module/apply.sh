#!/bin/bash
# Sourced by port_main.sh in its tools.sh environment.
set -euo pipefail
init_port_env "${1:-}"

_op13_audio_hal_apply() (
    set -euo pipefail
    local module_dir target record_dir temporary candidate report status
    module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
    # project_dir is supplied and validated by init_port_env above.
    # shellcheck disable=SC2154
    target="$project_dir/vendor/lib64/libbluetooth_audio_session_aidl_qti.so"
    record_dir="${OP13_AUDIO_HAL_RECORD_DIR:-}"

    # A missing target is a local skip. Existing links or directories are unsafe.
    if [[ -L "$target" || -L "$project_dir/vendor" || -L "$project_dir/vendor/lib64" ]]; then
        err_print "蓝牙 HAL 目标路径不能包含符号链接：$target"
        return 1
    fi
    if [[ ! -e "$target" ]]; then
        warn_print "缺少蓝牙 HAL 库，跳过本地 latency 日志补丁：$target"
        return 0
    fi
    if [[ ! -f "$target" ]]; then
        err_print "蓝牙 HAL 目标不是普通文件：$target"
        return 1
    fi
    if [[ -z "$record_dir" ]]; then
        err_print "请设置 OP13_AUDIO_HAL_RECORD_DIR 保存蓝牙 HAL 补丁记录"
        return 1
    fi
    python3 -B - "$module_dir" "$target" "$record_dir" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
try:
    import patch_hal
    patch_hal.no_symlinks(Path(sys.argv[2]))
    destination = patch_hal.no_symlinks(Path(sys.argv[3]))
    patch_hal.require(not destination.exists() or destination.is_dir(), "记录目录不是目录")
except (ImportError, OSError, ValueError) as error:
    print(f"audio-hal: 依赖/路径检查失败: {error}", file=sys.stderr)
    sys.exit(1)
PY
    mkdir -p -- "$record_dir"
    record_dir="$(cd -- "$record_dir" && pwd -P)"
    report="$(mktemp "$record_dir/hal-record.XXXXXX.json")"
    temporary="$(mktemp -d)"
    trap 'rm -rf -- "$temporary"' EXIT
    candidate="$temporary/libbluetooth_audio_session_aidl_qti.so"
    python3 -B "$module_dir/patch_hal.py" \
        --input "$target" --output "$candidate" --report "$report"
    status="$(python3 -B - "$report" <<'PY'
import json
import sys
from pathlib import Path
print(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["status"])
PY
)"
    # Candidate inherits the current input mode/owner/xattrs. Metadata paths and
    # entries are unchanged because this is only an existing-file content edit.
    replace_file_if_different "$candidate" "$target"
    if [[ "$status" == already_patched ]]; then
        skip_print "蓝牙 HAL 本地 latency INFO 已修补；语义复核通过"
    else
        std_print "已抑制蓝牙 HAL 本地 latency INFO，保留查询、赋值及错误路径"
    fi
)

_op13_audio_hal_apply
unset -f _op13_audio_hal_apply
