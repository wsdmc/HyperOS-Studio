#!/usr/bin/env bash
set -euo pipefail
sla_port=$1
sla_target=$2
sla_session=$3
sla_record=$4
sla_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p -- "$sla_session" "$sla_record"
if [[ -e "$sla_session/finalized" || -L "$sla_session/finalized" ]]; then
    printf 'SLA: use a fresh session to decode the current finalized JAR\n' >&2
    exit 1
fi
# An existing unfinished session may contain other transforms. Its baseline
# must still be the current input; its changed.entries is deliberately retained.
if [[ -f "$sla_session/ready" ]]; then
    cmp -s -- "$sla_target" "$sla_session/original.archive" || {
        printf 'SLA: current JAR differs from the unfinished session input\n' >&2
        exit 1
    }
fi
# shellcheck source=/dev/null
source "$sla_port/tools/apk_patcher.sh"
apk_patcher_open "$sla_session" "$sla_target" jar
# shellcheck disable=SC2154 # apk_patcher_open exports the current decoded tree.
python3 -B "$sla_module/sla_capability.py" "$SESSION_DECODE_DIR" "$sla_record" "$sla_session/changed.entries"
if [[ -s "$sla_session/changed.entries" && "${OP13_MIUI_SERVICES_DEFER_FINALIZE:-0}" != "1" ]]; then
    apk_patcher_finalize
fi
