#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
sla_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck disable=SC2154 # Existing tools.sh initializes project_dir.
sla_target="$project_dir/system_ext/framework/miui-services.jar"
python3 -B - "$sla_module" "$project_dir" "$sla_target" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from sla_capability import safe_path
safe_path(Path(sys.argv[3]), Path(sys.argv[2]))
PY
[[ ! -L "$sla_target" ]] || { err_print 'SLA: target is a symlink'; return 1; }
if [[ ! -e "$sla_target" ]]; then
    warn_print 'SLA: miui-services.jar missing; skipping only SLA'
    return 0
fi
[[ -f "$sla_target" ]] || { err_print 'SLA: target is not a regular file'; return 1; }
: "${OP13_SLA_RECORD_DIR:?Set OP13_SLA_RECORD_DIR to this run evidence directory}"
sla_record=$OP13_SLA_RECORD_DIR
sla_work=${OP13_SLA_WORK_DIR:-$sla_record/work}
# shellcheck source=/dev/null
source "$sla_module/../../miui_services_cache.sh"
miui_services_cache preflight
if [[ -n "${OP13_MIUI_SERVICES_SHARED_SESSION:-}" ]]; then
    mkdir -p -- "$OP13_MIUI_SERVICES_SHARED_SESSION"
    sla_session="$OP13_MIUI_SERVICES_SHARED_SESSION"
else
    mkdir -p -- "$sla_work"
    sla_session=$(mktemp -d "$sla_work/session.XXXXXX")
    trap 'rm -rf -- "$sla_session"' EXIT
fi
# shellcheck disable=SC2154 # Existing tools.sh initializes port_dir.
bash "$sla_module/patch_jar.sh" "$port_dir" "$sla_target" "$sla_session" "$sla_record"
if [[ -s "$sla_session/changed.entries" && -f "$sla_session/finalized" ]]; then
    miui_services_cache cleanup "$sla_record"
fi
std_print 'SLA repeated stack logging candidate complete; original queries and faults retained'
