#!/system/bin/sh
# 传统三段式按键：在官方三段键页面为某一档选择“自定义脚本”，再编辑相应函数。
# 参数：up=上档、center=中档、down=下档。只在拨动时执行，不在开机时自动运行。
# 原生版编辑 /data/system/oplus-tristate/t-stage.sh；测试模块编辑模块目录的本文件。
# 使用 action <名称> 调用固定 actions.sh 中的常用命令，也可以直接写自己的 shell 命令。
# 示例：action wechat_pay / action bluetooth_toggle / action screen_record_start
# 脚本按当前 Android 用户执行；TRISTATE_USER 由动作服务提供。
tri_directory=${TRISTATE_MODULE:-${0%/*}}
[ "$tri_directory" != /data/system/oplus-tristate ] || tri_directory=/system/etc/oplus-tristate
tri_user=${TRISTATE_USER:-0}
action() { sh "$tri_directory/actions.sh" "$1" 0 0 "$tri_user"; }

stageup() {
    # 在这里自定义上档操作。默认：静音。
    action silent
}
stagecenter() {
    # 在这里自定义中档操作。默认：震动。
    action vibrate
}
stagedown() {
    # 在这里自定义下档操作。默认：响铃。
    action ring
}

case "${1:-}" in
    up) stageup;;
    center|middle) stagecenter;;
    down) stagedown;;
    *) printf '用法：t-stage.sh up|center|down\n' >&2; exit 2;;
esac
