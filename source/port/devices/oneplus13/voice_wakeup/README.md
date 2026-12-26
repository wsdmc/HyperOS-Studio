# 一加 13 语音唤醒

供现有移植框架加载的原生 ROM 补丁。它直接修改解包的 `product`、`odm`、`vendor` 工作树和对应 metadata，随后由现有 IMG 打包流程写入镜像。应用包含已确认的 r6 唤醒修复、隐藏“定制唤醒词”入口和最大版本码。独立模块负责 VoiceTrigger、模型、RM 和 PAL 的同一运行链，因此与现有音频 appname 遥测补丁分开。

将本目录放在 `devices/oneplus13/voice_wakeup` 后，通过框架执行：

```bash
bash port_main.sh --project-dir /path/to/project devices/oneplus13/voice_wakeup
```

`apply.sh` 由框架隔离加载，不直接运行。现有 `devices/oneplus13/entry.py` 以 `voice` 阶段加载本模块；默认 apply 和 `--all` 在 native 后执行。单独使用时：

```bash
python3 devices/oneplus13/entry.py apply --project /path/to/project --record /path/to/records/voice --phase voice
```

模块执行不依赖 KSU、ksud、ADB、Mountify、热挂载或手机状态；它自身不打包 IMG、不保存自动备份。

## 输入和修改范围

| 目标 | 来源与处理 |
| --- | --- |
| `product/app/VoiceTrigger/VoiceTrigger.apk` | 用户授权固定的本模块 `assets/VoiceTrigger.apk`，versionCode 2147483647、versionName 10.0.19.0-xiaomi |
| `odm/etc/XiaoAiTongXueMi.udm` | 固定完整 OS3 UIM，29,302,840 字节；保留两个原模型阶段 |
| `odm/etc/UserDefinedMi.udm` | 固定原 UDK，155,804 字节 |
| `odm/etc/resourcemanager.xml` | 每次读取当前 ROM，语义匹配原 mono CUSTOM1 stream 后仅补齐两个兼容 UUID；已完成则保持原文 |
| `vendor/lib64/libar-pal.so` | 每次读取当前 ROM，由 `native/patch_pal.py` 重新定位并修补；不分发预改 PAL |
| 首个存在的 `vendor/build.prop` 或 `vendor/etc/build.prop` | 合入 `permian=1`、`wakeupword=3`、`sva-7.0=1` 三个 `ro.vendor.audio.soundtrigger.*` 属性 |

RM 保留当前 ROM 的原节点、捕获 profile 和参数；不会替换整个旧 XML，也不增加 usecase/KV/ACDB 文件。参考流按 `libcustomva_intf.so`、CUSTOM1、16kHz/PCM16/mono 及已审核参数语义唯一选择，参考 UUID 和名称允许更改；零/多候选、参数 ID 或节点关系发生未支持变化、只存在一个目标 UUID、已有目标内容冲突时，准备阶段报错。固定应用沿用 QC PDK、69/75 阈值和 2000 ms history / 500 ms preroll；模块同时检查当前底包原 QC PDK 参数、第二阶段库和捕获 profile，保留其原节点。

应用已修复重复 enable/resources 导致的二次 start，并保留原录音结束后的正常恢复及本地 session 失效处理。仅隐藏定制词卡片、居中默认词卡片；没有修改定制词算法或模型。固定 APK 保留原签名材料，不重签；它依赖移植系统原有的应用完整性兼容流程，不是能在任意原厂 Android 上覆盖安装的新签名 APK。

## 准备、metadata 与提交

依赖 Python 3.10+、Bash、coreutils、现有 `tools/tools.sh` / `tools/partition_metadata.py`，以及 PAL 修补器使用的 Capstone 5.x 和 pyelftools 0.32+。Debian 13 可安装 `python3-capstone`、`python3-pyelftools`；其他发行版需确认版本，或使用 `native/requirements.txt` 在独立 Python 环境安装。`prepare.py` 先读取全部固定素材和当前 ROM 输入，生成全部候选。属性允许原有合法 `import` 行，并通过公共 `ensure_prop` 在临时文件准备。全部载荷计划完成后，`metadata.py` 调用公共 `merge_metadata` / `write_lines` 生成 metadata。

staging 位于当前工程配置目录内。提交前统一检查来源、目标、文件大小、inode 字段和必需工具，并先在 staging 文件上设置所需 uid/gid/mode，确认当前主机具备这些操作权限。然后通过公共 `replace_file_if_different` 原子替换各文件；需要能保留这些文件所有权的 Linux/WSL 权限。流程不是跨分区事务：提交时遇到磁盘写入或外部并发修改等错误，可能已有部分文件替换，应解决原因后重新运行。结构和依赖错误在首次 ROM 文件替换前处理。

contexts/fsconfig 路径由 `get_part_contexts_path` / `get_part_fsconfig_path` 提供，因此沿用框架的 `DNA_config` / `config` 选择和优先级，不自行推导文件名。已有 APK、RM、PAL、build.prop 要求精确路径的 contexts 和 fsconfig，保留其字段和主机 inode 所有者/模式；两个模型的文件和 metadata 统一使用 root:root、0644、`vendor_configs_file`。所需父目录必须已经存在并具有 fsconfig，原父目录 contexts/正则保持不变。修改 metadata 时使用公共去重与转义路径规则。

固定 APK 替换时精确清理 `VoiceTrigger.apk.fsv_meta`、`.prof`、`.bprof` 及 profile 的 `.fsv_meta`，和 `oat/{arm,arm64,x86,x86_64,riscv64}/VoiceTrigger.{odex,vdex,art}` 及对应 `.fsv_meta`；根据当前与固定 APK 实际根目录 DEX 成员并集，同时清理相应 `VoiceTrigger-classesN.{odex,vdex,art}[.fsv_meta]`，不写死 DEX 编号。全部清理目标在首次工作树写入前检查，现存文件通过公共 `remove_path_if_exists` 删除；metadata 候选通过公共 `remove_prefix` 同步移除全部已知目标，包括文件已不存在但 metadata 尚残留的目标。其它 stem、未知后缀和未知架构文件保留；不递归删除整个 oat 目录。APK 替换目标不存在时清理也跳过。

仅依靠父目录 contexts 正则而没有既有替换目标精确条目的 ROM，会在此模块 metadata 准备阶段被拒绝，即使该 ROM 的标签规则本身合法。模块不猜测标签或展开正则；需要先由移植框架明确所需精确条目。模型属于本模块新增数据，使用明确声明的标签。

已有 APK、RM、PAL 替换目标不存在时仅警告并跳过对应步骤，其他独立步骤继续。模型是明确新增载荷，缺失不是跳过条件。目标类型错误、符号链接、缺少必要 metadata、未知二进制或 XML 结构均在提交前失败。`voice-wakeup-manifest.json` 留在框架配置目录，记录本次实际输入、变化和跳过项；临时产物结束时清理，不保存回滚副本。

## PAL 接口

`native/patch_pal.py` 导出 `analyse_and_patch(data: bytes) -> tuple[bytes, dict]`。报告 `state` 为 `applied` 或 `already_patched`；未能唯一确认语义或不支持的结构抛出 `ValueError`。库名保持不变，地址和指令定位必须从本次 ELF 得到。新的编译布局仅在修补器能确认相同语义时接受，不能依据旧固定偏移猜测。

## 验证边界

2026-11-08 审查已执行当前 ROM 必要文件临时工程：未经修改的 vendor/build.prop 因 25 个重复属性键在写入前失败；所有重复值相同，仅在测试 fixture 去除重复后，config 和 DNA_config 两套 profile 均连续执行两次通过，第二次 payload/metadata 字节和模式不变。DNA_config/config 并存时优先前者。XML 30 变体覆盖语义参考更名、参数写法、节点重排、零/多候选、错误父节点、重复或未知阶段、已有补丁冲突及幂等；14 个临时工程异常/metadata/缺失目标用例符合预期，异常均在写入前保持项目字节不变。上述完整 Shell 集成测试发生在新增 stale 清理之前。

新增 stale 清理已完成最终 Windows 候选/metadata 测试和 Linux 集成验证：config、DNA_config 各包含 9 类现存 stale 与 7 类其它 stem、未知后缀或未知架构输入，连续执行两次通过。精确删除已知 stale 文件及其 metadata，已缺失 sidecar 的残留 metadata 同步清理，所有非目标内容/metadata 保留，第二次 payload/metadata 字节不变。stale 文件符号链接、目录类型和 oat 父目录符号链接均在首次写入前失败且项目字节不变。最终 Bash 语法、ShellCheck、Python AST 和新增 diff 空白检查通过。WSL 超时期间排队旧修改曾引入重复参数，已精确去重并在最终源码重新执行以上集成测试；Windows/WSL 五个 wrapper 文件最终内容一致。证据位于 `research/merge-review-20261108/xiaomi-camera/voice-wrapper/`。

模块未在生产 ROM 执行、未进行新的设备验证。此前 r6 实机证据仅属于原版本已确认行为；未来 ROM 硬件唤醒仍需实机确认。

有界 HAL 死亡自动重连和跨模块 callback epoch 隔离未实现。原先会破坏空缓存 resume 的旧 PAL guard 不在本模块内。固定 APK 和模型是此次明确授权的复用例外，PAL/RM 仍现场修补。
