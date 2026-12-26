#!/usr/bin/env bash
# Serialize APK/JAR decoding and policy builds on this 8 GiB WSL instance.
set -euo pipefail
if (( $# == 0 )); then
    printf 'usage: bash run_heavy.sh COMMAND [ARG ...]\n' >&2
    exit 2
fi
repair_build_lock=${OP13_REPAIR_BUILD_LOCK:-${TMPDIR:-/tmp}/op13-port-log-repairs.lock}
_bs='\'
_fs='/'
repair_build_lock="${repair_build_lock//"$_bs"/"$_fs"}"
python3 -B - "$repair_build_lock" <<'PY'
import os, stat, sys
from pathlib import Path
path = Path(os.path.abspath(sys.argv[1]))
for item in (path, *path.parents):
    if item.is_symlink():
        raise SystemExit('repair lock contains symlink: ' + str(item))
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
except FileExistsError:
    pass
info = path.stat()
if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
    raise SystemExit('repair lock is not an independent regular file')
PY
# Nested public modules inherit the same open file description. Reuse it only
# when fd 9 names this lock and we can actually hold its exclusive lock.
case "${OSTYPE:-}" in
    msys*|cygwin*|win32*)
        if [[ "${OP13_REPAIR_LOCK_HELD:-0}" == "1" ]]; then
            "$@"
            exit $?
        fi
        ;;
esac
if [[ -e /proc/self/fd/9 && /proc/self/fd/9 -ef "$repair_build_lock" ]] && flock -n -x 9; then
    export OP13_REPAIR_LOCK_HELD=1
    "$@"
    exit $?
fi
exec 9<> "$repair_build_lock"
printf 'Waiting for the shared repair build slot: %s\n' "$1"
flock -x 9
export OP13_REPAIR_LOCK_HELD=1
printf 'Acquired repair build slot: %s\n' "$1"
"$@"
