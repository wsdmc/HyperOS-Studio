# 固定 qcrilmsgtunnel 成品

按用户指定，用随模块分发的成品替换当前工程 `system_ext/priv-app/qcrilmsgtunnel`。APK、ARM64 ODEX 和 VDEX 三个文件整套原样复用，不反编译、不重新签名、不重新生成 OAT。后续执行不再访问本机 Downloads。

2026-11-11 用户再次确认此成品可仅作占位，要求直接替换，不以进程运行或功能启用为交付条件。
该原件声明 `persist.oplus.qspa.modem=enabled` 才参与扫描；当前 MI 系统缺此属性会忽略它。
本插件不新增 QSPA 属性或 RC、不迁移当前 ROM 签名；已知手动开启该属性会触发与现有
`android.uid.qtiphone` 的签名冲突，不应把“强制启用”与本次占位替换混用。

固定来源为用户提供的 `C:\Users\a1510\Downloads\qcrilmsgtunnel`：

| 文件 | 字节数 |
| --- | ---: |
| qcrilmsgtunnel.apk | 90526 |
| oat/arm64/qcrilmsgtunnel.odex | 17328 |
| oat/arm64/qcrilmsgtunnel.vdex | 1052 |

文件放在 `assets/qcrilmsgtunnel/`。这些大小仅记录来源，不作为未来原包版本匹配条件。固定成品替换由用户明确授权，不属于动态 DEX patch。

执行方式：

```bash
bash port_main.sh --project-dir /path/to/project common/qcrilmsgtunnel
```

模块通过 `init_port_env`、`get_part_contexts_path`、`get_part_fsconfig_path` 使用当前框架配置。框架优先选 `DNA_config`，否则使用 `config`；模块不拼接 profile 名称或 metadata 文件名。需要 Python 3、Bash 和框架已有文件/metadata 工具，不需要 Java、apktool 或设备连接。

开始修改前验证三件固定载荷、目标父目录、现有目录树、完整 metadata 清单，再在临时目录中用现有 `partition_metadata.py` 准备上下文和权限。只清除目标应用目录内不属于三件载荷的旧残留（包括其它架构 OAT、旧 profile、fsv_meta）；不删除邻接应用。缺目标 APK 时仅警告跳过，缺固定载荷/metadata、非普通文件或符号链接路径时明确失败。

六条 contexts/fsconfig 完整覆盖应用根、oat、arm64 及三个文件。文件为 root:root 0644，目录为 root:root 0755，SELinux 文件类型沿用当前工程的 `system_file`。所有者由最终 fsconfig 明确指定。metadata 按框架规则删除旧目录前缀后合入固定清单，整个文件按路径去重、保留注释，写回时保持原模式。相同输入再次运行不重写三件载荷或 metadata。

`common/fix_modem_xts` 独立负责 TeleService 的 OEM Hook 修正，不负责 qcrilmsgtunnel 的来源、选择或替换。本模块没有修改 TeleService、native 库、Tango、权限 XML、SELinux allow 或服务启动策略。电话故障的 Tango ABI/Lyra 根因修复由主流程处理，不能把本次文件替换宣称为该故障的已验证修复。

测试使用临时工程和真实框架 helper，覆盖两种 profile、DNA 优先级、三件成品及 OAT 完整复制、旧残留清理、metadata 转义/去重/模式保持、重复运行不重写、缺目标跳过以及错误输入在修改前失败。测试命令：

```bash
PYTHONDONTWRITEBYTECODE=1 QCRIL_TEST_PORT_ROOT=/path/to/port \
  python3 common/qcrilmsgtunnel/test_integration.py
```

隔离构建和检查不代表真机运行已验证。本目录不保存 ROM 快照或额外 APK 备份；回退时由主流程重新选择用户保留的输入并同步其 metadata。
