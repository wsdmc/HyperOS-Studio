# 一加13刷新率开关

在 `common/fix_boot_refresh_rate` 之后执行。通过 `PORT_SOURCE_DEVICE_FEATURE_FILE` 获取本次原包 XML，保留硬件生成的刷新率列表，设置 `smart_fps_value=120`、`defaultFps=120`、`dc_backlight_fps_incompatible=false`；不修改 `support_smart_fps`。局部替换目标值，保留注释及其它内容；120 必须在现有列表中，拒绝超出硬件上限或重复条目。

将本次工程 `product/etc/build.prop` 的 `ro.display.enable_pwm_switch` 改为 `false`，关闭小米“自适应刷新率 Pro”入口及对应 Settings observer。这个开关来自系统属性，不是 device_features 的智能刷新率开关。使用现有 `merge_prop_file` 合并；属性来源、目标或预期条目缺少时警告并跳过属性子步骤，格式错误、重复属性及符号链接拒绝。

首次默认改为小米原生“自定义 120Hz”。当前 Settings 和 miui-services 读取 `is_smart_fps` 时写死缺省 1；仅改 `defaultFps` 无法选中自定义。`default_refresh.py` 因而在本次 Settings.apk 中动态定位 PRE_BOOT 刷新率迁移：通过 `user_refresh_rate`、PRE_BOOT、System→Secure 的读取/返回寄存器和已有选择分支联合确认，注入一个仅在 System/is_smart_fps、System/user_refresh_rate、Secure/user_refresh_rate 三项均不存在时运行的初始化方法。依次写 System 120、Secure 120，两个写入均成功后才写 System/is_smart_fps=0。已有任何选择均不更改；原生迁移、智能模式、后续用户手选和现有 LTPO 代码保持原样。

不固定原类名、混淆方法/字段名或 DEX 序号；当前结构不支持、候选不唯一、已有注入不完整或被修改时明确停止。`patch_settings_defaults.sh` 沿用 `tools/apk_patcher.sh` 的原签名材料保留流程，仅登记真实所在 DEX；全量流程与分辨率 Settings 补丁共享一次回编译。默认 `native` 路径通过 `native_integration.replay_settings` 直接处理现有解码会话，XML 在 `prepare_features` 候选上局部更新，不漏默认调用、不额外解码。后续 native 阶段从当前工程 APK 读取而非旧成品覆盖。

不新增分区文件，不改变权限、contexts 或 fsconfig；不主动修改用户的 `mimotion_pwm_enable` 设置或发送 mode20。修改 DEX 后仍保留原签名材料，实际可安装性依赖现有 ROM 系统包流程，不能称修改后的 DEX 与原签名内容一致。

小米旧调光入口另由 `hide_flicker_backlight`、`support_dc_backlight`、`support_low_flicker_backlight` 及用户空间状态控制。当前原包后两项均 false，关闭 Pro 不会自动恢复旧入口。本补丁保留这些能力声明。`display-stack` v0.6 已通过独立三态页面及 DPC 宿主使用 mode `0xF301`、cookie `0x465633` 请求 PanelFeature201；该链不要求打开小米旧 DC 入口，也不受 Pro 属性关闭影响。当前 STC HAL 对旧 mode20 返回 `-EOPNOTSUPP`，避免旧两态请求争用同一 PWM 状态。

依据：既有显示研究的 `candidate/flicker/disable-pro/REPORT.md` 对当前 Settings、DFMS、刷新率投票和旧 DC 控制器的语义定位；`candidate/flicker-runtime-v3/INTEGRATION.md` 和 `AUTO_PATCH_HANDOFF.md` 的三态/v0.6 交付记录，以及现有 `native_stack/configuration.py`、运行库源码中的同值属性与独立三态接点。

2026-11-10 验证：当前 `E:/MIO/MI` OS4.0.0.29 的实际 Settings 类可 patch；16 项测试覆盖未设置/已有智能/已有手动/部分已设置/重复执行、DEX 移动、类方法字段与标签变化、零及多候选、未知结构和部分注入。用同一 APKTool 3.0.3 引擎汇编实际类，放到 classes17.dex 重新反编译后再次 patch 零改动；只构建单类夹具，不生成新 Settings 成品、EXE/APK 工具或 IMG。原 native preflight 11 项测试中 10 项通过、1 项因未提供生产工程而跳过；replay_settings 使用实际分辨率 payload 和本次 receiver 的联合夹具执行两遍通过（仅 face patch 模拟）。首次刷机 UI 与实际刷新率仍需真机验证；旧 XiaoMi-Release 目录已不存在，未宣称两个真实 ROM 版本均通过。原三态光学/LTPO能力不由这些离线测试证明。
