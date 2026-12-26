#!/system/bin/sh
tri_module=${0%/*}
[ ! -f "$tri_module/disable" ] && [ ! -f "$tri_module/remove" ] || exit 0
# Blocking Unix socket; there is no input-device polling or periodic timer.
if [ -f /system/etc/init/oplus-tristate.rc ] && [ -x /system/bin/oplus-tristate-actions ]; then
    printf '原生 ROM 动作服务已接入，由 init 启动\n' >> "$tri_module/actions.log"
else
    "$tri_module/bin/tristate-actions" "$tri_module" >> "$tri_module/actions.log" 2>&1 &
fi
sh "$tri_module/diagnose.sh" > "$tri_module/last-test.txt" 2>&1
