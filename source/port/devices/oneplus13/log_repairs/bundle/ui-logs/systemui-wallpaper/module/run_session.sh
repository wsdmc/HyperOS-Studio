#!/usr/bin/env bash
# Private worker: paths/exclusive files are prepared by build_archive.py.
set -euo pipefail
_bs='\'; _fs='/'
ui_port="${1//"$_bs"/"$_fs"}"
ui_kind=$2
ui_input="${3//"$_bs"/"$_fs"}"
ui_output="${4//"$_bs"/"$_fs"}"
ui_session="${5//"$_bs"/"$_fs"}"
ui_report="${6//"$_bs"/"$_fs"}"
export PYTHONDONTWRITEBYTECODE=1
# shellcheck source=/dev/null
source "$ui_port/tools/apk_patcher.sh"
ui_module=$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]//"$_bs"/"$_fs"}")")
ui_archive_kind=apk
if [[ "$ui_kind" == framework ]]; then ui_archive_kind=jar; fi
apk_patcher_open "$ui_session" "$ui_output" "$ui_archive_kind"
python3 - "$ui_input" "$ui_output" "$ui_session/original.archive" <<'PY'
from pathlib import Path
import sys
paths = list(map(Path, sys.argv[1:]))
for p in paths:
    assert p.is_file() and not p.is_symlink() and p.stat().st_nlink == 1
assert len({(p.stat().st_dev, p.stat().st_ino) for p in paths}) == len(paths)
assert paths[0].read_bytes() == paths[1].read_bytes() == paths[2].read_bytes()
PY
python3 "$ui_module/patch_ui_logs.py" "$ui_kind" "$SESSION_DECODE_DIR" "$ui_report/first"
while IFS= read -r ui_entry; do
    ui_entry="${ui_entry%$'\r'}"
    if [[ -n "$ui_entry" ]]; then apk_patcher_record_entry "$ui_entry"; fi
done < "$ui_report/first/changed.entries"
if [[ "${OP13_VERIFY_REOPEN:-0}" != "1" ]]; then
    python3 "$ui_module/patch_ui_logs.py" "$ui_kind" "$SESSION_DECODE_DIR" "$ui_report/reopened"
    [[ ! -s "$ui_report/reopened/changed.entries" ]]
fi
apk_patcher_finalize
apk_patcher_compare_contract "$ui_input" "$ui_output" "$ui_report/first/changed.entries"
if [[ "$ui_archive_kind" == apk ]]; then
    python3 - "$ui_port/tools/apk_signing_block.py" "$ui_input" "$ui_output" <<'PY'
import importlib.util
from pathlib import Path
import sys
spec = importlib.util.spec_from_file_location("ui_signing_tool", sys.argv[1])
signing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signing)
if signing.read_signing_block(Path(sys.argv[2]).read_bytes()) != signing.read_signing_block(Path(sys.argv[3]).read_bytes()):
    raise SystemExit("Original Signing Block changed")
PY
fi
if [[ "${OP13_VERIFY_REOPEN:-0}" == "1" ]]; then
    mkdir -- "$ui_session/reopened-session"
    apk_patcher_open "$ui_session/reopened-session" "$ui_output" "$ui_archive_kind"
    python3 "$ui_module/patch_ui_logs.py" "$ui_kind" "$SESSION_DECODE_DIR" "$ui_report/reopened"
    [[ ! -s "$ui_report/reopened/changed.entries" ]]
    apk_patcher_finalize
    printf '%s\n' 'Independent original contract and real reopened session idempotence passed'
else
    printf '%s\n' 'Independent original contract and in-session idempotence passed'
fi
