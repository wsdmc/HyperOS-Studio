# Oplus HAL 的 Xiaomi 触感扩展

本模块在原 vendor.oplus.hardware.vibrator-service 的 init service 中加入 LD_PRELOAD，在 zygote 前的 post-fs-data 配齐 Xiaomi 触感场景属性，并补齐框架和设置的触感调用，接入 Xiaomi vendor.hardware.vibratorfeature.IVibratorExt，把私有效果通过 Oplus/RichTap 原生 RTP 接口送给原厂马达驱动。标准 IVibrator 与原服务、设备路径、马达配置、linear prop/RC 均保留。

两套 Binder extension descriptor 和强度协议不兼容，文件或属性不能完成转换，因此需要 HAL 进程内的兼容库；不是 LSPosed/Magisk 模块。原 extension 留在进程内供 RTP 使用，对外 extension 改为 Xiaomi。直接读取 Oplus/RichTap extension 的额外客户端不属于此模块的兼容范围。

## 输入、构建与安装

- sources/ 包含原版 Xiaomi IVibratorExt、标准 IVibrator、Oplus/RichTap 接口库和目标 libbinder_ndk.so。交易编号由具名 Bp 方法反汇编生成。
- 设备入口显式指定经过批准的 RTP 来源，feature 内不硬编码机型目录：

      export OPLUS_MI_HAPTICS_RTP_DIR="$port_dir/devices/oneplus13/sources/op13-hyperos-fix/app/src/main/assets/rtp"
      bash "$port_dir/features/oplus_mi_haptics/build.sh"

- NDK 通过公共 toolchain API 解析。产物 prebuilt/odm/lib64/liboplus_mi_haptics.so 为 ARM64、16 KiB 页对齐、静态 libc++；运行时只需 Binder NDK/log/dl/m/c。
- 经 tools/tools.sh 加载后 source apply.sh PROJECT。stage 只读检查服务的 setExtension 导入、IVibrator Class_define 导入、唯一 service RC、预存 LD_PRELOAD 冲突及 RTP 清单与编译合约一致。
- 将库、来源中 ID > 12 的 RTP、原 RC 中 preload 和 post-fs-data 场景属性块以及 contexts/fsconfig 写入 ODM。运行时 ODM contexts 同步。config/haptics-policy.cil 需纳入统一 vendor policy 编译；bundle load 本身不编译策略。

## 强度与效果语义

- Xiaomi ID 7 按来源校准映射到 OnePlus ID 2（键盘强点击）；其余标准 ID 0–12 保留原波形。未收到 Xiaomi 显式增益时原 strength 参数不变；有增益时按源 ID 消费配置，再通过原 HAL 编码 800–2400 校准强度并以 STRONG 执行。HAL 不按包名区分，同号 source 7 场景均采用该映射。
- USER 滑条、DIRECT 单次覆盖、STOP、BCL 和 per-effect 配置按来源语义消费。DIRECT 不改持久 USER 状态；越界 DIRECT 清除覆盖。
- 来源 RTP 按原始文件是否 > 24,000 bytes 选择长效果增益，长文件进行 signed stereo→mono 和最多 60 ms 前导静音裁剪，effect 192 使用来源的 160 ms 裁剪。长效果转换后小于 24,000 bytes 仍保留长效果增益。
- 短波形增益 176、长波形 136、返回手势 229 与 1.44 waveform gain 来自来源校准，统一马达 scale 为 1/3 至 1.30。
- RTP 通过密封 memfd 和原生 performRtp FD 协议发送。单个 completion worker 管理最新 callback；stop 或新效果取消旧 callback，避免每次振动新增线程。
- 官方滑条只有 effect 1 同时存在 per-effect 配置时才用来源 effect 162 的 [6,179) 单周期，回调占用至少 32 ms；普通 effect 1 保留。USER 变化写入 OplusMiHaptics 日志供真机核对。
- Xiaomi 专有动态 JSON play/pause/seek 返回 unsupported，动态能力属性关闭；设置演示经框架发送打包 RTP。
- config/haptics.props 的场景 effect,strength 来自已批准 Xiaomi ODM 来源；linear、version、infinitelevel 和所有场景必须在 zygote 前设置。旧 boot_completed 开关不能初始化 system_server 已缓存的马达能力。
- src/HapticRuntime.java 和 patch_runtime.py 为共享 native_integration 接口：build_helpers 编译 Java，依次对 services、miui-services、SystemUI、Settings 调用 patch_services(session,payload,report)、patch_miui_services(...)、patch_systemui(...)、patch_settings(...)。接口使用公共 native_smali 记录 changed.entries 并安装 helper，不自行重签或写入项目 APK。
- services 的反馈类 Step/Primitive/PWLE 使用原系统滑条的 0–1 归一化映射 1/3–1.30；普通铃声通知的强度仍走系统原逻辑。服务端直接收到的 Xiaomi 0x10000000–18 常量使用当前 OS4 ID_TO_KEY 映射，避免按不同版本 MIUIX 常量错位。
- SystemUI 精确补齐通知长按、通知清理、指纹成功/失败别名；认证后触感只在原成功流程已设置解锁模式后执行，350 ms 去重。Settings 双马达预览 effect 1 改单马达 171，主视频发送 effect 192，取消沿用原生命周期。

## 验证与限制

2026-11-04 最终 ARM64 编译、ShellCheck、bash -n、Python AST 全部退出 0。生产 C++ 的 host 模拟 Binder + ASan/UBSan 覆盖原厂 ID 转发、校准强度、DIRECT 单次消费、长效果分类、密封 FD、完成/取消/连续替换的回调与引用计数、supported IDs 和 unsupported 动态调用。DNA_config / config / 双 profile 优先级临时工程安装两次，内容保持一致，metadata 覆盖/转义去重/模式保持通过。

host 模拟不能验证 Android linker interposition、真实 Binder kernel、SELinux、马达电气响应与手感。RTP 来源以公开项目校准为依据；本次真机已确认旧兼容库加载、RTP 私有 ID 被调用，但这不证明手感。2026-11-04 本轮新增候选尚待父流程热更新后实测，不得声称已达到来源录制效果。回调按 24 kHz 样本时长推算，不是驱动完成通知。Xiaomi 强度按 HAL 进程全局状态串行消费，跨进程并发仍需真机确认。

## 撤销

移除原 RC 中本模块的 LD_PRELOAD 行及标记的 early scenes 属性块，并从干净来源重放其它已启用补丁以撤销本模块的三个 DEX 补丁，移除 liboplus_mi_haptics.so、miui_rtp 目录及其 contexts/fsconfig，再从统一策略输入移除该 CIL 并重编译。保留原 vibrator service、原 native extension 库、RICHTAP 配置和 linear boot 操作。不自动创建备份。

## 来源

协议及波形策略参考 [Maga-King/OP13HyperOSFix](https://github.com/Maga-King/OP13HyperOSFix) 1.58 的 haptics/HookEntry.java、RtpPlayer.java 和 assets/rtp。原仓库保持在设备 sources；LICENSE 保留 AGPL-3.0 文本，派生源码按同许可提供。厂商接口二进制版权属于原权利人。

## 2026-11-04 真机反馈修复

已确认旧 ROM 的 getprop 仅有 sys.haptic.motor=linear，且在 boot_completed 才设置；system_server 在 init 时缓存的 isLinearOrZLinear 因此可能拒绝取得扩展，HapticFeedbackUtil 缺场景属性也会退回 150 ms one-shot。证据在机型 session_evidence/runtime-feedback-20261104/haptics，包含逐项属性来源记录。

本轮 ARM64/Java 编译、三个隔离候选的两次幂等执行及 Apktool smali 汇编、stage 重复内容一致、bash -n、ShellCheck、Python AST 均通过。工作目录没有 .git，git diff --check 实际退出 129，改以修改源码的尾空白/冲突标记检查；未伪报 Git 检查成功。编译和汇编不代替实际滑条、通知、指纹与视频手感验证。


### 热更新暴露的 HAL 实例选择问题

提前启用 linear 后，原 miui-services 在 vendor API < 202504 时选择 IVibrator/vibratorfeature 并无限等待；Oplus VINTF 只声明 IVibrator/default。patch_miui_services 仅把 getHal() 旧 API 分支改到真实 default 实例，保留原 Binder 取扩展和异常处理。Settings 自身 HAL 客户端已使用 default，不需要对应改名。这项必须与早期属性同时交付；只提前属性会卡住 system_server 启动。新增 miui-services 隔离候选双次幂等、Apktool 汇编和 AST 检查均通过，修复后启动仍由父流程真机确认。


### OS4 主滑条现场校验

父流程热更新后，2026-11-04 16:23:56–16:24:31 的 132 条 OplusMiHaptics USER 日志实测覆盖 0.000、0.500、1.000；设置值 1.5 对应 HAL USER 1.0，观察者/扩展已接通。VibratorManager dump 也显示反馈 scale 0.33–1.30。记录在 slider-monitor-45s.txt 和 slider-runtime-verification.json；这证明参数送达，不代替手感评价。

OS4 两个主滑条类 performHaptic() 实际用 mesh_light→effect5，并非参考中的 effect1。独立候选 patch_slider_preview.py 的 patch(session,report) 把这两个预览入口切到已配置 boundary_time→effect1，从而用 HAL 的短162单周期；保留原视频、开关、usage判断并32ms节流。该候选单独 classes4 汇编与幂等通过，需由主集成调用后才生效。

### 键盘强点击映射

讯飞实际请求 source7，原厂默认7的峰值27、RMS11.91，参考综合模块则明确把7转成原厂2（峰值126、RMS55.01）。本轮补齐7→2，保持滑条800–2400、其他原厂编号及长RTP。真实Oplus HAL确认特殊 setAmplitude 写周期magnitude，perform STRONG写另一个常量字段，不覆盖周期幅值；最终归一化值1已达32767，继续扩大该值没有依据。实际Xiaomi HAL确认USER与逐效果系数的乘法/一次消费语义。详见设备记录 keyboard-strength-analysis.md。

本次ARM64构建与ASan/UBSan模拟Binder回归通过；仅源码/候选库更新，用户键盘、滚动边缘与滑条实际手感待主流程热测。独立滑条API未自动接入。

### Notes 全部完成效果

新增 patch_runtime.patch_miui_framework(session,report)，作用于 system_ext/framework/miui-framework.jar 的 HapticFeedbackUtil.performExtHapticFeedback(I)。按综合模块仅在包 com.miui.notes、线程 todoAniWorker、源效果206同时匹配时改205；单项完成保持206，继续原系统开关和原委托。现版Notes的专用线程与调用均已核对，真机历史确为206；205资产与Settings正确预览171逐字节相同（440.17ms）。HAL和增益保持用户认可的版本，不修改Notes APK。新JAR完整装配、双次及jumbo后幂等通过；全部/单项手感待主流程实测。

## 自动化寄存器与滑条适配（2026-11-05）

滑条通过视频播放布尔分支识别预览入口，支持标签重命名与 .locals/.registers 布局；节流放在独立小方法，保留 32ms 阈值与 boundary_time 波形，不再匹配 .locals 3 或 :cond_0。原官方 mesh_normal/mesh_light 和完整旧节流补丁分别识别，已有旧版会升级，来源契约异常时拒绝。

指纹解锁触感按 unlock mode 写入实例对应的 monitor-exit 定位，在锁外动态分配 scratch；场景回调使用连续参数临时块与 invoke-static/range，兼容高编号参数。其它原有低寄存器入口补丁增加可用 locals 与指令编码范围检查，避免在不支持的布局上静默写坏代码。

回归入口：PYTHONDONTWRITEBYTECODE=1 python3 tools/test_native_smali_registers.py。当前五个完整类和十种滑条布局样例经项目 Apktool 内置 SmaliBuilder 实际 DEX 组装通过；不等同新ROM全功能或真机验证。

2026-11-05 DEX 回编复跑：auth 和 scene 根据 helper 调用、参数来源及结果分支识别，滑条核对独立节流方法的可执行指令。scale、effect provider、grid 和 Notes 的已注入入口按完整代码与跳转关系比较，忽略调试元数据、自动标签、const-string/jumbo 和 goto 指令宽度；packed-switch 的每个目标仍逐项核验。受损的效果表、事件码、分支或节流阈值会停止，避免二次追加同一逻辑。

回归工具 `tools/test_native_smali_roundtrip.py` 接收 `--accepted` 八载体会话目录、`--current-settings` 当前 Settings 解码目录和全新 `--record` 输出目录。实际组装13个完整类两轮并重新反编译，12个目标类复跑无变化，另验证5种损坏结构拒绝。现有十种滑条布局及高参数 scene 的16个回编样例也复跑无变化。设备效果仍以已有真机记录为准。


## 2026-11-08 ????????

`patch_runtime.py` ?????? helper ???VibrationSettings ? feedback-scale wrapper????? IVibrator ????/lookup/result ????????? helper ?? default ????????????????? owned ??????????????????/??????????????? native-stock Settings ??????????????????? APK/DEX??????jumbo ?????????/?????????Settings/services ??????????????????????????????????????

???????`PYTHONDONTWRITEBYTECODE=1 python3 devices/oneplus13/runtime_repairs/test_runtime_semantic.py --haptics-only CURRENT_CARRIER_SESSIONS`???13?????3??????? SmaliBuilder ????? baksmali ?????????????????feedback scale?HAL ????????????????????????????????????
