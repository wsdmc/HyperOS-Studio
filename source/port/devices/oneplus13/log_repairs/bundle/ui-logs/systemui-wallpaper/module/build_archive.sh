#!/usr/bin/env bash
# Build only. No project publishing. The coordinator supplies the heavy-work lock.
set -euo pipefail
_bs='\'; _fs='/'
ui_port="${1//"$_bs"/"$_fs"}"
if [[ -f "$ui_port/tools/toolchain.sh" ]]; then
    # shellcheck source=/dev/null
    source "$ui_port/tools/toolchain.sh"
fi
ui_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]//"$_bs"/"$_fs"}")" && pwd -P)
case "${OSTYPE:-}" in msys*|cygwin*|win32*) ui_module=$(cygpath -m -- "$ui_module") ;; esac
export PYTHONDONTWRITEBYTECODE=1
python3 "$ui_module/build_archive.py" "$@"
