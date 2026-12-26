#!/usr/bin/env bash
# Build one existing Android overlay; inputs and partitions remain read-only.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
(( $# == 5 )) || { printf '%s\n' 'Usage: build.sh source-overlay.apk source-framework-res.apk target-overlay.apk output.apk report-dir' >&2; exit 2; }
_bs='\'; _fs='/'
corner_source="${1//"$_bs"/"$_fs"}"
corner_framework="${2//"$_bs"/"$_fs"}"
corner_target="${3//"$_bs"/"$_fs"}"
corner_output="${4//"$_bs"/"$_fs"}"
corner_report="${5//"$_bs"/"$_fs"}"
corner_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]//"$_bs"/"$_fs"}")" && pwd -P)
corner_port=$(cd -- "$corner_module/../.." && pwd -P)
# shellcheck source=/dev/null
source "$corner_port/tools/apk_patcher.sh"
corner_module=$(_port_pwd_p "$corner_module")
corner_port=$(_port_pwd_p "$corner_port")
toolchain_resolve_apktool
toolchain_resolve_zipalign
for corner_input in "$corner_source" "$corner_framework" "$corner_target"; do
    [[ -f "$corner_input" && ! -L "$corner_input" ]] || { printf 'Invalid input: %s\n' "$corner_input" >&2; exit 1; }
done
python3 - "$corner_source" "$corner_framework" "$corner_target" "$corner_output" "$corner_report" <<'PY'
from pathlib import Path
import sys
inputs = [Path(x).resolve(strict=True) for x in sys.argv[1:4]]
out, report = map(Path, sys.argv[4:])
if out.is_symlink() or report.is_symlink():
    raise SystemExit("Output/report must not be symbolic links")
if out.resolve() in inputs:
    raise SystemExit("Candidate output must not overwrite any input")
if out.exists() and not out.is_file():
    raise SystemExit("Candidate output is not a file")
if report.exists() and not report.is_dir():
    raise SystemExit("Report destination is not a directory")
PY
mkdir -p -- "$(dirname -- "$corner_output")" "$corner_report"
corner_stage=$(mktemp -d "${TMPDIR:-/tmp}/display-corners-build.XXXXXX")
corner_stage=$(_port_pwd_p "$corner_stage")
trap 'rm -rf -- "$corner_stage"' EXIT
"${PORT_TOOL_APKTOOL_COMMAND[@]}" d -f -s "$corner_source" -o "$corner_stage/source" > "$corner_report/decode-source.log" 2>&1 &
corner_pid_source=$!
"${PORT_TOOL_APKTOOL_COMMAND[@]}" d -f -s "$corner_framework" -o "$corner_stage/framework" > "$corner_report/decode-framework.log" 2>&1 &
corner_pid_framework=$!
"${PORT_TOOL_APKTOOL_COMMAND[@]}" d -f -s "$corner_target" -o "$corner_stage/target" > "$corner_report/decode-target.log" 2>&1 &
corner_pid_target=$!
corner_decode_rc=0
wait "$corner_pid_source" || corner_decode_rc=$?
wait "$corner_pid_framework" || corner_decode_rc=$?
wait "$corner_pid_target" || corner_decode_rc=$?
(( corner_decode_rc == 0 )) || exit "$corner_decode_rc"
python3 "$corner_module/patch.py" "$corner_stage/source" "$corner_stage/framework" "$corner_stage/target" "$corner_report"
if [[ $(<"$corner_report/changed") == 0 ]]; then
    python3 "$corner_port/tools/apk_resource_paths.py" "$corner_target" "$corner_target" "$corner_target" \
        "$corner_stage/resources.arsc" "$corner_report/resource-paths.json" "${PORT_TOOL_APKTOOL_COMMAND[2]}"
    cp -- "$corner_target" "$corner_stage/aligned.apk"
else
    if ! "${PORT_TOOL_APKTOOL_COMMAND[@]}" b "$corner_stage/target" -o "$corner_stage/rebuilt.apk" > "$corner_report/build.log" 2>&1; then
        # aapt2 requires @*android for existing private framework references.
        # Qualify only compiler-reported references in the build staging tree;
        # original binary XML stays in the APK under the selected-entry contract.
        python3 - "$corner_stage/target" "$corner_report/build.log" "$corner_report/private-framework-refs.json" <<'PY'
from pathlib import Path
import json, re, sys
decoded, log, report = map(Path, sys.argv[1:])
errors = sorted(set(re.findall(r"error: resource (android:[A-Za-z0-9_]+/[A-Za-z0-9_]+) is private\.", log.read_text())))
if not errors:
    raise SystemExit("Resource compilation failed: " + str(log))
changes = []
for path in sorted((decoded / "res").glob("**/*.xml")):
    before = path.read_text()
    after = before
    for resource in errors:
        after = re.sub(r"@" + re.escape(resource) + r"(?=[\"'\s<])", "@*" + resource, after)
    if after != before:
        path.write_text(after)
        changes.append(path.relative_to(decoded).as_posix())
if not changes:
    raise SystemExit("Private framework references could not be located uniquely")
report.write_text(json.dumps({"compiler_private_references": errors,
                              "build_only_xml": changes,
                              "binary_xml_replaced": False}, indent=2) + "\n")
PY
        "${PORT_TOOL_APKTOOL_COMMAND[@]}" b "$corner_stage/target" -o "$corner_stage/rebuilt.apk" > "$corner_report/build-retry.log" 2>&1
    fi
    cp -- "$corner_target" "$corner_stage/candidate.apk"
    python3 "$corner_port/tools/apk_resource_paths.py" "$corner_target" "$corner_stage/rebuilt.apk" "$corner_target" \
        "$corner_stage/resources.arsc" "$corner_report/resource-paths.json" "${PORT_TOOL_APKTOOL_COMMAND[2]}"
    (cd -- "$corner_stage" && zip -q -0 candidate.apk resources.arsc)
    printf '%s\n' resources.arsc > "$corner_stage/changed.entries"
    apk_patcher_compare_contract "$corner_target" "$corner_stage/candidate.apk" "$corner_stage/changed.entries"
    "$PORT_TOOL_ZIPALIGN" -f -P 16 4 "$corner_stage/candidate.apk" "$corner_stage/aligned.apk"
    python3 "$corner_port/tools/apk_signing_block.py" extract "$corner_target" "$corner_stage/signing.before" > "$corner_report/signing.log"
    python3 "$corner_port/tools/apk_signing_block.py" insert "$corner_stage/aligned.apk" "$corner_stage/signing.before" >> "$corner_report/signing.log"
    apk_patcher_compare_contract "$corner_target" "$corner_stage/aligned.apk" "$corner_stage/changed.entries"
fi
cp --attributes-only --preserve=all -- "$corner_target" "$corner_stage/aligned.apk"
python3 - "$corner_report/result.json" "$corner_source" "$corner_framework" "$corner_target" "$corner_output" <<'PY'
from pathlib import Path
import json, sys
report = Path(sys.argv[1])
data = json.loads(report.read_text())
data["archives"] = dict(zip(("source_overlay", "source_framework", "target_overlay", "candidate"),
                           (str(Path(x).resolve()) for x in sys.argv[2:])))
data["pipeline"] = "repository Apktool -> resources.arsc only -> zipalign -P 16 -> original Signing Block"
data["metadata"] = "existing APK path, owner, mode and capabilities unchanged"
data["backup_created"] = False
report.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
PY
mv -f -- "$corner_stage/aligned.apk" "$corner_output"
printf '%s\n' '圆角资源候选已生成；仅涉及 general/top/bottom，待真机视觉验证。'
