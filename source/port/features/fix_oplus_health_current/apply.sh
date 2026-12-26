#!/usr/bin/env bash
# Loaded in the existing port_main/tools environment, in its isolated shell.
set -euo pipefail
init_port_env "${1:-}"

health_current_apply() (
    local module_dir target work compiler
    module_dir="$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]}")")"
    # project_dir is supplied by init_port_env.
    # shellcheck disable=SC2154
    target="$project_dir/vendor/bin/hw/android.hardware.health-service.qti"
    if [[ ! -e "$target" && ! -L "$target" ]]; then
        warn_print 'Health HAL 不存在，跳过瞬时电流单位适配'
        return 0
    fi
    if [[ ! -f "$target" || -L "$target" || "$(_port_realpath -- "$target")" != "$target" ]]; then
        err_print "Health HAL 不是无链接的普通目标文件：$target"
        return 1
    fi
    : "${OP13_HEALTH_CURRENT_PROFILE_FILE:?Device entry must supply the current unit/sign profile}"
    # init_port_env supplies project_dir and port_dir.
    # shellcheck disable=SC2154
    local -a profile_args=(--profile "$OP13_HEALTH_CURRENT_PROFILE_FILE"
                         --project "$project_dir" --port "$port_dir")
    if [[ -n "${OP13_HEALTH_CURRENT_RECORD_DIR:-}" ]]; then
        profile_args+=(--record "$OP13_HEALTH_CURRENT_RECORD_DIR")
    fi
    python3 -B "$module_dir/validate_profile.py" "${profile_args[@]}"
    if ! python3 -B -c 'import capstone, elftools' >/dev/null 2>&1; then
        err_print 'Health 电流补丁需要当前 Python 3 的 capstone 和 pyelftools'
        return 1
    fi
    toolchain_resolve_ndk
    # PORT_TOOL_NDK is resolved by the existing toolchain helper.
    # shellcheck disable=SC2154
    if [[ "${_port_is_msys_win:-false}" == true ]]; then
        compiler="$PORT_TOOL_NDK/toolchains/llvm/prebuilt/windows-x86_64/bin/aarch64-linux-android33-clang.exe"
        [[ -x "$compiler" ]] || compiler="$PORT_TOOL_NDK/toolchains/llvm/prebuilt/windows-x86_64/bin/aarch64-linux-android33-clang.cmd"
    else
        compiler="$PORT_TOOL_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android33-clang"
    fi
    if [[ ! -x "$compiler" ]]; then
        err_print '所选 NDK 缺少当前主机 ARM64 Android 33 clang'
        return 1
    fi
    work="$(mktemp -d "${TMPDIR:-/tmp}/op13-health-current.XXXXXX")"
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM HUP
    python3 -B "$module_dir/patch.py" --input "$target" \
        --output "$work/health" --compiler "$compiler" \
        --work "$work/build" --report "$work/patch.json" >"$work/build.log"
    # Content-only replacement: retain existing attributes and unchanged
    # contexts/fsconfig; do not copy the target's data over the candidate.
    if [[ "${_port_is_msys_win:-false}" == true ]]; then
        touch -r "$target" "$work/health" 2>/dev/null || true
    else
        cp --attributes-only --preserve=all -- "$target" "$work/health"
    fi
    if [[ -n "${OP13_HEALTH_CURRENT_RECORD_DIR:-}" ]]; then
        mkdir -p -- "$OP13_HEALTH_CURRENT_RECORD_DIR"
        replace_file_if_different "$work/patch.json" "$OP13_HEALTH_CURRENT_RECORD_DIR/patch.json"
        replace_file_if_different "$work/build.log" "$OP13_HEALTH_CURRENT_RECORD_DIR/build.log"
    fi
    replace_file_if_different "$work/health" "$target"
    std_print 'Health 瞬时电流已转换为 µA、充电正值；平均电流保留原能力'
)

health_current_apply
