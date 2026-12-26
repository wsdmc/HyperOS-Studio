#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
wallet_module="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
: "${COS_WALLET_CONFIG:?需由一加13入口指定钱包来源配置}"
: "${COS_WALLET_RECORD:?需由组合入口指定构建记录目录}"
std_print '复用已改好的钱包应用和 LSP JAR；八个澎湃系统文件按当前 ROM patch'
# shellcheck disable=SC2154 # tools.sh exports project_dir and port_dir.
python3 "$wallet_module/build.py" --project "$project_dir" --port "$port_dir" \
    --config "$COS_WALLET_CONFIG" --record "$COS_WALLET_RECORD" --apply
std_print '钱包文件与 metadata 已处理；SELinux 继续由 bundle/Maga 阶段合并'
