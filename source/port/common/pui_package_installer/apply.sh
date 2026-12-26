#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"

installer_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
installer_source="$installer_module/assets/PackageInstaller.apk"
# shellcheck disable=SC2154 # project_dir is initialized by tools.sh.
installer_target="$project_dir/system/system/priv-app/PackageInstaller/PackageInstaller.apk"
if [[ ! -e "$installer_target" && ! -L "$installer_target" ]]; then
    warn_print '缺少 system 安装器目标；保留 product 安装器，跳过 PUI 替换'
    exit 0
fi
for installer_path in "$installer_source" "$installer_target"; do
    if [[ ! -f "$installer_path" || -L "$installer_path" || "$(realpath -e -- "$installer_path")" != "$installer_path" ]]; then
        err_print "安装器必须为普通文件且不得经过符号链接：$installer_path"
        exit 1
    fi
done
for installer_part in system product; do
    check_file_exists "$(get_part_contexts_path "$installer_part")"
    check_file_exists "$(get_part_fsconfig_path "$installer_part")"
done
check_partition_metadata_tool >/dev/null
installer_work=$(mktemp -d "${TMPDIR:-/tmp}/pui-installer.XXXXXX")
cleanup_installer() {
    [[ ! -d "$installer_work" ]] || find "$installer_work" -depth -delete
}
trap cleanup_installer EXIT
# Stage all permission edits and validate paths before replacing the APK.
PYTHONDONTWRITEBYTECODE=1 python3 "$installer_module/prepare.py" \
    --project "$project_dir" --payload "$installer_source" --output "$installer_work"
cp -- "$installer_source" "$installer_work/PackageInstaller.apk"
cp --attributes-only --preserve=all -- "$installer_target" "$installer_work/PackageInstaller.apk"
replace_file_if_different "$installer_work/PackageInstaller.apk" "$installer_target"
while IFS= read -r installer_relative; do
    installer_relative="${installer_relative%$'\r'}"
    [[ -n "$installer_relative" ]] || continue
    installer_permission_target="$project_dir/$installer_relative"
    installer_permission_source="$installer_work/files/$installer_relative"
    if [[ -f "$installer_permission_target" ]]; then
        cp --attributes-only --preserve=all -- "$installer_permission_target" "$installer_permission_source"
    else
        chmod 0644 -- "$installer_permission_source"
    fi
    replace_file_if_different "$installer_permission_source" "$installer_permission_target"
done < "$installer_work/permission-files.txt"
installer_permission_relative='system/etc/permissions/privapp-permissions-pui-installer.xml'
ensure_part_fsconfig_entry system "$installer_permission_relative" 0 0 0644
printf '/system/system/etc/permissions/privapp-permissions-pui-installer\\.xml u:object_r:system_file:s0\n' > "$installer_work/contexts"
merge_contexts_file "$installer_work/contexts" "$(get_part_contexts_path system)"
while IFS= read -r installer_relative; do
    installer_relative="${installer_relative%$'\r'}"
    [[ -n "$installer_relative" ]] || continue
    installer_part=${installer_relative%%/*}
    remove_path_if_exists "$project_dir/$installer_relative"
    remove_part_metadata_prefix "$installer_part" "${installer_relative#*/}"
done < "$installer_work/removals.txt"
std_print 'PUI 安装器已内置 system，包名 com.miui.packageinstaller；product 重复安装器和旧 OAT 已清理'
