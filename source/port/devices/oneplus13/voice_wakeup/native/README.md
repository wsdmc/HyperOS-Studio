# PAL 原库语义补丁模块

每次读取新 ROM 自己的 **OnePlus vendor/lib64/libar-pal.so**，根据该文件的
ELF 符号、实际 PLT/GOT 重定位、函数范围和 AArch64 控制/数据流重新生成补丁。
无需旧 ROM 成品、冻结 contract、研究目录、ADB、KSU 或挂载组件。
由上层 `prepare.py` 先生成候选，再经 `apply.sh` 写进准备移植的 ROM 工作树。
此目录提供纯 bytes API 和可选离线 CLI。

原作者记录用户已确认集成 r6 的唤醒行为。本轮合入审查运行离线 bytes 幂等、变化/损坏矩阵与 CLI 验证。
不进行设备、原生指令执行或唤醒测试。

## 接口和依赖

将以下 **5 个文件放在同一目录**，例如移植模块的 `native/`：

- `patch_pal.py`：API、幂等完整性核对、CLI、输出记录。
- `pal_elf.py`：ELF、Android packed relocation、实际 PLT/GOT、符号及 EH 范围。
- `pal_flow.py`：显式指令效果、CFG、寄存器/栈来源、保守未知值。
- `pal_semantic.py`：VOICE_UI 分派、缓存归属、真实错误出口等语义推导。
- `pal_emit.py`：动态寄存器/字段/栈偏移编码、分支距离与 RX 尾空间检查。

需要 Python 3.10+、**Capstone 5.x**、pyelftools 0.32+。Capstone 4 不受支持。
本机 Debian trixie 仓库提供 `python3-capstone 5.0.7`、`python3-pyelftools 0.32`：

```sh
apt-get install python3-capstone python3-pyelftools
```

其他环境可使用独立虚拟环境：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

```python
from patch_pal import analyse_and_patch

patched, manifest = analyse_and_patch(original_bytes)
# manifest['state']: 'applied' / 'already_patched'
# 未知、歧义、部分状态和无法证明安全的输入：raise ValueError
```

API 不读写 ROM 路径，只接收/返回 bytes。调用者应先完成全部目标的分析，再统一写回
ROM 工作树。CLI 明确输入与独立输出路径，拒绝覆盖输入或既有输出：

```sh
python3 patch_pal.py --input /path/to/new-rom/vendor/lib64/libar-pal.so \
  --output /path/to/staging/libar-pal.so
```

输出旁有 `libar-pal.so.patch.json`，含此次输入推导出的证据、变更范围及直接字节
来源记录。记录内的源字节是**此次新输入产生的证据**，不用于用旧整函数匹配新 ROM。

## 保留的行为

在 VOICE_UI 缓存提交调用返回后加守卫：

1. 返回 0，沿原路径运行。
2. 其他流类型，沿原路径运行。
3. VOICE_UI 返回恰好 `-22`，缓存指针为 null 且完整 uint64 长度为 0，沿原路径运行。
4. VOICE_UI 其他非零结果，保留原错误，走已证明的睡眠投票清理/返回路径；保留缓存和
   PCM/mmap 归属，跳过 PCM 启动及活动状态赋值。

不提前跳过提交，不引入“状态 4 才算空缓存”等假设，也不把空缓存解释成 DSP 已有模型。

## 可适配范围和拒绝边界

根据符号/EH/重定位与指令关系重新定位，支持目标函数/块地址、PLT/GOT 地址、寄存器
分配、可编码栈偏移和缓存字段偏移发生变化。可识别所实现的等价标量加载、加法和
比较分支形式；缓存字段相邻时用 LDP，否则可用两个独立 64 位 LDR。

须能唯一证明：属性类型最后一次支配分派的读取到 hook 之间没有复用、缓存
ptr/uint64 size 及 setParameters 中的分配/64 位累积维护、成功释放/清零、
现有错误值存储、一次 sleep vote 撤销、寄存器/栈恢复、两条路径上的 scratch/flags
活跃性、helper 不释放输入 payload，以及可安全使用的文件内 RX 尾。

只支持公开 PAL `VOICE_UI=17`、AAPCS64 和当前识别的 libc++ 归属模式。必要符号缺失、
未知间接跳转/清理、数据流歧义、无法证明的别名写入、未知 ABI、无法搬移的 hook
指令、分支过远、RX 空间不足或半补丁状态都会拒绝。不是任意编译器输出的通用重写器。

幂等时先检查完整映射/hook/guard，再只在内存还原原指令与 RX 尺寸，重新执行语义
推导并生成补丁，最后要求生成结果与输入逐字节相同。不存在只认 marker 的快速放行。

## 当前构建结果

2026-11-08 09:04:03（UTC+08）完成唯一一次最终候选构建，使用 Python 3.13.5、
Capstone 5.0.7、pyelftools 0.32。退出码 0，5 个运行模块 AST 解析通过。

当前原库生成的 PAL 与此前已确认的 PAL 成品**逐字节完全一致**：

- 文件大小 5,402,888 字节，未改变。
- 动态生成守卫 52 字节。
- 3 个改动范围（4 字节 hook、52 字节 RX guard、16 字节 PHDR 尺寸），实际差异 49 字节。
- 当前库的 hook、字段/栈偏移、错误入口、scratch 和 RX 尾均由新实现推导得到。

以上是此次已完成的静态构建记录；发行模块不携带旧 PAL 成品。
每次执行都会把本次新输入推导出的详细证据写入工程配置目录的
`voice-wakeup-manifest.json`。这里继承的是用户已确认 r6 中同一 PAL 文件的结论，
不表示对任意未来重编译版本已有真人验证。

2026-11-08 合入审查补充：当前 C17 原库与 project PAL 实际逐字节相同，只计一份
真实编译版本；当前原库的生成结果与原作者 r6 成品相同，r6 再执行返回
`already_patched` 且逐字节不变。原作者旧 guard 版本不能完整再生成，明确拒绝。

离线变化/损坏及 CLI 矩阵 50 项全部通过。实际改变当前 ELF 的文件偏移 16 KiB、
PLT 重定位顺序、PLT 和原子 helper 寄存器、独立符号、build-id；另将 44 处缓存
访问及维护从 128/136 改至 96/104，重新定位与幂等通过。零/多候选、GOT 歧义、
越界 switch、ELF 对齐/范围冲突、未知指令和部分/损坏 guard 均明确拒绝。

新增拒绝检查：PT_LOAD 合法对齐/同余/VA 范围，非零符号与 EH 范围一致，原子
helper 的 scratch 不破坏旧计数、指针或 addend，feature 分派来源与指令顺序。
CLI 分析前拒绝输入/候选/manifest 路径重合，写出失败清理本次新建输出。

Debian 实测 Python 3.13.5/Capstone 5.0.7/pyelftools 0.32 的原库与 r6 构建/重复执行；
Windows 实测 Python 3.12.10/Capstone 5.0.7/pyelftools 0.33 的上述完整矩阵。
变化输入属于离线构造证据，不代表第二份厂商编译版本或任意未来版本通用。
本轮没有执行原生指令、设备唤醒或冷启动验证。
