# USB configfs 与框架状态修复

每次读取当前 ROM 的 system RC、vendor FunctionFS RC 和 services.jar，不再整份覆盖内置旧 RC。
MTP/PTP 的 legacy 与 FunctionFS 分支互斥；验证当前 init 导入顺序后保留 vendor 挂接、system UDC 绑定和 ADB ready 时序。
完整的小米 MTP ramdump 正常/诊断分区会在严格验证后，把全部八个 binding gate 从
`ro.boot.ramdump` 迁移为 `sys.usb.config.ramdump`，并在文件最前添加唯一的
`on early-init / setprop sys.usb.config.ramdump ${ro.boot.ramdump:-disable}`。
缺失或空启动值落到 disable；真实 enable 保留原诊断命令，unknown 值不匹配 MTP binding。
正常/诊断仍互斥，PTP 与独立 ADB-start 不增加 ramdump 条件；原 VID、HAL、JNI 与状态写入顺序不变。
没有 ramdump 分区的输入不新增 selector。完整已归一化布局可无标记幂等识别，半迁移、
缺失/重复/未知或晚执行 initializer，以及 system/vendor/当前 init 导入闭包中的额外 selector 引用或写入均拒绝。
OP13_COLOROS_ROOT 指向当次底包时，按原动作语义补回旧模板丢失的三个独立动作；不覆盖其它配置。

services.jar 的 USB 缓存快速返回前检查实际 sys.usb.config 与 sys.usb.state 都等于本次选择的 OEM 功能。
不一致时执行原重配路径；保留 none 只充电、用户 USB 选择、ADB 偏好和原通知条件。
目标按当前方法完整控制流定位，已 patch 的无注释 DEX 也能识别；未知结构拒绝。

RC/JAR 候选与目标 metadata 全部预检成功后才发布。APK/JAR 内容未变时不删除 oat、profile 或 fsv_meta；
发生变化才清理相应编译缓存并通过 tools/partition_metadata.py 更新元数据。
保留原工具的 META-INF / Signing Block 处理，不重新签名。

OnePlus13 默认与 --all 使用最终 usb 阶段（所有 APK/JAR writer 之后、策略之前）；
显式选择 services 也补执行 usb。可单独执行 --phase usb 或 bash port_main.sh common/fix_mtp。
另一个模块 common/fix_mi_mtp_kill_self 共用 staging/publisher，保留 MTP 隔离及 DownloadProvider 防自杀。

本次完整 JAR 回编译、回解、无标记重 patch 和 RC 结构/导入链测试通过；
当前设备处于 ADB 已启用状态，关 ADB 后冷启动是否恢复仍待真机验证。不是已证实的唯一故障根因。

2026-11-23 的独立候选复用了 `audit-report/RC-AUDIT.md` 与保存的 OS4.0.31.0 手机 RC，
没有重新解码 APK/IMG。已验证原未 split / 已 split、缺失/空/disable/enable/unknown、
MTP/MTP+ADB/PTP/PTP+ADB、FFS 0/1 和 ADB ready 0/1，另覆盖路径与动作/trigger 重排、
CRLF/无末尾换行、重复输入幂等、未知布局、selector 冲突、global/wildcard binding 拒绝。
保存手机 RC 的输出只增加最前 initializer 并更改八个 gate 名称，其余原始字节完全保留。
这些是离线动作选择与命令执行模拟；修复后的真实 UDC 绑定、冷启动枚举和文件传输待主代理验证。
`USB_PHONE_INPUTS` 可显式指向保存手机 RC 目录；正式模块未提供该目录时只跳过此特定输入测试。

## Windows 设备管理器旧名称

2026-11-10 只读检查发现：连接设备的 `BusReportedDeviceDesc` 已为 `Xiaomi 18 Pro Max`，但 Windows `FriendlyName` 缓存仍是“一加 15”。当前 ROM 的 MTP 名称来自 `ro.product.marketname`；USB 描述符由 `vendor/bin/init.qcom.usb.sh` 读取 `ro.vendor.oplus.market.name`，再经 vendor USB RC 写入 configfs。当前两项来源均已跟随小米原包，无需替换 MTP APK 或修改 USB VID/PID。

`tools/repair_windows_usb_name.ps1` 默认只检查本机已连接的 Oplus USB 设备，输出旧 FriendlyName 与实际总线上报名称。管理员 PowerShell 显式加 `-Apply` 可只更新这一个缓存属性；不删除驱动、不重枚举、不连接 ADB。工具只接受已知“一加 15 / OnePlus 15”旧名，并在写入前重新验证同一设备仍上报目标名称。若总线仍上报旧名则明确停止，应先检查 ROM 身份。此项是 Windows 本机维护工具，不在离线 ROM patch 或 Linux 流程中自动运行。

```powershell
powershell.exe -NoProfile -File tools/repair_windows_usb_name.ps1
# Administrator PowerShell, after checking the audit output:
powershell.exe -NoProfile -File tools/repair_windows_usb_name.ps1 -Apply
```

本轮只完成只读诊断；当前会话没有管理员令牌，未修改 Windows 名称缓存，也未操作手机。
