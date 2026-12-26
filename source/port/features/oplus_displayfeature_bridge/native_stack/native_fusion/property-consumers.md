# 自动亮度包属性的实际消费者

当前合入默认保留全部属性的现有值；原始 `system.prop` 仅作为审核输入归档。
官方 Fusion 算法、校准、精确光感选源及硬件 CWB 不依赖新增这 13 项声明。
HDR 和其它属性仍按原有配置保留。不得把某个属性写入成功当作对应功能已接通。
当前值指解包五分区 `build.prop` / `etc/build.prop` 的声明，不代表本轮已读取手机 property area。

| 属性 | 当前证据 | 合入处理 |
| --- | --- | --- |
| `ro.vendor.oplus.sensor.high_pwm_rgb` | 当前 QSH 有 property getter，ODM 已为 `true` | 保留同值，支持官方多通道 RAW 输入 |
| `vendor.manualbrightness_ltm_disable` | 当前 libhwcsensor 与 displaypanelfeature 服务读取，ODM 已为 `1` | 保留同值 |
| `ro.vendor.localhbm.enable` | 当前小米 FOD/libmisurfaceflinger 读取，用于指纹局部高亮 | 保留当前，不作为自动亮度开关新增 |
| `ro.display.brightness.dobly.enter.rate` | OppoGallery2 的 HDR BrightenSessionManager 实际调用 `getInt`，包值 `3750` | 保留当前，相册 HDR 过渡非本次自动亮度职责 |
| `ro.display.brightness.dobly.exit.rate` | 同一相册 HDR 路径实际 `getInt`，包值 `700` | 保留当前 |
| `ro.display.brightness.curve.name` | 当前扫描范围未找到消费者 | 保留当前，不宣称 expressiveness 属性生效 |
| `ro.display.brightness.brightness.mode` | 同上 | 保留当前 |
| `ro.display.brightness.new.animation` | 同上 | 保留当前 |
| `persist.sys.op13.ghbm.enter_lux` | 同上 | 保留当前；HBM 门限来自实际 DDC |
| `persist.sys.op13.ghbm.exit_lux` | 同上 | 保留当前 |
| `persist.sys.op13.coloros_native_fusion` | 同上，包内旧 bootstrap/算法也没有该 getter | 保留当前；Fusion 使用真实注册/loader 接入 |
| `persist.sys.op13.linear_slider` | 同上 | 保留当前；完整亮度映射资源另行合入 |
| `ro.vendor.hbm_backlight.enable` | 当前扫描范围未找到消费者 | 保留当前 |

2026-11-13 有限搜索覆盖当前 ROM 6699 个 native/bin 文件、791 个 DEX、365 个 rc/sh，
以及包内旧主库、bootstrap 与算法依赖。对已命中的 native 属性另外检查 getter 入参，
相册属性从 BrightenSessionManager 经 GallerySystemProperties、SystemPropertiesWrapper
追到 `com.oplus.wrapper.os.SystemProperties.getInt`。相册进入速率默认 `-1` 时会回退
`sys.oplus.multibrightness`（默认 `8160`），退出默认 `1500`；包的 `3750/700` 会改变 HDR 过渡。

“未找到”限于这些输入和搜索方法；动态拼接键、隐藏实现或未来版本仍可能有消费者。
扫描中有 10 个 broken symlink 和 2 个非有效 ZIP APK，未覆盖其内容；当前 misf 的
195 个 getter 中有 1 项入参未知。这些例外已保留在本轮研究证据中。
这一结论不证明属性永远无效，也不新增未验证的亮度控制器。每次运行的
`native-fusion-config.json` / `result.json` 记录实际属性决策；明确的未来消费者变化
需要重新审核后才改决策。
