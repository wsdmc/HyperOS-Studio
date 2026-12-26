#!/bin/bash
set -euo pipefail

init_port_env "${1:-}"

std_print "禁用小米 8 Elite 的 Vulkan 特性（不禁用可能卡在首屏）"
std_print

# project_dir 由 tools.sh 的 init_port_env 设置。
# shellcheck disable=SC2154
prop_key="persist.sys.enhance_vkpipelinecache.enable"
prop_relatives=(
	"product/etc/build.prop"
	"product/build.prop"
	"system/system/build.prop"
	"system/build.prop"
	"system/mi_ext/etc/build.prop"
	"system/system/mi_ext/etc/build.prop"
	"system_ext/etc/build.prop"
	"system_ext/build.prop"
	"mi_ext/etc/build.prop"
	"mi_ext/product/etc/build.prop"
	"mi_ext/system_ext/etc/build.prop"
	"mi_ext/system/etc/build.prop"
	"mi_product/etc/build.prop"
)

checked_props=0
disabled_props=0
already_disabled_props=0

for rel_prop in "${prop_relatives[@]}"; do
	prop_file="$project_dir/$rel_prop"
	if [[ -L "$prop_file" ]]; then
		err_print "不支持直接修改符号链接：$prop_file"
		exit 1
	elif [[ ! -e "$prop_file" ]]; then
		continue
	elif [[ ! -f "$prop_file" ]]; then
		err_print "属性目标不是普通文件：$prop_file"
		exit 1
	fi
	checked_props=$((checked_props + 1))
	if grep -Eq '^[[:space:]]*persist\.sys\.enhance_vkpipelinecache\.enable[[:space:]]*=' "$prop_file"; then
		comment_prop "$prop_file" "$prop_key"
		std_print "已禁用 $rel_prop 中的 $prop_key"
		disabled_props=$((disabled_props + 1))
	elif grep -Eq '^[[:space:]]*#[[:space:]]*persist\.sys\.enhance_vkpipelinecache\.enable[[:space:]]*=' "$prop_file"; then
		skip_print "$rel_prop 中的 $prop_key 已禁用"
		already_disabled_props=$((already_disabled_props + 1))
	fi
done

if (( checked_props == 0 )); then
	warn_print "属性目标不存在，跳过：$prop_key"
elif (( disabled_props == 0 && already_disabled_props == 0 )); then
	warn_print "属性不存在，跳过：$prop_key"
fi

cleanup_pipeline_infos() {
	local part_name="$1"
	local rel_dir="$2"
	local part_dir="$project_dir/$part_name"
	local target_dir="$part_dir/$rel_dir"
	local contexts_file
	local fsconfig_file

	if [[ -L "$part_dir" ]]; then
		err_print "分区目录不能是符号链接：$part_dir"
		exit 1
	fi
	if [[ ! -d "$part_dir" ]]; then
		return 0
	fi
	contexts_file="$(get_part_contexts_path "$part_name")"
	fsconfig_file="$(get_part_fsconfig_path "$part_name")"
	if [[ -e "$target_dir" || -L "$target_dir" ]]; then
		check_file_exists "$contexts_file"
		check_file_exists "$fsconfig_file"
		check_partition_metadata_tool >/dev/null
		remove_path_if_exists "$target_dir"
		remove_part_metadata_prefix "$part_name" "$rel_dir"
	elif [[ -f "$contexts_file" && -f "$fsconfig_file" ]]; then
		check_partition_metadata_tool >/dev/null
		remove_path_if_exists "$target_dir"
		remove_part_metadata_prefix "$part_name" "$rel_dir"
	else
		skip_print "路径不存在：$part_name/$rel_dir"
	fi
}

cleanup_pipeline_infos product etc/pipeline_infos
cleanup_pipeline_infos mi_ext product/etc/pipeline_infos

std_print "处理完成"
