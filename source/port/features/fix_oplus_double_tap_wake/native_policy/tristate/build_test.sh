#!/usr/bin/env bash
# Offline end-to-end entry. All carrier decoding/rebuilding uses apk_patcher.sh.
set -euo pipefail
tri_source=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if (( $# != 4 )); then
    printf '用法：%s <port> <当前解包ROM> <全新记录目录> <输出模块.zip>\n' "$0" >&2
    exit 2
fi
[[ ! -e "$3" && ! -e "$4" ]] || { printf '记录目录和输出ZIP必须是全新路径\n' >&2; exit 2; }
bash "$tri_source/verify_framework.sh" "$1" "$2" "$3"
python3 -B "$tri_source/build_test_module.py" --project "$2" --record "$3" --output "$4"
python3 -B "$tri_source/test_module.py" "$4"
