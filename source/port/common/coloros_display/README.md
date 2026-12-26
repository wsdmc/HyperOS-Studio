# ColorOS displayconfig 接入

本模块从当前底包 my_product/vendor/etc 与 vendor/etc/displayconfig 生成最终 vendor/product 显示配置，补齐 PORT_TARGET_DISPLAY_ID 的物理 Display ID 别名；my_product 仅作取材源，不作为最终挂载分区。亮度生成器使用官方面板表和 lux 表，Dolby visual fallback 使用当前底包既有 schema。保留 vendor/odm 原生显示库、hals.conf、CWB 服务和传感器 HAL。

## 已确认显示资源的保留策略

显示 RRO 与 FusionLight 是独立可选步骤，默认保留：

| 环境变量 | 默认值 | 可选值 |
| --- | --- | --- |
| COLOROS_DISPLAY_RRO_MODE | preserve | preserve / source |
| COLOROS_FUSIONLIGHT_MODE | preserve | preserve / source |

preserve 不复制或删除 product overlay / system_ext FusionLight 文件，也不改这两项的 metadata。不要求可选来源清单中的文件存在。即使全流程重复执行，已确认 overlay 和 profile 仍保留。OP13 全流程采用此默认策略；组合入口可以显式传 preserve。

source 才按 config/display_rro_files.tsv 与 config/fusionlight_files.tsv 迁移，开始修改工程前校验来源、目标与 metadata。当前本地清单是 OP13/C17 project 23821：android_framework_res_overlay.display.product.23821.apk、oplus_framework_res_overlay.display.product.23821.apk 和 fusionlight_Main_1_3.json。早先日志/文档中的 OnePlus 15、24831、Main_1_A/2_A 是过时描述，不能据此判断实际导入机型。明确选择 source 前应确认机型清单已适配；不自动按当前身份重新猜测来源。

此模块没有写 DevicesOverlay.apk 或 DevicesAndroidOverlay.apk 的步骤；OP13 的 OS3 状态栏 padding 由 runtime_repairs 的独立资源修补负责。

## 其余显示流程

- 合并 my_product/vendor/etc 到最终 vendor/etc，并转换 contexts/fsconfig。
- 从官方 brightness panel/lux 表生成 DisplayDeviceConfig；支持 COLOROS_BRIGHTNESS_PANEL_SOURCE、COLOROS_BRIGHTNESS_LUX_SOURCE、COLOROS_HBM_ENTER_LUX。
- 完整替换 product/etc/displayconfig 为当前 vendor 同一套配置，目标 ID 同时写入 vendor/product。设备第二面板同曲线由组合流程的 runtime brightness 步骤处理。
- 显示 Dolby schema 复制到 system/system/etc/dolby_vision.cfg、product/etc/dolby_vision.cfg、odm/etc/surfaceflinger/dolby_vision.cfg；解码器 schema 复制到既定 odm/vendor fallback。
- 禁用缺少脚本/domain 的 qti-testscripts 调试启动项。
- SELinux bundle 仍由 common/fix_vendor_avc 统一合并；本修复不新增 domain 或 permissive。

metadata 通过 tools.sh 的 profile 接口定位，文件替换与条目去重使用公共接口。preserve 策略只约束可选 RRO/FusionLight 步骤，显示曲线、Dolby 和 vendor/etc 合并继续执行。

## 执行与验证

    COLOROS_DISPLAY_RRO_MODE=preserve COLOROS_FUSIONLIGHT_MODE=preserve PORT_TARGET_DISPLAY_ID=4630946756802996883 bash port_main.sh common/coloros_display

验证包括 bash -n、ShellCheck，以及对脚本实际可选步骤的临时工程测试：preserve 在来源缺失时不调用迁移接口且保留文件/metadata；source 仍执行相应迁移。没有为验证改写真实分区或建立新的备份。

2026-11-04 全量执行的两份 23821 RRO 和 FusionLight 目标与 OP13 ColorOS17 原始来源字节相同（无哈希）；日志不能提供执行前字节，因此不声称已证明执行前后完全相同。恢复和再次运行由统一主流程处理。
