#!/bin/bash
set -euo pipefail
init_port_env "${1:-}"
patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
: "${DOLBY_NATIVE_CONFIG:?需由机型入口指定杜比来源配置}"
: "${DOLBY_NATIVE_RECORD:?需由组合入口指定记录目录}"
std_print "按当前 ROM 配置执行 DolbyBuiltinPatcher 原生 patch"
# shellcheck disable=SC2154 # tools.sh 的 init_port_env 导出这两个路径。
python3 "$patcher_dir/patch.py" --project "$project_dir" --port "$port_dir" \
    --config "$DOLBY_NATIVE_CONFIG" --record "$DOLBY_NATIVE_RECORD" --apply
std_print "杜比文件与配置已处理；SELinux 由统一 bundle/final-policy 阶段合并"
