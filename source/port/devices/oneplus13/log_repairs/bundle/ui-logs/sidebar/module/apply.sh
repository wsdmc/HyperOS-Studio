#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
sidebar_module_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck disable=SC2154 # Initialized by tools.sh/init_port_env.
sidebar_target="$project_dir/product/priv-app/MIUISecurityCenter/MIUISecurityCenter.apk"
if [[ -L "$sidebar_target" || ( -e "$sidebar_target" && ! -f "$sidebar_target" ) ]]; then
    err_print '安全中心目标不是普通文件'
    return 1
fi
if [[ ! -e "$sidebar_target" ]]; then
    warn_print '安全中心目标缺失，跳过侧栏生命周期补丁'
    return 0
fi
check_file_exists "$(get_part_contexts_path product)"
check_file_exists "$(get_part_fsconfig_path product)"
check_partition_metadata_tool >/dev/null
sidebar_stale=("$(dirname -- "$sidebar_target")/oat" "$sidebar_target.fsv_meta" "$sidebar_target.prof" "$sidebar_target.prof.fsv_meta" "$sidebar_target.bprof" "$sidebar_target.bprof.fsv_meta")
for sidebar_path in "${sidebar_stale[@]}"; do
    if [[ -L "$sidebar_path" ]]; then
        err_print "拒绝清理符号链接缓存：$sidebar_path"
        return 1
    fi
    if [[ -e "$sidebar_path" ]]; then
        if [[ "$sidebar_path" == */oat ]]; then
            [[ -d "$sidebar_path" ]] || { err_print 'oat缓存不是目录'; return 1; }
        else
            [[ -f "$sidebar_path" ]] || { err_print 'APK旁缓存不是普通文件'; return 1; }
        fi
    fi
done
# shellcheck disable=SC2154 # Initialized by tools.sh.
if [[ -n "${OP13_REPAIR_META_LOCK_PRODUCT:-}" ]]; then
    (
        flock -x 8
        PYTHONDONTWRITEBYTECODE=1 python3 "$sidebar_module_dir/preflight.py" \
            "$project_dir" "$_port_root_dir" "$(get_part_contexts_path product)" \
            "$(get_part_fsconfig_path product)" "${sidebar_stale[@]}"
    ) 8<> "$OP13_REPAIR_META_LOCK_PRODUCT"
else
    PYTHONDONTWRITEBYTECODE=1 python3 "$sidebar_module_dir/preflight.py" \
        "$project_dir" "$_port_root_dir" "$(get_part_contexts_path product)" \
        "$(get_part_fsconfig_path product)" "${sidebar_stale[@]}"
fi
toolchain_resolve_apktool
toolchain_resolve_zipalign
sidebar_record_root=${OP13_SIDEBAR_RECORD_DIR:-"$(dirname -- "$project_dir")/sidebar-record"}
mkdir -p -- "$sidebar_record_root"
sidebar_work=$(mktemp -d "$sidebar_record_root/build.XXXXXX")
# shellcheck disable=SC2154 # Both roots are initialized by tools.sh.
PYTHONDONTWRITEBYTECODE=1 python3 "$sidebar_module_dir/build.py" \
    --project "$project_dir" --port "$_port_root_dir" --record "$sidebar_work"
sidebar_action=$(PYTHONDONTWRITEBYTECODE=1 python3 "$sidebar_module_dir/publication.py" "$sidebar_work/result.json")
if [[ "$sidebar_action" == unchanged ]]; then
    skip_print '侧栏生命周期补丁已存在，保留APK、缓存及metadata'
    return 0
fi
if [[ "$sidebar_action" == publish && -f "$sidebar_work/MIUISecurityCenter.apk" ]]; then
    if [[ -n "${OP13_REPAIR_META_LOCK_PRODUCT:-}" ]]; then
        (
            flock -x 8
            chown --reference="$sidebar_target" -- "$sidebar_work/MIUISecurityCenter.apk"
            chmod --reference="$sidebar_target" -- "$sidebar_work/MIUISecurityCenter.apk"
            replace_file_if_different "$sidebar_work/MIUISecurityCenter.apk" "$sidebar_target"
            for sidebar_path in "${sidebar_stale[@]}"; do
                remove_path_if_exists "$sidebar_path"
                remove_part_metadata_prefix product "${sidebar_path#"$project_dir/product/"}"
            done
        ) 8<> "$OP13_REPAIR_META_LOCK_PRODUCT"
    else
        chown --reference="$sidebar_target" -- "$sidebar_work/MIUISecurityCenter.apk"
        chmod --reference="$sidebar_target" -- "$sidebar_work/MIUISecurityCenter.apk"
        replace_file_if_different "$sidebar_work/MIUISecurityCenter.apk" "$sidebar_target"
        for sidebar_path in "${sidebar_stale[@]}"; do
            remove_path_if_exists "$sidebar_path"
            remove_part_metadata_prefix product "${sidebar_path#"$project_dir/product/"}"
        done
    fi
    std_print '侧栏按实际窗口登记状态清理；原签名材料流程保留，真机待验证'
else
    err_print '侧栏构建未提供可发布产物'
    return 1
fi
