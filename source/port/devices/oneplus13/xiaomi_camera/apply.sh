#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
camera_module="$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]}")")"
export PYTHONDONTWRITEBYTECODE=1
for camera_tool in python3 mktemp cp chmod chown dirname basename cmp mv rm realpath; do
    command -v "$camera_tool" >/dev/null || { err_print "缺少 $camera_tool"; exit 1; }
done
# shellcheck disable=SC2154 # project_dir/config_profile/port_dir are framework exports.
if [[ -L "$project_dir/$config_profile" ]]; then
    err_print "配置目录不能是符号链接"
    exit 1
fi
# shellcheck disable=SC2154 # The framework owns project_dir.
case "$(get_config_dir)/" in
    "$project_dir"/*/) ;;
    *) err_print "配置目录必须位于当前工程"; exit 1 ;;
esac
camera_staging="$(mktemp -d "$(get_config_path '.xiaomi-camera.XXXXXX')")"
cleanup_camera() {
    if [[ -n "$camera_staging" && -d "$camera_staging" ]]; then
        remove_path_if_exists "$camera_staging"
    fi
}
trap cleanup_camera EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
camera_result="$(get_config_path 'xiaomi-camera-manifest.json')"
# shellcheck disable=SC2154 # Paths come from init_port_env and metadata helpers.
python3 "$camera_module/prepare.py" --project "$project_dir" --port "$port_dir" \
    --staging "$camera_staging" --contexts "$(get_part_contexts_path product)" \
    --fsconfig "$(get_part_fsconfig_path product)" --result "$camera_result"
IFS= read -r camera_operation < "$camera_staging/operation.txt"
if [[ "$camera_operation" == skip ]]; then
    warn_print "未找到 MiuiCamera.apk，跳过固定 r59 替换"
    replace_file_if_different "$camera_staging/manifest.json" "$camera_result"
    exit 0
fi
IFS= read -r camera_relative < "$camera_staging/target.txt"
camera_target="$project_dir/$camera_relative"
if [[ "$camera_operation" == replace ]]; then
    cp -- "$camera_module/assets/MiuiCamera.apk" "$camera_staging/candidate.apk"
    # Keep the existing APK inode attributes, including any supported xattrs.
    if [[ "${_port_is_msys_win:-false}" == true ]]; then
        touch -r "$camera_target" "$camera_staging/candidate.apk" 2>/dev/null || true
    else
        cp --attributes-only --preserve=all -- "$camera_target" "$camera_staging/candidate.apk"
    fi
fi
while IFS=$'\t' read -r camera_source camera_destination; do
    [[ -n "$camera_source" ]] || continue
    chown --reference="$camera_destination" -- "$camera_source"
    chmod --reference="$camera_destination" -- "$camera_source"
done < "$camera_staging/metadata.tsv"
if [[ -f "$camera_result" ]]; then
    chown --reference="$camera_result" -- "$camera_staging/manifest.json"
    chmod --reference="$camera_result" -- "$camera_staging/manifest.json"
fi
python3 "$camera_module/prepare.py" --project "$project_dir" --staging "$camera_staging" --validate
if [[ "$camera_operation" == replace ]]; then
    replace_file_if_different "$camera_staging/candidate.apk" "$camera_target"
fi
while IFS= read -r camera_stale; do
    [[ -n "$camera_stale" ]] || continue
    remove_path_if_exists "$project_dir/$camera_stale"
done < "$camera_staging/cleanup.txt"
while IFS=$'\t' read -r camera_source camera_destination; do
    [[ -n "$camera_source" ]] || continue
    replace_file_if_different "$camera_source" "$camera_destination"
done < "$camera_staging/metadata.tsv"
python3 "$camera_module/prepare.py" --project "$project_dir" --staging "$camera_staging" --mark-installed
replace_file_if_different "$camera_staging/manifest.json" "$camera_result"
std_print "小米相机 r59 已接入，旧编译缓存按白名单清理"
