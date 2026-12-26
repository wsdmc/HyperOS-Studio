#!/system/bin/sh
# Fixed action dispatcher. The root socket bridge supplies four validated fields.
# Also usable from t-stage.sh/cust.sh: sh "$TRISTATE_MODULE/actions.sh" <action> 0 0 <user>
set -u
tri_module=${0%/*}
tri_action=${1:-none}
tri_position=${2:-0}
tri_gesture=${3:-0}
tri_user=${4:-0}
case "$tri_user" in ''|*[!0-9]*) echo 'Invalid Android user' >&2; exit 2;; esac
case "$tri_position" in 0|1|2|3) ;; *) echo 'Invalid slider position' >&2; exit 2;; esac
case "$tri_gesture" in 0|10|20|30|11|21) ;; *) echo 'Invalid gesture' >&2; exit 2;; esac

tri_fail() { printf '%s\n' "$*" >&2; exit 1; }
tri_pkg() { pm path --user "$tri_user" "$1" 2>/dev/null | grep -q '^package:'; }
tri_require_pkg() { tri_pkg "$1" || tri_fail "Application unavailable: $1"; }
tri_am() {
    tri_output=$(am "$@" 2>&1)
    tri_status=$?
    printf '%s\n' "$tri_output"
    [ "$tri_status" = 0 ] || return "$tri_status"
    case "$tri_output" in *Error:*|*Exception*|*'does not exist'*) return 1;; esac
    return 0
}
tri_start() { tri_am start --user "$tri_user" "$@"; }
tri_service() { tri_am start-service --user "$tri_user" "$@"; }
tri_running() {
    dumpsys activity services "$1" 2>/dev/null | grep 'ServiceRecord{' | grep -Fq "$2"
}
tri_screen_active() {
    dumpsys media_projection 2>/dev/null | grep -Fq 'com.miui.screenrecorder'
}
tri_foreground_camera() {
    dumpsys activity activities 2>/dev/null | grep -E 'mResumedActivity|topResumedActivity' | grep -Eq 'com\.(android|oplus)\.camera/'
}
tri_unlocked_non_home() {
    # Breeno's own warning applies to its OCR entry; avoid launching it over home/keyguard.
    tri_window=$(dumpsys window policy 2>/dev/null)
    case "$tri_window" in *'showing=true'*|*'mShowingLockscreen=true'*) return 1;; esac
    tri_top=$(dumpsys activity activities 2>/dev/null | grep -E 'mResumedActivity|topResumedActivity')
    [ -n "$tri_top" ] || return 1
    case "$tri_top" in *com.miui.home/*|*com.oplus.launcher/*|*com.android.launcher*) return 1;; esac
}

tri_torch() {
    # Root fallback for user scripts; the normal Java action uses CameraManager.
    tri_torch_mode=$1
    if [ -e /sys/class/leds/led:torch_0/brightness ] && [ -e /sys/class/leds/led:switch_0/brightness ]; then
        tri_led=/sys/class/leds/led:torch_0
        tri_switch=/sys/class/leds/led:switch_0
        if [ "$tri_torch_mode" = toggle ]; then
            if [ "$(cat "$tri_switch/brightness")" = 0 ]; then tri_torch_mode=on; else tri_torch_mode=off; fi
        fi
        if [ "$tri_torch_mode" = on ]; then
            tri_level=500
            tri_max=$(cat "$tri_led/max_brightness" 2>/dev/null || printf 500)
            case "$tri_max" in ''|*[!0-9]*) tri_fail 'Invalid torch brightness limit';; esac
            [ "$tri_level" -le "$tri_max" ] || tri_level=$tri_max
            printf '%s\n' "$tri_level" > "$tri_led/brightness" || return 1
            printf '1\n' > "$tri_switch/brightness"
        else
            printf '0\n' > "$tri_switch/brightness" || return 1
            printf '0\n' > "$tri_led/brightness"
        fi
    elif [ -e /sys/class/leds/white:flash-1/brightness ] && [ -e /sys/class/leds/white:flash-3/brightness ]; then
        tri_led=/sys/class/leds/white:flash-1
        if [ "$tri_torch_mode" = toggle ]; then
            if [ "$(cat "$tri_led/brightness")" = 0 ]; then tri_torch_mode=on; else tri_torch_mode=off; fi
        fi
        tri_level=0
        [ "$tri_torch_mode" != on ] || tri_level=4
        printf '%s\n' "$tri_level" > "$tri_led/brightness" || return 1
        printf '%s\n' "$tri_level" > /sys/class/leds/white:flash-3/brightness
    else
        tri_fail 'No supported torch control nodes'
    fi
}

tri_record() {
    if tri_pkg com.android.soundrecorder; then
        tri_record_action=com.android.soundrecorder.RECORDING_REQUEST
        [ "$1" != stop ] || tri_record_action=com.android.soundrecorder.RECORDING_STOP
        tri_am broadcast --user "$tri_user" -n com.android.soundrecorder/.receiver.RecordingRequestReceiver -a "$tri_record_action"
    elif tri_pkg com.coloros.soundrecorder; then
        if [ "$1" = start ]; then
            tri_start -n com.coloros.soundrecorder/.TransparentActivity
        else
            # ColorOS command supplied by the user. Prefer Xiaomi's save/stop receiver above.
            tri_am force-stop --user "$tri_user" com.coloros.soundrecorder
        fi
    else
        tri_fail 'Supported recorder not installed'
    fi
}

tri_screen_record() {
    tri_record_mode=$1
    if tri_pkg com.miui.screenrecorder; then
        if [ "$tri_record_mode" = toggle ]; then
            if tri_screen_active; then tri_record_mode=stop; else tri_record_mode=start; fi
        fi
        if [ "$tri_record_mode" = stop ]; then
            tri_service -n com.miui.screenrecorder/.service.RecorderService --ez stop_screenrecorder true
        else
            tri_service -n com.miui.screenrecorder/.service.RecorderService --ez is_start_immediately true --ez need_check_audio_permission true
        fi
    elif tri_pkg com.oplus.screenrecorder; then
        if [ "$tri_record_mode" = toggle ]; then
            if tri_running com.oplus.screenrecorder '.RecorderService'; then tri_record_mode=stop; else tri_record_mode=start; fi
        fi
        if [ "$tri_record_mode" = stop ]; then
            tri_service -n com.oplus.screenrecorder/com.oplus.screenrecorder.floatwindow.services.CommandRecorderService --ez recorder_game true --ei recorder_command 3
        else
            tri_start -n com.oplus.screenrecorder/.MainActivity
        fi
    else
        tri_fail 'Supported screen recorder not installed'
    fi
}

tri_clash() {
    tri_family=$1
    tri_mode=$2
    if [ "$tri_family" = meta ]; then
        tri_package=com.github.metacubex.clash.meta
        tri_require_pkg "$tri_package"
        if [ "$tri_mode" = toggle ]; then
            if tri_running "$tri_package" TunService; then tri_mode=stop; else tri_mode=start; fi
        fi
        tri_intent=com.github.metacubex.clash.meta.action.START_CLASH
        [ "$tri_mode" != stop ] || tri_intent=com.github.metacubex.clash.meta.action.STOP_CLASH
        tri_start -n com.github.metacubex.clash.meta/com.github.kr328.clash.ExternalControlActivity -a "$tri_intent"
    else
        tri_package=com.github.kr328.clash
        tri_require_pkg "$tri_package"
        if [ "$tri_family" = v3 ]; then
            tri_component=com.github.kr328.clash/com.github.kr328.clash.VpnService
            tri_short=.VpnService
        else
            tri_component=com.github.kr328.clash/com.github.kr328.clash.service.TunService
            tri_short=.service.TunService
        fi
        if [ "$tri_mode" = toggle ]; then
            if tri_running "$tri_package" "$tri_short"; then tri_mode=stop; else tri_mode=start; fi
        fi
        if [ "$tri_mode" = stop ]; then
            tri_am stop-service --user "$tri_user" -n "$tri_component"
        else
            tri_service -n "$tri_component"
        fi
    fi
}

case "$tri_action" in
    none) exit 0;;
    silent) cmd audio set-ringer-mode SILENT;;
    vibrate) cmd audio set-ringer-mode VIBRATE;;
    ring) cmd audio set-ringer-mode NORMAL;;
    toast)
        tri_require_pkg com.cmd2gui
        tri_service -n com.cmd2gui/.svc -a Toast -e content '这是一个三段键提示';;
    wechat_pay) tri_start -n com.tencent.mm/.plugin.offline.ui.WalletOfflineCoinPurseUI;;
    wechat_scan) tri_start -n com.tencent.mm/.plugin.scanner.ui.BaseScanUI;;
    alipay_pay) tri_start -a android.intent.action.VIEW -p com.eg.android.AlipayGphone -d 'alipays://platformapi/startapp?appId=20000056';;
    alipay_scan) tri_start -n com.eg.android.AlipayGphone/com.alipay.mobile.scan.as.main.MainCaptureActivity;;
    torch_on) tri_torch on;;
    torch_off) tri_torch off;;
    turn_on_torch) tri_torch toggle;;
    bluetooth_on) svc bluetooth enable;;
    bluetooth_off) svc bluetooth disable;;
    bluetooth_toggle)
        if dumpsys bluetooth_manager | grep -Eq 'enabled: true|state: ON'; then svc bluetooth disable; else svc bluetooth enable; fi;;
    record_start) tri_record start;;
    record_stop) tri_record stop;;
    screen_record_start) tri_screen_record start;;
    screen_record_stop) tri_screen_record stop;;
    screen_record_toggle|launch_screen_recorder) tri_screen_record toggle;;
    coloros_screenshot)
        service check color_screenshot | grep -Eq ': found$' || tri_fail 'ColorOS screenshot service is unavailable'
        service call color_screenshot 1;;
    breeno_screen)
        tri_require_pkg com.coloros.directui
        tri_unlocked_non_home || tri_fail 'Unlock and leave the launcher before using Breeno recognition'
        tri_am start-foreground-service --user "$tri_user" -a com.coloros.directui.SidebarScenesFunction -n com.coloros.directui/.DirectUIServices --es extra_entrance_function full_screen_ocr;;
    breeno_memory)
        tri_require_pkg com.coloros.colordirectservice
        tri_am start-foreground-service --user "$tri_user" -p com.coloros.colordirectservice -a coloros.colordirectservice.intent.action.COLLECT_DATA --ei triggerType 2;;
    camera_secure)
        input keyevent KEYCODE_WAKEUP
        tri_start -a android.media.action.STILL_IMAGE_CAMERA_SECURE;;
    video_start)
        tri_start -W -a android.media.action.VIDEO_CAMERA || exit 1
        sleep 1
        tri_foreground_camera || tri_fail 'Camera did not become foreground; volume key was not sent'
        input keyevent KEYCODE_VOLUME_UP;;
    video_stop)
        tri_foreground_camera || tri_fail 'Camera is not foreground; volume key was not sent'
        input keyevent KEYCODE_VOLUME_UP;;
    charging_enable|charging_disable)
        tri_node=/sys/class/oplus_chg/battery/mmi_charging_enable
        [ -w "$tri_node" ] || tri_fail 'Battery charging control is unavailable'
        tri_value=1
        [ "$tri_action" != charging_disable ] || tri_value=0
        printf '%s\n' "$tri_value" > "$tri_node";;
    clash_v3_start) tri_clash v3 start;;
    clash_v3_stop) tri_clash v3 stop;;
    clash_v3_toggle) tri_clash v3 toggle;;
    clash_v2_start) tri_clash v2 start;;
    clash_v2_stop) tri_clash v2 stop;;
    clash_v2_toggle) tri_clash v2 toggle;;
    clash_meta_start) tri_clash meta start;;
    clash_meta_stop) tri_clash meta stop;;
    clash_meta_toggle) tri_clash meta toggle;;
    custom_script)
        export TRISTATE_MODULE="$tri_module" TRISTATE_USER="$tri_user"
        tri_scripts=$tri_module
        # Native ROM runner stays read-only; only the two user templates live in /data.
        if [ "$tri_module" = /system/etc/oplus-tristate ]; then
            tri_scripts=/data/system/oplus-tristate
        fi
        if [ "$tri_position" != 0 ]; then
            case "$tri_position" in 1) tri_slot=up;; 2) tri_slot=center;; 3) tri_slot=down;; esac
            exec sh "$tri_scripts/t-stage.sh" "$tri_slot"
        fi
        [ "$tri_gesture" != 0 ] || tri_fail 'Custom script needs a slider position or gesture'
        exec sh "$tri_scripts/cust.sh" "$tri_gesture";;
    *) tri_fail "Unknown action: $tri_action";;
esac
