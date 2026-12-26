#!/usr/bin/env bash
set -euo pipefail
runtime_port=$1
runtime_target=$2
runtime_session=$3
runtime_record=$4
runtime_module=$5
mkdir -p -- "$runtime_session"
# shellcheck source=/dev/null
source "$runtime_port/tools/apk_patcher.sh"
apk_patcher_open "$runtime_session" "$runtime_target" jar
python3 "$runtime_module/patch_runtime_jar.py" "$runtime_session" "$runtime_record" "$runtime_module"
while IFS= read -r runtime_entry; do
    [[ -n "$runtime_entry" ]] && apk_patcher_record_entry "$runtime_entry"
done < "$runtime_session/runtime-target.entries"
if [[ -s "$runtime_session/runtime-target.entries" ]]; then
    apk_patcher_finalize
else
    printf 'Runtime JAR semantic validation passed; no changed DEX, skipping rebuild.\n'
fi
