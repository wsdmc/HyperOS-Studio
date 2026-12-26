#!/usr/bin/env bash
set -Eeuo pipefail
patch_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
port_root=$(cd -- "$patch_dir/../../.." && pwd -P)
# shellcheck source=../../../tools/apk_patcher.sh
# shellcheck disable=SC1091
source "$port_root/tools/apk_patcher.sh"
[[ $# == 1 ]] || { printf '用法：%s <Settings.apk>\n' "$0" >&2; exit 1; }
apk_path=$1
work_dir=''
cleanup() {
    if [[ -n "$work_dir" && -d "$work_dir" ]]; then
        find "$work_dir" -depth -delete
    fi
}
trap cleanup EXIT
if [[ -n "${APK_PATCHER_SESSION_DIR:-}" ]]; then
    session_dir=$APK_PATCHER_SESSION_DIR
else
    work_dir=$(mktemp -d "${TMPDIR:-/tmp}/op13-refresh-default.XXXXXX")
    session_dir=$work_dir
fi
apk_patcher_open "$session_dir" "$apk_path" apk
# Python validates the unique current-input method before atomically modifying
# one Smali file. A failed module aborts the existing shared session pipeline.
changed_dex=$(PYTHONDONTWRITEBYTECODE=1 python3 "$patch_dir/default_refresh.py" --decoded "$SESSION_DECODE_DIR")
changed_dex="${changed_dex%$'\r'}"
if [[ -n "$changed_dex" ]]; then
    entry_count=$(apk_patcher_entry_count "$apk_path" "$changed_dex")
    entry_count="${entry_count%$'\r'}"
    [[ "$entry_count" == 1 ]] || {
        printf 'Settings 目标 DEX 不唯一：%s\n' "$changed_dex" >&2
        exit 1
    }
    apk_patcher_record_entry "$changed_dex"
    if [[ -n "$work_dir" ]]; then
        apk_patcher_finalize
    fi
    printf '[*] 已接入小米首次默认自定义 120Hz：%s\n' "$changed_dex"
else
    printf '[*] 小米首次默认自定义 120Hz 已接入，保留已有用户选择\n'
fi
