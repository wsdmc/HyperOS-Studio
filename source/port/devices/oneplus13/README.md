# OnePlus 13 / HyperOS 4 自动化入口


Windows 与 Linux 均在混合工程准备完成后，从本次 system、product、vendor 的 build.prop 读取真实安全补丁日期，使用三者中的最大值。界面独立显示三个分区的修改前和读回后的日期。记录为 security-patch.json；日期缺失、冲突或打包前不再匹配时停止。系统报告的补丁日期仅是属性设置，不会安装实际安全修复。
`log-repairs` 组依次运行 `devices/oneplus13/log_repairs`、`devices/oneplus13/native_ui`。原生界面模块读取已处理的当前工程与本作业的小米原包，单独记录时钟遮挡 APK 与 Settings 客户端结果。默认只生成待核对的 APK 候选；如提供同签返回件，仍须经过该模块的签名与内容校验。Settings 客户端读取当前 framework.jar。完整入口与单阶段入口共用模块分发；每次实际调用都创建新的外部记录父目录，`module-results.json` 中的 `native_ui_record` 指向该次结果。重试不会覆盖上一次失败的原生界面记录。显示阶段的 Apollo/Demura 处理见[显示模块说明](../../features/oplus_displayfeature_bridge/README.md)。

## 2026-11-10 默认刷新率、Tango 与 Windows USB 名称

本轮源码修订已支持当前 `E:/MIO/MI` 的 `OS4.0.29.0.XEOCNXM`。默认刷新率使用小米 Settings 原生 PRE_BOOT 初始化，三项刷新率选择均未保存时才设置自定义 120 Hz；已保存选择不覆盖。`device_features` 使用当前机型 XML，`defaultFps=120`，仍保留智能模式和现有 LTPO。全量 display 路径及默认 native 路径均接入同一语义 patch，连续修改读取当前载体，详见 [刷新率模块](fix_refresh_rate_switch/README.md)。

`tango` 阶段默认按 `runtime → tango → native` 执行，单选后仍接 `upstream-policy → policy`。2026-11-11 已撤销旧静态 ABI、强制双 Zygote、late-fs 注册及 C17 translator 替换；仅参考 `一加13-hyperos-tango转译.zip`，从源码编译固定功能 helper，在 post-fs-data 更新五项属性并注册转译器，保留原生 MI 次级 Zygote和当前 Xiaomi translator。SELinux 复用 init 域，权限进入现有 bundle 流程。详见 [Tango 模块](../../features/oplus_tango_bridge/README.md)。

Windows 本机只读检查确认 USB 总线上报 `Xiaomi 18 Pro Max`，而设备管理器 `FriendlyName` 缓存仍为“一加 15”。ROM 身份无此旧名；新增 [Windows 名称维护工具](../../tools/repair_windows_usb_name.ps1)，默认诊断，显式 `-Apply` 且管理员权限才修改这一个 Windows 缓存字段，不操作 ADB、驱动或 USB 连接。此工具不在离线移植阶段自动执行。

本轮仅修改两份自动化源码并执行离线／隔离验证，现有 EXE、Android APK 和五分区 IMG 尚未重封这些变更。当前不操作手机，Tango 与首次刷新率效果仍待真机验证；亮度补丁已随后交付并合入源码，仍暂不重新封装。本文后续带日期的记录属于历史状态，不能替代本轮交付边界。

亮度补充：独立候选已交付并审查，ManualMax无效换算保护与当前DDC回退已接入原 `display-stack` 的当前session流程；两版本各52项分支复跑通过。首次候选构建误写的两个方法已精确撤回并验证，正式接入只复制patch源码，没有覆盖生产JAR。见显示模块README与本轮 `manual-max-integration.json`；工具和IMG仍未重封。

2026-11-09 最新状态：选择性撤回本轮蓝牙代码、仍重复的充电退避与 TouchFeature 探测补丁；其余已解决或没有失败证据的修改保留。日志 RC 已扩为 533 个 S 属性，手机效果尚未验收。此前全量构建与 IMG 的成功记录保留为历史，这些 IMG 早于本次撤回，暂缓交付。

当前硬件基线为 OnePlus 13 PJZ110 ColorOS17 `17.0.0.103(CN01)`，sun/SM8750，内核6.6；系统基线为 Xiaomi18 Pro Max madrid/M154FF `OS4.0.27.0.XEOCNXM`，Android17/API37。

本目录保存已落地修复的模块、必要文件来源、策略参考、原仓库 APK 工具和文件级记录。入口处理已解包/已拼接的混合工程。本轮反馈修订已在 DSU 热更新，当前代码载体为5个APK和3个JAR；圆角、色彩、五状态指纹圈和内置指纹动画已获用户确认，速启行为仍待用户复测。最新作者主页卡片已热挂且两个跳转获用户确认，delivery完整流程与runtimefix五分区镜像打包均已退出0，最终镜像已保留供用户刷机验收，不能用此前 native 镜像的成功记录代替。

## 工作树与来源

- 原生工作树 `/root/oneplus13-hyperos4-work/project`：一加13 vendor/odm，小米 system/system_ext/product。**system 两层，修改内层 `project/system/system/...`。**
- 本地修改脚本 `/root/oneplus13-hyperos4-work/port`，没有 `.git`。OnePlus13 必须使用下面的 entry；`OP15_port.sh` 仍是上游一加15示例。
- Windows 导出 `E:\MIO\OnePlus13-HyperOS4-work\automation\OnePlus13-Port-Script`。旁边 tar.gz 保存 Linux 权限和符号链接，移动后运行 configure_host.py。
- 原包只读：`E:\MIO\OnePlus13-ColorOS17`、`E:\MIO\XiaoMi-Release`、`E:\MIO\OnePlus13-ColorOS16-plantHyperOS4`、`E:\MIO\OS3`。
- 上游 `https://github.com/yangFenTuoZi/OnePlus15-Port-Script`，commit `dc3e1f63484a75b98c2eed56078913ba4b6e0c87`。
- SELinux `Maga-King/ROMPolicyMerge`，commit `d8c988dc0255032beed00ac31759faa8b8299ffd`；原解析/冲突流程，仅适配 Debian host 路径和编译器调用。

## 已收集到脚本目录的输入

`sources/policy/{coloros17,xiaomi-release,c16-hyperos4,dna-origin}`：CIL、所有嵌套 ABI mapping、contexts、vendor 版本文件。C17 构成 target 原始 vendor/odm；追加来源顺序是小米→旧C16移植→DNA→相机→伴生→runtime。

`sources/rules/camera.rule` 来自 `C:\Users\a1510\Videos\欧加相机OTA输出\适配_20261026_225137_463936\sepolicy.rule`。`companion-without-ksu.rule` 来自 Downloads 的 `sepolicy.rule(内置伴生)`；只移除用户授权7条KSU，原文和行号保留在 excluded-ksu.json。

`sources/account/{mi_odm,mi_vendor,config}` 为本地小米正式版的62份经过诊断的来源文件。**不是云端载荷，也不是 zip2 的账号文件。** 采用仓库 replace/metadata/bundle 流程；私有 `libmiacct_*` 和消费者 DT_NEEDED/SONAME 变更依据 dependency-closure.json、private-abi-stage.json。Fido/支付/MiKeyBag 的 executable 标签修正已在账号模块中保留。

`sources/hardware`：旧C16光感 wrapper、一加13 power_profile 原XML及已编译AXML、小米 fingerprint feature XML、OS3 双分辨率 density 和 padding 参考 APK、同版官方 `DevicesOverlay-official.apk`、原始硬件身份。归档 DevicesOverlay 只保留为历史参考；处理前从当前目标提取资源表路径，并按当前 ZIP 成员校验，保留完整内置指纹动画。`sources/identity/xiaomi-release` 是历史属性参考；identity 修复默认读取当前拼接工程 system/system_ext/product/mi_vendor/mi_odm 的小米属性，冲突明确停止，不回退到旧版本。

`policy_tools` 包含原 Maga Java 算法、policytool、小米原 secilc 及其 QEMU runtime、许可说明。`host_tools` 包含当前使用的 Apktool3.0.3、SDK37 zipalign及libc++；native bridge 的NDK另行指定。

## 命令

在 Debian/Ubuntu 中运行；指纹圈资源处理依赖 Pillow。固定小米相机的身份校验另外要求 PATH 中可执行的 aapt2；一加相机自带的私有工具不等于已加入 PATH。更换主机后先检查 aapt2 version，本轮已使用 Google Maven 8.13.2-14304508 实际通过 r59 dump badging。移动或解压后先配置工具路径：

```bash
python3 devices/oneplus13/configure_host.py --ndk /root/oneplus13-hyperos4-work/tools/android-ndk-r25c
python3 devices/oneplus13/entry.py inventory
python3 devices/oneplus13/entry.py apply --project /root/oneplus13-hyperos4-work/project --record /tmp/op13-run --all --references
python3 devices/oneplus13/entry.py pack --project /root/oneplus13-hyperos4-work/project --record /tmp/op13-run --out /mnt/e/MIO/out/op13-next
```

默认 apply 执行 runtime→native→voice→display-stack→scheduler→camera→xiaomi-camera→dolby→wallet→privacy→upstream-policy→policy。`--all --references` 在此前增加 base→display→services，并合并参考策略。阶段失败后保留实际日志，用显式 `--phase` 选择重试阶段；native 的现成 decoded 和钱包的非空记录不能冒充新输入，重试应使用新的主 `--record`。显示使用新时间戳子目录。privacy 的项目专属持久记录独立于主 `--record`，须保留；代码/配方升级不接受旧 MAX 候选，要求未处理的当前源。最终打包所用主记录必须完成本轮 policy。

只执行已验证显示链时使用 `--phase display-stack`，入口自动补 `upstream-policy→policy`。选择 `display` 也会包含该显示栈。其代码在共享 Settings 会话与 native 阶段结束后，基于当前载体现改；后续模块各自从当前包建立会话，保留显示修改。完整说明见 [显示现场插件](../../features/oplus_displayfeature_bridge/README.md)。建议将 `TMPDIR` 指向 Linux 磁盘目录，避免 APK 解码占满小容量 `/tmp`。

从原始已解包目录组装新的混合工程：

```bash
python3 devices/oneplus13/assemble_baseline.py --base /mnt/e/MIO/OnePlus13-ColorOS17 --donor /mnt/e/MIO/XiaoMi-Release --project /root/op13-new/project --record-dir /root/op13-new/records
```

组装脚本保留 Linux 链接与 fsconfig，同时准备 mi_* 来源树；不会覆盖已存在工程。底包身份参考、账号依赖、ABI与硬件名单是当前版本证据，换版本需更新相应 sources/manifest，不能宣称任意版本全自动适配。

重新生成当前已诊断的账号来源：

```bash
python3 devices/oneplus13/sources/prepare_account_sources.py --donor /mnt/e/MIO/XiaoMi-Release --out /tmp/op13-account
ACCOUNT_SOURCE_ROOT=/tmp/op13-account bash port_main.sh --project-dir /root/op13-new/project common/fix_mi_account
```

未来更换电池模型时，用仓库 Apktool 从 carrier 编译新 AXML，再交给 runtime：

```bash
bash devices/oneplus13/sources/compile_power_profile.sh "$PWD" /path/to/power_profile.xml /path/to/vendor/overlay/FrameworksResTarget_Vendor.apk /tmp/power_profile.axml
OP13_POWER_PROFILE_AXML=/tmp/power_profile.axml python3 devices/oneplus13/entry.py apply --project /root/op13-new/project --record /tmp/op13-new-run
```

APK/JAR 沿用上游 Apktool→目标ZIP条目更新→zipalign→原Signing Block回插，**不重签**。未找到新版命名类/方法锚点时记录并停止相关 DEX 步骤，不能乱猜固定 DEX号或偏移。

## 接入范围

| 修复 | 入口/来源 | 状态 |
| --- | --- | --- |
| 五分区小米身份、ODM PJZ110 文本 | runtime identity，sources/identity | 已接入 |
| OS3 双档DPI | runtime density，2K640/1080p480、MIUI600、vendor备用560 | 已接入 |
| 指纹feature、坐标、物理基准 | runtime fingerprint，中心720/2353，221尺寸；五状态圈资源8px源线宽 | 已接入；8px圈用户确认通过 |
| 一加13双面板亮度 | coloros_display + runtime brightness，两ID同XML | 已接入 |
| 光感 wrapper | runtime light + contexts/fsconfig | 已接入，运行待测 |
| vendor 去my_*挂载 | runtime fstab | 已接入 |
| 智能最高120/手动档位 | runtime JAR manual patch + refresh switch prop | 已接入；游戏投票待测 |
| 缺温度节点日志 | runtime JAR thermal patch | 已接入；不造温度 |
| iorap/millet ready 门控 | runtime kernel + policy delta | 已接入；Millet6.6未完成 |
| qsguard linker/属性访问 | runtime policy | 已接入 |
| 电池续航模型 | runtime battery，仅原power_profile XML | 已接入；不引入手机管家电池hook |
| 状态栏边距 | runtime padding，OS3 70px | 已接入 |
| linear motor开关 | enable_linear_motor_only，只prop/rc | 已接入 |
| Fido/支付/MiKeyBag executable 标签 | fix_mi_account/config/exec_context_overrides.tsv | 工作树和完整账号临时重跑验证通过；TEE delta IMG已打包 |
| Settings新版分辨率/DisplayFeature metadata | 已适配原上游模块 | 已接入 |
| face/NFC/audio/MTP/modem | services 原流程及正式版适配 | 已接入；没有新增双卡伪补丁 |
| CameraMR 新版锚点 | 不在默认base组 | 未解决 |

上游一加15 FOD protocol/animation、Settings haptic、linear effect mapping、LHDC 四项旧调用继续禁用。本轮 native 阶段已从同版小米官方载体重建相关代码与蓝牙APEX，重放正确模块后安装；此前历史IMG不随工作树更新。

双卡由用户插稳SIM恢复；FUSE由用户移除metadata中的Dolby模块恢复。没有加入radio或StorageManager伪修复。AI通话调查取消。

## 验证、打包与清理

脚本 AST/bash-n/ShellCheck、runtime临时fixture与复跑、命名class补丁、执行器失败传播/Settings finalize/路径搬迁、账号来源重制和真实libselinux标签匹配已测试。详细实际结果在 session_evidence/automation-integration-20261103。完整Maga参考合并的结果以 policy-installed.json 为准；不得将未完成测试写成通过。

policy 最后删除 vendor 的 dontaudit/dontauditx，支持多行表达式，保存移除原文；小米 normal/debug 最终编译，同步打包 contexts、新文件fsconfig以及旧预编译策略缓存删除。原Maga使用 `-G -N`，不宣称 neverallow 检查通过，不引入先前自定义 strict-retention 引擎。

pack 为 EROFS 分区IMG，仅五大分区；不产super/刷机包、不接ADB、不重启、不保存新回滚IMG、不做MD5/SHA或IMG读回/挂载/解码验证。用户已有回滚包，按模块记录撤精确条目；不整份旧metadata覆盖新修改。打包记录的 baseline 从当前工程 product 的 build.prop 读取，不再写死旧原包版本；无法识别时记录 null。

WSL 已清理14个本会话完成的解包/候选目录，记录 wsl-cleanup.json；项目、sources、工具链、TEE/FOD工作、用户备份均保留。后续清理同样只按已知临时目标，禁止删输入和其它独立会话工作。

## 当前产物与限制

当前目标交付目录为 `E:\MIO\out\OnePlus13_HyperOS4_OS4.0.27.0.XEOCNXM_20261104_runtimefix`。`feedback-accepted-pipeline-20261104` 已完整退出0，但未包含之后新增的作者主页卡片。最终版本已在 `session_evidence/feedback-delivery-pipeline-20261104` 从base完整执行全部阶段并退出0，包括“作者主页／酷安@下北沢最速傳說”和交流群卡片；27个模块、38条native命令和6个策略来源均成功；五分区pack已于2026-11-04T18:44:21+0800完成，全部mkfs.erofs退出0。最终IMG已保留在上述目录的images子目录，等待用户刷机验收。

`E:\MIO\out\OnePlus13_HyperOS4_OS4.0.27.0.XEOCNXM_20261104_native` 是历史阶段镜像，2026-11-04 15:00:49 的五分区打包成功不包含后续全部真机反馈修订。`session_evidence/full-pipeline-20261104` 与 `feedback-full-pipeline-20261104` 分别保留此前实际流程记录，不能冒充最终反馈版本记录。此前20261103 runtime、os3_ui、tee目录同样是历史产物。

已确认：五状态8px指纹圈、圆角、鲜艳与自由色温、内置指纹动画、F4手势、第一段AOD遮挡防误触、键盘手感与强度、笔记待办、查找设备和云备份均有用户通过反馈；LHDC已加载三库并产生真实编码帧；LTPO同一init顺序加载成功且最低60Hz。云备份另有完整服务器成功结果，详见本文末节与 [FIXES.md](session_evidence/runtime-feedback-20261104/FIXES.md)。

资源验证边界：圆角overlay lookup三项与Display/Window四角均为133px；鲜艳和自由色温XML/两条prop已进工程并真机热挂，用户对圆角与色彩回复“都好了”。五状态8px指纹圈获用户“可以了”，修复资源路径后的内置指纹动画获用户“OK了”。速启生命周期helper已热挂，实际侧滑行为仍待用户复测；delivery完整流程和五分区pack均退出0，最终IMG已保留待用户刷机验收。快充小数已有用户通过反馈及本次实际快充HAL采样：110条中9条有效小数、协议5/6、quick4，拔出清零；33/100W为HAL报告值，未使用外部电表。TEE私有TA/真实硬件FID、实际支付宝支付、CameraMR新版锚点、Millet6.6、qesdsys原provider sharedUID签名兼容、其他独立TEE/FOD问题仍按各自范围跟进。冷启动、长期息屏耗电、其他开关组合及云端恢复全流程也不能由当前热测结果推定。

## 2026-11-04 原生融合与完整运行入口

本轮新增 `native` 阶段，默认 apply 为 runtime → native → policy。按用户要求完整运行时使用：

```bash
python3 devices/oneplus13/entry.py apply --project /root/oneplus13-hyperos4-work/project --record "$PWD/devices/oneplus13/session_evidence/feedback-delivery-pipeline-20261104" --all --references
python3 devices/oneplus13/entry.py pack --project /root/oneplus13-hyperos4-work/project --record "$PWD/devices/oneplus13/session_evidence/feedback-delivery-pipeline-20261104" --out /mnt/e/MIO/out/OnePlus13_HyperOS4_OS4.0.27.0.XEOCNXM_20261104_runtimefix
```

`--all` 实际执行 base → display → services → runtime → native → display-stack → scheduler → camera → dolby → wallet → upstream-policy → policy。只包含适配过的一加13模块；retired 的一加15动画、强制震动和旧 LHDC 入口仍不执行。完整流程失败会停止打包，记录实际模块/命令/退出码。

`native_integration.py` 将当前九个载体解码为代码输入，只替换语义定位的目标 DEX，其余资源由明确的后置资源步骤按名单处理；重放 Settings 分辨率/人脸和 miui-services 手动刷新/thermal 修复。重复构建会登记旧 helper 所在 DEX，避免重复 class。DEX 索引空间不足时把新增 helper 放入有空间的现有 DEX，原签名材料仍由上游工具处理，**不重签**。

| 编号 | 集成内容 | 模块与边界 |
| --- | --- | --- |
| NATIVE-01 | 低功耗双击亮屏、AOD防误触 | fix_oplus_double_tap_wake/native_policy；System gesture_wakeup/gesture_wakeup_option观察者驱动触控 HAL，关闭时停用；绝不执行旧HBP5后台服务 |
| NATIVE-02 | 更多通知设置、图标0–6 | notification_settings_native；具体channel设置入口，不解除系统不可屏蔽/locked通道约束 |
| NATIVE-03 | 指纹动画与速启/圈资源 | oplus_fod_native；五状态10条图片（4 PNG、6 WEBP）统一8px源线宽，圈与内置动画用户确认通过；速启pointer生命周期修复已热挂待复测，保留认证条件与350ms延迟 |
| NATIVE-04 | 移动/口袋/抬起/步数 | native_policy；使用一加类型/事件转换，拷贝事件数组，system_server计步 |
| NATIVE-05 | 三段键自定义 | native_policy/tristate；小米官方界面、48项选择；输入成员组识别、原生动作服务与脚本；默认上静音/中震动/下响铃；UI/脚本已验证，r3 合并设备改名修复已通过实际拨键 |
| NATIVE-06 | LHDC V5（撤回） | 用户报告采样率/链路质量回归，native 自动接入及独立 apply_native 已停用；蓝牙 APEX 恢复本次小米原包，日志改 RC 属性。 |
| NATIVE-07 | LTPO恢复最低60Hz | fix_oplus_ltpo/native；KO位于system/system/fixko，runtime /system/fixko，boot_completed → tp_notify/FOD → LTPO；6.6系列门控，不卡具体小版本 |
| NATIVE-08 | 快充/小数/功率 | oplus_micharge_bridge；MiCharge V2到Oplus ICharger V12只读桥，实际HAL数据；电池仍用原power_profile，不patchSecurityCenter |
| NATIVE-09 | 震动补全与强度 | oplus_mi_haptics；原厂HAL进程内扩展，原effects0–12保留，RTP使用RichTap扩展；不是替换原厂服务 |
| NATIVE-10 | 支付宝指纹接口 | oplus_ifaa_native；IFingerprintPay交易6和当前用户登记ID；私有TEE/真实支付仍待验证 |
| NATIVE-11 | 云备份设备token | cloudbackup_wlan_native；真实factory MAC与权限；精确空FID异常回原MAC分支，保留正常FID与已有token；真实备份4/4成功 |
| NATIVE-12 | AOD全屏模式衔接 | native_policy；feature217模式4/0，构造/设置/进入退出Doze同步；第一段容器遮挡gate已获用户确认；两档亮度实效另测 |
| NATIVE-13 | 查找设备NOTZ | finddevice_notz_native；语义定位SDK29/NONE/TZ及凭据调用关系，选用原NoTZ路径；不伪造FID；用户确认通过 |
| NATIVE-14 | 笔记待办震动 | oplus_mi_haptics 的 miui-framework/HAL适配；Notes APK不改，用户确认待办场景通过 |

当前修改的应用/框架代码载体共9份：6个APK、3个JAR，全部已登记在 `native_integration.py` 的 CARRIERS。代码输入直接来自当前工程对应载体，各候选记录 input.json；归档 native-stock 仅作历史参考。

| 类型 | 载体 | 工程路径 |
| --- | --- | --- |
| APK | Settings | system_ext/priv-app/Settings/Settings.apk |
| APK | SystemUI | system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk |
| APK | CloudBackup | product/priv-app/MIUICloudBackup/MIUICloudBackup.apk |
| APK | IFAA | product/app/IFAAService/IFAAService.apk |
| APK | FindDevice | product/priv-app/MIUIFindDeviceCN/MIUIFindDeviceCN.apk |
| APK | SecurityCore | product/app/SecurityCoreAdd/SecurityCoreAdd.apk |
| JAR | services | system/system/framework/services.jar |
| JAR | miui-services | system_ext/framework/miui-services.jar |
| JAR | miui-framework | system_ext/framework/miui-framework.jar |

蓝牙另以 `com.android.bt.apex` 重建，不计入上述9个APK/JAR载体。Notes APK没有修改；换机APK按先前“新版已修”要求未改。圆角overlay、五状态8px指纹圈和内置动画资源路径已接入自动化及真机热挂，均获用户确认通过。资源修订不增加新的代码载体，速启三种显示状态完整主观复测另行记录；最终IMG已生成并保留。

MIUICloudBackup/IFAAService 的 versionCode 均固定2147483647，保留versionName，拒绝普通低版本安装，不阻止同版本或强制降级。FindDevice不改版本号。

sources/native-stock 保留八份历史官方参考，不再作为构建代码来源；sources/op13-hyperos-fix 是实际完整参考，revision `9e0bb4eafcda3564de815778b55fce6cd99476e8`。COS-OS4-Device-Params-LSPosed只有设备参数展示，未用它冒充硬件修复。

`common/coloros_display` 默认保留已有RRO/FusionLight与metadata；一加13入口明确传preserve。原日志中OnePlus15字样已修正，实际现有23821来源已字节对照C17。DisplayFeature策略验证接受Maga合法累加typeattributeset，按target ABI检查符号，保留其他来源版本。人脸补丁接受等价const-string/jumbo，保证完整重跑。

`native_integration.py --build-only` 只构建九个 APK/JAR 候选；正式 native 阶段不再调用 LHDC builder，`--lhdc-only` 已移除，历史 apply_native.sh 明确拒绝执行。更换 ROM 基线后仍对当前工程 APK/JAR 解码并按调用关系处理，每次使用新的 record 目录。


## 完整复跑的SELinux与打包适配

SELinux属性的exact与prefix选择器分别保留；同名多段typeattributeset是合法累加，既有复杂表达式原样保留。导入生成base_typeattr仍检查ABI，不把不同来源的生成编号当作兼容证明。AVC匹配支持跨多条属性集取成员；已有属性的bool/int等值约束不被丢弃。上述修复避免完整流程重跑把既有Maga结果误判为冲突，相关行为与实际normal/debug保留/幂等检查已通过。

打包contexts/fsconfig由tools.sh统一解析，遵守DNA_config优先于config；源EROFS UUID继续从解包config下的fs_options读取。两个profile的临时实际metadata处理均通过。


## 2026-11-04 真机反馈修订与验证

此前完整反馈流程实际记录在 `session_evidence/feedback-full-pipeline-20261104`。`feedback-final-pipeline-20261104` 已完整退出0，但其native使用旧圈资源和旧FOD行为，作为历史记录保留；包含五状态8px、速启生命周期与内置动画路径修订的 `feedback-accepted-pipeline-20261104` 已完整退出0；加入作者主页卡片后的 `feedback-delivery-pipeline-20261104` 已完整退出0，五分区pack也全部退出0并保留最终IMG。新增内容包括 Settings 抬起入口、AOD单击/移动/第一段防误触、全XML点击10秒模式、37项前置触感属性与场景/连续缩放、LHDC APEX jniLibs、充电UI SOC/15秒有限探测、fixko精确标签，以及 FindDevice NOTZ、云备份空FID回退和 miui-framework 笔记待办适配。

F4手势使用 HBP node1=1，实测12条F4事件，用户反馈“完美”。第一段 AodView 容器 gate 经“遮挡→息屏→单/双击→移开遮挡”验证后用户回复“可以了”。键盘震感与强度获用户“舒服了，震动强度震感都很不错”的确认；笔记待办修复走框架/HAL，Notes APK保持不变。

LHDC修正APEX内外manifest的jniLibs后，新Bluetooth进程已加载三库并进入48kHz/24bit编码，播放帧数478→1604，dropped/underflow/crash均0。LTPO在Enforcing DSU由原init顺序成功加载，min_fps参数与driver节点均60。快充桥读取UI电量正常，用户针对小数显示明确回复“有 这个我验证过”；随后150秒有界采集实际记录110样本，其中9条有效快充小数，协议5/6、quick4、HAL报告33/100W，拔出回0/空。例raw4307,4312→decimal7/rate50；功率为Oplus HAL报告而非外部电表测量，见 session_evidence/runtime-feedback-20261104/charge/fastcharge-verification.json。

FindDevice按SDK29门槛、NONE/TZ内部枚举及两处凭据调用关系唯一定位，不固定混淆类名或DEX号，转入原NoTZ路径，不生成虚假FID。云备份仅精确空FID异常回原MAC设备token分支，保留已有token与其他异常。主流程热更新后，新云备份PID22660于16:56:39取得 COMPLETE（4/4完成、0失败）与 RESULT_CODE_SUCCESSED，共126427973字节，needRetry=false；用户明确确认“查找设备 云备份 笔记待办都好了”。这证明本次备份成功，不代表硬件FID恢复或云端恢复流程已验证。

指纹圈最终采用五状态10条图片（4 PNG、6 WEBP）、8px源线宽、440dpi和150px外径；各状态原画布/中心保持，2K密度640下理论显示线宽约11.64px。该圈版本热挂 SystemUI-ring-8px.apk 后仅重启SystemUI（当次PID20092，system_server9369），用户回复“可以了”。圆角已从小米172恢复一加133，lookup/Display/Window读值一致；鲜艳及自由色温两prop已工程/真机安装，用户对圆角与色彩回复“都好了”。后续内置动画路径候选热挂并重启zygote后，用户回复“OK了”；这些进程ID只记录此前圈资源验证。资源已接入自动化，最终runtimefix的delivery完整apply和五分区pack均已退出0，镜像已保留。

本轮APK/JAR继续使用原Signing Block流程，无新增重签。详细证据、热挂撤销边界与待测项见 [FIXES.md](session_evidence/runtime-feedback-20261104/FIXES.md)；云备份总结果见 `session_evidence/runtime-feedback-20261104/cloudbackup/post-hotupdate-verification.json`。


## 本轮资源自动化

`native_integration.finalize_resources()` 在 SystemUI DEX 完成后调用 `features/oplus_fod_native/patch_ring.py` 的 `patch_archive(candidate, report, spec_path)`，使用 `config/fod_ring.json` 与候选中的当前图片。按透明度和几何校验原图，只移除内缘像素；已为 8px 时保持不变，比目标更细或几何不符时拒绝。普通、亮色、灰色、录入灰色、AOD五状态，每态default与440dpi两份，共10条图片统一为8px源线宽：4条PNG和6条WEBP，WEBP以lossless/exact保存。原440dpi、150px外径与中心保持；普通/亮色画布158×158，灰色/录入灰色150×150，AOD228×228，各自不缩放。2K density640下理论显示线宽为8×640/440≈11.64px。用户已确认当前五状态版本“可以了”，原资源表保留，处理依赖带WebP支持的Debian `python3-pil`。

旧4.33px仅处理普通态，用户反馈AOD和其它指纹页面仍粗，因此已被当前五状态8px方案取代；最终重跑使用当前图；若已被削薄到 4.33px 会明确拒绝，需提供配套原图，不反推或编造丢失像素。构建检查见 `session_evidence/runtime-feedback-20261104/fod-ring/all-states-8px-validation.json`；当前记录为10项检查通过、10条图片改变、幂等结果already_target，runtime_verified=true，并包含五状态8px用户确认。

圆角由 `features/oplus_display_corners_native` 在最后native阶段修复，来源为 `sources/hardware/display-corners` 的一加原版显示overlay与framework-res，只把既有DevicesAndroidOverlay的general/top/bottom三项对齐133px，避免前序display重放覆盖。真机overlay lookup三项、Display/Window四角均为133px；`session_evidence/runtime-feedback-20261104/` 下的 `final-resource-runtime.json` 与 `final-resource-display.txt`、`final-resource-window.txt`、`final-resource-crash.txt` 保留读值和边界。用户已回复“都好了”，圆角视觉按用户观察通过登记。

早期桥只恢复鲜艳和自由色温；此前记录见 `session_evidence/runtime-feedback-20261104/display-color/analysis-and-validation.json`。2026-11-06 的 `display-stack` 已替换生产入口：普通/专家 P3/sRGB、色温、护眼纸质淡彩/黑白、三态调光、工具箱、HAL/STC/seed、SF防窥/metadata10055和CWB均接入现场patch。智能色温/CCT尚未实现；保留当前HDR配置，不加入亮度温控或改动LTPO。

`config/display_stack.props` 明确选择已验证的一加13能力；`config/display_color.props` 继续只提供两条色温能力。XML使用框架的 `PORT_SOURCE_DEVICE_FEATURE_FILE`，不写死机型文件名。当前ColorOS模型/LUT由 `DISPLAYFEATURE_COLOROS_ROOT` 提供（默认本机ColorOS17目录），不依赖研究目录或冻结ROM载体。现有组件现场改、自研三库源码编译；未知代码/ABI拒绝。新增文件和被清理的对应编译缓存均同步contexts/fsconfig。

显示v0.6测试模块已由用户重启并确认画面、工具箱/护眼/调光及CWB自动亮度测试通过；本次插件完成临时工程两遍实际框架执行，26个文件全字节幂等，20条运行权限通过原Maga/小米secilc normal/debug编译。单独feature结果 `installed_pending_policy` 表示仍须后续策略阶段；该插件本轮没有安装手机、修改真实ROM工程或生成新IMG。


## 指纹速启与内置动画修订

速启的真实输入记录证明：F5 UP表示离开指纹区域，可比屏幕BTN_TOUCH UP早408–1013ms。旧helper共用live状态，侧滑离开区域时会在350ms展示前误判整次触摸结束。`FodEvents.java` 已按综合LSP参考分开pointer生命周期，F5只记录区域和控制原指纹触摸；DOWN按Up → Down → catch=true重放，保留官方认证、用户开关、配置条件与350ms延迟，不凭只有F5的输入强开速启。6种真实helper事件序列回归与javac/D8通过，新helper已通过tmpfs加载并增加定点RomFod时序日志，**速启实际侧滑仍待用户复测**。记录见 `session_evidence/runtime-feedback-20261104/fod-quick-open/` 的 `lsp-comparison.md`、`fod-area-vs-screen-release.json`、`lifetime-validation.json`。

内置指纹动画的根因是DevicesOverlay资源表中153条引用经Apktool规范化后指向不存在的440dpi路径，而ZIP实际成员仍在nxhdpi-v4。原SystemUI的150帧是透明占位，完整150帧720×720px资源来自该overlay；修复对象是动画资源引用。`patch_statusbar_padding.sh` 现在即使padding已为70也校正路径；共用 `tools/apk_resource_paths.py` 按package、资源名、ID、config配对，只修resources.arsc，保留ZIP文件。圆角builder同样检查资源路径与ZIP成员一致，资源路径输入为当前目标，归档 `sources/hardware/DevicesOverlay-official.apk` 不参与当前路径回填。

动画候选已热挂并重启zygote，overlay lookup动画路径正确，padding70与圆角133保持；用户回复“OK了”，内置动画按用户复测通过登记。构建及真机记录见 `session_evidence/runtime-feedback-20261104/fod-builtin-animation/` 的 `padding-resource-paths.json`、`builtin-frames.json`、`module-checks.json`、`hotupdate-verification.json`。此通过状态不代替速启行为复测或最终IMG完成记录。


## 资源表路径影响检查
用户要求排查其它APP是否受同类问题影响。本轮实际检查5个原生APK、2个改表overlay、framework-res、TeleService、MtpService，共37,714条资源文件引用，工程与对应原包缺失均0。97个已安装overlay中95个资源表与来源一致，其余两项是已修路径的边距overlay和圆角overlay。已确认历史问题仅DevicesOverlay的150个指纹帧与3个充电背景引用，两个资源表回编译入口均已接入语义路径检查。检查范围是资源路径存在性，不代表所有APP功能均经逐项操作。详见session_evidence/runtime-feedback-20261104/resource-path-impact/summary.json。


## 关于手机作者主页与交流群

`common/about_phone_links/patch.py` 已接入native的Settings共享会话，配置来自 `config/about_phone_links.json`。保修期卡片显示“作者主页／酷安@下北沢最速傳說”，打开 `https://www.coolapk.com/u/24655132`；本机权益卡片显示“点击加入交流群”，打开 `https://qm.qq.com/q/h5tchWooFO`。只在用户点击时发起标准HTTPS VIEW，不改资源表或manifest。本版只更改classes3.dex，定位按两张卡片的资源和业务语义，兼容混淆名称与DEX位置变化；未知或歧义结构停止，不盲改。

模块5项检查已通过；用户已确认两个跳转正常。最后“作者”改为“作者主页”的候选已重新热挂，界面层级读数确认标题、完整用户名和交流群标题正确。证据在 `session_evidence/runtime-feedback-20261104/settings-about-links/`。热更新使用系统路径tmpfs绑定，不等同于开放任意APK的覆盖安装；本次没有新增通用签名校验绕过。

### Native Dolby patch

The `dolby` group runs features/dolby_native after native integration and before
upstream-policy and final policy. `--all` and the default apply include it;
`--phase dolby` also schedules the two policy phases. The device configuration is
`config/dolby_native.json`. The manager remains the user's fixed source
`E:\MIO\OnePlus13-ColorOS16-plantHyperOS4\my_preload\system_ext\priv-app\LunarisDolby\LunarisDolby.apk`,
without a new signature. The same approved manager and payload are bundled under
`sources/dolby`. Configuration uses relative paths; original provenance is retained.
This is a source-driven patch, not a prepatched partition archive. The current
candidate has offline/temporary-fixture checks only; cold boot and audio are pending.


### 2026-11-05 相机与杜比组合接入

用户已确认相机10个预改APK/JAR稳定并允许复用，此项不再阻止接入。camera阶段使用devices/oneplus13/camera_c17，config/camera_c17.json指定本次未修改小米原包和一加donor，环境变量可覆盖。native、HAL按当前来源生成，兼容应用按指定素材复用，权限按实际APK/当前framework生成。

默认入口和--all执行native→camera→dolby→upstream-policy→policy；显式phase顺序也保证相机在杜比前，避免相机素材覆盖杜比配置。两模块策略共同进入已有bundle/Maga流程；camera单阶段也复用04-camera-rule。相机默认使用记录目录所在磁盘临时空间，至少8GiB；更多依赖和边界见camera_c17/README.md。

现有IMG保留。新增两模块真机验收尚未完成；正式打IMG仍需完整entry --all --references及pack。

## 2026-11-05 原生调度与 COS 钱包联合接入

完整默认流程及 --all 已包含 native → scheduler → camera → dolby → wallet → upstream-policy → policy；单独阶段也补齐后续策略。调度原厂域缺失时先复用现有六来源 Maga 导入，已有完整依赖时不重复。两个模块现都在当前 ROM 上修改代码，共用 miui-services.jar 时后续补丁保留前序修改。

调度使用 PORT_SOURCE_DEVICE_FEATURE_FILE 的当前 XML，仅将唯一 support_power_mode=false 改为 true；两条 prop 完整保留。文件与 service/seapp/metadata 冲突在复制前预检。钱包四个旧配套应用、新 FinShell 5.50.9 和 LSP oplus-fwk.jar 固定复用，其余八个系统载体每次当前提取并真实 patch；未知布局或歧义停止。NFC 所有重建成员相同则保留当前归档，避免仅 ZIP 时间变化。

SELinux 沿用现有 bundle/Maga 和原小米 secilc，普通/debug及六来源联合验证通过；原流程 -G -N 不代表 neverallow 检查。调度原生开机、钱包实际刷卡/eID/支付仍待真机验证，钱包 RF profile 来源仍未定位，缺失时不会伪装成功。实际生产 ROM 和原 IMG 本轮未更新。

## 2026-11-06 钱包 r4 与开机审计策略

钱包已升级至 2026.11.06.4，加入通过 test2 修正的一加账号中心预制输入：导航及可选马达各自捕获 LinkageError，保留 com.oplus.permission.safe.ACCOUNTS 的 signature|privileged 权限和 APK 内 12 个原生库。账号中心随批准的 r4 固定复用；原授权 FinShell、四个配套应用及 oplus-fwk.jar 不变。八个澎湃 APK/JAR 仍每次从当前 ROM 提取并真实 patch，继续保留首次新增目标、空 APK、sidecar 及 NFC 归档幂等修正。共享脚本安装改变 17 个文件，再次安装零变化；当前生产输入只读权限规划通过。

调度 provider 完整接入用户指定 op13-native-postboot-selinux.zip 的 hotfix.cil，原样保留 197 allow、5 allowx 和一条 op13_scheduler_mode permissive，包括 init 到 mode 的 108 类权限以及其他服务审计规则。普通/debug 均沿用现有合并工具和原小米 secilc 编译通过，重复合并结果一致；82 个引用均为当前策略的具体类型。原 -G -N 保持，因此不表示已检查 neverallow。

本次完成共享脚本接入和隔离验证，没有重跑生产 ROM 或更新 IMG；2026-11-05 镜像继续保留，不能视为已包含本次 r4 与开机审计策略。永久策略的下次开机、钱包实际刷卡/eID/支付仍待真机验证。记录见 session_evidence/native-r4-integration-20261106。

三段键补丁复用 Settings、services、miui-services 共享会话，并加入当前
`product/app/SecurityCoreAdd/SecurityCoreAdd.apk`。只改现有 DEX，manifest/资源不变；
由 `tools/apk_patcher.sh` 统一回编译。APK 保留原签名材料但不重新签名，不能据此宣称
修改后的 APK 通过常规签名校验；JAR 走同一归档契约而不经过 APK 签名块分支。
语义索引联合字符串、签名、调用、资源引用和寄存器流，定位歧义/不支持明确失败。
新增界面与默认状态恢复详见
`features/fix_oplus_double_tap_wake/native_policy/tristate/README.md`。
已完成隔离当前载体回编译与幂等验证，手机官方界面/选择和专用域脚本测试通过。
r2 拨键失效定位为指纹与三段键合并后逻辑设备改名，r3 按原生输入成员组识别，
经用户批准重启 Android 系统服务后，默认三档连续拨动验证成功；冷启动、多用户
与全部预设效果待验证。Settings 搜索索引
仍沿用原 AI 键逻辑，不新增 device_features；动作服务专用域按授权 permissive。

## 2026-11-07 MTP 与 DownloadProvider 开机保护

services 组既有 common/fix_mi_mtp_kill_self 现在同时保留 MTP 独立进程，并将综合 LSP 的 DownloadProvider 开机空闲自杀保护转为当前 APK 自动 patch。DownloadProvider versionCode 为 2147483647，正常崩溃退出与下载服务停止逻辑保留；类/方法改名和 DEX 位置变化按语义定位处理。用户要求全程离线验证，未热更新手机，本次未重打 IMG。详见 common/fix_mi_mtp_kill_self/README.md 与 session_evidence/downloadprovider-bootguard-20261107。

<!-- voice-wakeup-native:begin -->
## 2026-11-08 原生语音唤醒模块

`voice` 已加入默认 apply 和 `--all`，顺序在 native 后、显示与策略阶段前。
也可以仅将这项修复写入指定 ROM 工作树：

```bash
python3 devices/oneplus13/entry.py apply --project /path/to/project --record /path/to/records/voice --phase voice
```

[voice_wakeup/README.md](voice_wakeup/README.md) 列出完整前提与修改范围。
模块直接写入 product/app/VoiceTrigger/VoiceTrigger.apk、vendor/lib64/libar-pal.so、
odm/etc/resourcemanager.xml 和两个模型，并合并 vendor 三个唤醒属性与打包 metadata。
VoiceTrigger.apk 固定为已完成恢复修复和隐藏定制词入口的成品，versionCode 为
2147483647；完整 UIM 与 UDK 随模块携带。PAL 和 RM 每次读取当前 ROM 重新修补。
PAL 按 ELF、调用和数据流识别重新编译后的布局，只有能确认原有语义时才接受；
不通过库名、旧固定偏移或整库替换假定未来版本兼容。

依赖 Python >=3.10、Capstone >=5 和 pyelftools；Debian 13 可安装
`python3-capstone`、`python3-pyelftools`，更旧发行版需按模块说明安装满足版本的依赖。
应用完整性仍沿用
现有 ROM 流程和固定 APK 的原签名材料，不重签。模型补入明确的 root:root、0644、
vendor_configs_file 元数据；既有文件保留原字段，metadata 路径由公共框架提供。
配置目录的 voice-wakeup-manifest.json 记录变化与跳过项。没有 KSU、ksud、ADB 或
Mountify 运行依赖；后续现有 pack 会把改动打进镜像。

本次只完成模块/入口接入、静态分析及必要构建组成检查；未执行共享生产 ROM、
重打 IMG、设备测试或新增运行日志。既有手机唤醒成功和用户确认自定义入口隐藏，
不代表所有未来 ROM 已经过实机验证。未知 PAL/XML、必要 metadata 缺失会在提交前
停止；已有替换目标缺失按框架规则警告并跳过该步骤。多个文件不是整体事务，
无自动备份；按各次清单恢复对应当前原包文件/属性，再重新运行已授权阶段。
<!-- voice-wakeup-native:end -->


## 2026-11-08 接入与全量审查

三段键 r3 继续走 native 的四个当前载体共享会话，已补已改方法的API/数据流复核和动作桥UID/SELinux进程身份检查。小米相机 r59 按用户明确授权固定复用本模块APK；语音唤醒 VoiceTrigger 和两个模型同样固定复用，PAL/RM XML仍对当前ROM语义修补。隐私插件0.3.0 recipe4每次检查当前六包并处理，放在全部APK修改之后。

同一个APK/JAR的各阶段严格串行。runner只有boot-refresh/face显式共享Settings，进入任何独立模块前先finalize，后续共享模块重新解码当前包；finalize失败阻止后续模块。privacy记录默认放项目旁 `.<项目名>-privacy-cloud-record`，可用 `PRIVACY_PATCH_RECORD` 显式指定项目外独立目录，不放临时会话或每轮时间戳目录。

apply开始会使本轮旧策略成功记录失效；单独选择native也补齐upstream-policy→policy。最终策略记录绑定当前工程及policy/metadata文件的本地stat状态，打包前复核，旧记录或后续变化需重新执行policy。这是构建新鲜度检查，不是内容摘要或密码学验证。入口在首个补丁前使用既有 normalize_props 规范化 system/system/build.prop、system_ext/etc/build.prop、product/etc/build.prop、vendor/build.prop、odm/etc/build.prop 和 odm/build.prop 的同值重复键；跨import或不同值不猜覆盖顺序。

本轮审查包括历史运行时、FOD、通知、IFAA、充电、震动、音频、显示、一加相机、钱包、metadata、策略和打包边界；新增已patch方法完整验证、String8实际参数追踪、ELF歧义拒绝及精确编译缓存清理。多版本证据按具体变体记录：类名/DEX位置/寄存器/地址移动可证明等价时接受，接口、控制流或未知结构变化明确停止，不承诺所有未来ROM自动通过。

检查结果与各模块真实退出码见 `session_evidence/merge-review-20261108/README.md`。两份源码已同步并执行生产树补丁；用户随后暂缓IMG，本轮仅完成补丁与最终审查，实际结果见本轮记录，2026-11-05保留IMG仍是旧版。不能把历史热更新或临时构建称为新镜像冷启动验证。正式重新打IMG必须完整运行 `entry.py apply --all --references`，成功后用同轮record打包。

## 2026-11-08 杜比来源归档

config/dolby_native.json 使用相对路径 sources/dolby/payload.zip 与 sources/dolby/LunarisDolby.apk，随框架交付。原 C16 目录已不存在；管理器从 2026-11-04 审查确认与指定原件逐字节一致的 payload 成员恢复，仍为 org.lunaris.dolby、versionCode 5、AlphaDroid-port-3.1.3-20260818，未重签或修改 APK。原始路径与恢复证据见 sources/dolby/provenance.json。

## 2026-11-08 当前执行顺序与交付范围

完整入口按 base → display → services → runtime → native → voice → display-stack → scheduler → camera → xiaomi-camera → dolby → wallet → privacy → upstream-policy → policy 串行执行；此前日期段落中的短顺序只描述当时版本。独立模块处理共享 APK 前提交既有会话，后续从当前目标重新提取。

用户已暂缓本轮 IMG，先完成现有补丁和最终离线核对；后续功能修改结束、再次收到打包要求时，仍须完整 apply --all --references 后使用同轮策略记录 pack。已有 IMG 不包含本轮更新。WSL 收尾仅清理精确已结束临时产物，不压缩 VHDX。

## 2026-11-08 原生类型的策略顺序修正

当前native先安装contexts，Maga的首个来源阶段就会验证它们。现有参考合并前先由同一Maga工具消费完整current native/runtime delta，确保真实声明先到位；01小米→02旧C16→03DNA→04相机→05伴生及最终06 delta顺序保留。不删除标签、不生成占位type，正常/debug都继续验证。没有中间来源阶段时直接06处理即可。此修正来自三段键actions_exec/data_file在首轮校验尚未声明的实际失败。


本次实际处理完成：34 个模块步骤、native 的 41 个命令成功，最终策略经顺序修正后恢复成功并通过当前工程检查；原完整入口退出 1，策略恢复退出 0，详见本轮 FINAL_BUILD.md。未生成新 IMG。
# 2026-11-08 当前输入自动 patch

Current defaults revision global-s-20261109-r4 replaces the historical 533 per-tag settings with four SILENT thresholds: log.tag, persist.log.tag, log.tag.bluetooth and persist.log.tag.bluetooth. It removes redundant per-tag overrides from current final partitions while preserving nonlogging commands, seven OS3 triggers and the two Bluetooth snoop-disable settings. The eight retained log modules and framework-ui-logs stay selected; withdrawn Bluetooth/charger/TouchFeature code patches stay withdrawn. Original Millet and 30-degree board modules stay enabled. Logging suppression does not establish that underlying faults are repaired. Final policy compilation and cold-boot acceptance are recorded separately.

一加13入口清除父进程遗留的 `DEVICE_DISPLAY_NAME`、`DEVICE_IDENTITY_PROP` 和旧原生模块记录/内核参数，防止原作者独立一加15流程污染本次配置。显示身份和MTP名称仍由当前小米原包提供；硬件参数保持一加13。MTP服务使用全局 `ro.product.marketname`，为空时回退 `Build.MODEL`，完整runtime身份步骤会同步五分区。



## 2026-11-09 Health current conversion

The new [Health feature](../../features/fix_oplus_health_current/README.md) runs native-runtime -> health -> log-repairs -> upstream-policy -> policy in default/full pipelines. The explicit device config declares mA/discharge-positive; the current vendor ELF is dynamically converted to uA/charge-positive. Records remain outside project/port and existing metadata is preserved. No hot-install permissions are added. The eight retained log modules and framework-ui-logs stay enabled; withdrawn patches stay withdrawn. Cold boot and unplugged discharge await user acceptance.


## 2026-11-09 LHDC functional bridge retained

Restore the existing lifecycle-triggered LHDC V5 software bridge. The withdrawal applies to Bluetooth HAL/JNI log-code experiments; it does not disable the previously implemented LHDC function. Native composition and apply_native.sh read and dynamically patch the current Bluetooth APEX. The legacy cold apply.sh stays retired. Global S r4 logging settings remain unchanged. This correction modifies only system/system/apex/com.android.bt.apex; no vendor HAL or other APK phases are replayed. New APEX boot/playback acceptance remains pending.


## PUI 安装器（2026-11-11）

privacy 组最后执行 `common/pui_package_installer`。用户指定 PUIInstaller 源码改包名为 `com.miui.packageinstaller` 后编译并用公开 testkey 签名，固定替换 system 安装器，删除 product 安装器及旧 OAT，同步 system 的安装/卸载特权权限和 metadata。两个入口的实际模块列表同步；小米隐私 patch 按 Manifest application 类排除 PUI，重复执行不会误改。旧 GSI 方案已移除。详见模块 README 和 source 构建记录。

## Selected unpacked inputs (2026-11-10)

`assemble_baseline.py --base COLOROS --donor XIAOMI --project PROJECT --record-dir RECORD` validates both metadata profiles through tools.sh and records `.port-sources.json`. `entry.py apply --project PROJECT --record RECORD --all --references` automatically consumes that selection; `--base` and `--donor` may explicitly confirm it and cannot switch an existing project to a different input. Camera stock input, ColorOS display/context sources, base identity snapshot, original Xiaomi policy source and Xiaomi secilc/Bionic runtime follow the selected directories. Historical prepared account, C16/DNA references and explicitly approved fixed payloads remain bundled. The production tree and existing images are not used as OTA patch inputs.


## Portable policy host and heap (2026-11-10)

Each `policy_merge.py` job sends its canonical absolute target and current source
as two independent JVM properties, `op13.policy.target` and `op13.policy.source`.
The Java worker accepts only the exact root for each role; it still rejects root
symlinks, non-directory inputs, broad directories and overlapping source/target
roots. An explicitly bound two-component root such as `/inputs/base` or
`/inputs/donor` is accepted; `/` and one-component roots such as `/inputs` or
`/tmp` remain rejected. Prepared references and the selected current Xiaomi donor use the same
per-job authorization. Paths with spaces, commas and non-ASCII names remain single
arguments. The Java compiler and worker receive `LC_ALL=C.UTF-8` so Java can encode
non-ASCII Linux filenames. Rule parsing and Maga merge behavior are unchanged.

`OP13_POLICY_HEAP` controls only the Java maximum heap, defaulting to `5g`.
Use `OP13_POLICY_HEAP=2g` for a 4 GiB build VM. Accepted sizes are integer `m` or
`g` values from 512 MiB through 16 GiB inclusive; extra JVM arguments and values
outside that range fail before policy mutation. This limit does not cap native
compiler or other pipeline memory usage. From `devices/oneplus13`, run:

```bash
python3 -B -m unittest -v test_policy_host_paths test_policy_stage_order
```

This checks
the compiled Java path boundary, UTF-8 locale, heap validation and merge ordering.
These 17 checks passed on 2026-11-10, including real `/inputs/base` and
`/inputs/donor` fixtures with cleanup of only newly created empty directories; the full shell syntax check also
passed for 129 scripts. These disposable tests do not establish ROM compilation or cold-boot acceptance.

Successful native/native-runtime phases are recorded immediately in
`native-phase-records.json`, bound to the project directory identity and selected
inputs. Reuse the same `--record` when resuming; final policy includes earlier
successful native fragments without rebuilding APKs. The default record is now
`project.parent/op13-records/<unique-run>`, and native-runtime temporary outputs
stay inside it. Records for another/recreated project are rejected.


## Maga failure diagnostics (2026-11-10)

Maga keeps a failed `op13-maga-*` workspace beside the project so the original
candidate, per-source job reports and compiler output remain available. Successful
runs remove this temporary workspace as before. Failure and Ctrl-C print its path,
the candidate `target/` path and the selected record directory to stderr.
`<record>/policy-failed-workspace.json` records the same locations and exception
when the record directory is writable; diagnostic write errors do not replace the
original failure. Cleanup errors and Ctrl-C during cleanup also report the path;
`cleanup_may_be_partial` identifies a workspace that deletion may have already
partly removed. Stage logs stay in the record directory, while `audit.jsonl`,
validation and other job reports remain under the retained workspace.

This retains the workspace already used by the failed merge; it creates no extra
ROM backup or image snapshot. Retrying creates a fresh workspace, and an earlier
failed workspace remains until it is explicitly removed after diagnosis. Android's
existing private helper also keeps failures, including Ctrl-C, and cleans successful
work; the public helper now provides that lifecycle with project-parent placement
and a record JSON. No other temporary directory lifecycle was changed.
Run `python3 -B -m unittest -v test_policy_workspace test_policy_stage_order` from
`devices/oneplus13` for lightweight success/failure, Ctrl-C, diagnostic-write failure
and cleanup-boundary tests without running Java or a ROM pipeline. All 14 checks
passed on 2026-11-10.
# 2026-11-11 安装器与特权权限模式

privacy 组顺序为 `common/privacy_cloud_patch` → `common/pui_package_installer` → `common/disable_privapp_allowlist`。PUI 包名为 `com.miui.packageinstaller`，versionCode 为 `2147483647`，system 特权权限 XML 保留。独立属性模块将当前各分区既有 `ro.control_privapp_permissions` 统一为 `disable`，并在 `system/system/build.prop` 补一份；Windows / WSL 同步接入。

## 2026-11-11 Tango ABI / qcril 接入

`runtime` 首项执行 `common/qcrilmsgtunnel`，默认流程与 --all 均覆盖；--all 的
services 阶段先完成 TeleService OEM Hook patch，固定 qcril 后置且仅运行一次。
qcril 固定载荷随插件分发，包含用户指定 APK 和 ARM64 ODEX/VDEX，后续无需 Downloads。

`tango` 在 runtime 后按当前 services.jar 语义修复转译 ARM32 被误当原生 ABI 的判断，
避免 Lyra 共享库扫描失败造成 TeleService 启动崩溃。具体预检、缓存清理、版本兼容
与真机验证边界见 `features/oplus_tango_bridge/README.md`。

## 2026-11-13 原厂 Fusion 自动亮度接入

`display-stack` 继续使用现有共享显示模块，设备入口新增
`DISPLAYFEATURE_FUSION_PAYLOAD` 和 `DISPLAYFEATURE_FUSION_PANEL_IDS`。默认启用
`coloros-native` / `hardware-cwb`，完整算法及校准输入在本目录
`sources/display_fusion`；39 个输入及用途列于其 `manifest.json`。
来源选择与当前机型 XML 仍由框架负责，消费 `PORT_SOURCE_DEVICE_FEATURE_FILE`。

当前 ROM 的 SensorService、libgui、SurfaceFlinger 和厂商显示 SDK 保留。
现场 patch 当前 SensorService 依赖并从源码构建适配库；15 个官方私有算法/接口库
在当次依赖、符号版本、重定位及有限对象 ABI 通过后迁入。
ROM-owned APK/JAR 按当次输入使用 apk_patcher 修改，保留原 META-INF/Signing Block。
完整 4675 点校准和自动亮度曲线用于两个真实面板及 framework aliases，精确选择
`OPLUS Fusion Light Sensor Next Gen`。旧自研 CWB native/Java/helper 库在同一 Stage 退出。

需要更新审核输入时，在本机解压对应包后执行：

```bash
python3 -B devices/oneplus13/stage_display_fusion_payload.py \
  --input /absolute/path/to/extracted/package
```

脚本只选已定义成员，不复制包内旧系统主库。算法原字节和校准保留；正式执行会
重新核 ABI/依赖并改私有 SONAME/符号。重复 patch 幂等，未知接口或布局拒绝。
现有色彩、护眼、工具箱、三态调光和手动满格保护保留；HDR、LTPO、亮度温控
不因本次 Fusion 接入额外调整。包内属性有无实际消费者的边界见
共享模块 `native_stack/native_fusion/property-consumers.md`。

本轮当前输入整套准备通过，75 个输出在临时 Linux 工程实际安装两遍，文件内容、
权限/属主及 metadata 正确，无关文件保持，第二遍 Java 无 changed entries。
私有依赖/最终 bootstrap 闭包、9357 条算法库重定位、3074 条当前 loader 重定位、
事件与生命周期契约及六组 host sanitizer 通过；当前所需内存访问 allow 已存在，
新增权限为 0。后续仍须由 `upstream-policy` / `policy` 完成整体策略编译。
本轮没有写生产 ROM、安装手机、重启或生成 IMG。

新 Fusion 的实机启动、亮灭屏/UID 恢复、强光手动满格与 CWB 效果尚待验收。
DSPP 采样覆盖 SoC 后处理，对后续 DDIC seed/gamma 覆盖及 CWB 服务死亡后重连
尚无实机保证。旧 v0.6 的通过记录不能替代本次新接入验收。


## 2026-11-14 USB 全链路审查接入

默认及 --all 新增最终 usb 阶段，在 log-repairs 后、upstream-policy 前执行。
services 不重复直接跑 USB 两模块，选择 services 时入口自动补 usb。
当前 RC 局部修改、导入顺序检查、当前 services.jar 缓存校验与 MTP/DownloadProvider 加固统一串行处理。
全部目标候选和 metadata 预检后发布；未知版本结构明确失败，重复执行不改文件或清理有效 sidecar。
这轮不改手机和 IMG；冷启动 MTP 仍需实机确认。详见 common/fix_mtp/README.md。
