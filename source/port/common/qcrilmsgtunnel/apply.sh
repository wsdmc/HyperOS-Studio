#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"

qcril_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
qcril_payload="$qcril_module/assets/qcrilmsgtunnel"
# shellcheck disable=SC2154 # project_dir is initialized by tools.sh.
qcril_target="$project_dir/system_ext/priv-app/qcrilmsgtunnel"
for qcril_ancestor in "$project_dir/system_ext" "$project_dir/system_ext/priv-app" "$qcril_target"; do
    if [[ -L "$qcril_ancestor" || ( -e "$qcril_ancestor" && ! -d "$qcril_ancestor" ) ]]; then
        err_print "qcrilmsgtunnel 目标父目录类型错误：$qcril_ancestor"
        exit 1
    fi
done
if [[ "$(realpath -m -- "$qcril_target/qcrilmsgtunnel.apk")" != "$qcril_target/qcrilmsgtunnel.apk" ]]; then
    err_print 'qcrilmsgtunnel 目标不得经过符号链接'
    exit 1
fi
if [[ ! -e "$qcril_target/qcrilmsgtunnel.apk" && ! -L "$qcril_target/qcrilmsgtunnel.apk" ]]; then
    warn_print '缺少 system_ext 的 qcrilmsgtunnel.apk，跳过固定成品替换'
    exit 0
fi
check_part_exists system_ext
qcril_contexts=$(get_part_contexts_path system_ext)
qcril_fsconfig=$(get_part_fsconfig_path system_ext)
check_file_exists "$qcril_contexts"
check_file_exists "$qcril_fsconfig"
check_partition_metadata_tool >/dev/null
qcril_work=$(mktemp -d "${TMPDIR:-/tmp}/qcrilmsgtunnel.XXXXXX")
cleanup_qcril() {
    [[ ! -d "$qcril_work" ]] || find "$qcril_work" -depth -delete
}
trap cleanup_qcril EXIT

# Validate the complete source, target and metadata before touching the project.
PYTHONDONTWRITEBYTECODE=1 python3 "$qcril_module/prepare.py" \
    --project "$project_dir" --payload "$qcril_payload" --output "$qcril_work" \
    --contexts "$qcril_contexts" --fsconfig "$qcril_fsconfig" \
    --contexts-patch "$qcril_module/metadata/contexts" \
    --fsconfig-patch "$qcril_module/metadata/fsconfig"
cp -p -- "$qcril_contexts" "$qcril_work/contexts"
cp -p -- "$qcril_fsconfig" "$qcril_work/fsconfig"
remove_contexts_prefix "$qcril_work/contexts" /system_ext/priv-app/qcrilmsgtunnel
remove_fsconfig_prefix "$qcril_work/fsconfig" system_ext/priv-app/qcrilmsgtunnel
merge_contexts_file "$qcril_module/metadata/contexts" "$qcril_work/contexts"
merge_fsconfig_file "$qcril_module/metadata/fsconfig" "$qcril_work/fsconfig"

qcril_files=(qcrilmsgtunnel.apk oat/arm64/qcrilmsgtunnel.odex oat/arm64/qcrilmsgtunnel.vdex)
qcril_dirs=("$qcril_target" "$qcril_target/oat" "$qcril_target/oat/arm64")
for qcril_dir in "${qcril_dirs[@]}"; do
    mkdir -p -- "$qcril_dir"
    chmod 0755 -- "$qcril_dir"
done
for qcril_relative in "${qcril_files[@]}"; do
    replace_file_if_different "$qcril_payload/$qcril_relative" "$qcril_target/$qcril_relative"
    chmod 0644 -- "$qcril_target/$qcril_relative"
done
while IFS= read -r qcril_relative; do
    [[ -n "$qcril_relative" ]] || continue
    remove_path_if_exists "$qcril_target/$qcril_relative"
done < "$qcril_work/removals.txt"
replace_file_if_different "$qcril_work/contexts" "$qcril_contexts"
replace_file_if_different "$qcril_work/fsconfig" "$qcril_fsconfig"
std_print 'qcrilmsgtunnel 已替换为指定固定成品，完整保留 APK、ARM64 ODEX/VDEX 与原签名'
