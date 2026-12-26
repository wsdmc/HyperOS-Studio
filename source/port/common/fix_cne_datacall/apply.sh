#!/bin/bash
set -euo pipefail

init_port_env "${1:-}"
module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=../../tools/apk_patcher.sh
# shellcheck disable=SC1091
source "$port_dir/tools/apk_patcher.sh"

# Dynamically discover CneApp.apk across vendor / system_ext without hardcoding a single slot.
declare -a cne_candidates=(
    "vendor:app/CneApp/CneApp.apk"
    "vendor:priv-app/CneApp/CneApp.apk"
    "system_ext:app/CneApp/CneApp.apk"
    "system_ext:priv-app/CneApp/CneApp.apk"
)

patched_count=0
for entry in "${cne_candidates[@]}"; do
    part="${entry%%:*}"
    rel_in_part="${entry#*:}"
    apk_path="$project_dir/$part/$rel_in_part"
    if [[ ! -f "$apk_path" ]]; then
        continue
    fi
    if [[ -L "$apk_path" ]]; then
        err_print "CneApp.apk 不能是符号链接：$apk_path"
        exit 1
    fi

    session_dir="$(mktemp -d "${TMPDIR:-/tmp}/op13-cne-patch.XXXXXX")"
    apk_patcher_open "$session_dir" "$apk_path" apk
    state="$(python3 -B "$module_dir/patch_cne_tracker.py" patch "$session_dir/decoded" --session "$session_dir")"
    apk_patcher_finalize
    rm -rf -- "$session_dir"

    # Clean stale preopt/verity companions and remove their metadata entries idempotently.
    app_dir_rel="$(dirname -- "$rel_in_part")"
    for sidecar in "$rel_in_part.prof" "$rel_in_part.bprof" "$rel_in_part.dm" "$rel_in_part.fsv_meta"; do
        if [[ -e "$project_dir/$part/$sidecar" ]]; then
            remove_path_if_exists "$project_dir/$part/$sidecar"
            remove_part_metadata_prefix "$part" "$sidecar"
        fi
    done
    if [[ -d "$project_dir/$part/$app_dir_rel/oat" ]]; then
        remove_path_if_exists "$project_dir/$part/$app_dir_rel/oat"
        remove_part_metadata_prefix "$part" "$app_dir_rel/oat"
    fi

    std_print "已动态修复 $part/$rel_in_part (.qtidataservices NetworkCallback 崩溃防护，原厂签名块保留): $state"
    patched_count=$((patched_count + 1))
done

if (( patched_count == 0 )); then
    warn_print "未发现 CneApp.apk，跳过 .qtidataservices 修复"
fi
