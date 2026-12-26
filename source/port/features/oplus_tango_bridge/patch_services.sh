#!/usr/bin/env bash
set -Eeuo pipefail
(( $# == 4 || $# == 5 )) || { printf '%s\n' 'Usage: patch_services.sh PORT target.jar session record [--rollback-only]' >&2; exit 2; }
module_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
port=$1
target=$2
session=$3
record=$4
options=()
if (( $# == 5 )); then
    [[ $5 == --rollback-only ]] || { printf '%s\n' 'Unsupported option' >&2; exit 2; }
    options=(--rollback-only)
fi
# shellcheck disable=SC1091 # Explicit caller-supplied framework path.
source "$port/tools/apk_patcher.sh"
mkdir -p -- "$session"
apk_patcher_open "$session" "$target" jar
python3 -B "$module_dir/patch_native_abis.py" "$SESSION_DECODE_DIR" "$record" "${options[@]}"
entries=$(python3 -B - "$record" <<'PY'
import json
import sys
for entry in json.load(open(sys.argv[1], encoding='utf-8'))['changed_entries']:
    print(entry)
PY
)
while IFS= read -r entry; do
    entry="${entry%$'\r'}"
    [[ -n $entry ]] || continue
    apk_patcher_record_entry "$entry"
done <<< "$entries"
apk_patcher_finalize
