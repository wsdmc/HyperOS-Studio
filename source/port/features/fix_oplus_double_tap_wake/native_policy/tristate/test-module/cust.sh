#!/system/bin/sh
# 新版自定义按键的动作模板。一加 13 为传统三段键，本脚本不代表已启用新版硬件监听。
# 原生版编辑 /data/system/oplus-tristate/cust.sh；测试模块编辑模块目录的本文件。
# 接入新版硬件监听后，以 {点击次数}{是否长按} 调用本脚本：
# 10=单击，20=双击，30=三击，11=长按，21=单击后长按。
# 默认不执行动作；把 action none 替换成所需 action，例如 wechat_scan、torch_on。
tri_directory=${TRISTATE_MODULE:-${0%/*}}
[ "$tri_directory" != /data/system/oplus-tristate ] || tri_directory=/system/etc/oplus-tristate
tri_user=${TRISTATE_USER:-0}
action() { sh "$tri_directory/actions.sh" "$1" 0 0 "$tri_user"; }
case "${1:-}" in
    10) # 单击
        action none;;
    20) # 双击
        action none;;
    30) # 三击
        action none;;
    11) # 长按
        action none;;
    21) # 单击后长按
        action none;;
    *) printf '未配置的手势：%s\n' "${1:-}" >&2; exit 2;;
esac
