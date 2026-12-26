#!/usr/bin/env bash
# Source with the existing tools.sh environment and current project argument.
(
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
touch_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
case "${OP13_TOUCHFEATURE_TARGETS:-powerkeeper}" in
    powerkeeper) ;;
    framework|both)
        err_print "TouchFeature framework is held: miui-framework.jar belongs to BOOTCLASSPATH/DEX2OAT_BOOTCLASSPATH and its boot artifact lifecycle is unresolved"
        exit 1 ;;
    *) err_print "OP13_TOUCHFEATURE_TARGETS must be powerkeeper; framework/both remain held"; exit 1 ;;
esac
init_port_env "${1:-}"
# shellcheck disable=SC2154 # Existing tools.sh initializes these paths.
touch_port=$_port_root_dir
# shellcheck disable=SC2154 # Existing init_port_env output.
touch_project=$project_dir
touch_part=system_ext
touch_relative=app/PowerKeeper/PowerKeeper.apk
touch_target="$touch_project/$touch_part/$touch_relative"
[[ -n "${OP13_TOUCHFEATURE_RECORD_DIR:-}" && -n "${OP13_REPAIR_BUNDLE_ROOT:-}" ]] || {
    err_print "TouchFeature requires fresh OP13_TOUCHFEATURE_RECORD_DIR and OP13_REPAIR_BUNDLE_ROOT from the repair runner"; exit 1;
}
touch_record=$OP13_TOUCHFEATURE_RECORD_DIR
touch_heavy="$OP13_REPAIR_BUNDLE_ROOT/coordinator/run_heavy.sh"
touch_preflight_args=()
if [[ -e "$touch_target" || -L "$touch_target" ]]; then
    touch_preflight_args=(--contexts "$(get_part_contexts_path "$touch_part")" --fsconfig "$(get_part_fsconfig_path "$touch_part")")
    check_partition_metadata_tool >/dev/null
fi
python3 -B "$touch_module/touch_preflight.py" "$touch_project" "$touch_port" "$touch_record" "$touch_heavy" "${touch_preflight_args[@]}"
if [[ ! -e "$touch_target" ]]; then
    warn_print "TouchFeature current PowerKeeper carrier is missing; skipping: $touch_target"
    python3 -B - "$touch_record" <<'PY'
import json, sys
from pathlib import Path
record = Path(sys.argv[1])
preflight = json.loads((record / 'preflight.json').read_text())
(record / 'summary.json').write_text(json.dumps({**preflight, 'state': 'missing_carrier_skipped', 'installed': False, 'changed_dex': [], 'cleaned_prefixes': [], 'device_tested': False}, indent=2) + '\n')
PY
    exit 0
fi
touch_work="$touch_record/work"
touch_output="$touch_work/PowerKeeper.apk"
mkdir -- "$touch_work"
# shellcheck disable=SC2317,SC2329 # EXIT invokes this function in the sourced subshell.
touch_cleanup() {
    python3 -B - "$touch_module" "$touch_project" "$touch_port" "$touch_record" "$touch_work" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from touch_preflight import cleanup_work
cleanup_work(*sys.argv[2:])
PY
}
trap touch_cleanup EXIT
# Current carrier copy/open/finalize and fresh reopen both finish before install.
bash "$touch_heavy" bash "$touch_module/build_touch.sh" "$touch_port" "$touch_target" apk "$touch_output" "$touch_work/build"
touch_session=$(<"$touch_work/build/build-session.path")
touch_first="$touch_session/record/touch-hidl.json"
mkdir -- "$touch_record/first"
cp -p -- "$touch_first" "$touch_record/first/touch-hidl.json"
cp -p -- "$touch_session/record/touch-hidl.patch" "$touch_record/first/touch-hidl.patch"
cp -p -- "$touch_session/touch.entries" "$touch_record/first/changed.entries"
if [[ -d "$touch_session/record/smali" ]]; then cp -a -- "$touch_session/record/smali" "$touch_record/first/smali"; fi
bash "$touch_heavy" bash "$touch_module/reopen_touch.sh" "$touch_port" "$touch_target" "$touch_output" apk "$touch_work/reopen" "$touch_record/verify.json" "$touch_record/first/touch-hidl.json"
cmp -s -- "$touch_target" "$touch_session/original.archive" || {
    err_print "TouchFeature current carrier changed during build; refusing installation"; exit 1;
}
touch_installed=false
if [[ -s "$touch_record/first/changed.entries" ]]; then
    python3 -B - "$touch_record/preflight.json" "$touch_record/stale.paths" <<'PY'
import json, sys
from pathlib import Path
Path(sys.argv[2]).write_text('\n'.join(json.load(open(sys.argv[1]))['stale_prefixes']) + '\n')
PY
    mapfile -t touch_stale < "$touch_record/stale.paths"
    replace_file_if_different "$touch_output" "$touch_target"
    for touch_stale_path in "${touch_stale[@]}"; do
        remove_path_if_exists "$touch_project/$touch_stale_path"
        remove_part_metadata_prefix "$touch_part" "${touch_stale_path#"$touch_part"/}"
    done
    touch_installed=true
fi
python3 -B - "$touch_record" "$touch_installed" <<'PY'
import json, sys
from pathlib import Path
record = Path(sys.argv[1])
preflight = json.loads((record / 'preflight.json').read_text())
first = json.loads((record / 'first/touch-hidl.json').read_text())
verification = json.loads((record / 'verify.json').read_text())
installed = sys.argv[2] == 'true'
result = {**preflight, 'state': 'changed_installed' if installed else verification['state'],
          'installed': installed, 'changed_dex': first['changed_dex'],
          'cleaned_prefixes': preflight['stale_prefixes'] if installed else [],
          'verification': 'verify.json', 'first_record': 'first/touch-hidl.json', 'device_tested': False}
(record / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
PY
std_print "TouchFeature PowerKeeper complete; runtime behavior and cost remain untested"
)
