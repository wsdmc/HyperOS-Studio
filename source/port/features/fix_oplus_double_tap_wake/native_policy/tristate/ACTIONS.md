# 三段键动作与脚本

原 15 项小米动作保留。新增微信/支付宝付款和扫码、提示、手电开关、蓝牙开关/切换、录音开始/停止、录屏开始/停止/切换、小布识屏/记忆、ColorOS 截屏、锁屏相机、录像音量键操作、电池充电开关、Clash v2/v3/Meta 开关/切换，以及自定义脚本。未安装的应用留在选项中，执行时提示不可用。

小米录音通过本次 APK 的 `RecordingRequestReceiver` 发送 `RECORDING_REQUEST` / `RECORDING_STOP`，分别调用 `AIRecorderManager.startRecording()` / `stopRecording()`。小米录屏沿用本次 APK 官方 AppFunction 使用的 `RecorderService`，开始参数 `is_start_immediately=true, need_check_audio_permission=true`，停止参数 `stop_screenrecorder=true`。首次权限或悬浮窗未允许时，应用可能要求用户确认。

Java 原生处理微信/支付宝 Intent、系统 Toast、CameraManager 手电、蓝牙、小米录音和录屏及锁屏相机。特殊 root 操作和自定义脚本通过 `op13_tristate_actions` 抽象 Unix socket 请求固定命令，不轮询输入节点。协议为 `action position gesture user\n`，客户端确认服务端 UID 为 0；服务端同时验证调用方 UID 为 1000、`SO_PEERSEC` 为精确的 `u:r:system_server:s0`，再验证所有字段。安全上下文读取失败、截断或不匹配均拒绝；其他 UID1000 系统应用和 root/shell probe 不被授权执行动作或探测。此校验不依赖调用者域是否 permissive。回复 `OK\n` 代表接受请求，不是应用最终操作结果；动作的退出状态写入服务标准错误日志。

`src-native/tristate_actions.c` 使用无限期阻塞的 `poll` 等待 socket 或信号管道事件，空闲时没有定时轮询；信号管道保证子进程退出和停止服务时及时唤醒。请求读取总限时 2 秒、最多 128 字节，同时最多执行 4 个动作；执行入口固定为模块的 `actions.sh`，请求不会拼接成 shell 命令。服务由 root 启动，唯一参数为 `/data/adb/modules/op13_tristate_native_test` 或 `/system/etc/oplus-tristate`。`_probe 0 0 0\n` 仅探测服务，不执行动作，也要求 UID1000 且 system_server 安全上下文。

2 秒仅限制请求读取，动作执行没有统一时限；用户的自定义脚本可长期运行，每个仍在运行的脚本占用一个槽位。四个长期脚本或卡住的外部命令会让新动作返回 busy，探测仍可响应。服务停止时向当前活跃动作的进程组发送 TERM，最多等待 1 秒后发送 KILL，再最多等待 1 秒收割直接子进程；这些等待只发生在停止阶段，正常空闲仍无周期唤醒。正常动作退出不会杀掉它已启动的后台任务，也不改变 Clash 应用自己的后台服务。父动作已退出或另建进程组的后台任务由应用、脚本作者或原生 init 的进程组/cgroup 生命周期负责，独立启动的测试桥不承诺收回这些任务。原生 init 的冷启动和收尾仍待设备验证。

ROM 自动接入安装 `/system/bin/oplus-tristate-actions`、`/system/etc/init/oplus-tristate.rc` 与只读 `/system/etc/oplus-tristate/actions.sh`。init 以 root 启动动作服务；只有专用 `oplus_tristate_actions` 域按用户要求设为 permissive，策略继续通过框架现有 Maga normal/debug 编译。原生模式不依赖 KSU/Magisk。测试 ZIP 在旧 ROM 上自行启动桥；发现完整原生服务资产时交给 init，避免争抢 socket。

在页面将某档设为“自定义脚本”后，编辑原生目录 `/data/system/oplus-tristate/t-stage.sh` 的 `stageup`、`stagecenter` 或 `stagedown`。启动时仅为缺失模板复制默认内容，升级保留已有编辑；目录 root:root 0700、模板 root:root 0600。测试 ZIP 使用包目录的同名脚本。脚本支持 `action wechat_pay` 等命令，也能写自己的 shell。初始对应静音、震动、响铃；开机只初始化模板，不执行自定义操作。`cust.sh` 提供新版按键 10/20/30/11/21 手势模板；当前一加 13 监听传统三段键，未接入新版按键手势生成。

`mmi_charging_enable` 的 1/0 表示允许/暂停电池充电，因此界面不把它声称为已验证的旁路充电。录像选项明确标注“音量键”，只在相机前台发送按键，具体拍照/录像行为仍取决于相机自己的音量键设置。ColorOS 录音停止沿用用户给出的 force-stop 命令，其保存行为须在对应版本确认；当前小米录音使用正常停止保存接口。

脚本的常用命令以同目录 `actions.sh` 的 case 列表为准。手机不存在某服务、应用或节点时返回错误，不安装应用、不改权限或 SELinux。框架自动 patch 的 APK/JAR finalize 和签名流程不变。

桥接程序使用 `build_bridge.py --port <移植框架目录> --output <产物路径>` 构建，经框架 `tools/toolchain.sh` 解析 NDK，再编译为 arm64 Android 33 PIE 程序，同时生成构建记录。`test_bridge.py` 在主机编译独立 socket 的测试程序，验证调用 UID、参数传递、无效请求、并发上限和探测；`test_actions.py` 使用模拟 Android 命令验证动作分发，不启动真实手机应用。上述主机测试及 Android 交叉编译已通过，实际动作结果仍以设备验证为准。

`test_bridge_lifecycle.py` 用独立主机 socket 和模拟进程验证长期自定义脚本不被运行时限终止、普通退出保留后台任务，以及停止时清理活跃进程组中忽略 TERM 的后代；并通过主机专用的安全上下文 fixture 验证正确上下文接受、缺失/截断/错误上下文拒绝。fixture 不证明真实 SELinux 标记或 Android socket 行为；Android 构建禁止启用 `TRI_HOST_TEST`，生产不能通过主机测试分支跳过身份检查。

`build_probe.py --port <移植框架目录> --output <tristate-probe.jar>` 复用框架的 Java/D8 helper 构建旧的 `probes/TristateProbe.java`。该工具即使降到 UID1000，也保留其自身 SELinux 域；新桥按精确 system_server 上下文拒绝它的 `_probe` 是预期结果。它不能再用来证明新桥授权通路成功；需要从真实 system_server 内执行动作或探测并核对结果，不为诊断扩大动作权限。工具不接受动作参数，也不修改 SELinux。

`test_module.py <模块ZIP>` 只在主机验收 ZIP、四个 APK/JAR 载体、arm64 桥接程序、脚本语法/权限、窄范围 oat 覆盖和两份驱动 keylayout，并确认安装脚本不调用已移除的 ROM/DEX/属性校验。它不执行安装脚本，也不要求旧的 `contract-checks.sh`、`contracts/dex.txt` 或 `contracts/properties.txt`。
