# HyperOS appname 音频卡顿修复

本特性补丁用于 HyperOS 上层音频策略库搭配 Oplus 底包 Audio HAL 的场景。HyperOS 在应用开始或停止发声时会向音频流下发 `appname=+包名`、`appname=-包名`，其中一个主输出调用使用 `dynamic_audio_usecase_pkg`；Oplus HAL 不支持该私有参数并返回 `BAD_VALUE`，可能使 AudioFlinger 将输出流切入 standby 后再唤醒，形成约 200 ms 的卡顿。

## 修补范围

补丁只处理两个 `system_ext/lib64` ARM64 库：

| 文件 | 导出函数语义范围 | 调用点数量 |
| --- | --- | --- |
| `libaudiopolicymanagerimpl.so` | `AudioPolicyManagerImpl::setAppNameParameter` 与 `setParametersForSystemClient` | 2 + 1 |
| `libmiaudiopolicymanager.so` | `MiAudioPolicyManager::startInput` 与 `stopInput` | 3 + 2 |

目标调用是从音频流对象虚表偏移 `0x68` 取出 `setParameters` 后执行的BLR（目标寄存器从同一调用链解析），修补后替换为 ARM64 `nop`（`1f 20 03 d5`）。这是无法通过属性或 XML 阻止的库内虚函数调用，因此采用最小二进制定点修补。补丁不修改 32 位库，也不改动其它音量、路由或硬件控制调用。

## OTA 适配与安全拒绝

补丁不记录、不比较、也不输出输入或输出系统库的完整摘要，不以固定文件大小作为准入条件。它会自行解析 ELF，并通过以下契约定位调用点：

- 文件必须是 little-endian ELF64 AArch64 共享库，程序头、节表和符号表边界必须有效。
- 目标导出函数必须各自唯一，并具有非零函数范围；函数范围必须完整落在可执行 `PT_LOAD` 中。
- 每个调用点通过函数语义范围、虚表 slot `0x68` 读取、参数寄存器准备以及调用后字符串处理指令共同定位。另沿当前 CFG 和 String8 构造、复制、append、setTo 调用追踪实际 X2 参数：七处为 appname，一处为 dynamic_audio_usecase_pkg。错误键、对象来源或构造调用拒绝，不能靠库内存在相同字符串放行。
- 每种指令形态的命中数必须严格符合表中的 3 + 5 个；歧义、缺失、未知周边代码或未知调用指令都会在写入前失败。

因此，OTA 只要保留相同函数和机器码语义，即使文件整体长度、其它内容或函数文件偏移改变仍可定位。寄存器分配和栈上String地址变化通过指令解码及一一对应的数据流关系重新定位；ABI参数寄存器、虚表slot和字段读取语义仍校验。控制流或接口槽位语义变化无法证明等价时拒绝。函数边界、可执行段映射歧义均在写入前检查。

## 幂等与 metadata 约束

- 所有语义锚点均为匹配虚表目标寄存器的BLR 时判定为原始状态并修补。
- 所有语义锚点均为 `nop` 时判定为已完成，重复执行不写入。
- 原始与 NOP 混合、任一点为其它指令，或锚点数量不符时拒绝处理。
- 两个存在的目标会先全部通过二进制与 metadata 预检，再在 `mktemp` 临时副本中修补并用 `replace_file_if_different` 写回。
- 单个目标文件不存在时只警告并跳过该文件。
- 目标路径必须已在 `system_ext` contexts 中唯一标记为 `u:object_r:system_lib_file:s0`，并在 fsconfig 中唯一登记为 `0 0 0644`。本补丁不新增或放宽 SELinux 规则。

若把修补后的库脱离本工程、改用 KSU/Mountify 等方式单独挂载，挂载文件仍必须具有 `u:object_r:system_lib_file:s0` 标签；错误标签可能导致 audioserver 拒绝加载。该运行时挂载方式不属于本特性补丁的输出范围。

## 验证边界

可执行以下主机侧契约测试，它只修补临时副本：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 features/fuck_audio_appname/test_contract.py
```

测试覆盖文件/函数偏移迁移、临时寄存器重分配、栈地址变化；确认只修改 8 条登记指令、重复执行幂等，并拒绝混合状态、错误调用寄存器、槽位变化、未知指令和错误 ELF 架构。主机侧检查不等同于 Enforcing 运行测试或刷机后的冷启动验证。

本次 OS4.0.27.0.XEOCNXM 导出函数反汇编确认接口虚表偏移为0x68、两个输出调用的对象寄存器变为x25，更新严格锚点后仍只命中3+5处。证据保存于 research/audio-release，原库保留于 backups/audio-release。

2026-11-08 审查补充：当前原库键变异、伪造尾部键、String8 对象流断开及构造目标变异均拒绝；11项主机测试通过。功能范围仍为原来的8个调用点。

## 2026-11-13 Spatializer 日志崩溃修复

同一音频入口额外处理当前底包 `odm/lib64/soundfx/libOplusSpatializerAidl_DKY.so`。实际 DSU tombstone 显示 `EffectImpl::getParameter` 经 `__android_log_print`、`vsnprintf`、`strlen` 崩溃，随后 Audio HAL 和 audioserver 反复重启。原库的 VERBOSE 日志格式有四个 `%s`，实参只有三个字符串；开启日志会暴露原库问题。修改日志阈值会掩盖故障，因此选择 NOP 唯一坏日志的 BL 指令，保留音效、字符串释放、返回状态及原来的八处 appname 修补。

`patch_spatializer_log.py` 每次解析当前 ELF64/AArch64、函数符号、ADRP/ADD 字符串引用和 PLT/GOT/RELA。连续实参准备必须符合 Id/Parameter.toString 返回的字符串对象及三个实参布局；验证两条析构分支都汇合到重新定义 x0 的 `AStatus_newOk`，不存在跳入准备/清理中段的分支。NOP 状态仍验证当前日志 PLT。布局、函数/字符串地址、临时寄存器和栈槽的等价变化可定位；补齐第四实参、返回值变成有效数据、未知调用/控制流或歧义明确拒绝。

目标不存在只跳过这一子步骤。存在时，ODM contexts/fsconfig 必须具有唯一正确条目；内容修改保留原路径、文件权限/属主及 metadata，不增加 SELinux 权限。输入/输出拒绝符号链接、Windows reparse point、硬链接和报告别名。所有可用音频目标先预检及生成临时候选，再按顺序写回，不替换整份原库。

可用当前原库运行 `python3 features/fuck_audio_appname/test_spatializer_log.py --library <当前原库路径>`。18 项契约检查和独立误接受回归已通过；含文件偏移迁移、VA/PLT/GOT 迁移、寄存器/栈槽变化、只改 4 字节、重复零写入及危险结构拒绝。Windows/WSL 框架同步；此次未修改手机或 IMG，冷启动修复效果待新镜像验证。
