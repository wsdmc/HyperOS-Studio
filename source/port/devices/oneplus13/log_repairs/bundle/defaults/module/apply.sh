#!/usr/bin/env bash
# Loaded by port_main/tools. Isolated subshell keeps caller state and traps intact.
(
    set -euo pipefail
    init_port_env "${1:-}" || exit $?
    defaults_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || exit $?
    defaults_work=$(mktemp -d "${TMPDIR:-/tmp}/op13-defaults.XXXXXX") || exit $?
    trap 'rm -rf -- "$defaults_work"' EXIT
    # shellcheck disable=SC2154 # project_dir/port_dir are assigned by init_port_env from loaded tools.
    defaults_args=(--project "$project_dir" --work "$defaults_work"
        --metadata-tool "$port_dir/tools/partition_metadata.py"
        --port "$port_dir" --log-tags "$defaults_module/log-tags.prop"
        --log-rc "$defaults_module/bt_trash_log_disable.rc")
    if [[ -n "${DEFAULTS_AAPT2:-}" ]]; then
        defaults_args+=(--aapt2 "$DEFAULTS_AAPT2")
    else
        toolchain_resolve_apktool || exit $?
        defaults_apktool=${PORT_TOOL_APKTOOL_COMMAND[-1]}
        if [[ "$defaults_apktool" != *.jar ]]; then
            err_print "当前 apktool 不是 JAR；请用 DEFAULTS_AAPT2 指定现有工具链的 aapt2"
            exit 1
        fi
        defaults_args+=(--apktool-jar "$defaults_apktool")
    fi
    for defaults_part in system system_ext product mi_ext mi_product; do
        defaults_contexts=$(get_part_contexts_path "$defaults_part") || exit $?
        defaults_fsconfig=$(get_part_fsconfig_path "$defaults_part") || exit $?
        defaults_args+=(--metadata "$defaults_part" "$defaults_contexts" "$defaults_fsconfig")
    done
    PYTHONDONTWRITEBYTECODE=1 python3 "$defaults_module/prepare.py" "${defaults_args[@]}" || exit $?
    if [[ -n "${DEFAULTS_RECORD_DIR:-}" ]]; then
        mkdir -p -- "$DEFAULTS_RECORD_DIR" || exit $?
        cp -- "$defaults_work/plan.json" "$DEFAULTS_RECORD_DIR/plan.json" || exit $?
    fi
    # All manifests, RC contents, paths and deletion metadata are validated above.
    while IFS=$'\t' read -r defaults_action defaults_path defaults_extra; do
        case "$defaults_action" in
            remove)
                remove_part_metadata_prefix "$defaults_path" "$defaults_extra" || exit $?
                remove_path_if_exists "$project_dir/$defaults_path/$defaults_extra" || exit $?
                ;;
            replace)
                replace_file_if_different "$defaults_extra" "$project_dir/$defaults_path" || exit $?
                ;;
            merge-contexts)
                merge_contexts_file "$defaults_extra" "$project_dir/$defaults_path" || exit $?
                ;;
            merge-fsconfig)
                merge_fsconfig_file "$defaults_extra" "$project_dir/$defaults_path" || exit $?
                ;;
            *) err_print "未知 defaults 操作：$defaults_action"; exit 1 ;;
        esac
    done < "$defaults_work/operations.tsv"
    if [[ -n "${DEFAULTS_RECORD_DIR:-}" ]]; then
        printf '{"status":"applied","device_tested":false}\n' > "$DEFAULTS_RECORD_DIR/result.json" || exit $?
    fi
    std_print "默认精简已完成：Daemon/qseelogd 处理及日志属性子步骤完成"
)
