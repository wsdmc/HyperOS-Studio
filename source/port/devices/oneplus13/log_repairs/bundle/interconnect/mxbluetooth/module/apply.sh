#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
mxbluetooth_module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
: "${MXBLUETOOTH_RECORD:?入口须指定本次独立 MxBluetooth 构建记录目录}"
# project_dir/port_dir are injected by the existing tools.sh environment.
# shellcheck disable=SC2154
mxbluetooth_target="$project_dir/product/app/MiLinkOS4Cn/MiLinkOS4Cn.apk"
if [[ ! -e "$mxbluetooth_target" && ! -L "$mxbluetooth_target" ]]; then
    warn_print "MiLinkOS4Cn.apk 不存在，跳过耳机 SDK 生命周期修复"
else
    if [[ ! -f "$mxbluetooth_target" || -L "$mxbluetooth_target" ]]; then
        err_print "MiLinkOS4Cn.apk 必须为普通文件"
        exit 1
    fi
    check_file_exists "$(get_part_contexts_path product)"
    check_file_exists "$(get_part_fsconfig_path product)"
    check_partition_metadata_tool >/dev/null
    mxbluetooth_publish="$mxbluetooth_module_dir/../../module/publish.py"
    # shellcheck disable=SC2154
    mxbluetooth_publish_args=(
        --project "$project_dir"
        --target product/app/MiLinkOS4Cn/MiLinkOS4Cn.apk
        --contexts "$(get_part_contexts_path product)"
        --fsconfig "$(get_part_fsconfig_path product)"
        --port "$port_dir"
    )
    if [[ -n "${OP13_REPAIR_META_LOCK_PRODUCT:-}" ]]; then
        (
            flock -x 8
            python3 -B "$mxbluetooth_publish" --preflight "${mxbluetooth_publish_args[@]}" \
                --record "${MXBLUETOOTH_RECORD}.preflight" >/dev/null
        ) 8<> "$OP13_REPAIR_META_LOCK_PRODUCT"
    else
        python3 -B "$mxbluetooth_publish" --preflight "${mxbluetooth_publish_args[@]}" \
            --record "${MXBLUETOOTH_RECORD}.preflight" >/dev/null
    fi
    std_print "修复耳机 SDK 的独立连接归属与重复清理"
    # shellcheck disable=SC2154
    python3 -B "$mxbluetooth_module_dir/build.py" --port "$port_dir" --source "$mxbluetooth_target" --output "$MXBLUETOOTH_RECORD"
    if [[ -n "${OP13_REPAIR_META_LOCK_PRODUCT:-}" ]]; then
        (
            flock -x 8
            python3 -B "$mxbluetooth_publish" --prepare "${mxbluetooth_publish_args[@]}" \
                --candidate "$MXBLUETOOTH_RECORD/MiLinkOS4Cn.apk" \
                --changed-entries "$MXBLUETOOTH_RECORD/session/changed.entries" \
                --record "$MXBLUETOOTH_RECORD/publish" >/dev/null
            # shellcheck disable=SC1091
            source "$MXBLUETOOTH_RECORD/publish/commit.sh"
        ) 8<> "$OP13_REPAIR_META_LOCK_PRODUCT"
    else
        python3 -B "$mxbluetooth_publish" --prepare "${mxbluetooth_publish_args[@]}" \
            --candidate "$MXBLUETOOTH_RECORD/MiLinkOS4Cn.apk" \
            --changed-entries "$MXBLUETOOTH_RECORD/session/changed.entries" \
            --record "$MXBLUETOOTH_RECORD/publish" >/dev/null
        # shellcheck disable=SC1091
        source "$MXBLUETOOTH_RECORD/publish/commit.sh"
    fi
    std_print "耳机 SDK 候选已生成并写入指定工程"
fi
