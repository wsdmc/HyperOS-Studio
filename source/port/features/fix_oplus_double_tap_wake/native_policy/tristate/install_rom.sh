#!/usr/bin/env bash
set -euo pipefail
_bs='\'; _fs='/'
module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]//"$_bs"/"$_fs"}")" && pwd -P)"
# shellcheck disable=SC1091 # Shared port utilities.
source "$module_dir/../../../../tools/tools.sh"
module_dir="$(_port_pwd_p "$module_dir")"
init_port_env "${1:-}"
asset_root="$(realpath -e -- "${2:?需要本次动作桥构建目录}")"
# shellcheck disable=SC2154 # init_port_env supplies project_dir.
system_root="$project_dir/system/system"
pack_contexts="$(get_part_contexts_path system)"
fsconfig="$(get_part_fsconfig_path system)"
runtime_contexts=("$system_root/etc/selinux/plat_file_contexts")
for part in system/system system_ext product vendor odm; do
    if [[ -e "$project_dir/$part/etc/selinux/precompiled_file_contexts" ]]; then
        runtime_contexts+=("$project_dir/$part/etc/selinux/precompiled_file_contexts")
    fi
done
for source in "$asset_root/metadata/files.tsv" "$asset_root/metadata/system.contexts.patch" \
    "$asset_root/metadata/system.fsconfig.patch" "$asset_root/metadata/runtime.contexts.patch" \
    "$asset_root/actions-policy.cil" "$pack_contexts" "$fsconfig" "${runtime_contexts[@]}"; do
    check_file_exists "$source"
    [[ ! -L "$source" ]] || { err_print "动作桥输入/metadata 不能为符号链接：$source"; exit 1; }
done
check_part_exists system
while IFS=$'\t' read -r relative mode; do
    [[ "$relative" == system/system/* && "$relative" != *..* && "$relative" != *' '* && "$mode" =~ ^0(644|755)$ ]] || exit 1
    check_file_exists "$asset_root/assets/$relative"
    [[ ! -L "$asset_root/assets/$relative" && ! -L "$project_dir/$relative" && ! -d "$project_dir/$relative" &&
       "$(realpath -m -- "$project_dir/$relative")" == "$project_dir/$relative" ]] || exit 1
done < "$asset_root/metadata/files.tsv"
PYTHONDONTWRITEBYTECODE=1 python3 - "$module_dir" "$asset_root/metadata" "$pack_contexts" "$fsconfig" "${runtime_contexts[@]}" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0,str(Path(sys.argv[1]).parents[3]/'tools'))
from partition_metadata import merge_metadata,normalize_lines_for_write,read_lines
checks=[('contexts','system.contexts.patch',sys.argv[3]),('fsconfig','system.fsconfig.patch',sys.argv[4])]
checks += [('contexts','runtime.contexts.patch',target) for target in sys.argv[5:]]
for kind,patch,target in checks:
    normalize_lines_for_write(Path(target),merge_metadata(read_lines(Path(sys.argv[2])/patch),read_lines(Path(target)),kind),kind)
PY
while IFS=$'\t' read -r relative mode; do
    replace_file_if_different "$asset_root/assets/$relative" "$project_dir/$relative"
    chmod "$mode" -- "$project_dir/$relative"
done < "$asset_root/metadata/files.tsv"
merge_contexts_file "$asset_root/metadata/system.contexts.patch" "$pack_contexts"
merge_fsconfig_file "$asset_root/metadata/system.fsconfig.patch" "$fsconfig"
for target in "${runtime_contexts[@]}"; do
    merge_contexts_file "$asset_root/metadata/runtime.contexts.patch" "$target"
done
std_print "已安装原生三段键动作桥和 init；用户脚本首次启动创建到 /data/system/oplus-tristate"
std_print "actions-policy.cil 必须随既有 native-policy.cil 完成 Maga normal/debug 编译后再打包"
