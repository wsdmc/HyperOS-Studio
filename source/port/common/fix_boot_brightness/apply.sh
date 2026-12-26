#!/bin/bash
set -euo pipefail

patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
init_port_env "${1:-}"

std_print "保留一加 15 开机默认亮度"
std_print "只安装 135 nit 启动亮度 Overlay，不修改自动亮度曲线或 Display ID 映射"
std_print

check_part_exists product

# project_dir 由 tools.sh 的 init_port_env 设置。
# shellcheck disable=SC2154
product_contexts="$(get_part_contexts_path product)"
product_fsconfig="$(get_part_fsconfig_path product)"
contexts_patch="$patcher_dir/config/product_file_contexts"
fsconfig_patch="$patcher_dir/config/product_fsconfig"
overlay_source="$patcher_dir/prebuilt/product/overlay/OnePlus15BootBrightnessOverlay.apk"
overlay_checksum="$patcher_dir/config/boot_brightness_overlay.sha256"
# shellcheck disable=SC2154 # project_dir 由 init_port_env 注入。
overlay_target="$project_dir/product/overlay/OnePlus15BootBrightnessOverlay.apk"
legacy_auto_overlay_target="$project_dir/product/overlay/MiuiFrameworkResOverlay.apk"

for required_file in \
	"$product_contexts" \
	"$product_fsconfig" \
	"$contexts_patch" \
	"$fsconfig_patch" \
	"$overlay_source" \
	"$overlay_checksum"; do
	check_file_exists "$required_file"
done
for metadata_file in "$product_contexts" "$product_fsconfig" "$contexts_patch" "$fsconfig_patch"; do
	if [[ -L "$metadata_file" ]]; then
		err_print "启动亮度 metadata 不能是符号链接：$metadata_file"
		exit 1
	fi
done
if [[ -d "$overlay_target" ]]; then
	err_print "启动亮度 Overlay 目标不能是目录：$overlay_target"
	exit 1
fi
if [[ -L "$overlay_target" ]]; then
	err_print "启动亮度 Overlay 目标不能是符号链接：$overlay_target"
	exit 1
fi

if ! (cd -- "$patcher_dir" && sha256sum -c -- "$overlay_checksum"); then
	err_print "启动亮度 Overlay 校验失败"
	exit 1
fi

replace_file_if_different "$overlay_source" "$overlay_target"
merge_contexts_file "$contexts_patch" "$product_contexts"
merge_fsconfig_file "$fsconfig_patch" "$product_fsconfig"
remove_part_metadata_prefix product overlay/MiuiFrameworkResOverlay.apk
remove_path_if_exists "$legacy_auto_overlay_target"
std_print "✅ 已移除旧自动亮度曲线 Overlay（MiuiFrameworkResOverlay.apk）"
std_print "✅ 已保留 product/overlay/OnePlus15BootBrightnessOverlay.apk（135 nit）"
std_print "✅ 启动亮度 Overlay contexts/fsconfig 已同步"
std_print "处理完成"
