# 一加 13 三段键：原生自动 patch 与测试包

设置首页显示“三段键”，详情页复用当前小米 SecurityCore 的 Activity、PreferenceFragment 和 MIUIX 下拉选择。页面只保留三档选择和恢复默认。上、中、下分别设置，默认上静音、中震动、下响铃；48 项选项包含原厂预设、常用命令和自定义脚本。配置保存到当前用户 Secure，可恢复默认。

## 原生接入

仍通过 devices/oneplus13/entry.py 的 native 阶段运行。native_integration.py 在共享会话中完成三段键补丁，安装动作服务和 keylayout，并将动作策略加入原 native-policy.cil 聚合，由框架原有 Maga normal/debug 流程编译。

本次修改四个当前 ROM 载体：Settings.apk、services.jar、miui-services.jar、SecurityCoreAdd.apk。services.jar 保存 helper 和初始化；miui-services.jar 的最外层输入策略先处理三段键，避免被内层返回路径绕过；Settings 和 SecurityCore 使用本版语义发现的入口及控件。只修改现有 DEX，资源和 manifest 保留。

解码、回编译和签名统一沿用 tools/apk_patcher.sh：open 当前输入→修改共享 decoded→登记 changed.entries→widen_strings→finalize。APK 保留原签名材料及 Signing Block，**不重新签名**；原签名块不构成修改包通过常规签名验证的证明，继续依赖移植 ROM 现有验证策略。JAR 使用同一归档契约，不走 APK Signing Block 分支。

| 路径 | 用途 |
| --- | --- |
| /system/bin/oplus-tristate-actions | init 启动的 root 动作服务 |
| /system/etc/init/oplus-tristate.rc | 服务与数据目录初始化 |
| /system/etc/oplus-tristate/actions.sh | 固定只读动作入口 |
| /system/etc/oplus-tristate/{t-stage.sh,cust.sh} | 出厂模板 |
| /data/system/oplus-tristate/{t-stage.sh,cust.sh} | 用户可编辑模板，缺失时复制，升级保留 |

原生版本无需 KSU/Magisk。只有专用 oplus_tristate_actions 域按用户要求设为 permissive；文件标签、fsconfig、运行时和现存 precompiled contexts 随安装合并。数据目录 root:root 0700、模板 0600。动作桥验证 UID1000 且 SO_PEERSEC 为 system_server，客户端验证 root 服务端；请求字段固定，最多四个 worker，固定执行 actions.sh。停止时回收仍活跃的 worker 进程组，自定义脚本运行中不设统一时限。详细用法见 [ACTIONS.md](ACTIONS.md)。

init 保持 Enforcing。启动权限明确包含 init 对专用 exec 文件的 read/open/getattr/map/execute，以及进入动作域的 noatsecure；目标域的 permissive 不替代调用方权限。2026-11-09 在当前 21800 字节动作服务上补这两项后，init 从每 5 秒启动失败恢复为 running，专用域 root 服务和 UID1000/system_server 连接探针通过，观察期间没有新增相关 AVC。保留全部已有 permissive 声明。

传统三段键编辑数据目录 t-stage.sh。cust.sh 提供新版按键手势动作模板；当前补丁仅监听一加 13 传统三段键，没有生成新版按键手势。

## 输入与更新适配

实际驱动为 oplus,hall_tri_state_key，scan61，proc 状态 1上/2中/3下。Android 会把同身份的指纹和三段键合并为一个逻辑设备，并改变代表名称；仅匹配 KeyEvent 的设备名会在合并后失效。启动和 InputManager 设备通知时，通过当前 InputManagerService 的 native dump 对应 EventHub 硬件名与逻辑设备成员，缓存确实包含三段键的组 ID。输入回调按 scan 和已验证成员处理，普通键盘 F3 保留；事件后短延时读取 proc。没有固定 event 编号、getevent 守护或周期轮询。wake lock 在采样和动作完成后立即释放。keylayout 同时安装原名和 Android 规范化的 oplus_hall_tri_state_key.kl。

semantic_index.py、ui_contract.py 和 policy_entry.py 提供构建时类似 DexKit 的索引：遍历 DEX，联合字符串、签名、调用、继承链、资源字段和寄存器数据流发现当前入口及混淆后的控件。重复候选、缺失合约和无法证明的数据流明确失败；不保证任意未来版本都无需适配。

审查修订会在已打补丁的当前输入上重新核验 MIUIX API 的语义和可见性、当前原 APK 中 XML 的真实资源映射及两行控件。旧常量不能跳过核验；方法更名和 DEX 移动可重新定位，已改载体中旧类描述符失效则明确拒绝。已有 Settings 出口与 systemReady 初始化同时核验位置及原参数来源。安装器遇到额外 if/try 包裹或未知参数时停止，避免覆盖别的补丁逻辑。

启动、切用户、解锁或修改当前档配置时只恢复固定响铃状态；不会自动启动应用、录音或自定义脚本。未知配置按“无”处理。“无”仍消费拨键事件。要求解锁的动作在锁屏时拒绝，具体原厂功能取决于当前 ROM 和应用。

## 测试 ZIP 与源码交付

KSU/Magisk ZIP 仅作测试载体，包含四个当前 APK/JAR、keylayout、动作桥和脚本。按用户要求不运行 ROM/DEX/SDK/硬件安装校验；构建时继续验证语义、归档和装配。安装采用现有元模块挂载，隐藏应用旧 oat，不删除数据或原分区文件。发现原生服务资产时不再启动第二个模块桥。

离线完整构建：

~~~bash
bash features/fix_oplus_double_tap_wake/native_policy/tristate/build_test.sh \
  /path/to/port /path/to/current-unpacked-rom /path/to/fresh-record /path/to/test.zip
~~~

源码 ZIP 的 install_into_port.py --port <框架路径> --report <记录.json> 安装本功能源文件并生成小范围接入 diff，支持首次接入和旧版升级，保留其它功能。安装源码不等于重新生成整套 ROM；下次正常 native 阶段会生成原生资产和策略。

## 本次验证

2026-11-08 已完成四载体框架 finalize、补丁幂等、9 项语义变异、5 项官方 UI 合约、输入/动作/桥接测试、8 组 ZIP 验收和 6 组源码安装器测试。原生资产与 keylayout 在临时工程验证安装和元数据；Maga normal/debug 编译及3701个标签验证通过。

手机已确认小米原生页面和下拉滚动、选择保存、当前项勾选、恢复默认；原 r3 已热更新验证删除提示行。原生服务在专用域临时启动，旧版 UID1000 客户端连接和下档自定义脚本执行退出0。r2 开机后已确认监听线程和配置观察器正常；六组实际拨键与官方输入日志证明三段键被合并到名称为 oplus_fp_input 的逻辑设备，旧名称匹配拒绝事件。r3 增加精确成员组识别，按用户授权重启 Android 系统服务后，合并设备识别与默认三档连续拨动通过；用户也确认使用正常。审查新增的 SO_PEERSEC 和停止收尾只做离线验证，不将旧版实测当新版认证真机验证。冷启动 init、多用户和全部应用动作仍待验证。未重启整机，原 r3 完整记录见原始交付目录 VALIDATION.md。
