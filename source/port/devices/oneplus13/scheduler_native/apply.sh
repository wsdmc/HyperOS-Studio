#!/bin/bash
set -euo pipefail
init_port_env "${1:-}"
patcher_dir="$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]}")")"
# shellcheck disable=SC2154 # Supplied once by the framework's init_port_env.
record="${OP13_SCHEDULER_RECORD:-$(mktemp -d "$(get_config_path '.scheduler-native.XXXXXX')")}"
mkdir -p -- "$record"
for part in vendor system_ext product; do
    check_part_exists "$part"
    check_file_exists "$(get_part_contexts_path "$part")"
    check_file_exists "$(get_part_fsconfig_path "$part")"
done
std_print "准备原生 CPU/GPU/DDR 调度、模式和当前 APK/JAR 补丁"
# shellcheck disable=SC2154 # project_dir, port_dir, source feature are framework exports.
python3 "$patcher_dir/prepare.py" --project "$project_dir" --port "$port_dir" \
    --record "$record" --feature "${PORT_SOURCE_DEVICE_FEATURE_FILE:-}"
load_selinux_bundle_manifest "$patcher_dir/config/selinux_bundle.tsv" "$patcher_dir"
python3 "$patcher_dir/install_metadata.py" --project "$project_dir" --port "$port_dir" --record "$record" --check-only
while IFS=$'\t' read -r source relative mode _context; do
    source="${source%$'\r'}"
    relative="${relative%$'\r'}"
    mode="${mode%$'\r'}"
    [[ -n "$relative" ]] || continue
    target="$project_dir/$relative"
    existing_inode=""
    if [[ "${_port_is_msys_win:-false}" != true && -f "$target" && ! -L "$target" ]]; then
        existing_inode="$(stat -c '%u %g %a' -- "$target")"
    fi
    replace_file_if_different "$source" "$project_dir/$relative"
    if [[ "${_port_is_msys_win:-false}" != true ]]; then
        if [[ -n "$existing_inode" ]]; then
            read -r uid gid old_mode <<< "$existing_inode"
            chown "$uid:$gid" -- "$target"
            chmod "$old_mode" -- "$target"
        else
            chmod "$mode" -- "$target"
        fi
    fi
done < "$record/payload.tsv"
while IFS= read -r relative; do
    relative="${relative%$'\r'}"
    [[ -n "$relative" ]] || continue
    part=${relative%%/*}
    remove_path_if_exists "$project_dir/$relative"
    remove_part_metadata_prefix "$part" "${relative#*/}"
done < "$record/remove.txt"
# Use the framework metadata implementation for all inode/path merges.
python3 "$patcher_dir/install_metadata.py" --project "$project_dir" --port "$port_dir" --record "$record"
for part in vendor system_ext; do
    while IFS=$'\t' read -r key value; do
        key="${key%$'\r'}"
        value="${value%$'\r'}"
        [[ -n "$key" ]] || continue
        target="$project_dir/$part/build.prop"
        [[ -f "$target" ]] || target="$project_dir/$part/etc/build.prop"
        if [[ -f "$target" ]]; then
            ensure_prop "$target" "$key" "$value"
        else
            warn_print "缺少 $part build.prop，仅跳过属性 $key"
        fi
    done < <(python3 - "$patcher_dir/config/properties.json" "$part" <<'PY'
import json,sys
for k,v in json.load(open(sys.argv[1],encoding='utf-8'))[sys.argv[2]].items():print(k+'\t'+v)
PY
)
done
python3 "$patcher_dir/check_installed.py" --project "$project_dir" --record "$record"
std_print "原生调度载荷和属性已写入；SELinux 由框架 bundle + Maga 专用工具统一合并编译"
