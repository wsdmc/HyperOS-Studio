#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
# shellcheck disable=SC2154 # Framework exports project_dir; save before source-profile subshells.
tango_project="$project_dir"
tango_module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck disable=SC2154 # Framework exports project_dir and port_dir.
tango_sources="$(python3 - "$tango_project" "$port_dir" <<'PY'
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(sys.argv[2]) / 'devices/oneplus13'))
from source_inputs import read_selection
selection = read_selection(Path(sys.argv[1]))
if selection is None:
    base, donor = os.environ.get('OP13_COLOROS_ROOT'), os.environ.get('OP13_XIAOMI_ROOT')
    if not base or not donor:
        raise SystemExit('Tango requires the selected ColorOS and Xiaomi input roots')
    selection = {'base': base, 'donor': donor}
print(selection['base'])
print(selection['donor'])
PY
)"
mapfile -t tango_roots <<< "$tango_sources"
[[ "${#tango_roots[@]}" == 2 ]] || { err_print 'Tango 来源路径不完整'; return 1; }
tango_base="${tango_roots[0]%$'\r'}"
tango_donor="${tango_roots[1]%$'\r'}"
tango_contexts="$(get_part_contexts_path system_ext)"
tango_fsconfig="$(get_part_fsconfig_path system_ext)"
# Resolve source metadata through the same tools.sh profile selection.
tango_donor_contexts="$(project_dir="$tango_donor"; _load_config_profile "$tango_donor"; get_part_contexts_path system_ext)"
# shellcheck disable=SC2030 # Source profile stays inside this command substitution by design.
tango_donor_fsconfig="$(project_dir="$tango_donor"; _load_config_profile "$tango_donor"; get_part_fsconfig_path system_ext)"
tango_work="$(mktemp -d "${TMPDIR:-/tmp}/port-tango-postfs.XXXXXX")"
trap 'rm -rf -- "$tango_work"' EXIT
mkdir -- "$tango_work/stage"
tango_args=()
tango_abi_args=()
if [[ "${OP13_TANGO_ROLLBACK_ONLY:-0}" == 1 ]]; then
    tango_args+=(--rollback-only)
    tango_abi_args+=(--rollback-only)
fi
tango_services_pid=''
tango_services_stage="$tango_work/services-stage"
tango_services_log="$tango_work/services-stage.log"
tango_system_contexts="$(get_part_contexts_path system)"
tango_system_fsconfig="$(get_part_fsconfig_path system)"
if [[ -e "$tango_project/system_ext/etc/init/mi-32bit-trans.rc" ]]; then
    mkdir -- "$tango_services_stage"
    printf '{}\n' > "$tango_services_stage/report.json"
    : > "$tango_services_stage/copies.tsv"
    python3 -B "$tango_module_dir/stage_services.py" --project "$tango_project" \
        --port "$port_dir" --stage "$tango_services_stage" \
        --contexts "$tango_system_contexts" \
        --fsconfig "$tango_system_fsconfig" "${tango_abi_args[@]}" \
        > "$tango_services_log" 2>&1 &
    tango_services_pid=$!
fi
tango_fg_status=0
if [[ "${OP13_TANGO_ROLLBACK_ONLY:-0}" != 1 ]]; then
    if toolchain_resolve_ndk; then
        # shellcheck disable=SC2154 # toolchain_resolve_ndk exports this result.
        python3 -B "$tango_module_dir/native/build.py" --ndk "$PORT_TOOL_NDK" \
            --output "$tango_work/op13-tango-postfs" || tango_fg_status=$?
        tango_args+=(--helper "$tango_work/op13-tango-postfs")
    else
        tango_fg_status=$?
    fi
fi
if (( tango_fg_status == 0 )); then
    python3 -B "$tango_module_dir/patch.py" --project "$tango_project" \
        --base "$tango_base" --donor "$tango_donor" \
        --contexts "$tango_contexts" --fsconfig "$tango_fsconfig" \
        --donor-contexts "$tango_donor_contexts" --donor-fsconfig "$tango_donor_fsconfig" \
        --stage "$tango_work/stage" "${tango_args[@]}" || tango_fg_status=$?
fi
tango_services_status=0
if [[ -n "$tango_services_pid" ]]; then
    wait "$tango_services_pid" || tango_services_status=$?
    if [[ -s "$tango_services_log" ]]; then
        cat -- "$tango_services_log"
    fi
fi
if (( tango_fg_status != 0 )); then
    return "$tango_fg_status"
fi
if [[ ! -f "$tango_work/stage/copies.tsv" ]]; then
    skip_print '当前工程缺少 MI Tango 链路'
    return 0
fi
if [[ -n "$tango_services_pid" ]]; then
    if (( tango_services_status != 0 )); then
        return "$tango_services_status"
    fi
    cat -- "$tango_services_stage/copies.tsv" >> "$tango_work/stage/copies.tsv"
    if [[ -f "$tango_services_stage/services-removals.txt" ]]; then
        cp -- "$tango_services_stage/services-removals.txt" "$tango_work/stage/services-removals.txt"
    fi
    python3 -B - "$tango_work/stage/report.json" "$tango_services_stage/report.json" <<'PY'
import json, sys
from pathlib import Path
main_path, svc_path = Path(sys.argv[1]), Path(sys.argv[2])
main_data = json.loads(main_path.read_text(encoding='utf-8'))
svc_data = json.loads(svc_path.read_text(encoding='utf-8'))
if 'services_native_abi' in svc_data:
    main_data['services_native_abi'] = svc_data['services_native_abi']
    main_path.write_text(json.dumps(main_data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
PY
else
    # Finish current-JAR analysis/build and system metadata planning before any ROM write.
    python3 -B "$tango_module_dir/stage_services.py" --project "$tango_project" \
        --port "$port_dir" --stage "$tango_work/stage" \
        --contexts "$tango_system_contexts" \
        --fsconfig "$tango_system_fsconfig" "${tango_abi_args[@]}"
fi
while IFS=$'\t' read -r tango_source tango_target tango_mode; do
    tango_source="${tango_source%$'\r'}"
    tango_target="${tango_target%$'\r'}"
    tango_mode="${tango_mode%$'\r'}"
    replace_file_if_different "$tango_source" "$tango_target"
    if [[ "$tango_mode" != preserve ]]; then
        chmod -- "$tango_mode" "$tango_target"
    fi
done < "$tango_work/stage/copies.tsv"
if [[ -f "$tango_work/stage/services-removals.txt" ]]; then
    while IFS= read -r tango_stale; do
        tango_stale="${tango_stale%$'\r'}"
        [[ -n "$tango_stale" ]] || continue
        remove_path_if_exists "$tango_stale"
    done < "$tango_work/stage/services-removals.txt"
fi
merge_contexts_file "$tango_work/stage/contexts.patch" "$tango_contexts"
merge_fsconfig_file "$tango_work/stage/fsconfig.patch" "$tango_fsconfig"
if [[ -n "${OP13_TANGO_RECORD:-}" ]]; then
    python3 - "$tango_work/stage/report.json" "$OP13_TANGO_RECORD" "$tango_project" <<'PY'
from pathlib import Path
import sys
source, target, project = [Path(s) for s in sys.argv[1:]]
target = target.absolute()
if target.is_relative_to(project) or any(p.is_symlink() for p in (target, *target.parents)):
    raise SystemExit('Tango record must be a safe path outside the ROM')
target.parent.mkdir(parents=True, exist_ok=True)
target.write_bytes(source.read_bytes())
PY
fi
if [[ "${OP13_TANGO_ROLLBACK_ONLY:-0}" == 1 ]]; then
    std_print '此前 Tango 改动已按当前原包局部撤销'
else
    std_print 'Tango 已按参考 ZIP 原生接入；当前 services.jar 已修复转译 ABI 误判'
fi
