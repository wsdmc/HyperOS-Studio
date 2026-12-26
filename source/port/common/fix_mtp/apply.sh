#!/usr/bin/env bash
set -Eeuo pipefail
patcher_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
port_root=$(cd -- "$patcher_dir/../.." && pwd -P)
init_port_env "${1:-}"
export PYTHONDONTWRITEBYTECODE=1
check_part_exists system
std_print '修复当前 USB configfs 与框架缓存状态'
# shellcheck disable=SC1091 # Shared staged publisher resolved from the current port.
source "$port_root/common/fix_mtp/transaction.sh"
usb_patch_transaction usb "$port_root"
std_print 'USB 处理完成'
