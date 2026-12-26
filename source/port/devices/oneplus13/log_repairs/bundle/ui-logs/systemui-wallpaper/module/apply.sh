#!/usr/bin/env bash
# Source from port_main/tools; module lives outside the shared port tree.
(
set -euo pipefail
ui_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
init_port_env "${1:-}"
export PYTHONDONTWRITEBYTECODE=1
# shellcheck disable=SC2154 # Existing tools.sh runtime interface.
ui_port=$_port_root_dir
ui_parts=(system system_ext)
ui_paths=(system/framework/framework.jar priv-app/MiuiSystemUI/MiuiSystemUI.apk)
ui_kinds=(framework systemui)
case "${UI_LOG_TARGETS:-both}" in
    both) ui_indexes=(0 1) ;;
    framework) ui_indexes=(0) ;;
    systemui) ui_indexes=(1) ;;
    *) err_print "UI_LOG_TARGETS只支持both/framework/systemui"; exit 1 ;;
esac
ui_selected=()
for ui_index in "${ui_indexes[@]}"; do
    # shellcheck disable=SC2154 # Existing init_port_env output.
    ui_target="$project_dir/${ui_parts[$ui_index]}/${ui_paths[$ui_index]}"
    if [[ ! -e "$ui_target" && ! -L "$ui_target" ]]; then
        warn_print "UI日志目标缺失，仅跳过：$ui_target"
        continue
    fi
    [[ -f "$ui_target" && ! -L "$ui_target" && "$(realpath -e -- "$ui_target")" == "$ui_target" ]] || {
        err_print "UI日志目标文件类型或路径不安全：$ui_target"; exit 1;
    }
    for ui_suffix in .fsv_meta .prof .prof.fsv_meta .bprof .bprof.fsv_meta; do
        ui_sidecar="$ui_target$ui_suffix"
        [[ ! -L "$ui_sidecar" && ( ! -e "$ui_sidecar" || -f "$ui_sidecar" ) ]] || {
            err_print "UI日志旁文件类型不安全：$ui_sidecar"; exit 1;
        }
    done
    if [[ "${ui_parts[$ui_index]}" == system_ext ]]; then
        ui_oat="${ui_target%/*}/oat"
        [[ ! -L "$ui_oat" && ( ! -e "$ui_oat" || -d "$ui_oat" ) ]] || {
            err_print "UI日志oat路径类型不安全：$ui_oat"; exit 1;
        }
    fi
    ui_selected+=("$ui_index")
done
if (( ${#ui_selected[@]} == 0 )); then
    std_print "UI日志：无当前目标，已跳过"
    exit 0
fi
# Framework is bootclasspath. The existing enclosing boot-artifact cleanup must
# own its boot*.art/oat/vdex lifecycle, not this call-site patch.
if [[ " ${ui_selected[*]} " == *" 0 "* && "${UI_LOG_BOOT_ARTIFACT_CLEANUP:-}" != enclosing_pipeline ]]; then
    err_print "framework.jar 接入需 UI_LOG_BOOT_ARTIFACT_CLEANUP=enclosing_pipeline，调用方承担现有bootclasspath产物清理"
    exit 1
fi
if [[ " ${ui_selected[*]} " == *" 0 "* ]] && ! declare -F ui_log_boot_artifact_cleanup >/dev/null; then
    err_print "framework.jar 接入需调用方提供真实 ui_log_boot_artifact_cleanup preflight/cleanup 函数"
    exit 1
fi
for ui_index in "${ui_selected[@]}"; do
    check_file_exists "$(get_part_contexts_path "${ui_parts[$ui_index]}")"
    check_file_exists "$(get_part_fsconfig_path "${ui_parts[$ui_index]}")"
    ui_target="$project_dir/${ui_parts[$ui_index]}/${ui_paths[$ui_index]}"
    ui_stale=()
    for ui_suffix in .fsv_meta .prof .prof.fsv_meta .bprof .bprof.fsv_meta; do
        ui_stale+=("$ui_target$ui_suffix")
    done
    if [[ "${ui_parts[$ui_index]}" == system_ext ]]; then ui_stale+=("${ui_target%/*}/oat"); fi
    ui_meta_lock=""
    case "${ui_parts[$ui_index]}" in
        system_ext) ui_meta_lock="${OP13_REPAIR_META_LOCK_SYSTEM_EXT:-}" ;;
        system) ui_meta_lock="${OP13_REPAIR_META_LOCK_SYSTEM:-}" ;;
    esac
    if [[ -n "$ui_meta_lock" ]]; then
        (
            flock -x 8
            python3 "$ui_module/preflight.py" "$project_dir" "$ui_port" \
                "$(get_part_contexts_path "${ui_parts[$ui_index]}")" "$(get_part_fsconfig_path "${ui_parts[$ui_index]}")" "${ui_stale[@]}"
        ) 8<> "$ui_meta_lock"
    else
        python3 "$ui_module/preflight.py" "$project_dir" "$ui_port" \
            "$(get_part_contexts_path "${ui_parts[$ui_index]}")" "$(get_part_fsconfig_path "${ui_parts[$ui_index]}")" "${ui_stale[@]}"
    fi
done
check_partition_metadata_tool >/dev/null
[[ -n "${OP13_RUNTIME_RECORD_DIR:-}" ]] || { err_print "需持久OP13_RUNTIME_RECORD_DIR记录构建证据"; exit 1; }
python3 - "$ui_module" "$project_dir" "$ui_port" "${TMPDIR:-/tmp}" "$OP13_RUNTIME_RECORD_DIR" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from preflight import prepare_record
try:
    prepare_record(*map(Path, sys.argv[2:]), create=False)
except (OSError, ValueError) as error:
    raise SystemExit('UI record preflight: ' + str(error))
PY
if [[ " ${ui_selected[*]} " == *" 0 "* ]]; then
    ui_log_boot_artifact_cleanup preflight "$project_dir" "$OP13_RUNTIME_RECORD_DIR"
fi
python3 - "$ui_module" "$project_dir" "$ui_port" "${TMPDIR:-/tmp}" "$OP13_RUNTIME_RECORD_DIR" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from preflight import prepare_record
try:
    prepare_record(*map(Path, sys.argv[2:]))
except (OSError, ValueError) as error:
    raise SystemExit('UI record creation: ' + str(error))
PY
ui_work=$(mktemp -d "${TMPDIR:-/tmp}/ui-log-patch.XXXXXX")
# shellcheck disable=SC2317 # Called indirectly by the EXIT trap in this subshell.
ui_cleanup() { find "$ui_work" -depth -delete; }
trap ui_cleanup EXIT
ui_record=$OP13_RUNTIME_RECORD_DIR
export UI_LOG_PROTECTED_PROJECT="$project_dir"
# All builds and reopened checks complete before writing the first target.
for ui_index in "${ui_selected[@]}"; do
    ui_target="$project_dir/${ui_parts[$ui_index]}/${ui_paths[$ui_index]}"
    bash "$ui_module/build_archive.sh" "$ui_port" "${ui_kinds[$ui_index]}" "$ui_target" \
        "$ui_work/${ui_kinds[$ui_index]}.archive" "$ui_work/${ui_kinds[$ui_index]}" "$ui_record/${ui_kinds[$ui_index]}"
done
if [[ " ${ui_selected[*]} " == *" 0 "* && -s "$ui_record/framework/first/changed.entries" ]]; then
    ui_log_boot_artifact_cleanup cleanup "$project_dir" "$ui_record"
fi
for ui_index in "${ui_selected[@]}"; do
    ui_part=${ui_parts[$ui_index]}
    ui_relative=${ui_paths[$ui_index]}
    ui_target="$project_dir/$ui_part/$ui_relative"
    if [[ ! -s "$ui_record/${ui_kinds[$ui_index]}/first/changed.entries" ]]; then
        continue
    fi
    ui_meta_lock=""
    case "$ui_part" in
        system_ext) ui_meta_lock="${OP13_REPAIR_META_LOCK_SYSTEM_EXT:-}" ;;
        system) ui_meta_lock="${OP13_REPAIR_META_LOCK_SYSTEM:-}" ;;
    esac
    if [[ -n "$ui_meta_lock" ]]; then
        (
            flock -x 8
            replace_file_if_different "$ui_work/${ui_kinds[$ui_index]}.archive" "$ui_target"
            for ui_suffix in .fsv_meta .prof .prof.fsv_meta .bprof .bprof.fsv_meta; do
                remove_path_if_exists "$ui_target$ui_suffix"
                remove_part_metadata_prefix "$ui_part" "$ui_relative$ui_suffix"
            done
            if [[ "$ui_part" == system_ext ]]; then
                ui_oat="${ui_relative%/*}/oat"
                remove_path_if_exists "$project_dir/$ui_part/$ui_oat"
                remove_part_metadata_prefix "$ui_part" "$ui_oat"
            fi
        ) 8<> "$ui_meta_lock"
    else
        replace_file_if_different "$ui_work/${ui_kinds[$ui_index]}.archive" "$ui_target"
        for ui_suffix in .fsv_meta .prof .prof.fsv_meta .bprof .bprof.fsv_meta; do
            remove_path_if_exists "$ui_target$ui_suffix"
            remove_part_metadata_prefix "$ui_part" "$ui_relative$ui_suffix"
        done
        if [[ "$ui_part" == system_ext ]]; then
            ui_oat="${ui_relative%/*}/oat"
            remove_path_if_exists "$project_dir/$ui_part/$ui_oat"
            remove_part_metadata_prefix "$ui_part" "$ui_oat"
        fi
    fi
done
std_print "UI日志精确补丁完成；运行时效果仍需设备验证"

)
