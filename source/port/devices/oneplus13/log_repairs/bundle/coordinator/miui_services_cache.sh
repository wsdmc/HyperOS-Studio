#!/usr/bin/env bash
# Source after tools.sh; share one precise lifecycle between Mimd and SLA.
miui_services_cache() (
    set -euo pipefail
    local cache_phase=${1:?} cache_record=${2:-}
    local cache_helper cache_paths cache_relative
    cache_helper=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
    # shellcheck disable=SC2154 # Current tools.sh owns project_dir and port_dir.
    local -a cache_args=("$project_dir" "$port_dir" "$(get_part_contexts_path system_ext)" "$(get_part_fsconfig_path system_ext)")
    check_partition_metadata_tool >/dev/null
    if [[ -n "${OP13_REPAIR_META_LOCK_SYSTEM_EXT:-}" ]]; then
        exec 8<> "$OP13_REPAIR_META_LOCK_SYSTEM_EXT"
        flock -x 8
    fi
    case "$cache_phase" in
        preflight)
            python3 -B "$cache_helper/miui_services_cache.py" "${cache_args[@]}" >/dev/null
            ;;
        cleanup)
            [[ -d "$cache_record" && ! -L "$cache_record" ]] || { err_print 'miui-services缓存记录目录缺失'; exit 1; }
            cache_paths=$(mktemp "${TMPDIR:-/tmp}/miui-services-cache.XXXXXX")
            trap 'rm -f -- "$cache_paths"' EXIT
            python3 -B "$cache_helper/miui_services_cache.py" "${cache_args[@]}" --record "$cache_record/miui-services-cache.json" > "$cache_paths"
            while IFS= read -r cache_relative; do
                cache_relative="${cache_relative%$'\r'}"
                # shellcheck disable=SC2154 # Fixed validated helper emits only system_ext-relative members.
                remove_path_if_exists "$project_dir/system_ext/$cache_relative"
                remove_part_metadata_prefix system_ext "$cache_relative"
            done < "$cache_paths"
            ;;
        *) err_print 'miui-services缓存阶段未知'; exit 2 ;;
    esac
)
