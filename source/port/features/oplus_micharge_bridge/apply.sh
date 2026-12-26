#!/bin/bash
set -euo pipefail
init_port_env "${1:-}"
patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck disable=SC2154
target="$project_dir/odm"
contexts="$(get_part_contexts_path odm)"
fsconfig="$(get_part_fsconfig_path odm)"
for file in "$patcher_dir/prebuilt/odm/bin/hw/vendor.oplus.micharge-bridge" \
 "$target/lib64/vendor.oplus.hardware.charger-V12-ndk.so" "$contexts" "$fsconfig"; do
 check_file_exists "$file"
done
python3 "$patcher_dir/check_install.py" "$project_dir"
load_selinux_bundle_manifest "$patcher_dir/config/selinux_bundle.tsv" "$patcher_dir"
std_print "接入 Oplus → Xiaomi MiCharge 只读充电识别 HAL"
replace_file_if_different "$patcher_dir/prebuilt/odm/bin/hw/vendor.oplus.micharge-bridge" "$target/bin/hw/vendor.oplus.micharge-bridge"
replace_file_if_different "$patcher_dir/config/vendor.oplus.micharge-bridge.rc" "$target/etc/init/vendor.oplus.micharge-bridge.rc"
replace_file_if_different "$patcher_dir/config/vendor.oplus.micharge-bridge.xml" "$target/etc/vintf/manifest/vendor.oplus.micharge-bridge.xml"
merge_contexts_file "$patcher_dir/config/odm_contexts" "$contexts"
merge_fsconfig_file "$patcher_dir/config/odm_fsconfig" "$fsconfig"
merge_contexts_file "$patcher_dir/config/odm_contexts" "$target/etc/selinux/odm_file_contexts"
std_print "充电识别载荷已安装；需统一应用 framework patch 并编译附带 CIL 后打包"
