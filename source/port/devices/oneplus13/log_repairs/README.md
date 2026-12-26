# 一加 13 当前输入自动补丁

2026 年 11 月 9 日按用户要求选择性撤回 `audio-hal`、`audio-apex`、`charger-max-w-power`、`touchfeature-powerkeeper` 及 `touchfeature-framework` 实验，这些项目改用日志属性拦截。其他项目保留；不能因同一个进程或同一个标签还有别的日志，就认定原补丁未生效。这个自动入口停用不等于已恢复生产工程或手机中已经修改的载体，真实载体撤回由本轮负责人另行记录。

`devices/oneplus13/entry.py apply` 的默认流程和 `--all` 均包含 `native-runtime`、`log-repairs`。任意 `--phase` 顺序按设备组合依赖排序：所有载体写入结束后执行本目录，之后执行 `upstream-policy` 和最终 `policy`。单独 `--phase log-repairs` 也接现有策略收尾；直接 `port_main.sh` 调用只运行本模块。

```bash
python3 -B devices/oneplus13/entry.py apply --project /path/to/current-project
python3 -B devices/oneplus13/entry.py apply --project /path/to/current-project --phase log-repairs
python3 -B devices/oneplus13/entry.py apply --project /path/to/current-project --phase log-repairs \
  --log-repairs-experiment framework-ui-logs
```

当前 8 项固定顺序是 defaults、Mimd V2、修正 SLA、sidebar、native rendering、SystemUI clock、MIShare、MxBluetooth。Mimd 与 SLA 顺次读取同一当前 JAR；侧栏和 SystemUI 在前序对应 APK 写入之后重新打开。通过当前方法、调用、控制流或 ELF 指令定位，不用旧整库、APK、JAR 或 DEX 覆盖输入。缺失目标局部跳过；已有未知输入、歧义、类型错误或不安全链接拒绝并停止后续步骤。MxBluetooth 生命周期项目及既有 appname 修复不属于此次 HAL/JNI 撤回范围。

| 撤回项 | 依据 | 当前入口行为 |
| --- | --- | --- |
| audio-hal | 用户在报告采样率和链路质量异常后明确要求撤回蓝牙 HAL 改动；未把因果归结为某一条指令 | 不解析、不改写蓝牙音频 HAL |
| audio-apex | 同一蓝牙撤回要求，包含 JNI 日志改动 | 不重建蓝牙 APEX，不解析其密钥或引入 APEX 工具依赖 |
| charger-max-w-power | 16:09 样本的 50.015 秒内，精确目标 `/sys/class/oplus_chg/wireless/max_w_power` 缺失仍打印 26 次 | 不再修改 charger 可选节点 backoff，改以 `ChargerInfo` 属性拦截 |
| touchfeature-powerkeeper、touchfeature-framework | 16 次 getTransport 缺服务记录定位到 6 组 PowerKeeper、2 组 system_server ITouchFeature 调用；能力回退存在，但查询和不支持信息仍重复 | 两个 owner 的代码补丁停用，保留其他温控及 framework 变更 |

被撤项目的原源码、构建说明和历史验收证据仍保留于 `bundle/`，注册表将其移入 `withdrawn_modules`，两个公共 runner 都不会选择这些项目。这不撤回独立充电桥或其他已确认功能。

设备配置 `../config/log_repairs.json` 只保留 `framework-ui-logs` 实验。`--no-log-repairs-experiments` 可显式关闭，选中后仍按现有流程动态构建当前 `framework.jar`、重新打开校验、清理当前 classpath 缓存并同步 metadata。直接调用 `port_main.sh` 时由 `OP13_LOG_REPAIRS_EXPERIMENTS` 选择。显式传入已撤回的 `touchfeature-framework` 会在修改前拒绝，独立实验 CLI 同样拒绝。当前样本中 framework 六种 unchanged 信息、壁纸帧调试、时钟矩形和侧栏失败精确消息为零，不以其他 UI 日志推定这几项失败。

`defaults` 保留按 manifest 包名精简 `com.miui.daemon`，删除 qseelogd 二进制及专用 RC，禁止重新启用 qseelogd。qseecomd、qseecom-service 和通信库保留。SystemHelper、messaging 的已知空输入继续按限定路径排除，不扩大为任意损坏 APK 放行。

Global SILENT was explicitly authorized on 2026-11-09, including INFO: log.tag=S, persist.log.tag=S, log.tag.bluetooth=S, persist.log.tag.bluetooth=S (4 properties). OS3-derived bt_trash_log_disable.rc retains its original triggers and reasserts these values from post-fs-data through boot_completed. The defaults module removes redundant log.tag overrides from current partition .prop files and normalizes literal log-tag setprop commands in RC/scripts to S; unrelated settings and triggers stay intact, unknown dynamic assignments fail before mutation. Native HAL/APK functionality is unchanged. Kernel printk/events/custom writers can bypass this threshold. Runtime global readback succeeded after a new boot; init RC execution remains unverified. No property-area rebuild or device restart is performed.

原始 Millet 和固定 30°C board KO 由独立 `native_runtime` 拥有。本目录 policy provider 检查当前 scheduler bundle 是否完整且拥有准确的 `logd → bluetooth_prop` grant；未拥有时只提供该条授权，避免重复。沿现有 registry/Maga/小米 secilc 处理，不直接向内核加载策略。

`apply.sh` 由 `port_main.sh` 在既有 tools 环境加载，子模块在独立 shell 执行并继承统一身份快照。所有重构建共用真实 FD 9 flock。`OP13_REPAIR_BUILD_LOCK` 可指定稳定锁文件；记录默认新建于当前用户 `.local/state/op13-port/log-repairs/run-*`，或由 `--log-repairs-record` 指定尚不存在的外部目录。每项保留 module.log 和实际退出结果。不创建 ROM 快照、备份或 IMG。

当前依赖保留 tools、partition_metadata、apk_patcher、原签名材料流程、pal_elf/native_smali、APKTool/D8/android.jar、zipalign、Python capstone/pyelftools 和 Java。capstone/pyelftools 仍供保留的 native-rendering 项目使用。NDK、蓝牙 APEX repack/AVB key 及其 openssl/debugfs/e2fsck 工具不再是本适配器运行依赖。详情见 `bundle/external_dependencies.json`。

`check_adapter.py` 使用临时工程验证双 metadata profile、8 项缺目标流程、精简与 RC 幂等、撤回的 HAL/APEX/charger 字节和权限不变、4 项不再可选、TouchFeature 实验拒绝、未知 APK 拒绝、输出隔离、策略来源及保留实验路径。测试报告以实际运行结果为准，源码检查不代表生产恢复、蓝牙听感或 CPU 收益通过。原签名材料保留也不代替修改后运行时完整性和 ART 验收。

Revision global-s-20261109-r4 gates argument parsing on literal log-tag setprop commands, preserving unrelated shell continuations and multiline RC quotes. Unknown log assignment structure still fails before publication. Fifteen defaults/log tests pass; current project logging preflight stages two property replacements without writing the project.
