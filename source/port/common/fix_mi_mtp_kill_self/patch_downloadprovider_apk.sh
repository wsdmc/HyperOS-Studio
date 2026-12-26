#!/usr/bin/env bash
set -Eeuo pipefail

patcher_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
port_root=$(cd -- "$patcher_dir/../.." && pwd)
# shellcheck source=../../tools/apk_patcher.sh
# shellcheck disable=SC1091 # Resolve the existing tool through the module root.
source "$port_root/tools/apk_patcher.sh"
if [[ "${_port_is_msys_win:-false}" == true ]]; then
	patcher_dir=$(_port_pwd_p "$patcher_dir")
	port_root=$(_port_pwd_p "$port_root")
fi
export PYTHONDONTWRITEBYTECODE=1

(( $# >= 1 && $# <= 2 )) || {
	printf '用法：%s <DownloadProvider.apk> [report-dir]\n' "$0" >&2
	exit 1
}
archive=$1
[[ -f "$archive" && ! -L "$archive" ]] || {
	printf 'DownloadProvider APK 必须是普通文件：%s\n' "$archive" >&2
	exit 1
}
archive=$(realpath -e -- "$archive")
work=$(mktemp -d "${TMPDIR:-/tmp}/downloadprovider-guard.XXXXXX")
if [[ "${_port_is_msys_win:-false}" == true ]]; then
	archive=$(cygpath -m -- "$archive")
	work=$(_port_pwd_p "$work")
fi
cleanup() {
	if [[ -n "$work" && -d "$work" ]]; then
		find "$work" -depth -delete
	fi
}
trap cleanup EXIT
report=${2:-"$work/report"}
mkdir -p -- "$report"
report=$(realpath -e -- "$report")

apk_patcher_resolve_apktool
apk_patcher_resolve_zipalign
# Full current-input decode is required to compile versionCode in the manifest.
"${APK_PATCHER_APKTOOL_COMMAND[@]}" d -j 4 -f -o "$work/decoded" "$archive"
python3 "$patcher_dir/patch_downloadprovider.py" --session "$work" --report "$report"
if [[ ! -s "$work/changed.entries" ]]; then
	printf 'DownloadProvider 已有完整防自杀补丁及最大版本号，保持 APK 原样。\n'
	exit 0
fi
cp -a -- "$archive" "$work/original.archive"
printf '%s\n' "$archive" > "$work/archive.path"
printf 'apk\n' > "$work/archive.kind"
touch "$work/ready"
SESSION_DIR=$work
SESSION_ARCHIVE_PATH=$archive
SESSION_ARCHIVE_KIND=apk
SESSION_DECODE_DIR="$work/decoded"
export SESSION_DIR SESSION_ARCHIVE_PATH SESSION_ARCHIVE_KIND SESSION_DECODE_DIR
apk_patcher_finalize
python3 "$APK_PATCHER_SIGNING_TOOL" extract "$archive" "$work/signing.after" >/dev/null
cmp -s -- "$work/signing.before" "$work/signing.after"
"$APK_PATCHER_ZIPALIGN_COMMAND" -c -P 16 4 "$archive"
printf 'DownloadProvider 开机空闲自杀已阻断；versionCode=2147483647。\n'
