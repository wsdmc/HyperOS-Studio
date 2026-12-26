#!/usr/bin/env bash
# All destinations supplied by stage.py are in its private scratch directory.
set -euo pipefail
port=$1
op=$2
shift 2
case "$op" in
    entries)
        source "$port/tools/apk_patcher.sh"
        SESSION_DIR=$1
        shift
        for entry in "$@"; do apk_patcher_record_entry "$entry"; done
        ;;
    compare)
        source "$port/tools/apk_patcher.sh"
        apk_patcher_compare_contract "$1" "$2" "$3"
        ;;
    metadata-paths)
        source "$port/tools/tools.sh"
        init_port_env "$1" >/dev/null
        get_part_contexts_path "$2"
        get_part_fsconfig_path "$2"
        ;;
    metadata-preview)
        source "$port/tools/tools.sh"
        contexts=$1 fsconfig=$2 context_add=$3 fs_add=$4 removals=$5
        if [[ -s "$context_add" ]]; then merge_contexts_file "$context_add" "$contexts"; fi
        if [[ -s "$fs_add" ]]; then merge_fsconfig_file "$fs_add" "$fsconfig"; fi
        while IFS= read -r rel; do
            remove_contexts_prefix "$contexts" "/$rel"
            remove_fsconfig_prefix "$fsconfig" "$rel"
        done < "$removals"
        ;;
    copy)
        source "$port/tools/tools.sh"
        copy_file_missing_only "$1" "$2"
        ;;
    *) exit 64 ;;
esac
