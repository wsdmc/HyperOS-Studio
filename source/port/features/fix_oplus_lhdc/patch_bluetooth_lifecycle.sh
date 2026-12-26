#!/usr/bin/env bash
set -euo pipefail
module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck disable=SC1091 # Shared helper path is resolved from this module.
# shellcheck source=../../tools/apk_patcher.sh
source "$module_dir/../../tools/apk_patcher.sh"
archive="${1:?Bluetooth APK}"
report="${2:?Patch record}"
session="$(mktemp -d "${TMPDIR:-/tmp}/op13-lhdc-apk.XXXXXX")"
trap 'rm -rf -- "$session"' EXIT
mkdir -- "$session/first"
apk_patcher_open "$session/first" "$archive" apk
python3 -B "$module_dir/patch_bluetooth_lifecycle.py" "$SESSION_DECODE_DIR" "$report"
python3 -B - "$report" > "$session/changed.entries" <<'PY'
import json
import sys
report = json.load(open(sys.argv[1], encoding='utf-8'))
for entry in report['changed_entries']:
    print(entry)
PY
while IFS= read -r entry || [[ -n "$entry" ]]; do
    entry="${entry%$'\r'}"
    [[ -n "$entry" ]] || continue
    apk_patcher_record_entry "$entry"
done < "$session/changed.entries"
apk_patcher_finalize
if [[ "${OP13_VERIFY_REOPEN:-0}" == 1 ]]; then
    mkdir -- "$session/fresh"
    apk_patcher_open "$session/fresh" "$archive" apk
fi
python3 -B "$module_dir/patch_bluetooth_lifecycle.py" "$SESSION_DECODE_DIR" "$session/fresh.json"
python3 -B - "$report" "$session/fresh.json" "${OP13_VERIFY_REOPEN:-0}" <<'PY'
import json
import sys
from pathlib import Path
first_path, fresh_path, verify_reopen = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
first = json.loads(first_path.read_text(encoding='utf-8'))
fresh = json.loads(fresh_path.read_text(encoding='utf-8'))
if fresh['changed_entries']:
    raise SystemExit('LHDC lifecycle fresh reopen is not an exact patched state')
if first['codec_id'] != fresh['codec_id']:
    raise SystemExit('LHDC lifecycle codec changed during build')
first['fresh_reopen'] = fresh
first['fresh_reopen_mode'] = 'full_reopen' if verify_reopen == '1' else 'in_place_idempotency'
first['fresh_reopen_passed'] = True
first_path.write_text(json.dumps(first, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
PY
