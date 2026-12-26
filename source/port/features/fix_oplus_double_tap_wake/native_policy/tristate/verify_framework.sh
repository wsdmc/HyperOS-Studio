#!/usr/bin/env bash
set -euo pipefail
tri_port="$1"
tri_project="$2"
tri_record="$3"
tri_source=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ ! -e "$tri_record" ]] || { printf '请使用全新隔离记录目录\n' >&2; exit 1; }
mkdir -p -- "$tri_record"
# Record the exact failing or successful exit of each stage.
tri_stage=preflight
tri_status=0
trap 'tri_status=$?; printf "%s\t%s\n" "$tri_stage" "$tri_status" >> "$tri_record/exits.tsv"' EXIT
# shellcheck source=/dev/null
source "$tri_port/tools/apk_patcher.sh"
for tri_spec in 'settings:system_ext/priv-app/Settings/Settings.apk' 'services:system/system/framework/services.jar' 'miui-services:system_ext/framework/miui-services.jar' 'core:product/app/SecurityCoreAdd/SecurityCoreAdd.apk'; do
    tri_name="${tri_spec%%:*}"
    tri_rel="${tri_spec#*:}"
    tri_candidate="$tri_record/$tri_name/$(basename -- "$tri_rel")"
    mkdir -p -- "$tri_record/$tri_name/session"
    cp -- "$tri_project/$tri_rel" "$tri_candidate"
    tri_kind=apk
    [[ "$tri_candidate" == *.jar ]] && tri_kind=jar
    tri_stage="open-$tri_name"
    apk_patcher_open "$tri_record/$tri_name/session" "$tri_candidate" "$tri_kind" > "$tri_record/$tri_name/open.log" 2>&1
    printf '%s\t0\n' "$tri_stage" >> "$tri_record/exits.tsv"
    : > "$tri_record/$tri_name/session/changed.entries"
done
tri_stage=preflight-tests
python3 -B "$tri_source/verify_preflight.py" "$tri_port" "$tri_record"
printf '%s\t0\n' "$tri_stage" >> "$tri_record/exits.tsv"
tri_stage='patch'
python3 -B "$tri_source/patch.py" --port "$tri_port" --settings "$tri_record/settings/session" --services "$tri_record/services/session" --miui "$tri_record/miui-services/session" --core "$tri_record/core/session" --hardware "$tri_port/devices/oneplus13/config/native_wake_sensors.json" --report "$tri_record/patch"
printf '%s\t0\n' "$tri_stage" >> "$tri_record/exits.tsv"
tri_stage=idempotence
python3 -B "$tri_source/verify_idempotence.py" "$tri_port" "$tri_record"
printf '%s\t0\n' "$tri_stage" >> "$tri_record/exits.tsv"
for tri_name in settings services miui-services core; do
    tri_stage="widen-$tri_name"
    python3 -B "$tri_source/verify_session.py" "$tri_port" "$tri_record/$tri_name/session" "$tri_record/$tri_name"
    printf '%s\t0\n' "$tri_stage" >> "$tri_record/exits.tsv"
    tri_stage="finalize-$tri_name"
    bash "$tri_port/tools/apk_patcher.sh" finalize "$tri_record/$tri_name/session" > "$tri_record/$tri_name/finalize.log" 2>&1
    printf '%s\t0\n' "$tri_stage" >> "$tri_record/exits.tsv"
done
tri_stage=complete
printf '所有 APK/JAR 已通过移植框架共享会话回编译\n'
