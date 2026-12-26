#!/usr/bin/env bash
set -euo pipefail
_bs='\'; _fs='/'
init_port_env "${1:-}"
corner_module=$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]//"$_bs"/"$_fs"}")")
corner_source=${OPLUS_DISPLAY_CORNERS_SOURCE_OVERLAY:?Set original hardware display overlay}
corner_source="${corner_source//"$_bs"/"$_fs"}"
corner_framework=${OPLUS_DISPLAY_CORNERS_SOURCE_FRAMEWORK:?Set original hardware framework-res APK}
corner_framework="${corner_framework//"$_bs"/"$_fs"}"
corner_relative=${OPLUS_DISPLAY_CORNERS_TARGET_REL:?Set existing target Android overlay path}
# shellcheck disable=SC2154 # project_dir is the tools.sh initialized project.
corner_target="$project_dir/$corner_relative"
python3 - "$project_dir" "$corner_relative" <<'PY'
from pathlib import Path
import sys
project, rel = Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2])
if rel.is_absolute() or ".." in rel.parts or len(rel.parts) < 3:
    raise SystemExit("Invalid overlay path")
if rel.parts[0] not in ("product", "system_ext", "vendor", "odm") or rel.parts[1] != "overlay" or rel.suffix != ".apk":
    raise SystemExit("Expected an existing partition overlay APK")
if not (project / rel).resolve().is_relative_to(project):
    raise SystemExit("Target escapes project")
PY
if [[ ! -e "$corner_target" ]]; then
    warn_print "圆角目标 overlay 不存在，跳过：$corner_relative"
    exit 0
fi
[[ -f "$corner_target" && ! -L "$corner_target" ]] || { err_print '圆角目标不是常规 APK'; exit 1; }
check_file_exists "$(get_part_contexts_path "${corner_relative%%/*}")"
check_file_exists "$(get_part_fsconfig_path "${corner_relative%%/*}")"
corner_stage=$(mktemp -d "${TMPDIR:-/tmp}/display-corners-apply.XXXXXX")
corner_stage=$(_port_pwd_p "$corner_stage")
trap 'rm -rf -- "$corner_stage"' EXIT
corner_report=${OPLUS_DISPLAY_CORNERS_RECORD_DIR:-"$corner_stage/report"}
corner_report="${corner_report//"$_bs"/"$_fs"}"
std_print "按原硬件 overlay 修复屏幕圆角"
bash "$corner_module/build.sh" "$corner_source" "$corner_framework" "$corner_target" "$corner_stage/candidate.apk" "$corner_report"
replace_file_if_different "$corner_stage/candidate.apk" "$corner_target"
std_print "圆角已写入既有 overlay；其它资源与 metadata 保留"
