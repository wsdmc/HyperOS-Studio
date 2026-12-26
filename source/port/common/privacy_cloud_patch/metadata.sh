#!/usr/bin/env bash
# Exact companion paths only; use the framework's metadata profile and removal APIs.
set -euo pipefail
if (( $# != 5 )); then
    printf 'Usage: metadata.sh PORT PROJECT preflight|apply REMOVAL_LIST INVENTORY_JSON\n' >&2
    exit 2
fi
privacy_port=$1
privacy_project=$2
privacy_action=$3
privacy_removals=$4
privacy_inventory=$5
privacy_plugin=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ "$privacy_action" == preflight || "$privacy_action" == apply ]] || exit 2
# shellcheck disable=SC1091 # The caller supplies the current framework root.
source "$privacy_port/tools/tools.sh"
init_port_env "$privacy_project"
declare -a privacy_paths=()
while IFS= read -r privacy_relative; do
    [[ -n "$privacy_relative" ]] || continue
    _is_safe_relative_path "$privacy_relative" || exit 2
    privacy_part=${privacy_relative%%/*}
    case "$privacy_part" in product|system|system_ext) ;; *) exit 2 ;; esac
    privacy_contexts=$(get_part_contexts_path "$privacy_part")
    privacy_fsconfig=$(get_part_fsconfig_path "$privacy_part")
    [[ -f "$privacy_contexts" && ! -L "$privacy_contexts" && -f "$privacy_fsconfig" && ! -L "$privacy_fsconfig" ]] || {
        err_print "隐私补丁伴随文件清理缺少有效 metadata：$privacy_part"
        exit 2
    }
    privacy_paths+=("$privacy_relative")
done < "$privacy_removals"
if [[ "$privacy_action" == apply ]]; then
    for privacy_relative in "${privacy_paths[@]}"; do
        privacy_part=${privacy_relative%%/*}
        PYTHONDONTWRITEBYTECODE=1 python3 "$privacy_plugin/check_companion.py" \
            "$privacy_project" "$privacy_inventory" "$privacy_relative"
        remove_path_if_exists "$privacy_project/$privacy_relative"
        remove_part_metadata_prefix "$privacy_part" "${privacy_relative#*/}"
    done
fi
