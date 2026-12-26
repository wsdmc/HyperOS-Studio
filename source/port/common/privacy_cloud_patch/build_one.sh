#!/usr/bin/env bash
# Build one isolated candidate using the unmodified upstream transaction helpers.
set -euo pipefail

if (( $# < 6 || $# > 7 )); then
    printf 'Usage: build_one.sh PORT_ROOT PROFILE INPUT_APK WORK_DIR APKTOOL_JAR ZIPALIGN [MIGRATION_METHOD_EVIDENCE]\n' >&2
    exit 2
fi
privacy_port=$(realpath -- "$1")
privacy_profile=$2
privacy_input=$(realpath -- "$3")
privacy_work=$(realpath -m -- "$4")
privacy_apktool=$(realpath -- "$5")
privacy_zipalign=$(realpath -- "$6")
privacy_plugin=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ -f "$3" && ! -L "$3" && -f "$privacy_input" ]] || exit 2
[[ ! -e "$privacy_work" ]] || { printf 'Refuse to reuse a build workspace: %s\n' "$privacy_work" >&2; exit 2; }
mkdir -p -- "$privacy_work/session"
cp -p -- "$privacy_input" "$privacy_work/candidate.apk"

# shellcheck disable=SC1091 # Caller supplies the reviewed upstream checkout.
source "$privacy_port/tools/apk_patcher.sh"
# Only host tool locations are supplied explicitly. The original open/finalize
# functions and signature code remain unchanged; shared local.properties is not edited.
_port_toolchain_loaded=true
# shellcheck disable=SC2154 # Associative array declared by sourced toolchain.sh.
_port_toolchain_paths[apktool]=$privacy_apktool
# shellcheck disable=SC2154 # Associative array declared by sourced toolchain.sh.
_port_toolchain_paths[zipalign]=$privacy_zipalign
export PYTHONDONTWRITEBYTECODE=1
export JAVA_TOOL_OPTIONS="${JAVA_TOOL_OPTIONS:-} -Xms256m -Xmx1536m -XX:+UseParallelGC -XX:TieredStopAtLevel=1"

apk_patcher_open "$privacy_work/session" "$privacy_work/candidate.apk" apk
if [[ "$privacy_profile" == "installer" && ! -f "$SESSION_DECODE_DIR/resources.arsc" ]]; then
    python3 "$privacy_port/tools/apk_patcher_fastzip.py" extract-entries "$privacy_work/session/original.archive" "$SESSION_DECODE_DIR" resources.arsc
fi
privacy_evidence_args=()
if [[ -n "${7:-}" ]]; then
    [[ -f "$7" && ! -L "$7" ]] || exit 2
    privacy_evidence_args=(--migration-evidence "$7")
fi
python3 "$privacy_plugin/patch_decoded.py" --profile "$privacy_profile" \
    --original "$privacy_input" --decoded "$SESSION_DECODE_DIR" --record "$privacy_work/patch-result.json" \
    --skip-first-replay "${privacy_evidence_args[@]}"
# The second invocation verifies the complete patched bodies and reconstructs
# the original semantic plan from its per-method evidence. It is not a marker-only skip.
python3 "$privacy_plugin/patch_decoded.py" --profile "$privacy_profile" \
    --original "$privacy_input" --decoded "$SESSION_DECODE_DIR" --record "$privacy_work/idempotence-result.json"
while IFS= read -r privacy_entry; do
    [[ -n "$privacy_entry" ]] && apk_patcher_record_entry "$privacy_entry"
done < "$privacy_work/patch-result.entries"
apk_patcher_finalize
python3 "$privacy_plugin/verify_candidate.py" --original "$privacy_input" \
    --candidate "$privacy_work/candidate.apk" --record "$privacy_work/patch-result.json" \
    --output "$privacy_work/verification.json"
python3 "$privacy_plugin/verify_classes.py" --original "$privacy_input" \
    --candidate "$privacy_work/candidate.apk" --expected "$SESSION_DECODE_DIR" \
    --record "$privacy_work/patch-result.json" --apktool "$privacy_apktool" \
    --output "$privacy_work/class-verification.json"
printf 'BUILT: %s\n' "$privacy_work/candidate.apk"
