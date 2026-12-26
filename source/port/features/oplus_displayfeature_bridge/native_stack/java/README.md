# 显示栈 Java / Settings 现场补丁

`build.py --project PROJECT --port PORT --output OUTPUT` 只从本次工程读取
Settings、services、miui-services 和 framework.jar；候选、逐类 patch、实际命令及
`result.json` 全部写入空的 OUTPUT。它不安装文件，不修改工程，不签发新证书。
独立 CLI 返回 0 表示三个依赖组完成；2 表示存在缺失文件/依赖组；1 表示输入、
语义、工具或校验失败。不得仅按进程“未报错”忽略 `complete`。

目标是 `system_ext/priv-app/Settings/Settings.apk`、
`system/system/framework/services.jar`、`system_ext/framework/miui-services.jar`。
同路径只改内容，因此本层不写 contexts/fsconfig；安装与旧编译缓存清理由组合负责。

## 工具

- JDK 11 或更高版本，`java`、`javac`、Python 3、bash、zip/unzip。
- `--android-jar` / `PORT_ANDROID_JAR`，默认框架
  `host_tools/android-sdk37/android.jar`；公开 Android API 即可。
- `--d8` / `PORT_D8`，默认 `host_tools/android-build-tools/d8`；也接受 D8 JAR。
- APKTool 与 zipalign 走 `tools/toolchain.sh`；DEX 完整审计使用同 APKTool JAR，
  从 `local.properties` 的 apktool 条目或 `PORT_APKTOOL_JAR` 解析。
- `TMPDIR` 应指向容量足够的磁盘目录。完整解码 session 位于标准 tempfile
  临时目录并在完成/失败时清理，不保留额外原文件备份。

`compile-stubs/android/view/Display.java` 只有编译声明，不打进 helper。
构建先读取当前 framework.jar 的 DEX 定义，确认 public 实例
`Display.getUniqueId()Ljava/lang/String;` 存在且有实现；缺失或歧义拒绝。
因此 CWB 仍使用 v3 的 `local:` 非零 unsigned physical ID，未退回旧 Physical 类型判断。

## 共享 session API

```python
payloads = build_module.build_helpers(port, helper_output, android_jar, d8)
result = patch_module.patch_sessions(
    {"Settings": settings_session, "services": services_session,
     "miui-services": miui_session}, payloads, patch_report, port)
```

调用方必须在加入 CWB 前调用 `dex_api.require_display_api(current_framework_jar)`。
session 是 `tools/apk_patcher.sh` 已打开且未 finalized 的会话，API 只修改其
`decoded` 和 `changed.entries`，不自行 finalize。调用方可与其它功能共用后一次 finalize。
所有 smali 修改先在内存规划并验证幂等再写入。color 需要两个 services 载体；
三态 UI 需要 Settings 与 services；CWB 需要 services。缺组明确记为跳过，不谎报完整。

## 修改与保留边界

只按当前方法签名/语义调用关系加入 CDS lifecycle/observer、DFMS Binder/restore、
HDR 观测、DPC 三态调光及 SensorService 启动接点；不使用冻结 ROM 类、方法、DEX
或整包覆盖。已有其它功能的方法内容保留，当前类所在 DEX 动态查找，只有插件自研
`research.*` helper 从这里的源码编译。现有 R8 annotation 保留，不夺取其它功能的类。

保留 v0.6 的专家 connect→setSoTimeout→Hello、工具箱状态、护眼淡彩/黑白的
原显示调用、三态调光与 CWB v3 库存重试/nativeStatus。设置页仅显示模式名，保留
保存/读取失败反馈。普通色温的既有接入维持；颜色模式数组改为按
`android:array/config_availableColorModes` 名称解析，避免冻结资源 ID。
没有加入亮度温控、LTPO、正常 HDR 或智能 CCT 策略。

2026-11-09 修正健康检查遇到 EOF/已关闭连接后无法自动重连的问题：
原逻辑的 `probe()` 异常会跳过后面的策略刷新和连接，每 2 秒重复探测同一条
已关闭连接，只有其它策略回调才可能恢复。现在独立处理探测失败，撤销旧连接
后继续刷新当前策略并重新握手；保留原有用户/session 隔离和 HDR 阻断条件。
增加 `host-probe`、`host-health` 阶段诊断，不输出设置内容。
修复由实际协议编解码器的断流回归验证。实机进一步定位到有效资源 overlay
未声明 301/303/307，导致 CDS 拒绝模式请求并撤销连接；资源修补现在由同一
显示插件按当前载体现场生成。首次断线仍需区分这些独立原因。

工具箱 19/27 的观察点移到同步 `setScreenEffectInternal(III)`：调用前捕获
owner、生命周期、用户和 transport，HAL 调用返回后在 CDS Handler 上读取
当前会话的权威状态。支持 native toolbox 的路线不再因重复 off 命令把状态
标成未知；稳定状态不会新增 Policy、Replace 或模式请求。旧路线仍保留
unknown 边界。真实 HAL 返回本身不表示成功，失败/错用户回执仍撤销原连接。
真实 Java→HAL relay→STC 联测验证重复 off 不撤专家层，工具箱退出无需等待
两秒健康任务即可恢复最新保存值。实际工具箱 on→off 在完成回调运行前仍有
短暂专家暂停窗口，尚未消除；面板效果以实机验证为准。

这些功能需要 ROM 服务 lifecycle 接点，单靠属性/资源不能建立观察者和 Binder
调用，因此必须增量修改 DEX。归档由框架原 `apk_patcher` finalize，保留原 signing
block/META-INF 与非目标成员，不宣称改 DEX 后内容签名仍有效；沿用框架的系统归档契约。

每次构建验证全部原 class owner、每个非目标 class 的完整反编译语义、所有计划中
目标/helper 类、原方法保留、DEX 索引上限及非目标 ZIP 内容/压缩/顺序。
本次启用的自研 helper 组按独立源码编译清单替换，清除不再生成的旧合成类；
产物 helper 集合与类体必须精确匹配当前源码，不把旧 helper 当作审计白名单。
ROM 原类、原方法和保留类的 DEX 归属检查不放宽；未启用组和共享 R8 注解保留。
重复执行接受已经匹配的接点，不重复加方法；未知签名、冲突调用/字段/包装方法拒绝。

## 已执行验证

2026-11-06 使用当前工程已有其它 native 集成修改的三个载体，在隔离临时 session
完成真实 decode→语义修改→compile→finalize→完整 DEX/归档审计：Settings 保留
43,970 个非目标类，services 保留 23,804 个非目标类，miui-services 保留 12,100 个
非目标类；原签名材料保留。对生成结果再次现场执行，三个载体 DEX 改动均为空，
没有新增类或重复接点。没有在手机运行本插件产物。

`tests/run_regressions.py --port PORT --output OUTPUT` 实际执行了专家旧序负对照、
连接失败关闭/诊断、工具箱、用户/观察者 lifecycle、HDR 策略、CWB identity/torch
恢复、三态 DPC 适配与设置页异步读写/切用户/失败状态测试。测试替身不打进产物。
API/DEX 检查与宿主回归不等于 ART/真实面板验证。

源码来源为显示栈 v0.6 研究交付的 toolbox-v3/java、cwb-runtime-v3/src、
flicker-runtime-v3/src 与 flicker/settings-src；接点按它们的已验证语义重新实现，
插件无需研究目录或其中的整包/DEX。测试结果和具体机器命令保存在调用 OUTPUT 中。
