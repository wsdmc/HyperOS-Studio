#!/usr/bin/env bash
set -Eeuo pipefail

PATCHER_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
PORT_DIR=$(cd -- "$PATCHER_DIR/../.." && pwd -P)
APK_PATCHER="$PORT_DIR/tools/apk_patcher.sh"

log() { printf '[*] %s\n' "$*"; }
fail() { printf '[!] %s\n' "$*" >&2; exit 1; }
WORK_DIR=''
SESSION_MODE=0
cleanup() {
    if (( SESSION_MODE == 0 )) && [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
        find "$WORK_DIR" -depth -delete >/dev/null 2>&1 || true
    fi
}
# shellcheck disable=SC1090
source "$APK_PATCHER"

(( $# == 1 )) || fail "用法：$0 <Settings.apk>"
APK_PATH=$1
[[ -f "$APK_PATH" && ! -L "$APK_PATH" ]] || fail "找不到 Settings.apk：$APK_PATH"
APK_PATH=$(cd -- "$(dirname -- "$APK_PATH")" && pwd -P)/$(basename -- "$APK_PATH")
APK_DIR=$(dirname -- "$APK_PATH")
if [[ -n "${APK_PATCHER_SESSION_DIR:-}" ]]; then
    SESSION_MODE=1
    SESSION_DIR="$APK_PATCHER_SESSION_DIR"
else
    WORK_DIR=$(mktemp -d "${SETTINGS_APK_PATCH_TMPDIR:-$APK_DIR}/.settings-apk-patcher.XXXXXX")
    SESSION_DIR="$WORK_DIR"
    trap cleanup EXIT
fi
APK_PATCHER_TARGET_CLASSES='Lcom/android/settings/faceunlock/' apk_patcher_open "$SESSION_DIR" "$APK_PATH" apk || fail "无法打开 Settings.apk 会话"
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

python3 "$PATCHER_DIR/patch.py" "$SESSION_DIR" "$SESSION_DIR/face-report" || fail "人脸语义补丁失败"
if (( SESSION_MODE == 1 )); then
    log "已登记人脸目标 DEX 修改，等待统一回编译"
else
    apk_patcher_finalize || fail "Settings.apk 最终回编译失败"
    log "APPLY：补丁完成：$APK_PATH"
fi
