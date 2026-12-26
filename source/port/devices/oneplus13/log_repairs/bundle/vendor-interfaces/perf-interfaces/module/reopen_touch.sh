#!/usr/bin/env bash
set -euo pipefail
touch_port=$1
touch_original=$2
touch_output=$3
touch_kind=$4
touch_work=$5
touch_record=$6
touch_first_record=${7:-}
touch_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p -- "$touch_work"
touch_session=$(mktemp -d "$touch_work/reopen.XXXXXX")
# shellcheck source=/dev/null
source "$touch_port/tools/apk_patcher.sh"
apk_patcher_open "$touch_session" "$touch_output" "$touch_kind"
touch_verify_args=(--reopened-carrier "$touch_session/original.archive")
if [[ -n "$touch_first_record" ]]; then touch_verify_args+=(--first-record "$touch_first_record"); fi
python3 -B "$touch_module/verify_touch.py" "$touch_original" "$touch_output" "$SESSION_DECODE_DIR" "$touch_record" "${touch_verify_args[@]}"
