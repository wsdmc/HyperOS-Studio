#!/usr/bin/env bash
set -euo pipefail
_bs='\'; _fs='/'
module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]//"$_bs"/"$_fs"}")" && pwd -P)"
# shellcheck disable=SC1091 # Existing shared utilities resolved from this feature.
source "$module_dir/../../../tools/tools.sh"
module_dir="$(_port_pwd_p "$module_dir")"
init_port_env "${1:-}"
asset_root="$(realpath -e -- "${2:?需要本次 keylayout 产物目录}")"
# shellcheck disable=SC2154 # init_port_env supplies the canonical project root.
odm_root="$project_dir/odm"
pack_contexts="$(get_part_contexts_path odm)"
fsconfig="$(get_part_fsconfig_path odm)"
listing="$asset_root/metadata/keylayout-files.txt"
contexts_patch="$asset_root/metadata/odm.contexts.patch"
fsconfig_patch="$asset_root/metadata/odm.fsconfig.patch"
runtime_contexts=("$odm_root/etc/selinux/odm_file_contexts")
if [[ -e "$odm_root/etc/selinux/precompiled_file_contexts" ]]; then
    runtime_contexts+=("$odm_root/etc/selinux/precompiled_file_contexts")
fi
check_part_exists odm
for item in "$listing" "$contexts_patch" "$fsconfig_patch" "$pack_contexts" "$fsconfig" "${runtime_contexts[@]}"; do
    check_file_exists "$item"
    if [[ -L "$item" ]]; then
        err_print "三段键 keylayout 输入或 metadata 不能为符号链接：$item"
        exit 1
    fi
done
mapfile -t keylayout_names < "$listing"
if (( ${#keylayout_names[@]} == 0 )); then
    err_print "本次 keylayout 文件列表为空"
    exit 1
fi
declare -A seen_names=()
for name in "${keylayout_names[@]}"; do
    if [[ ! "$name" =~ ^[A-Za-z0-9_-]+\.kl$ || -n "${seen_names[$name]+present}" ]]; then
        err_print "keylayout 名称无效或重复：$name"
        exit 1
    fi
    seen_names["$name"]=1
    source_file="$asset_root/assets/odm/usr/keylayout/$name"
    target_file="$odm_root/usr/keylayout/$name"
    check_file_exists "$source_file"
    if [[ -L "$source_file" || -L "$target_file" || -d "$target_file" ||
          "$(realpath -m -- "$target_file")" != "$target_file" ]]; then
        err_print "keylayout 来源或目标路径不安全：$name"
        exit 1
    fi
done
# Exercise the shared merger before the first target write; no project snapshots.
PYTHONDONTWRITEBYTECODE=1 python3 - "$module_dir" "$contexts_patch" "$fsconfig_patch" "$pack_contexts" "$fsconfig" "${runtime_contexts[@]}" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0,str(Path(sys.argv[1]).parents[2]/'tools'))
from partition_metadata import merge_metadata, normalize_lines_for_write, read_lines
checks=[('contexts',sys.argv[2],sys.argv[4]),('fsconfig',sys.argv[3],sys.argv[5])]
checks += [('contexts',sys.argv[2],target) for target in sys.argv[6:]]
for kind,patch,target in checks:
    normalize_lines_for_write(Path(target),merge_metadata(read_lines(Path(patch)),read_lines(Path(target)),kind),kind)
PY
for name in "${keylayout_names[@]}"; do
    replace_file_if_different "$asset_root/assets/odm/usr/keylayout/$name" "$odm_root/usr/keylayout/$name"
    chmod 0644 -- "$odm_root/usr/keylayout/$name"
done
merge_contexts_file "$contexts_patch" "$pack_contexts"
merge_fsconfig_file "$fsconfig_patch" "$fsconfig"
for target in "${runtime_contexts[@]}"; do
    merge_contexts_file "$contexts_patch" "$target"
done
std_print "已安装当前触摸/三段键 keylayout（含厂商前缀名称），并合并 ODM 打包与运行时 metadata"
