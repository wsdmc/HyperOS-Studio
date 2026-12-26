#!/usr/bin/env bash
set -euo pipefail
touch_port=$1
touch_input=$2
touch_kind=$3
touch_output=$4
touch_work=$5
touch_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ! -e "$touch_input" ]]; then
    printf 'warning: missing current carrier; skipping TouchFeature\n' >&2
    exit 0
fi
if [[ ! -f "$touch_input" || -L "$touch_input" || -L "$touch_output" ]]; then
    printf 'error: unsafe current carrier/output\n' >&2
    exit 1
fi
python3 -B - "$touch_input" "$touch_output" "$touch_work" <<'PY'
import os, sys
from pathlib import Path
source, output, work = map(Path, sys.argv[1:])
if source.resolve() == output.resolve() or (output.exists() and os.path.samefile(source, output)):
    raise SystemExit('error: source/output aliases')
if output.exists() and output.stat().st_nlink != 1:
    raise SystemExit('error: output has hardlink aliases')
for target in (source, output, work):
    for item in (target, *target.parents):
        if item.is_symlink():
            raise SystemExit('error: input/output/work path contains symlink')
PY
mkdir -p -- "$touch_work" "$(dirname -- "$touch_output")"
touch_session=$(mktemp -d "$touch_work/session.XXXXXX")
# A real independent current carrier is required: never link original.archive.
cp -p -- "$touch_input" "$touch_output"
# shellcheck source=/dev/null
source "$touch_port/tools/apk_patcher.sh"
apk_patcher_open "$touch_session" "$touch_output" "$touch_kind"
python3 -B - "$touch_input" "$touch_output" "$touch_session/original.archive" <<'PY'
import os, sys
from pathlib import Path
source, output, carrier = map(Path, sys.argv[1:])
for item in (output, carrier):
    if item.is_symlink() or item.stat().st_nlink != 1 or not item.is_file():
        raise SystemExit('error: build carrier must be a real independent file')
if os.path.samefile(source, output) or os.path.samefile(source, carrier) or os.path.samefile(output, carrier):
    raise SystemExit('error: source/output/session carrier inode aliases')
PY
python3 -B "$touch_module/touch_hidl.py" "$SESSION_DECODE_DIR" "$touch_session/record" "$touch_session/touch.entries"
while IFS= read -r touch_entry; do
    [[ -z "$touch_entry" ]] || apk_patcher_record_entry "$touch_entry"
done < "$touch_session/touch.entries"
if [[ -s "$touch_session/touch.entries" ]]; then
    apk_patcher_finalize
fi
printf '%s\n' "$touch_session" > "$touch_work/build-session.path"
