#!/usr/bin/env bash
# Thin external-module adapter. tools.sh owns identity, profiles and metadata.
set -uo pipefail

repair_port=$1
repair_project=$2
repair_plan=$3
repair_events=$4

# shellcheck disable=SC1091 # Caller validates the selected framework path.
source "$repair_port/tools/tools.sh" || exit 1
init_port_env "$repair_project" || exit 1

while IFS=$'\t' read -r -u 3 repair_id repair_apply repair_record_env repair_record; do
    [[ -n "$repair_id" ]] || continue
    printf 'begin\t%s\t%s\n' "$repair_id" "$(date +%s)" >> "$repair_events"
    std_print "APPLY: $repair_id"
    (
        # Match the isolation contract of port_main.sh. Each module chooses its
        # own strictness, while sharing the identity detected once above.
        set +e
        set +u
        set +o pipefail
        unset APK_PATCHER_SESSION_DIR
        export "$repair_record_env=$repair_record"
        export OP13_REPAIR_RECORD_DIR="$repair_record"
        # shellcheck disable=SC2154 # init_port_env above initializes project_dir.
        set -- "$project_dir"
        # shellcheck disable=SC1090 # Entry comes from the validated bundle manifest.
        source "$repair_apply"
    ) 3<&- < /dev/null > "${repair_record%/*}/module.log" 2>&1
    repair_status=$?
    printf 'end\t%s\t%s\n' "$repair_id" "$repair_status" >> "$repair_events"
    if (( repair_status != 0 )); then
        err_print "FAIL: $repair_id (exit $repair_status); log: ${repair_record%/*}/module.log"
        exit "$repair_status"
    fi
    std_print "DONE: $repair_id; log: ${repair_record%/*}/module.log"
done 3< "$repair_plan"
