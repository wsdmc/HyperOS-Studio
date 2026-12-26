#!/usr/bin/env bash
set -euo pipefail
_bs='\'; _fs='/'
module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]//"$_bs"/"$_fs"}")" && pwd -P)"
# shellcheck disable=SC1091 # Shared utilities resolved from the module path.
source "$module_dir/../../../tools/tools.sh"
module_dir="$(_port_pwd_p "$module_dir")"
init_port_env "${1:-}"
# shellcheck disable=SC2154 # Initialized by init_port_env.
system_root="$project_dir/system/system"
pack_contexts="$(get_part_contexts_path system)"
fsconfig="$(get_part_fsconfig_path system)"
runtime_contexts="$system_root/etc/selinux/plat_file_contexts"
record="${OP13_FIXKO_RECORD_DIR:-$module_dir/records/latest}"
files=(fixko/op13_fod_bridge.ko fixko/op13_ltpo_restore.ko fixko/load.sh etc/init/op13_fixko.rc)
check_part_exists system
if [[ ! -d "$system_root" ]]; then
    err_print "Missing system/system tree: $system_root"
    exit 1
fi
for file in "${files[@]}"; do
    check_file_exists "$module_dir/prebuilt/system/system/$file"
    if [[ -e "$system_root/$file" && ! -f "$system_root/$file" ]] || \
       [[ "$(realpath -m -- "$system_root/$file")" != "$system_root/$file" ]]; then
        err_print "Unsafe KO loader destination: $system_root/$file"
        exit 1
    fi
done
for metadata in "$pack_contexts" "$fsconfig" "$runtime_contexts"; do
    check_file_exists "$metadata"
    if [[ -L "$metadata" ]]; then
        err_print "Metadata must not be a symlink: $metadata"
        exit 1
    fi
done
check_file_exists "$module_dir/config/loader.cil"
# Validate every merge before the first project write; no rollback copies.
PYTHONDONTWRITEBYTECODE=1 python3 - "$module_dir" "$pack_contexts" "$fsconfig" "$runtime_contexts" <<'PY'
import sys
from pathlib import Path
module = Path(sys.argv[1])
sys.path.insert(0, str(module.parents[2] / "tools"))
from partition_metadata import merge_metadata, normalize_lines_for_write, read_lines
for kind, patch, target in zip(
    ("contexts", "fsconfig", "contexts"),
    ("pack_contexts", "fsconfig", "runtime_contexts"),
    sys.argv[2:],
):
    path = Path(target)
    normalize_lines_for_write(path, merge_metadata(
        read_lines(module / "config" / patch), read_lines(path), kind), kind)
PY
mkdir -p -- "$record"
for file in "${files[@]}"; do
    mkdir -p -- "$(dirname -- "$system_root/$file")"
    replace_file_if_different "$module_dir/prebuilt/system/system/$file" "$system_root/$file"
done
python3 "$module_dir/../../../tools/partition_metadata.py" merge --kind contexts --patch "$module_dir/config/pack_contexts" --target "$pack_contexts"
python3 "$module_dir/../../../tools/partition_metadata.py" merge --kind fsconfig --patch "$module_dir/config/fsconfig" --target "$fsconfig"
python3 "$module_dir/../../../tools/partition_metadata.py" merge --kind contexts --patch "$module_dir/config/runtime_contexts" --target "$runtime_contexts"
# Root integration merges this precise fragment with the other native changes,
# then performs the final Xiaomi secilc normal/debug compile before packing.
cp -- "$module_dir/config/loader.cil" "$record/loader.cil"
std_print "已安装/system/fixko下FOD→LTPO唯一加载器；仅boot_completed后启动，LTPO min=60"
std_print "策略片段：$record/loader.cil；必须进入最终小米secilc编译"
