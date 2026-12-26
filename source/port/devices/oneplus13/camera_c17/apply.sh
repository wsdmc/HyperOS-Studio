#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
camera_module="$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]}")")"
camera_python="${OP13_CAMERA_PYTHON:-python3}"
camera_os4="${OP13_CAMERA_OS4_ROOT:?请指定本次未修改的小米原包 OP13_CAMERA_OS4_ROOT}"
camera_donor="${OP13_CAMERA_DONOR_ROOT:?请指定本次一加原包 OP13_CAMERA_DONOR_ROOT}"
if [[ -n "${OP13_CAMERA_AAPT2:-}" ]]; then
    camera_aapt2="$OP13_CAMERA_AAPT2"
elif [[ "${_port_is_msys_win:-false}" == true ]]; then
    camera_aapt2="$(type -P aapt2 2>/dev/null || true)"
    [[ -n "$camera_aapt2" ]] && camera_aapt2="$(cygpath -m -- "$camera_aapt2")"
else
    camera_aapt2="$camera_module/tools/aapt2"
fi
export PYTHONDONTWRITEBYTECODE=1
"$camera_python" -c 'import elftools, capstone, Crypto' || { err_print '缺少 Python 依赖，请安装模块 requirements.txt'; exit 1; }
command -v patchelf >/dev/null || { err_print '缺少 patchelf'; exit 1; }
toolchain_resolve_ndk
[[ -x "$camera_aapt2" ]] || { err_print "aapt2 不可执行：$camera_aapt2"; exit 1; }
# Use the record volume by default: /tmp can be a 4 GiB tmpfs.
# shellcheck disable=SC2154 # port_dir is exported by init_port_env.
camera_record="${OP13_RUNTIME_RECORD_DIR:-$port_dir/devices/oneplus13/records}/camera-c17"
mkdir -p -- "$camera_record"
camera_tmp_root="${TMPDIR:-$camera_record}"
camera_tmp_root="${camera_tmp_root//\\//}"
[[ -d "$camera_tmp_root" && ! -L "$camera_tmp_root" ]] || { err_print "相机临时路径无效：$camera_tmp_root"; exit 1; }
camera_tmp_root="$(_port_pwd_p "$camera_tmp_root")"
"$camera_python" -c 'import shutil,sys
root=sys.argv[1]
if shutil.disk_usage(root).free < 8*1024**3:
    sys.exit("相机临时目录不足 8 GiB："+root)' "$camera_tmp_root"
export TMPDIR="$camera_tmp_root"
camera_work="$(mktemp -d "$camera_tmp_root/op13-camera-build-XXXXXXXX")"
trap 'rm -rf -- "$camera_work"' EXIT
# These variables are exported by the repository init_port_env.
# PORT_TOOL_NDK is set by the framework toolchain resolver.
# shellcheck disable=SC2154
"$camera_python" "$camera_module/build.py" --os4 "$camera_os4" --donor "$camera_donor" \
    --project "$project_dir" --ndk "$PORT_TOOL_NDK" --work "$camera_work/build" \
    --record "$camera_record" --output "$camera_work/payload.zip"
"$camera_python" "$camera_module/permissions.py" \
    --framework "$project_dir/system/system/framework/framework-res.apk" \
    --system-prop "$project_dir/system/system/build.prop" --aapt2 "$camera_aapt2" \
    --payload-dir "$camera_work/build/payload" --output "$camera_record/permissions"
args=(--project "$project_dir" --port "$port_dir" --record "$camera_record")
args+=(--payload "$camera_work/payload.zip" --permission-source "$camera_record/permissions")
args+=(--generation-report "$camera_record/generation.json")
for part in system system_ext product vendor odm; do
    args+=(--metadata "$part" "$(get_part_contexts_path "$part")" "$(get_part_fsconfig_path "$part")")
done
args+=(--policy-output "$(get_config_path oneplus13-camera-c17-policy.cil)")
args+=(--state-output "$(get_config_path oneplus13-camera-c17.json)")
"$camera_python" "$camera_module/install.py" "${args[@]}"
std_print '相机 native/HAL 已按本次原包处理，兼容应用按用户指定素材复用；继续运行杜比和统一 policy 阶段。'
