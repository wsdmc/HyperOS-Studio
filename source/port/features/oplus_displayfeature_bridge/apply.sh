#!/bin/bash
set -euo pipefail
init_port_env "${1:-}"
patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
: "${DISPLAYFEATURE_STACK_PROFILE:?机型入口必须指定显示能力 profile}"
: "${DISPLAYFEATURE_COLOROS_ROOT:?机型入口必须指定本次 ColorOS 来源目录}"
: "${DISPLAYFEATURE_STACK_RECORD:?机型入口必须指定本次显示记录目录}"
: "${DISPLAYFEATURE_FUSION_PAYLOAD:?机型入口必须指定经过审核的 Fusion 输入目录}"
: "${DISPLAYFEATURE_FUSION_PANEL_IDS:?机型入口必须指定实际面板 ID}"
: "${PORT_SOURCE_DEVICE_FEATURE_FILE:?框架尚未解析当前机型 XML}"
# tools.sh owns the project paths; special tools use the framework resolver.
# shellcheck disable=SC2154,SC1091
source "$port_dir/tools/toolchain.sh"
toolchain_resolve_ndk
std_print "从本次 ROM 现场 patch 显示链，构建 HAL/STC 并接入原厂 Fusion/CWB"
# init_port_env supplies the framework's canonical project and port paths.
# shellcheck disable=SC2154
args=(--project "$project_dir" --port "$port_dir" --output "$DISPLAYFEATURE_STACK_RECORD"
      --profile "$DISPLAYFEATURE_STACK_PROFILE" --feature-xml "$PORT_SOURCE_DEVICE_FEATURE_FILE"
      --ndk "$PORT_TOOL_NDK" --coloros "$DISPLAYFEATURE_COLOROS_ROOT"
      --cwb-backend coloros-native --fusion-roi-backend hardware-cwb
      --fusion-payload "$DISPLAYFEATURE_FUSION_PAYLOAD" --apply)
read -r -a fusion_panel_ids <<< "$DISPLAYFEATURE_FUSION_PANEL_IDS"
for fusion_panel_id in "${fusion_panel_ids[@]}"; do
    [[ "$fusion_panel_id" =~ ^[1-9][0-9]{0,18}$ ]] || {
        err_print "Fusion 面板 ID 格式无效"
        exit 1
    }
    args+=(--panel-id "$fusion_panel_id")
done
# Immutable identities are centralized by init_port_env. Only path-safe
# model identifiers are useful as calibrated-resource aliases.
if [[ "${PORT_SOURCE_DEVICE_MODEL:-}" =~ ^[A-Za-z0-9_.-]+$ ]]; then
    args+=(--model-alias "$PORT_SOURCE_DEVICE_MODEL")
fi
if [[ -n "${DISPLAYFEATURE_COLOR_PROP_FILE:-}" ]]; then
    args+=(--color-props "$DISPLAYFEATURE_COLOR_PROP_FILE")
fi
python3 -B "$patcher_dir/native_stack/patch.py" "${args[@]}"
std_print "显示组件已写入真实分区；SELinux 由后续 bundle/Maga 阶段合并"
