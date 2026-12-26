#!/usr/bin/env bash
# Merge this directory as common/privacy_cloud_patch; sourced by port_main.sh.
set -euo pipefail
init_port_env "${1:-}"

privacy_plugin_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck disable=SC2154 # tools.sh exports the current checkout and project.
privacy_port_root=$_port_root_dir
# Stable per resolved project, independent of a caller's timestamped build record.
# shellcheck disable=SC2154 # project_dir is resolved by init_port_env.
privacy_record=${PRIVACY_PATCH_RECORD:-"$(dirname -- "$project_dir")/.$(basename -- "$project_dir")-privacy-cloud-record"}
privacy_profiles=${PRIVACY_PATCH_PROFILES:-guard,security,systemhelper,analytics,msa,installer,trust,misight,market,aicr,wmsvc,hypercomm,registration}
toolchain_resolve_apktool
toolchain_resolve_zipalign
if (( ${#PORT_TOOL_APKTOOL_COMMAND[@]} != 3 )) || [[ "${PORT_TOOL_APKTOOL_COMMAND[1]}" != -jar ]]; then
    err_print '隐私补丁需要 local.properties 的 apktool 指向原工具链 JAR'
    exit 2
fi
privacy_apktool=${PORT_TOOL_APKTOOL_COMMAND[2]}
std_print '语义定位已保留隐私修复；精确撤回选定 0.9.8 新增分支，候选通过后写入'
# shellcheck disable=SC2154 # project_dir is set by init_port_env.
PYTHONDONTWRITEBYTECODE=1 python3 "$privacy_plugin_dir/build_project.py" \
    --project "$project_dir" --port "$privacy_port_root" --record "$privacy_record" \
    --apktool "$privacy_apktool" --zipalign "$PORT_TOOL_ZIPALIGN" --profiles "$privacy_profiles" --install
std_print '隐私修复与选择性撤回已写工作树；Analytics／MiTrust／手机管家保留，真机待验证'
