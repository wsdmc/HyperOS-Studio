# ROM 原生唤醒与 AOD 适配

此目录由现有组合入口统一编译、合并，不生成独立插件 APK。2026-11-04 运行反馈修复依据当前 ROM 的 Settings、SystemUI 和 MIUIAod 调用链；早期外部 APK 广播方案不作为实现依据。

## 组合入口 API

- build.build(config, output)：显式硬件参数编译 Java/D8 payload，硬件配置键不变。
- build.build_assets(config, output)：只生成当前触摸/拨键 keylayout、文件清单及 ODM metadata；安装阶段每次刷新，避免旧构建目录缺失厂商前缀名称。
- patch_sessions.apply_services(session, payload, report)：输入策略及低功耗触摸。
- patch_sessions.apply_systemui(session, payload, report)：传感器、睡眠转换、防误触及 AOD 分发。
- patch_sessions.apply_settings(session, payload, report)：本版两个 isSupportPickupWakeup(Context) 能力判断改真实 wakeup type22，不写用户开关。
- patch_sessions.apply_device_features(product_etc_device_features, report_json=None)：检查目录下全部 XML 后，设置十秒显示能力位。

Settings 和 SystemUI 必须在组合入口已有会话中合并。输出仍按 Apktool → 所选 ZIP entries → zipalign → 原 Signing Block 流程完成，不重新签名。MIUIAod.apk 不修改。新增 helper 位于既有 APK/JAR DEX 内。

`install_keylayouts.sh` 由组合入口 `install_native` 调用，只安装本次生成清单中的文件。拨键同时生成配置原名和 `oplus,` 前缀经 Android 文件名规则转换后的名称；当前为 `hall_tri_state_key.kl` 与 `oplus_hall_tri_state_key.kl`。二者使用 scan 61/F3/WAKE；扫描码来自硬件配置。ODM 打包 contexts/fsconfig、现有 `odm_file_contexts` 和存在时的 `precompiled_file_contexts` 一起合并。目录为 root:root 0755，keylayout 为 root:root 0644，标签沿用 `vendor_keylayout_file`，不新增 SELinux 规则。

## 行为

低功耗触摸独立读取当前用户的 gesture_wakeup / gesture_wakeup_option 和 doze_always_on。AOD 开启时启用固件单击位；双击亮屏开启时合并双击位。node21 的十进制组合掩码是配置 SINGLE_MASK | DOUBLE_MASK，此机为65538。现机 HBP 的 node1 必须为1，单击和双击的 ENABLE 配置均为1；touchDaemon 仅以 gesture_enabled==1 判断开启，旧驱动使用的值3在此机反而清除固件手势。关闭双击仍可单击显示 AOD，关闭 AOD 不妨碍双击亮屏。

低功耗事件由 system_server 发送到 SystemUI 的受 android.permission.DEVICE_POWER 保护的内部 receiver；随后调用当前 DozeServiceHostInjector 已连接的 MIUIAod 服务 onSystemUIAction(0x100, Bundle{keyEvent=354})。这是本版 SysUIKeyEventHandler 的实际转发入口，MIUIAod 再执行十秒 draw wakelock 和 fireAodState，不依赖黑屏 InputDispatcher 是否投递虚拟按键。

高功耗 AOD 单击继续经过原 FalsingManager 验证，最后转到同一十秒入口。双击使用小米当前用户开关。KeyguardSensorInjector 的 started-going-to-sleep 回调提前同步启用 proximity；真实 proximity 存在时必须收到 far 才允许动作，首样本尚未到达时不放行。当前版 MiuiGxzwIconView.setNonUIMode 同步遮挡状态作为额外防护，不调用旧反射链创建指纹对象。实机进一步确认第一段还会直接走 MIUIAod 的 DozeHost，所以 SystemUI AodView 容器加入距离门控：仅 dozing 且距离未知/近时取消并锁住当前触摸流；无遮挡事件全部原样交给 FrameLayout，指纹独立窗口和原始触摸 notifier 不改。

移动传感器独立按 AOD 开关、睡眠周期注册真实 wakeup33171026，摆脱指纹 AOD 图标开关的注册限制。保留原 FOD 移动/口袋回调和转换。抬起原有小米注册生命周期与设置观察保留，Settings 能力修复后用户可启用真实 type22。

设备 XML 使用已逆向确认的键：
aod_support_keycode_goto_dismiss=true、is_only_support_keycode_goto=true、is_default_temporary_style=true、support_aod_aon=false、support_aod_outer_screen_aon=false。本版 MIUIAod 将始终/定时隐藏，关闭智能 Attention 模式，剩余临时模式返回0，时长10000ms。全屏 AOD、亮度、FOD 几何配置保持。

三段键自定义由同目录 `tristate/patch.py` 在共享会话中接入，默认上静音、中震动、下响铃。旧固定映射保持停用；详见 `tristate/README.md`。

自动 patch 同时安装原生 root 动作桥与 init 服务。默认 runner 位于 `/system/etc/oplus-tristate`，可编辑模板首次创建到 `/data/system/oplus-tristate`，升级保留。仅专用 `oplus_tristate_actions` 域按用户要求设为 permissive，随既有 native-policy.cil 通过 Maga normal/debug 编译；原生运行无需 KSU/Magisk。脚本说明见 `tristate/ACTIONS.md`。

## 验证边界

Java/D8、完整 SystemUI 候选、Settings 与 services 修改类的独立 carrier 装配通过。补丁重入与 XML 重入已检查。真实设备已只读确认 DSU、root、type8/22/33171026 和旧 native helper 正在运行。首批热更新已确认type22实际注册、movement事件进入MIUIAod并请求10000ms；HBP node1改1后用户确认黑屏单/双击恢复，getevent实捕12条KEY_F4；当前容器门控候选尚待部署，不能据此声称全部实机已生效；组合入口仍需验证单/双击开关组合、第一段和黑屏遮挡、移动显示十秒及抬起开关。移动值语义沿用用户参考实现，需实机移动日志确认。
