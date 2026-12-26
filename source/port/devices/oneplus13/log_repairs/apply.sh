#!/usr/bin/env bash
# Device composition seam: loaded once by port_main after all carrier writers.
set -uo pipefail
init_port_env "${1:-}" || return $?
repair_module=$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]}")") || return $?
repair_bundle="$repair_module/bundle"
repair_lock=${OP13_REPAIR_BUILD_LOCK:-${TMPDIR:-${TMP:-${TEMP:-/tmp}}}/op13-port-log-repairs.lock}
repair_lock="${repair_lock//"$_port_bs"/"$_port_fs"}"
if [[ "${_port_is_msys_win:-false}" == true ]]; then
    repair_lock="$(cygpath -m -- "$repair_lock")" || return $?
fi
# Read-only tool resolution precedes the defaults mutation.
if [[ -z "${DEFAULTS_AAPT2:-}" ]]; then
    toolchain_resolve_apktool || return $?
else
    check_file_exists "$DEFAULTS_AAPT2" || return $?
fi
repair_archive_present=false
# shellcheck disable=SC2154 # Current roots are exported by init_port_env.
for repair_target in system_ext/framework/miui-services.jar \
    product/priv-app/MIUISecurityCenter/MIUISecurityCenter.apk \
    system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk \
    product/priv-app/MIShare/MIShare.apk product/app/MiLinkOS4Cn/MiLinkOS4Cn.apk; do
    if [[ -e "$project_dir/$repair_target" ]]; then repair_archive_present=true; fi
done
if [[ "$repair_archive_present" == true || -n "${OP13_LOG_REPAIRS_EXPERIMENTS:-}" ]]; then
    toolchain_resolve_apktool || return $?
    toolchain_resolve_zipalign || return $?
    command -v java >/dev/null || { err_print '缺少当前java'; return 1; }
fi
if [[ "$repair_archive_present" == true ]]; then
    for repair_command in zip unzip; do
        command -v "$repair_command" >/dev/null || { err_print "缺少当前archive工具: $repair_command"; return 1; }
    done
fi
# shellcheck disable=SC2154 # MiLink helper uses existing framework tool inputs.
if [[ -e "$project_dir/product/app/MiLinkOS4Cn/MiLinkOS4Cn.apk" ]]; then
    command -v javac >/dev/null || { err_print '缺少当前javac'; return 1; }
    check_file_exists "$port_dir/host_tools/apktool_3.0.3.jar" || return $?
    if [[ "${_port_is_msys_win:-false}" == true ]]; then
        repair_d8="${PORT_D8:-$port_dir/host_tools/android-build-tools/d8.cmd}"
        [[ -f "$repair_d8" ]] || repair_d8="$port_dir/host_tools/android-build-tools/lib/d8.jar"
        check_file_exists "$repair_d8" || return $?
    else
        check_file_exists "${PORT_D8:-$port_dir/host_tools/android-build-tools/d8}" || return $?
        [[ -x "${PORT_D8:-$port_dir/host_tools/android-build-tools/d8}" ]] || {
            err_print '当前D8不可执行'; return 1;
        }
    fi
    check_file_exists "${PORT_ANDROID_JAR:-$port_dir/host_tools/android-sdk37/android.jar}" || return $?
fi
# shellcheck disable=SC2154 # init_port_env exports the current roots.
repair_args=(--project "$project_dir" --port "$port_dir" --lock "$repair_lock"
    --experiments "${OP13_LOG_REPAIRS_EXPERIMENTS:-}")
if [[ -n "${OP13_LOG_REPAIRS_RECORD_ROOT:-}" ]]; then
    repair_args+=(--record "$OP13_LOG_REPAIRS_RECORD_ROOT")
fi
for repair_part in system system_ext product vendor odm mi_ext mi_product; do
    repair_contexts=$(get_part_contexts_path "$repair_part") || return $?
    repair_fsconfig=$(get_part_fsconfig_path "$repair_part") || return $?
    repair_args+=(--metadata "$repair_part" "$repair_contexts" "$repair_fsconfig")
done
repair_record=$(python3 -B "$repair_module/preflight.py" "${repair_args[@]}") || return $?
export OP13_REPAIR_BUILD_LOCK="$repair_lock" OP13_REPAIR_BUNDLE_ROOT="$repair_bundle"
export OP13_LOG_REPAIRS_RECORD_ROOT="$repair_record"
export PYTHONDONTWRITEBYTECODE=1
# The descriptor remains inherited by all shell children and nested heavy calls.
exec 9<> "$repair_lock" || return $?
flock -x 9 || return $?
export OP13_REPAIR_LOCK_HELD=1
export OP13_REPAIR_META_LOCK_SYSTEM="$repair_record/.meta-system.lock"
export OP13_REPAIR_META_LOCK_SYSTEM_EXT="$repair_record/.meta-system_ext.lock"
export OP13_REPAIR_META_LOCK_PRODUCT="$repair_record/.meta-product.lock"
: > "$OP13_REPAIR_META_LOCK_SYSTEM"
: > "$OP13_REPAIR_META_LOCK_SYSTEM_EXT"
: > "$OP13_REPAIR_META_LOCK_PRODUCT"
std_print "自动日志补丁：当前输入，记录 $repair_record"
repair_cleanup_helpers() {
    rm -f -- "$OP13_REPAIR_META_LOCK_SYSTEM" "$OP13_REPAIR_META_LOCK_SYSTEM_EXT" \
        "$OP13_REPAIR_META_LOCK_PRODUCT" "$repair_record/.exp.preflight" \
        "$repair_record/.exp.preflight.tmp" "$repair_record/.exp.gate" \
        "$repair_record/.exp.gate.tmp"
    unset OP13_REPAIR_META_LOCK_SYSTEM OP13_REPAIR_META_LOCK_SYSTEM_EXT OP13_REPAIR_META_LOCK_PRODUCT
    unset -f repair_run_row repair_run_miui_rows repair_report_fail repair_cleanup_helpers 2>/dev/null || true
}
repair_run_row() {
    local r_events="$1" r_fail="$2" r_id="$3" r_apply="$4" r_env="$5" r_out="$6"
    local r_shared_session="${7:-}" r_defer_finalize="${8:-0}" r_rc
    std_print "APPLY: $r_id"
    printf 'begin\t%s\t%s\n' "$r_id" "$(date +%s)" >> "$r_events"
    (
        # Standalone invocation preserves each module's errexit and trap behavior.
        set +e
        set +u
        set +o pipefail
        unset APK_PATCHER_SESSION_DIR SESSION_DIR ARCHIVE_PATH ARCHIVE_KIND
        unset DECODE_DIR SNAPSHOT_DIR UI_LOG_PROTECTED_PROJECT UI_LOG_BOOT_ARTIFACT_CLEANUP
        unset SESSION_ARCHIVE_PATH SESSION_ARCHIVE_KIND SESSION_DECODE_DIR SESSION_SNAPSHOT_DIR
        unset INTERCONNECT_HEAVY_RUNNER OP13_MIUI_SERVICES_SHARED_SESSION OP13_MIUI_SERVICES_DEFER_FINALIZE
        unset -f ui_log_boot_artifact_cleanup 2>/dev/null || true
        export "$r_env=$r_out"
        export OP13_REPAIR_RECORD_DIR="$r_out"
        export OP13_FREEZE_WORK_DIR="$r_out/work"
        export OP13_SLA_WORK_DIR="$r_out/work"
        export UI_LOG_TARGETS=systemui
        if [[ -n "$r_shared_session" ]]; then
            export OP13_MIUI_SERVICES_SHARED_SESSION="$r_shared_session"
            export OP13_MIUI_SERVICES_DEFER_FINALIZE="$r_defer_finalize"
        fi
        # shellcheck disable=SC2154 # The identity snapshot stays inherited.
        set -- "$project_dir"
        # shellcheck disable=SC1090 # Fixed registry was validated before mutation.
        source "$r_apply"
    ) < /dev/null > "${r_out%/*}/module.log" 2>&1
    r_rc=$?
    printf 'end\t%s\t%s\n' "$r_id" "$r_rc" >> "$r_events"
    if (( r_rc != 0 )); then
        printf '%s\t%s\t%s\n' "$r_id" "$r_rc" "${r_out%/*}/module.log" > "$r_fail"
        return "$r_rc"
    fi
    std_print "DONE: $r_id"
    return 0
}
repair_run_miui_rows() {
    local m_events="$1" m_fail="$2"
    shift 2
    local -a m_rows=("$@")
    local m_count=${#m_rows[@]}
    local m_session="" m_idx m_line m_id m_apply m_env m_out m_defer m_rc=0
    if (( m_count == 0 )); then
        return 0
    fi
    if (( m_count > 1 )); then
        m_session="$repair_record/.miui-services-session"
        rm -rf -- "$m_session"
        mkdir -p -- "$m_session"
    fi
    for (( m_idx = 0; m_idx < m_count; m_idx++ )); do
        m_line="${m_rows[$m_idx]}"
        IFS=$'\t' read -r m_id m_apply m_env m_out <<< "$m_line"
        m_defer=0
        if (( m_count > 1 && m_idx + 1 < m_count )); then
            m_defer=1
        fi
        if ! repair_run_row "$m_events" "$m_fail" "$m_id" "$m_apply" "$m_env" "$m_out" "$m_session" "$m_defer"; then
            m_rc=$?
            break
        fi
    done
    if [[ -n "$m_session" ]]; then
        rm -rf -- "$m_session"
    fi
    return "$m_rc"
}
repair_report_fail() {
    local f_id f_rc f_log
    IFS=$'\t' read -r f_id f_rc f_log < "$1"
    rm -f -- "$1"
    err_print "FAIL: $f_id (exit $f_rc); $f_log"
    tail -n 12 -- "$f_log" >&2
    printf '{"state":"failed","module":"%s","exit_code":%s}\n' "$f_id" "$f_rc" > "$repair_record/result.json"
    return "$f_rc"
}
repair_miui_rows=()
repair_native_rows=()
repair_systemui_rows=()
repair_sidebar_rows=()
repair_mishare_rows=()
repair_mxbt_rows=()
repair_seq_rows=()
while IFS= read -r -u 3 repair_line; do
    [[ -n "$repair_line" ]] || continue
    IFS=$'\t' read -r repair_id _ <<< "$repair_line"
    case "$repair_id" in
        mimd-capability|sla-capability)
            repair_miui_rows+=("$repair_line") ;;
        native-rendering-logs)
            repair_native_rows+=("$repair_line") ;;
        systemui-clock-logs)
            repair_systemui_rows+=("$repair_line") ;;
        sidebar-lifecycle)
            repair_sidebar_rows+=("$repair_line") ;;
        mishare-interconnect)
            repair_mishare_rows+=("$repair_line") ;;
        mxbluetooth-lifecycle)
            repair_mxbt_rows+=("$repair_line") ;;
        *)
            repair_seq_rows+=("$repair_line") ;;
    esac
done 3< "$repair_record/plan.tsv"
for repair_line in "${repair_seq_rows[@]}"; do
    IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
    if ! repair_run_row "$repair_record/events.tsv" "$repair_record/.fail.seq" \
        "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output"; then
        repair_report_fail "$repair_record/.fail.seq"
        repair_status=$?
        repair_cleanup_helpers
        return "$repair_status"
    fi
done
repair_mem_kb=$(awk '/^MemTotal:/ {print $2; exit}' /proc/meminfo 2>/dev/null || echo 0)
repair_exp_parallel=false
repair_pid_exp=""
if (( repair_mem_kb >= 10485760 )) && [[ -n "${OP13_LOG_REPAIRS_EXPERIMENTS:-}" ]]; then
    repair_experiment_args=()
    IFS=',' read -r -a repair_experiments <<< "$OP13_LOG_REPAIRS_EXPERIMENTS"
    for repair_experiment in "${repair_experiments[@]}"; do
        repair_experiment_args+=(--experiment "$repair_experiment")
    done
    rm -f -- "$repair_record/.exp.preflight" "$repair_record/.exp.gate"
    # Run boot_experiments preflight before carriers start mutating metadata,
    # then build framework.jar in parallel and gate publication until all carriers exit.
    # shellcheck disable=SC2154 # Existing tools owns both roots.
    OP13_BOOT_EXPERIMENTS_PREFLIGHT_DONE="$repair_record/.exp.preflight" \
    OP13_BOOT_EXPERIMENTS_PUBLISH_GATE="$repair_record/.exp.gate" \
    python3 -B "$repair_module/boot_experiments.py" --port "$port_dir" --project "$project_dir" \
        --record "$repair_record/experiments" "${repair_experiment_args[@]}" > "$repair_record/experiments.log" 2>&1 &
    repair_pid_exp=$!
    while [[ ! -f "$repair_record/.exp.preflight" ]] && kill -0 "$repair_pid_exp" 2>/dev/null; do
        sleep 0.05
    done
    if [[ ! -f "$repair_record/.exp.preflight" ]]; then
        wait "$repair_pid_exp"
        repair_status=$?
        if (( repair_status != 0 )); then
            err_print "framework实验失败 (exit $repair_status); $repair_record/experiments.log"
            tail -n 12 -- "$repair_record/experiments.log" >&2
            printf '{"state":"failed","module":"boot-experiments","exit_code":%s}\n' "$repair_status" > "$repair_record/result.json"
            repair_cleanup_helpers
            return "$repair_status"
        fi
        repair_pid_exp=""
    else
        repair_exp_parallel=true
    fi
fi
if (( repair_mem_kb >= 10485760 )); then
    # Balanced 5-lane carrier execution: independent APKs/JARs decode & finalize concurrently,
    # while partition metadata preflight/publish sections serialize via per-partition flock.
    repair_lane_names=(miui systemui sidebar mishare mxbt)
    repair_lane_pids=()
    for repair_lane in "${repair_lane_names[@]}"; do
        : > "$repair_record/.events.${repair_lane}.tsv"
        rm -f -- "$repair_record/.fail.${repair_lane}"
    done
    (
        repair_run_miui_rows "$repair_record/.events.miui.tsv" "$repair_record/.fail.miui" \
            "${repair_miui_rows[@]}" || exit $?
        for repair_line in "${repair_native_rows[@]}"; do
            IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
            repair_run_row "$repair_record/.events.miui.tsv" "$repair_record/.fail.miui" \
                "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output" || exit $?
        done
    ) &
    repair_lane_pids+=($!)
    (
        for repair_line in "${repair_systemui_rows[@]}"; do
            IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
            repair_run_row "$repair_record/.events.systemui.tsv" "$repair_record/.fail.systemui" \
                "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output" || exit $?
        done
    ) &
    repair_lane_pids+=($!)
    (
        for repair_line in "${repair_sidebar_rows[@]}"; do
            IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
            repair_run_row "$repair_record/.events.sidebar.tsv" "$repair_record/.fail.sidebar" \
                "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output" || exit $?
        done
    ) &
    repair_lane_pids+=($!)
    (
        for repair_line in "${repair_mishare_rows[@]}"; do
            IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
            repair_run_row "$repair_record/.events.mishare.tsv" "$repair_record/.fail.mishare" \
                "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output" || exit $?
        done
    ) &
    repair_lane_pids+=($!)
    (
        for repair_line in "${repair_mxbt_rows[@]}"; do
            IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
            repair_run_row "$repair_record/.events.mxbt.tsv" "$repair_record/.fail.mxbt" \
                "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output" || exit $?
        done
    ) &
    repair_lane_pids+=($!)
    repair_first_fail=""
    for repair_lane_idx in "${!repair_lane_names[@]}"; do
        repair_lane="${repair_lane_names[$repair_lane_idx]}"
        wait "${repair_lane_pids[$repair_lane_idx]}"
        repair_lane_rc=$?
        if (( repair_lane_rc != 0 )) && [[ -z "$repair_first_fail" ]]; then
            repair_first_fail="$repair_record/.fail.${repair_lane}"
        fi
    done
    for repair_lane in "${repair_lane_names[@]}"; do
        cat "$repair_record/.events.${repair_lane}.tsv" >> "$repair_record/events.tsv"
        rm -f -- "$repair_record/.events.${repair_lane}.tsv"
    done
    if [[ -n "$repair_first_fail" ]]; then
        if [[ "$repair_exp_parallel" == true ]]; then
            printf 'fail\n' > "$repair_record/.exp.gate.tmp"
            mv -f -- "$repair_record/.exp.gate.tmp" "$repair_record/.exp.gate"
            wait "$repair_pid_exp" || true
        fi
        for repair_lane in "${repair_lane_names[@]}"; do
            if [[ "$repair_record/.fail.${repair_lane}" != "$repair_first_fail" ]]; then
                rm -f -- "$repair_record/.fail.${repair_lane}"
            fi
        done
        repair_report_fail "$repair_first_fail"
        repair_status=$?
        repair_cleanup_helpers
        return "$repair_status"
    fi
elif (( repair_mem_kb >= 5242880 )); then
    : > "$repair_record/.events.sys.tsv"
    : > "$repair_record/.events.prod.tsv"
    rm -f -- "$repair_record/.fail.sys" "$repair_record/.fail.prod"
    (
        repair_run_miui_rows "$repair_record/.events.sys.tsv" "$repair_record/.fail.sys" \
            "${repair_miui_rows[@]}" || exit $?
        for repair_line in "${repair_native_rows[@]}" "${repair_systemui_rows[@]}"; do
            IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
            repair_run_row "$repair_record/.events.sys.tsv" "$repair_record/.fail.sys" \
                "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output" || exit $?
        done
    ) &
    repair_pid_sys=$!
    (
        for repair_line in "${repair_sidebar_rows[@]}" "${repair_mishare_rows[@]}" "${repair_mxbt_rows[@]}"; do
            IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
            repair_run_row "$repair_record/.events.prod.tsv" "$repair_record/.fail.prod" \
                "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output" || exit $?
        done
    ) &
    repair_pid_prod=$!
    wait "$repair_pid_sys"
    repair_rc_sys=$?
    wait "$repair_pid_prod"
    repair_rc_prod=$?
    cat "$repair_record/.events.sys.tsv" "$repair_record/.events.prod.tsv" >> "$repair_record/events.tsv"
    rm -f -- "$repair_record/.events.sys.tsv" "$repair_record/.events.prod.tsv"
    if (( repair_rc_sys != 0 )); then
        rm -f -- "$repair_record/.fail.prod"
        repair_report_fail "$repair_record/.fail.sys"
        repair_status=$?
        repair_cleanup_helpers
        return "$repair_status"
    fi
    if (( repair_rc_prod != 0 )); then
        repair_report_fail "$repair_record/.fail.prod"
        repair_status=$?
        repair_cleanup_helpers
        return "$repair_status"
    fi
else
    if ! repair_run_miui_rows "$repair_record/events.tsv" "$repair_record/.fail.seq" \
        "${repair_miui_rows[@]}"; then
        repair_report_fail "$repair_record/.fail.seq"
        repair_status=$?
        repair_cleanup_helpers
        return "$repair_status"
    fi
    for repair_line in "${repair_native_rows[@]}" "${repair_systemui_rows[@]}" \
        "${repair_sidebar_rows[@]}" "${repair_mishare_rows[@]}" "${repair_mxbt_rows[@]}"; do
        IFS=$'\t' read -r repair_id repair_apply repair_record_env repair_output <<< "$repair_line"
        if ! repair_run_row "$repair_record/events.tsv" "$repair_record/.fail.seq" \
            "$repair_id" "$repair_apply" "$repair_record_env" "$repair_output"; then
            repair_report_fail "$repair_record/.fail.seq"
            repair_status=$?
            repair_cleanup_helpers
            return "$repair_status"
        fi
    done
fi
if [[ "$repair_exp_parallel" == true ]]; then
    printf 'ok\n' > "$repair_record/.exp.gate.tmp"
    mv -f -- "$repair_record/.exp.gate.tmp" "$repair_record/.exp.gate"
    wait "$repair_pid_exp"
    repair_status=$?
    if (( repair_status != 0 )); then
        err_print "framework实验失败 (exit $repair_status); $repair_record/experiments.log"
        tail -n 12 -- "$repair_record/experiments.log" >&2
        printf '{"state":"failed","module":"boot-experiments","exit_code":%s}\n' "$repair_status" > "$repair_record/result.json"
        repair_cleanup_helpers
        return "$repair_status"
    fi
elif [[ -n "${OP13_LOG_REPAIRS_EXPERIMENTS:-}" && -z "$repair_pid_exp" && ! -f "$repair_record/experiments/result.json" ]]; then
    repair_experiment_args=()
    IFS=',' read -r -a repair_experiments <<< "$OP13_LOG_REPAIRS_EXPERIMENTS"
    for repair_experiment in "${repair_experiments[@]}"; do
        repair_experiment_args+=(--experiment "$repair_experiment")
    done
    # shellcheck disable=SC2154 # Existing tools owns both roots.
    python3 -B "$repair_module/boot_experiments.py" --port "$port_dir" --project "$project_dir" \
        --record "$repair_record/experiments" "${repair_experiment_args[@]}" > "$repair_record/experiments.log" 2>&1
    repair_status=$?
    if (( repair_status != 0 )); then
        err_print "framework实验失败 (exit $repair_status); $repair_record/experiments.log"
        tail -n 12 -- "$repair_record/experiments.log" >&2
        printf '{"state":"failed","module":"boot-experiments","exit_code":%s}\n' "$repair_status" > "$repair_record/result.json"
        repair_cleanup_helpers
        return "$repair_status"
    fi
fi
repair_cleanup_helpers
printf '{"state":"selected_repairs_completed","device_tested":false}\n' > "$repair_record/result.json"
std_print "8项选定补丁完成；蓝牙HAL/JNI、charger及TouchFeature撤回项不执行，日志属性由defaults处理"
