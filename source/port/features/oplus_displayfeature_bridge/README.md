# 原生显示全链路现场 patch

此入口把已通过一加13 DSU v0.6 测试的显示修复接入现有移植框架。修改的是本次解包工程中的组件，产物直接进入 ROM 分区；运行时不需要 Magisk、KernelSU、Mountify 或挂载脚本。

2026-11-13 原厂 Fusion 候选接入保留当前 ROM 的 `libsensorservice.so`、`libgui.so`、SurfaceFlinger 和厂商显示 SDK，仅在本次输入上生成适配。新增官方 Fusion 算法依赖使用私有符号与 SONAME，原算法和校准字节保留；现场核对 Android 压缩重定位、相对重定位、版本符号和有限对象 ABI。原包旧系统主库不会归档或覆盖当前 ROM。

自动亮度明确选择 `OPLUS Fusion Light Sensor Next Gen`，原自研 CWB 的 native 接点、Java 观察器和库在同一候选事务中退役。现有色彩、护眼、工具箱、三态调光和手动最大亮度修复继续保留。正式默认使用官方硬件 CWB 的 DSPP 取色；此取色层包含 SoC 后处理，不宣称覆盖后续面板内部 seed。新接入完成离线验证后仍需实机核对加载、亮灭屏、自动亮度与强光满格行为，既有 v0.6 认可不等于此候选已经实机通过。

原自动亮度包的13项亮度属性默认保留当前值。8项在当前有限扫描内未找到消费者，2项硬件属性已同值，另外3项涉及相册HDR过渡和小米FOD局部高亮；实际算法和校准接入不依赖这些新增声明。逐项依据见 [属性消费者](native_stack/native_fusion/property-consumers.md)。

## 2026-11-10 满格强光降亮度修复

原始日志三次显示 ManualMax 换算得到 `-1.0` 后仍下发亮度。已将 `native_stack/java/manual_max_patch.py` 接入既有当前载体 session 的 color 依赖组，只修 `miui-services.jar` 的 `DisplayPowerControllerImpl.getMaxManualBrightness(F)F` 和 `DisplayManagerServiceImpl.setManualMaxBrightness(Parcel)Z`。

有效的原 mapper 结果直接保留；换算不可用时从本显示已加载的 DisplayDeviceConfig 曲线换算。非正数、NaN、无穷和超过1的结果不下发，沿原 Binder identity 恢复分支收尾。没有关闭 ManualMax、自动亮度、HBM，也没有修改 LTPO/温控。补丁在写入前确认当前 services.jar 的 DDC API 和两方法指令/异常处理契约，未知结构拒绝，不按固定DEX号/偏移写入，不使用候选JAR覆盖工程。当前契约保守依赖稳定框架类与字段名称，不能宣称任意混淆版本兼容。

生产版本和 OS4.0.29 两套实际解码各52项分支检查通过；独立会话的两个r2候选由框架回编译及全DEX审核通过，仅这两个方法/classes.dex变化，ZIP其它条目保留。本协调会话复跑的是集成后的共享源码和既有解码证据，没有再次改真实ROM或重建JAR。具体记录在 `research/ota-compat-4.0.0.29-20261110/manual-max-integration.json`。运行时 mapper 类型、实际曲线选择及满格强光效果仍待真机验收，现有 EXE/APK/IMG尚未重封本修改。

本机型显示能力 profile 指定已热测面板的 Apollo XML。显示阶段在提交前核对本次 ColorOS 原厂 XML 与最终 `vendor/etc` 同名文件，并把当前 64 位 `libsdmcore.so` 解析器的面板前缀和回退前缀一并转向该目录。按本次 ELF 和函数引用定位，保留路径长度，不改 XML、HDR 倍率或亮度算法。OS4.0.31 的 AA569 内屏在酷安同图进出时已验证解析器和背光提交；未进行光度测量，其他面板和内容未实测。

紧接上述 64 位 Apollo 步骤，按同一面板校验当前原厂与最终 vendor 的 Apollo、Demura v2 和 DBV gain 表。在本次 `vendor/lib` 和 `vendor/lib64` 分别识别 `libsdmcore.so` 的 ConfigMonitor 目录与 `libdemura_oem_plugin.so` 的 DBV 目录，并处理已确认的 32 位 Apollo 两个前缀。所有修改在同一次显示事务内准备；未知消费者或歧义拒绝，Trackpoint 保持原样。32 位 Apollo 和两个 ABI 的 Demura/DBV 只完成离线验证，未据此确认画质或插件正在运行。

## 功能与边界

| 功能 | 当前实现 |
| --- | --- |
| 普通/专家色彩 | 普通三档、专家 P3/sRGB、RGB/色相/饱和度/明度/对比度/Gamma，统一状态合成及 seed 切换时序 |
| 手动色温/护眼 | 对齐冷暖预设和自由色温；护眼关闭恢复、纸质淡彩/黑白合成 |
| 三态调光 | 原厂三种模式及 PanelFeature 协议；界面只显示模式名称，去掉“已保存，未确认应用”提示 |
| 视频/游戏工具箱 | 接收工具箱色彩请求并合成显示状态；LUT 从本次 ColorOS 输入生成 |
| HAL/STC | 自研 HAL 和 STC 从源码编译；保留原厂四项 STC 顺序，追加第五项 |
| SurfaceFlinger | 关闭无硬件支持的防窥请求和 gralloc metadata 10055 读取，保留其他路径 |
| CWB | 官方 Fusion 算法与硬件 CWB DSPP 采样；精确光感选源，旧自研补偿同步退役 |

智能色温/CCT **未实现**。保留当前 HDR 配置；不加入亮度温控策略，不修改 LTPO。官方 Fusion 使用保留的原始多通道事件生成独立光感输出。用户已认可旧 v0.6 自动亮度明暗画面测试；新接入的离线构建及临时工程验证不能代替下一次 ROM 启动验收。

当前能力配置为 `op13-coloros17-v06`，对应一加13 ColorOS17、23821/sun/A0019/P_3/Main_1_3 和已验证传感器 ABI。设备身份显示仍由框架按本次小米原包处理。现场 patch 不等于任意版本兼容：无法唯一定位的代码、未知 HAL/ABI、冲突的 STC 顺序会明确失败，不套旧偏移或旧整包。

## 为什么需要修改代码

两家系统的显示接口、色彩状态机及传感器数据格式不同，单独补 XML/属性无法接通。以下 ROM 自带组件均从本次工程读取并局部修改：

| 输入组件 | 处理方式 |
| --- | --- |
| `system_ext/priv-app/Settings/Settings.apk` | 当前 DEX 接入色彩和调光 UI；自研 helper 从 Java 源码生成 |
| `system/system/framework/services.jar` | 当前 DEX 接入显示观察与 CWB 生命周期 |
| `system_ext/framework/miui-services.jar` | 当前 DEX 接入色彩、护眼、工具箱请求合成 |
| `system_ext/lib64/libsurfaceflinger.so`、`libmisurfaceflinger.so` | 通过当前动态符号、函数契约、PLT/GOT/LOAD 定位后修改 |
| `system/system/lib64/libsensorservice.so` | 精确退休旧 CWB 接点，新增当前源码构建的 Fusion 适配依赖；保留当前导出和代码 |
| 当前 Android 资源载体 | 按 overlay 目标及资源名/显式映射寻找可用色彩数组，仅追加缺少的 301、303、307 |
| 当前设备 XML、RC、props、STC XML | 按字段/语义修改并保留其他插件内容；设备 XML 由框架选择 |

APK/JAR 使用框架 `tools/apk_patcher.sh`、APKTool、zipalign 和原 META-INF/Signing Block 回插流程，**不重新签名**。这保留原签名材料，不表示修改后的 APK 可通过原包内容的密码学签名校验；运行条件沿用现有移植框架。原有非目标类、DEX 归属和 ZIP 非目标条目有回归检查。DEX 改变时清理对应 APK/JAR 的 `.fsv_meta`、`.prof`、`.bprof` 及其伴随项和编译缓存；JAR 包括同名 `.classesN` 产物，APK 限当前应用的 oat 目录。清理同步精确 metadata，并保留其它载体缓存。

色彩资源由 `native_stack/resources.py` 读取本次工程的 system、system_ext、product、vendor、odm overlay，按 `targetPackage="android"`、`array/config_availableColorModes` 或 `resourcesMap` 目标选择载体，不固定 APK 名称、包名、资源 ID 或机型。所有定义该目标数组的 overlay 都补齐缺少的 `301/303/307`，保留原值、顺序和各配置限定符；没有定义 overlay 时处理 framework 的同名数组。显式映射到改名的本地数组受支持；别名、非整数或歧义结构明确失败。不改变 overlay 的启用条件、优先级或 manifest。

`config_mappedColorModes` 保持不变：本次 `ColorDisplayService` 仅在请求模式不属于 available 数组时，才按请求值索引该回退表；它不与 available 数组按位置一一对应。资源只用本次 APKTool 解码/回编译，按仓库规则恢复文件资源路径，恢复原表的资源可见性标志，最终仅替换原 APK 的 `resources.arsc`；AAPT 全资源对比只允许目标数组追加三项，通过 ZIP 非目标条目契约、zipalign 及原 Signing Block 回插流程。同路径资源更新保留原 mode/uid/gid 和 metadata，不清理无关 DEX 缓存。输入 APK 及 carrier 清单在生成前登记，安装前复核；缺少有效载体会阻止整个显示依赖组安装。

色彩资源修复属于现有 `display-stack` 阶段，在 display/runtime/native 的资源步骤之后执行。当前设备入口的后续阶段未发现覆盖这些数组的写入者；若以后添加资源整体替换，必须先完成替换再运行此阶段。

新生成的运行库为：

- `odm/lib64/hw/displayfeature.default.so`
- `vendor/lib64/libop13_stc_candidate.so`
- `system/system/lib64/libop13fusionbootstrap.so`
- `system_ext/lib64/op13fusion/` 下的官方算法私有依赖

HAL/STC 从 `native_stack/runtime/src` 编译，Fusion 适配从 `native_stack/native_fusion` 编译。官方算法依赖按当次版本符号和重定位审计后迁入；未知 HAL、SensorService 对象布局或生命周期接点明确拒绝。本模块历史 `prebuilt/` 和测试模块中的旧 ROM 载体不参与生产流程。

## 输入与调用

推荐使用已经接入依赖顺序的设备入口，在 Debian/WSL 中运行：

```bash
python3 -B devices/oneplus13/configure_host.py --ndk /root/oneplus13-hyperos4-work/tools/android-ndk-r25c
export TMPDIR=/root/oneplus13-hyperos4-work/tmp-display-plugin
mkdir -p "$TMPDIR"
python3 -B devices/oneplus13/entry.py apply \
  --project /root/oneplus13-hyperos4-work/project \
  --record /root/oneplus13-hyperos4-work/records/display-native \
  --phase display-stack
```

该命令实际执行 `display-stack → upstream-policy → policy`。默认 apply、`--all` 和选择 `display` 时均会纳入显示栈；前面的 Settings 共享会话和 native 阶段先完成，再建立本插件的当前载体会话。其余模块按现有设备入口执行。

需要 Python 3、Java/Javac、框架 APKTool/zipalign、SDK37 `android.jar`、D8 和 Linux NDK **r25c (25.2.9519653)**。SDK/D8 默认为 `host_tools/android-sdk37/android.jar`、`host_tools/android-build-tools/d8`，可由 `PORT_ANDROID_JAR`、`PORT_D8` 指定。NDK 由 `tools/toolchain.sh` 解析；SELinux 使用现有 bundle/Maga/原小米 secilc。

ColorOS 原包只读输入包括：

- `my_product/etc/fusionlight_profile/fusionlight_Main_1_3.json`
- `odm/etc/PanelChaplin/Game_{Vivid,HighDynamicRange,OldMovie}_Fliter.txt`
- `native_stack/runtime/vendor_abi_contract.json` 指定的当前厂商库

设备入口默认 ColorOS 路径为 `/mnt/e/MIO/OnePlus13-ColorOS17`，可用 `DISPLAYFEATURE_COLOROS_ROOT` 覆盖。Fusion 校准继续由原厂算法读取本机 SensorFeature，插件不固化其他设备的个体数值。算法和校准包使用设备来源目录 `sources/display_fusion`，仅包含实际使用的依赖和资源。

单独调用框架 feature 时，调用者须提供明确能力和记录目录：

```bash
DISPLAYFEATURE_STACK_PROFILE="$PWD/devices/oneplus13/config/display_stack.props" \
DISPLAYFEATURE_COLOR_PROP_FILE="$PWD/devices/oneplus13/config/display_color.props" \
DISPLAYFEATURE_COLOROS_ROOT=/mnt/e/MIO/OnePlus13-ColorOS17 \
DISPLAYFEATURE_FUSION_PAYLOAD="$PWD/devices/oneplus13/sources/display_fusion" \
DISPLAYFEATURE_FUSION_PANEL_IDS="4630946756802996883 4630946983774026899" \
DISPLAYFEATURE_STACK_RECORD=/root/oneplus13-hyperos4-work/records/display-candidate \
bash port_main.sh --project-dir /path/to/current-project features/oplus_displayfeature_bridge
```

`DISPLAYFEATURE_STACK_RECORD` 必须是新的或空目录。`PORT_SOURCE_DEVICE_FEATURE_FILE` 由 `init_port_env` 指向本次工程唯一源设备 XML，插件不写死 XML 文件名。可选色温 props 只接受两个已验证的 true 能力。普通配置/属性缺失会在对应子步骤记录跳过；依赖组不完整、已存在输入冲突或 ABI 未识别会阻止整组安装。

单独 feature 成功状态是 `installed_pending_policy`，**不能据此直接打包**。随后须完成现有 `upstream-policy` 和 `policy`；推荐用设备入口自动执行。`OP15_port.sh` 仍是其他设备示例，不会替它默认启用一加13能力。

仅准备候选时可调用 `native_stack/patch.py`，提供 `--project --port --output --profile --feature-xml --ndk --coloros --cwb-backend coloros-native --fusion-payload` 和每个实际面板的 `--panel-id`，省略 `--apply`；默认硬件 CWB。`--test` 会运行显示运行库宿主 sanitizer 测试。

## 分区、metadata 与策略

缺失的 Xiaomi AIDL 服务/接口库从**当前工程的 `mi_vendor`** 按 `config/mi_vendor_sources.tsv` 迁入 vendor，已有组件保留；RC 只移除已验证的小米专属节点/旧服务命令。contexts/fsconfig 使用框架 API，并遵循 `DNA_config` 优先于 `config`、system 两层布局和来源路径映射。

保留既有文件 mode/uid/gid；新增运行库为 root:root 0644，新目录补显式 metadata。每个文件由框架安全替换；全部候选预先构建、检查输入未变，再开始写入。不声称整个多文件安装具备失败回滚：中途 I/O 错误会记录 `commit_failed` 和实际步骤。不会自动创建额外原包备份或镜像快照。

策略仍登记 `config/selinux_bundle.tsv`。只有完整显示栈 marker 存在才生成20条显示运行权限，并按用户授权补充25条 `misight` 诊断权限与唯一新增的 `(typepermissive misight)`；原有基础显示策略及 property contexts 继续合并。新增诊断规则的源域仅为 `misight`，生成时核对当次策略的类型、类与权限。最终使用框架原有 Maga/小米 secilc 的 normal/debug 流程；当前编译流程使用既有 `-G -N`，不宣称执行了 neverallow 检查。

2026-11-13 真机已确认原厂 Fusion 光感被自动亮度使用，同步 CWB RGB 样本时间戳持续前进。当前原厂配置使用按需同步取样，连续监控队列为空并不表示 CWB 失败；画面切换时的实际补偿效果仍需结合用户观察与光感/亮度事件判断。`misight` 新增25条权限及 permissive 已从实际内核策略核实。KSU 规则输出将 CIL 的 `self` 转为具体源类型，避免安装器将其当成普通类型名。

## 记录与验证

线性亮度滑块在当前 APK 会话中处理：`system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk`
的控制中心 `BrightnessUtils`，以及 `system_ext/priv-app/Settings/Settings.apk` 的
`settingslib.display.BrightnessUtils`。Settings 的色彩和调光修改完成后，在同一会话追加
正反两个换算方法的线性映射，使用当次类的 `GAMMA_SPACE_MAX` 和运行时亮度上下限。
不固化 16383，也不修改自动亮度曲线、CWB、HBM 或手动阳光最大值策略。

滑块补丁逐方法核对参数签名与已有平方/指数、平方根/对数控制流，接受已完成的线性实现；
未知或歧义代码明确失败。当前 SystemUI 插件没有对应换算类，不额外替换插件 APK。
APK/JAR 仍由框架 `apk_patcher` 完成打包并保留原 META-INF/Signing Block；新增修改类加入
全 DEX 非目标类核验。`java/tests/test_linear_slider.py` 检查输出指令的端点、斜率、
往返误差、夹紧、零跨度、DEX 重排、幂等和未知代码拒绝。静态验证不代表已通过真机滑块观感验收。

输出目录记录 `result.json`、每条构建命令/退出码、当前输入位置、局部补丁、运行库 manifest、Java/ELF 定位结果、安装清单与必要警告。生产代码不依赖研究工作区路径。

Fusion 候选额外记录最终 SensorService 依赖修改、旧 CWB 退役、9357 条私有库及当前 loader 重定位核验、最终工厂映射、完整有限事件 ABI、HAL 输入和精确光感选源。启动前注册、亮灭屏和 UID/连接退役使用实际当前入口；永久 HAL 失败会记录失败，不假称采样已关闭。原厂 CWB 客户端尚未证实厂商服务崩溃后的重新连接，正常启动与异常服务重启须分别验证。

2026-11-06：实际 `port_main.sh` 在临时当前输入工程连续两遍完成，26个输出第二遍全字节幂等，其他插件哨兵内容与权限保留；Java 接点/非目标条目、22项 ELF 回归及真实 BTI 正负用例、7组 runtime sanitizer 与6项能力守卫通过。20条策略经原 Maga/小米 secilc normal/debug 编译、contexts 检查和 roundtrip 通过。配置及metadata小测试另覆盖编译缓存精确清理与输入变更拒绝。

这次自动化交付未向实体手机安装、重启或刷写，也未构建 IMG。恢复使用用户已有原工程/镜像重新执行构建；插件不保留额外原包副本。

2026-11-08 审查补充：已有显示 HAL 必须通过当前 ELF/HMI 导出、身份和方法指针、后端引用核查，不能仅凭几个标记字符串当作本模块旧桥覆盖。8项准入回归及22项既有ELF回归通过；载体缓存清理另有4项含两种metadata配置的临时工程测试。


## 2026-11-14 主会话审查修正

完整组成功现在同时要求 Settings 与 SystemUI 两份滑块修改完成；缺少任一载体时整组不发布。
线性映射数学代码保持不变，补上精确字段名称、有效寄存器布局、类路径与 descriptor 一致性、
重复方法和多类预检。支持当前语义中寄存器重分配、物理 p/v 别名和 DEX 位置改变；
仍限定已审查的类及方法签名。新版改名或控制流不符会失败，不宣称任意混淆版本自动兼容。
旧记录的两个 APK 来源为另一个 project，当前 OTA 工作树需独立执行完整显示构建。
滑块坐标线性不是感知亮度线性；真机效果尚待加载新版 APK 后验收。

构建发布前会再次核对编译伴生 inventory：记录 APK/JAR 的 prof、bprof、fsv_meta
以及本载体 OAT 文件清单；计划生成后新增、删除或替换的伴生文件使发布失败，避免留下旧缓存。
共享 framework/oat 中其它 JAR 的文件保持原样。只在载体内容改变时清理对应缓存及 metadata。

JAR 清理限定同名载体的 odex/vdex/art/prof/bprof 与 fsv_meta 编译伴生文件；共享 OAT 目录的未知扩展保留。APK 继续清理本包专属 OAT 目录，覆盖不同命名的多 DEX 缓存。
