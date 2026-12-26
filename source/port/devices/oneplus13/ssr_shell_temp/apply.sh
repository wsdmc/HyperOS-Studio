#!/bin/bash
set -euo pipefail
init_port_env "${1:-}"
module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck disable=SC2154
check_part_exists vendor

prebuilt_bin="$module_dir/prebuilt/vendor/bin/op13_shell_tempd"
if [[ ! -f "$prebuilt_bin" ]]; then
    bash "$module_dir/build.sh"
fi

contexts="$(get_part_contexts_path vendor)"
fsconfig="$(get_part_fsconfig_path vendor)"
check_file_exists "$prebuilt_bin"
check_file_exists "$module_dir/config/init.op13_ssr_chg.rc"
check_file_exists "$contexts"
check_file_exists "$fsconfig"

load_selinux_bundle_manifest "$module_dir/config/selinux_bundle.tsv" "$module_dir"

replace_file_if_different "$prebuilt_bin" "$project_dir/vendor/bin/op13_shell_tempd"
chmod 0755 -- "$project_dir/vendor/bin/op13_shell_tempd"
replace_file_if_different "$module_dir/config/init.op13_ssr_chg.rc" "$project_dir/vendor/etc/init/init.op13_ssr_chg.rc"
chmod 0644 -- "$project_dir/vendor/etc/init/init.op13_ssr_chg.rc"

merge_contexts_file "$module_dir/config/vendor_file_contexts" "$contexts"
merge_fsconfig_file "$module_dir/config/vendor_fsconfig" "$fsconfig"
if [[ -f "$project_dir/vendor/etc/selinux/vendor_file_contexts" ]]; then
    merge_contexts_file "$module_dir/config/vendor_file_contexts" "$project_dir/vendor/etc/selinux/vendor_file_contexts"
fi

check_selinux_bundle_requirements "$project_dir"
if [[ "$SELINUX_BUNDLE_ACTIVE" != true ]]; then
    err_print "op13_ssr_shell_temp SELinux bundle 未激活"
    exit 1
fi

std_print "已安装一加 13 全子系统 SSR 防崩、开机后 oplus_chg_v2 -524 静音与 0 耗电 PPS shell-temp (-2℃) 守护服务"
