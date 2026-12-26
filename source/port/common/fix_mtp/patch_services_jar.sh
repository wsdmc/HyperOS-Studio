#!/usr/bin/env bash
set -Eeuo pipefail

module_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
port_root=${OP13_MTP_PORT_ROOT:-$(cd -- "$module_dir/../.." && pwd -P)}
# shellcheck disable=SC1091 # The integration module uses the existing framework tool.
source "$port_root/tools/apk_patcher.sh"
export PYTHONDONTWRITEBYTECODE=1

(( $# >= 1 && $# <= 2 )) || { printf 'Usage: %s <services.jar> [report-dir]\n' "$0" >&2; exit 2; }
_bs='\'
_fs='/'
arg1="${1//"$_bs"/"$_fs"}"
archive=$(realpath -e -- "$arg1")
[[ -f "$archive" && ! -L "$arg1" && "$archive" == "$arg1" ]] || {
    printf 'services.jar must be a regular absolute file without symlink parents.\n' >&2
    exit 1
}
work=$(mktemp -d "${TMPDIR:-/tmp}/usb-cache-patch.XXXXXX")
cleanup() { find "$work" -depth -delete; }
trap cleanup EXIT
report=${2:-"$work/report"}
mkdir -p -- "$report"
mkdir -p -- "$work/session"
APK_PATCHER_TARGET_CLASSES='Lcom/android/server/usb/UsbDeviceManager$UsbHandlerLegacy;' apk_patcher_open "$work/session" "$archive" jar
python3 "$module_dir/patch_usb_cache.py" --session "$SESSION_DIR" --report "$report"
if [[ ! -s "$SESSION_DIR/changed.entries" ]]; then
    printf 'USB live-config guard already applied; services.jar unchanged.\n'
    exit 0
fi
apk_patcher_finalize
printf 'USB live-config guard applied using current services.jar.\n'
