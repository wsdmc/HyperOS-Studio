#!/system/bin/sh
# Installation guards removed at the user's request. KSU/Magisk owns extraction.
tri_previous=/data/adb/modules/op13_tristate_native_test
for tri_script in t-stage.sh cust.sh; do
    if [ -f "$tri_previous/$tri_script" ] && [ "$tri_previous" != "$MODPATH" ]; then
        cp -p "$tri_previous/$tri_script" "$MODPATH/$tri_script"
    fi
done
set_perm_recursive "$MODPATH" 0 0 0755 0644
set_perm_recursive "$MODPATH/bin" 0 0 0755 0755
for tri_script in action.sh service.sh diagnose.sh actions.sh t-stage.sh cust.sh; do
    set_perm "$MODPATH/$tri_script" 0 0 0755
done
ui_print '三段键测试包：小米官方界面，默认上静音 / 中震动 / 下响铃'
ui_print '已有 t-stage.sh / cust.sh 自定义内容已保留'
ui_print '安装校验已移除；下次进入 DSU 后由元模块挂载'
