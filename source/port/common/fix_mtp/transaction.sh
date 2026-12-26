#!/usr/bin/env bash
# Sourced by the two USB modules after init_port_env.
usb_patch_transaction() (
    set -Eeuo pipefail
    local mode=$1 port=$2 work report source target path
    # shellcheck disable=SC2154 # tools.sh init_port_env supplies project_dir.
    local root=$project_dir
    work=$(mktemp -d "${TMPDIR:-/tmp}/usb-staged.XXXXXX")
    trap 'find "$work" -depth -delete' EXIT
    report="$work/report"
    if [[ -n "${OP13_RUNTIME_RECORD_DIR:-}" ]]; then
        mkdir -p -- "$OP13_RUNTIME_RECORD_DIR"
        report=$(mktemp -d "$OP13_RUNTIME_RECORD_DIR/usb-$mode.XXXXXX")
    fi
    python3 "$port/common/fix_mtp/stage_usb.py" --mode "$mode" \
        --project "$root" --port "$port" --work "$work" --report "$report" \
        --contexts "$(get_part_contexts_path system)" --fsconfig "$(get_part_fsconfig_path system)"
    while IFS=$'\t' read -r source target; do
        [[ -n "$source" ]] || continue
        replace_file_if_different "$source" "$target"
    done < "$work/copies.tsv"
    while IFS= read -r path; do
        [[ -n "$path" ]] || continue
        remove_path_if_exists "$path"
    done < "$work/removals.txt"
    cp -- "$report/prepared.json" "$report/installed.json"
)
