# 只开启线性马达

仅在一加原厂 `odm/etc/init/vibrator-default.rc` 的开机完成触发器设置
`sys.haptic.motor=linear`。保留原厂服务、节点权限和效果配置；不写一加15效果编号，
不修改Settings/SystemUI/miui-services或蓝牙APEX。
用户已要求从自动化入口移除旧指纹动画、触感强制判断和LHDC补丁。
