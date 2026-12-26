#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
freeze_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck disable=SC2154 # Current tools.sh supplies the selected project.
freeze_target="$project_dir/system_ext/framework/miui-services.jar"
python3 -B - "$freeze_module" "$project_dir" "$freeze_target" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from mimd_node import safe_path
safe_path(Path(sys.argv[3]), Path(sys.argv[2]))
PY
if [[ ! -e "$freeze_target" ]]; then
    warn_print 'Mimd: miui-services.jar 缺失，仅跳过节点修复'
    return 0
fi
[[ -f "$freeze_target" && ! -L "$freeze_target" ]] || { err_print 'Mimd: JAR不是安全普通文件'; return 1; }
: "${OP13_FREEZE_RECORD_DIR:?Set OP13_FREEZE_RECORD_DIR to current evidence directory}"
freeze_work=${OP13_FREEZE_WORK_DIR:-$OP13_FREEZE_RECORD_DIR/work}
# shellcheck source=/dev/null
source "$freeze_module/../../../coordinator/miui_services_cache.sh"
miui_services_cache preflight
if [[ -n "${OP13_MIUI_SERVICES_SHARED_SESSION:-}" ]]; then
    mkdir -p -- "$OP13_MIUI_SERVICES_SHARED_SESSION"
    freeze_session="$OP13_MIUI_SERVICES_SHARED_SESSION"
else
    mkdir -p -- "$freeze_work"
    freeze_session=$(mktemp -d "$freeze_work/session.XXXXXX")
    trap 'rm -rf -- "$freeze_session"' EXIT
fi
# shellcheck disable=SC2154 # Current tools.sh supplies the framework.
bash "$freeze_module/patch_jar.sh" "$port_dir" "$freeze_target" "$freeze_session" "$OP13_FREEZE_RECORD_DIR"
if [[ -s "$freeze_session/changed.entries" && -f "$freeze_session/finalized" ]]; then
    miui_services_cache cleanup "$OP13_FREEZE_RECORD_DIR"
fi
std_print 'Mimd节点结果保护完成；Millet冻结后端仍需适配'
