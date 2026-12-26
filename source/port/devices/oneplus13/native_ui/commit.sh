#!/usr/bin/env bash
# Private writer: apply_current.py has verified the entire batch and signed APK payloads.
set -euo pipefail
[[ $# == 5 ]] || exit 64
port=$1 project=$2 ready=$3 operations=$4 reference=$5
[[ -d "$ready" && -f "$ready/operations.json" && -f "$operations" ]] || exit 64
# shellcheck disable=SC1091
source "$port/tools/tools.sh"
init_port_env "$project" >/dev/null
if [[ "${_port_is_msys_win:-false}" == true ]]; then
    project=$(_port_pwd_p "$project")
    ready=$(_port_pwd_p "$ready")
fi
# Reauthenticate both targets before the first metadata or cache operation.
native_sig() {
    python3 -B - "$(dirname -- "${BASH_SOURCE[0]}")/carrier" "$port" "$1" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from driver import PIN, sig
s = sig({"signer": Path(sys.argv[2])/"host_tools/android-build-tools/lib/apksigner.jar"}, Path(sys.argv[3]))
if not (s["valid"] and s["v3"] and s["cert_sha256"] == [PIN]):
    raise SystemExit(1)
print(s["cert_sha256"][0])
PY
}
check_apk() {
    local rel=$1 signed=$2 reference_cert final_cert
    [[ -f "$reference/$rel" && -f "$signed" && -f "${ready%/*}/carrier/unsigned/$rel" ]] || return 1
    reference_cert=$(native_sig "$reference/$rel") && final_cert=$(native_sig "$signed") || return 1
    [[ -n "$reference_cert" && "$reference_cert" == "$final_cert" ]] || return 1
    # shellcheck disable=SC1091
    source "$port/tools/apk_patcher.sh"
    apk_patcher_compare_contract "${ready%/*}/carrier/unsigned/$rel" "$signed" ""
}
selected=0
for rel in product/priv-app/MIUIAod/MIUIAod.apk system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk; do
    if [[ -f "$project/$rel" ]]; then
        selected=$((selected+1))
        if [[ -f "$ready/$rel" ]]; then check_apk "$rel" "$ready/$rel"
        else check_apk "$rel" "$project/$rel"; fi
    fi
done
(( selected > 0 )) || exit 65
python3 -B - "$project" "$ready" "$operations" <<'PY'
import json, os, sys
from pathlib import Path
project, ready, listing = map(Path, sys.argv[1:])
_p = (lambda p: p.as_posix()) if os.name == 'nt' else str
delta = json.loads((ready/'operations.json').read_text(encoding='utf-8'))
want=set()
for key,op in [('create_directories','dir'),('remove_files_with_matching_metadata','remove'),('write_files','file')]:
    for name in delta[key]:
        rel=Path(name)
        if not name or rel.is_absolute() or '..' in rel.parts or rel.as_posix()!=name:
            raise ValueError('Not a project-relative operation')
        want.add((op,_p(ready/rel) if op=='file' else '-',_p(project/rel)))
rows=[tuple(s.split('\t')) for s in listing.read_text(encoding='utf-8').splitlines()]
if len(rows)!=len(want) or set(rows)!=want:
    raise ValueError('Writer operations do not match the prepared closed delta')
PY
while IFS=$'\t' read -r operation source_path target_path; do
    target_path="${target_path%$'\r'}"
    source_path="${source_path%$'\r'}"
    [[ "$(realpath -ms -- "$target_path")" == "$target_path" && "$(realpath -m -- "$target_path")" == "$target_path" && "$target_path" == "$project/"* ]] || exit 65
    case "$operation" in
        dir) [[ ! -e "$target_path" ]] || exit 65
             if [[ "${_port_is_msys_win:-false}" == true ]]; then
                 mkdir -p -m 0755 -- "$target_path"
             else
                 install -d -m 0755 -o 0 -g 0 -- "$target_path"
             fi ;;
        file) [[ "$source_path" == "$ready/"* && -f "$source_path" && ! -L "$source_path" && "$(realpath -- "$source_path")" == "$source_path" ]] || exit 65
              replace_file_if_different "$source_path" "$target_path" ;;
        remove) [[ -f "$target_path" && ! -L "$target_path" ]] || exit 65
                remove_path_if_exists "$target_path" ;;
        *) exit 65 ;;
    esac
done < "$operations"
