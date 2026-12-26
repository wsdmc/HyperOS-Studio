#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
interconnect_module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
: "${INTERCONNECT_RECORD:?指定本次 MiShare 合并构建记录目录}"
# project_dir and port_dir are provided by the existing tools environment.
# shellcheck disable=SC2154
interconnect_target="$project_dir/product/priv-app/MIShare/MIShare.apk"
if [[ ! -e "$interconnect_target" && ! -L "$interconnect_target" ]]; then
    warn_print "MIShare.apk 不存在，跳过秒享修复"
else
    if [[ ! -f "$interconnect_target" || -L "$interconnect_target" ]]; then
        err_print "MIShare.apk 必须为普通文件"
        exit 1
    fi
    check_file_exists "$(get_part_contexts_path product)"
    check_file_exists "$(get_part_fsconfig_path product)"
    check_partition_metadata_tool >/dev/null
    # shellcheck disable=SC2154 # project_dir/port_dir come from init_port_env above.
    interconnect_publish_args=(--project "$project_dir" --target product/priv-app/MIShare/MIShare.apk
        --contexts "$(get_part_contexts_path product)" --fsconfig "$(get_part_fsconfig_path product)" --port "$port_dir")
    if [[ -n "${OP13_REPAIR_META_LOCK_PRODUCT:-}" ]]; then
        (
            flock -x 8
            python3 -B "$interconnect_module_dir/publish.py" --preflight "${interconnect_publish_args[@]}" --record "$INTERCONNECT_RECORD.preflight"
        ) 8<> "$OP13_REPAIR_META_LOCK_PRODUCT"
    else
        python3 -B "$interconnect_module_dir/publish.py" --preflight "${interconnect_publish_args[@]}" --record "$INTERCONNECT_RECORD.preflight"
    fi
    interconnect_build_command=(python3 -B "$interconnect_module_dir/build.py")
    if [[ -n "${INTERCONNECT_HEAVY_RUNNER:-}" ]]; then
        check_file_exists "$INTERCONNECT_HEAVY_RUNNER"
        interconnect_build_command=(bash "$INTERCONNECT_HEAVY_RUNNER" "${interconnect_build_command[@]}")
    fi
    std_print "合并 Wi-Fi 分享图标和 MiTouch 能力修复"
    # shellcheck disable=SC2154
    "${interconnect_build_command[@]}" --port "$port_dir" --source "$interconnect_target" --output "$INTERCONNECT_RECORD"
    if [[ -n "${OP13_REPAIR_META_LOCK_PRODUCT:-}" ]]; then
        (
            flock -x 8
            python3 -B "$interconnect_module_dir/publish.py" --prepare "${interconnect_publish_args[@]}" \
                --candidate "$INTERCONNECT_RECORD/MIShare.apk" --changed-entries "$INTERCONNECT_RECORD/session/changed.entries" --record "$INTERCONNECT_RECORD/publish"
            # shellcheck disable=SC1091 # Generated only after current paths and staged metadata validate.
            source "$INTERCONNECT_RECORD/publish/commit.sh"
        ) 8<> "$OP13_REPAIR_META_LOCK_PRODUCT"
    else
        python3 -B "$interconnect_module_dir/publish.py" --prepare "${interconnect_publish_args[@]}" \
            --candidate "$INTERCONNECT_RECORD/MIShare.apk" --changed-entries "$INTERCONNECT_RECORD/session/changed.entries" --record "$INTERCONNECT_RECORD/publish"
        # shellcheck disable=SC1091 # Generated only after current paths and staged metadata validate.
        source "$INTERCONNECT_RECORD/publish/commit.sh"
    fi
    std_print "秒享合并修复已写入指定工程"
fi
