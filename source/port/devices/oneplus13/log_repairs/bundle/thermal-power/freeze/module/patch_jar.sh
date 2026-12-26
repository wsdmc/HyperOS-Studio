#!/usr/bin/env bash
set -euo pipefail
freeze_port=${1:?port required}
freeze_target=${2:?target required}
freeze_session=${3:?session required}
freeze_record=${4:?record required}
freeze_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
python3 -B - "$freeze_module" "$freeze_target" "$freeze_session" "$freeze_record" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from mimd_node import safe_path
target, session, record = map(Path, sys.argv[2:])
safe_path(target, target.parent)
safe_path(session, session.parent)
safe_path(record, record.parent)
if not target.is_file():
    raise ValueError("Mimd current input must be a regular JAR")
if session.exists() and (session / "finalized").exists():
    raise ValueError("Use a fresh session after finalize")
if session.exists() and (session / "ready").exists():
    original = session / "original.archive"
    safe_path(original, session)
    if original.stat().st_nlink != 1 or original.samefile(target):
        raise ValueError("Session baseline is not a real independent carrier")
    with original.open('rb') as left, target.open('rb') as right:
        while True:
            a, b = left.read(1024 * 1024), right.read(1024 * 1024)
            if a != b:
                raise ValueError("Current JAR differs from unfinished session input")
            if not a:
                break
PY
mkdir -p -- "$freeze_session" "$freeze_record"
# shellcheck source=/dev/null
source "$freeze_port/tools/apk_patcher.sh"
apk_patcher_open "$freeze_session" "$freeze_target" jar
python3 -B - "$freeze_target" "$freeze_session" <<'PY'
from pathlib import Path
import sys
target, session = map(Path, sys.argv[1:])
for name in ('original.archive', 'patched.archive', 'rebuilt.archive', 'aligned.archive'):
    carrier = session / name
    if carrier.is_symlink() or (carrier.exists() and (carrier.stat().st_nlink != 1 or carrier.samefile(target))):
        raise ValueError("Unsafe shared carrier: " + str(carrier))
PY
# shellcheck disable=SC2154 # apk_patcher_open exports the decoded tree.
python3 -B "$freeze_module/mimd_node.py" "$SESSION_DECODE_DIR" "$freeze_record" "$freeze_session/changed.entries"
if [[ -s "$freeze_session/changed.entries" && "${OP13_MIUI_SERVICES_DEFER_FINALIZE:-0}" != "1" ]]; then
    apk_patcher_finalize
fi
