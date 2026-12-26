#!/system/bin/sh
# One-shot compatibility node loader. The kernel validates the module on insertion.
board_fail() {
    log -t Op13BoardTemp "$1"
    exit 1
}

[ "$(getprop sys.boot_completed)" = 1 ] || board_fail 'boot not complete'
board_dir=/sys/class/thermal/thermal_message
board_new_load=0

if [ ! -d /sys/module/op13_board_temp ]; then
    [ ! -e "$board_dir" ] && [ ! -L "$board_dir" ] || board_fail 'thermal_message already exists'
    insmod /system/op13-compat/op13_board_temp.ko || board_fail 'insmod failed'
    board_new_load=1
fi
[ -d /sys/module/op13_board_temp ] || board_fail 'module is not present after insmod'
for board_node in board_sensor_temp board_sensor_charge_temp; do
    [ -r "$board_dir/$board_node" ] || board_fail "missing board node: $board_node"
    [ "$(cat "$board_dir/$board_node")" = 30000 ] || board_fail "unexpected board value: $board_node"
done
if [ "$board_new_load" = 1 ]; then
    for board_process in com.xiaomi.aicr com.xiaomi.aicr:cognitionService com.xiaomi.aicr:actionprovider; do
        for board_pid in $(pidof "$board_process" 2>/dev/null); do
            case "$board_pid" in
                ''|*[!0-9]*) continue ;;
            esac
            [ "$board_pid" -gt 1 ] || continue
            board_command=$(tr '\000' '\n' < "/proc/$board_pid/cmdline" 2>/dev/null | head -n 1)
            [ "$board_command" = "$board_process" ] || continue
            if ! kill -TERM "$board_pid"; then
                kill -0 "$board_pid" 2>/dev/null && board_fail "AICR cache refresh denied: $board_process"
            fi
        done
    done
fi
log -t Op13BoardTemp 'fixed 30C compatibility nodes loaded and readable'
