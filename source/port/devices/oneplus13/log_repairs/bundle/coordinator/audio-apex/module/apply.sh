#!/usr/bin/env bash
# Sourced by the current port runner, which already loaded tools/tools.sh.
set -euo pipefail

_op13_audio_apex_apply() (
    set -euo pipefail
    local requested_project module_dir target presence record work report action jni_patch
    requested_project="${1:-${project_dir:-}}"
    init_port_env "${1:-}"
    module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
    # project_dir and port_dir are supplied by init_port_env.
    # shellcheck disable=SC2154
    target="$project_dir/system/system/apex/com.android.bt.apex"
    presence="$(python3 -B "$module_dir/lifecycle.py" target \
        --project "$project_dir" --requested-project "$requested_project")"
    if [[ "$presence" == missing ]]; then
        warn_print "缺少 Bluetooth APEX，跳过 JNI 日志补丁：$target"
        return 0
    fi
    record="${OP13_AUDIO_APEX_RECORD_DIR:-}"
    if [[ -z "$record" ]]; then
        err_print "请设置 OP13_AUDIO_APEX_RECORD_DIR 保存 Bluetooth APEX 补丁记录"
        return 1
    fi
    work="${OP13_AUDIO_APEX_WORK_DIR:-$record/work}"
    jni_patch="$(dirname -- "$(dirname -- "$module_dir")")/audio-jni/module/patch_jni_logs.py"
    toolchain_resolve_zipalign
    # port_dir and PORT_TOOL_ZIPALIGN come from the current tools environment.
    # shellcheck disable=SC2154
    report="$(python3 -B "$module_dir/lifecycle.py" build \
        --project "$project_dir" --port "$port_dir" --record "$record" --work "$work" \
        --zipalign "$PORT_TOOL_ZIPALIGN" --jni-patch "$jni_patch")"
    action="$(python3 -B "$module_dir/lifecycle.py" authorize --report "$report")"
    if [[ "$action" == already_patched ]]; then
        skip_print "Bluetooth APEX 的四处 JNI 日志已修补；当前输入语义复核通过"
        return 0
    fi
    # Only the freshly built candidate may be installed. authorize rechecks the
    # current target/key/candidate identities immediately before this call.
    replace_file_if_different "$action" "$target"
    python3 -B "$module_dir/lifecycle.py" installed --report "$report"
    std_print "已修补当前 Bluetooth APEX 的 JNI 日志，沿用现有项目 AVB 密钥并保留外层签名材料"
)

_op13_audio_apex_apply "${1:-}"
unset -f _op13_audio_apex_apply
