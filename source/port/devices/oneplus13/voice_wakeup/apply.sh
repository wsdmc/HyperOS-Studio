#!/bin/bash
set -euo pipefail
init_port_env "${1:-}"
patcher_dir="$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]}")")"
export PYTHONDONTWRITEBYTECODE=1
for required_tool in python3 mktemp cp stat chmod dirname basename cmp mv rm mkdir realpath env awk; do
    command -v "$required_tool" >/dev/null 2>&1 || { err_print "缺少 $required_tool"; exit 1; }
done
if [[ "${_port_is_msys_win:-false}" != true ]]; then
    command -v chown >/dev/null 2>&1 || { err_print "缺少 chown"; exit 1; }
fi
# shellcheck disable=SC2154 # project_dir is the canonical framework project.
case "$(get_config_dir)/" in
    "$project_dir"/*/) ;;
    *) err_print "配置目录必须位于当前 ROM 工程内"; exit 1 ;;
esac

# shellcheck disable=SC2154 # config_profile is the framework-selected current profile.
if [[ -L "$project_dir/$config_profile" ]]; then
    err_print "配置目录不能是符号链接"
    exit 1
fi

staging_dir="$(mktemp -d "$(get_config_path '.voice-wakeup.XXXXXX')")"
cleanup() {
    if [[ -n "$staging_dir" && -d "$staging_dir" ]]; then
        remove_path_if_exists "$staging_dir"
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# shellcheck disable=SC2154 # project_dir and port_dir are framework exports.
python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir"
while IFS= read -r warning; do
    [[ -z "$warning" ]] || warn_print "$warning"
done < "$staging_dir/warnings.txt"

# Prepare property changes with the framework API on a temporary file first.
# Existing property targets are optional; malformed files are not silently used.
property_target=''
for relative in vendor/build.prop vendor/etc/build.prop; do
    target="$project_dir/$relative"
    if [[ -L "$target" || ( -e "$target" && ! -f "$target" ) ]]; then
        err_print "属性目标不是普通文件：$relative"
        exit 1
    fi
    if [[ -f "$target" ]]; then
        property_target="$relative"
        break
    fi
done
if [[ -n "$property_target" ]]; then
    # Reject symlinked parents before a public helper accesses the file.
    python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir" \
        --validate-property-path "$property_target"
    cp -a -- "$project_dir/$property_target" "$staging_dir/vendor-properties.prepared"
    while IFS=$'\t' read -r key value; do
        [[ -n "$key" ]] || continue
        ensure_prop "$staging_dir/vendor-properties.prepared" "$key" "$value"
    done < "$staging_dir/properties.tsv"
    if [[ "${_port_is_msys_win:-false}" == true ]]; then
        read -r uid gid mode < <(python3 - "$project_dir" "$property_target" <<'PY'
from pathlib import Path
import sys
project, rel = Path(sys.argv[1]), sys.argv[2]
part = rel.split('/', 1)[0]
for cand in (project / 'DNA_config' / f'{part}_fsconfig.txt', project / 'config' / f'{part}_fs_config'):
    if cand.is_file():
        for line in cand.read_text(encoding='utf-8', errors='replace').splitlines():
            f = line.split()
            if len(f) >= 4 and not f[0].startswith('#') and f[0].rstrip('/') == rel:
                print(f'{f[1]} {f[2]} {int(f[3], 8):04o}')
                raise SystemExit(0)
print('0 0 0644')
PY
)
    else
        read -r uid gid mode < <(stat -c '%u %g %a' -- "$project_dir/$property_target")
    fi
    uid="${uid%$'\r'}"
    gid="${gid%$'\r'}"
    mode="${mode%$'\r'}"
    printf '%s\t%s\t%s\t%s\t%s\n' "$staging_dir/vendor-properties.prepared" \
        "$property_target" "$uid" "$gid" "$mode" >> "$staging_dir/payload.tsv"
else
    warn_print "缺少 vendor build.prop，只跳过三个唤醒属性"
fi
python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir" \
    --finish-plan "$property_target"
declare -A active_parts=()
declare -a metadata_args=()
while IFS=$'\t' read -r _source relative _uid _gid _mode; do
    [[ -n "$relative" ]] || continue
    active_parts["${relative%%/*}"]=1
done < "$staging_dir/payload.tsv"
for part in product odm vendor; do
    [[ -n "${active_parts[$part]+present}" ]] || continue
    check_part_exists "$part"
    metadata_args+=(--profile "$part" "$(get_part_contexts_path "$part")" "$(get_part_fsconfig_path "$part")")
done
# shellcheck disable=SC2154 # port_dir is supplied by init_port_env.
python3 "$patcher_dir/metadata.py" --port "$port_dir" --project "$project_dir" \
    --staging "$staging_dir" "${metadata_args[@]}"
manifest_target="$(get_config_path 'voice-wakeup-manifest.json')"
if [[ -L "$manifest_target" || ( -e "$manifest_target" && ! -f "$manifest_target" ) ]]; then
    err_print "结果清单目标不是普通文件"
    exit 1
fi
python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir" \
    --validate-plan "$manifest_target"
# Exercise the required inode ownership/mode operations on prepared files before
# any ROM payload replacement; the common copy helper preserves these values.
while IFS=$'\t' read -r source _relative uid gid mode; do
    [[ -n "$source" ]] || continue
    if [[ "${_port_is_msys_win:-false}" != true ]]; then
        chown "$uid:$gid" -- "$source"
        chmod "$mode" -- "$source"
    fi
done < "$staging_dir/payload.tsv"
while IFS=$'\t' read -r source _target uid gid mode; do
    [[ -n "$source" ]] || continue
    if [[ "${_port_is_msys_win:-false}" != true ]]; then
        chown "$uid:$gid" -- "$source"
        chmod "$mode" -- "$source"
    fi
done < "$staging_dir/metadata.tsv"
if [[ "${_port_is_msys_win:-false}" != true && -f "$manifest_target" ]]; then
    chown --reference="$manifest_target" -- "$staging_dir/manifest.json"
    chmod --reference="$manifest_target" -- "$staging_dir/manifest.json"
fi

std_print "语音唤醒候选及分区 metadata 已准备，写入固定应用/模型和当前 ROM 修补结果"
while IFS=$'\t' read -r source relative uid gid mode; do
    [[ -n "$relative" ]] || continue
    target="$project_dir/$relative"
    # Final path validation happens before the common atomic replacement helper.
    python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir" \
        --validate-output "$relative"
    replace_file_if_different "$source" "$target"
    if [[ "${_port_is_msys_win:-false}" != true ]]; then
        chown "$uid:$gid" -- "$target"
        chmod "$mode" -- "$target"
    fi
done < "$staging_dir/payload.tsv"
while IFS= read -r relative; do
    [[ -n "$relative" ]] || continue
    python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir" \
        --validate-stale-output "$relative"
    remove_path_if_exists "$project_dir/$relative"
done < "$staging_dir/remove.tsv"
while IFS=$'\t' read -r source target uid gid mode; do
    source="${source%$'\r'}"
    target="${target%$'\r'}"
    uid="${uid%$'\r'}"
    gid="${gid%$'\r'}"
    mode="${mode%$'\r'}"
    [[ -n "$target" ]] || continue
    python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir" \
        --validate-metadata-target "$target"
    replace_file_if_different "$source" "$target"
    if [[ "${_port_is_msys_win:-false}" != true ]]; then
        chown "$uid:$gid" -- "$target"
        chmod "$mode" -- "$target"
    fi
done < "$staging_dir/metadata.tsv"
python3 "$patcher_dir/prepare.py" --project "$project_dir" --staging "$staging_dir" --mark-installed
replace_file_if_different "$staging_dir/manifest.json" "$manifest_target"
std_print "语音唤醒模块已写入；保留当前 ROM 的其余配置，结果记录于 $(basename -- "$manifest_target")"
