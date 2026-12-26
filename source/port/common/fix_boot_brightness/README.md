# 一加 15 开机默认亮度

本模块从旧的 `fix_auto_brightness` 中单独保留开机亮度部分：安装前移除旧的 `MiuiFrameworkResOverlay.apk` 自动亮度曲线，再覆盖 `config_screenBrightnessSettingDefaultFloat` 的 `OnePlus15BootBrightnessOverlay.apk`，当前值为约 135 nit（0.390222547）。

它不生成或调校自动亮度曲线，不修改 Display ID 的 `screenBrightnessMap`、HBM 分界，也不携带 ColorOSDisplay 资料包中的一加 13 资源；原包已有的其他 Overlay 保持不动。contexts 与 fsconfig 使用当前工程配置 profile 合并。

```bash
bash port_main.sh common/fix_boot_brightness
```
