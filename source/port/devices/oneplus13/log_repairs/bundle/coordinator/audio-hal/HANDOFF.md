# Bluetooth HAL 本地 latency INFO 补丁

2026-11-08，状态：**offline_validated**。仅供本轮诊断负责人集成；未修改共享 project/port、未操作手机、未打包 IMG。

## 本次结果

当前输入 `/root/oneplus13-hyperos4-work/project/vendor/lib64/libbluetooth_audio_session_aidl_qti.so` 中，`BluetoothAudioSession::GetPresentationPosition(PresentationPosition&)` 在本地缓存路径每次成功取值后均执行 INFO guard，启用日志时构造 `Return local latency value` 输出。现有运行时报告约 50 次/秒；本子项没有重新采集或测量频率。已取证的 per-tag 控制无法精准覆盖这一个调用而保留同标签其它输出，参见只读参考 `../../audio-logs/controls/HANDOFF.md`。

补丁只把已证明的一个 `BL ShouldLog(INFO, BTAudioSessionAidl)` 改成 `MOV W0, WZR`。原有 `TBNZ W0, #0` 因而走不打印的成功路径。latency × 1000000 的输出赋值在这条指令之前；远程查询、session 未就绪、warning、解锁和成功/失败返回均不修改。根因定位置信度高，CPU 改善幅度及真实设备音频回归待负责人验证。

本库单独模块边界是 vendor ELF 的轻量依赖、元数据保持与失败处理；JNI/APEX 的反编译/打包由音频组负责。本模块使用既有框架接口，不新增总框架或全局日志属性。

## 集成接口

- 入口：`module/apply.sh`，由现有 `tools.sh` 环境 source，开头调用 `init_port_env "${1:-}"`。
- 环境：`OP13_AUDIO_HAL_RECORD_DIR`，目标存在时必需，用于每次运行的独立 `hal-record.XXXXXX.json`。目标不存在局部 warn/skip；已有未知版本、路径类型错误、符号链接、参数/控制流不符均非零退出。
- 目标：当前工程 `vendor/lib64/libbluetooth_audio_session_aidl_qti.so`；放在 vendor 最终工作树准备完成之后运行，避免后续 vendor 复制覆盖。
- 替换：既有 `replace_file_if_different`。候选从本次目标读取，不使用本次交付候选作为未来版本素材。重复运行不替换相同内容，实际集成已确认 inode 保持。
- Python API：`patch_bytes(data: bytes) -> (candidate_bytes, report_dict)`；内部 `analyze(data) -> (Elf, layout, status)` 可只读审查。异常使用 `PatchError`/解析异常，由 CLI 输出简洁拒绝原因并非零退出。
- CLI：`python3 -B module/patch_hal.py --input CURRENT.so --output CANDIDATE.so --report RECORD.json`。三个路径必须独立；输出父目录须预先存在。先完整解析、验证、再原子生成候选；不在原输入上写。
- 运行依赖：Python 3、capstone、pyelftools；本机实际为 Python 3.13、capstone 5.0.7、pyelftools 0.32。标准库 lzma 用于当前输入的 mini debug ELF。Unicorn 2.1.4 仅测试使用，不是模块依赖。
- 路径、属主、权限和能力字段未变，不增删 contexts/fsconfig；候选复制本次输入 mode/uid/gid/xattrs，逐项检查后交既有替换接口。

## 自动 patch 定位与边界

解析当前 AArch64 little-endian ET_DYN ELF 的 PT_LOAD 映射、普通符号和当前文件的 `.gnu_debugdata`；目标非空函数定义去重后必须唯一。不是旧地址、文件偏移或库副本匹配。

PLT 名称来自当前 GOT 重定位和实际 `ADRP/LDR/ADD/BR` 指令绑定，不按 PLT 顺序计算。日志文字通过当前函数中 X1 字符串、X2 长度和调用点交叉引用定位；每个基本块重置常量来源，寄存器覆写不会保留旧 ADRP。

进一步检查当前 `lock → IsSessionReady → cache flag → uint16 latency × 1000000 → PresentationPosition 写入`、guard 的 INFO/tag、唯一日志 true 块、ctor/stream/字符插入/toString/ushort 输出/dtor/errno 恢复和同一个成功解锁出口。证明路径只接受已建模的指令；未知/原子写入、写回寻址及 W 寄存器截断指针都会拒绝。内存写入同时检查地址、来源和宽度。幂等必须是这一条 `MOV W0,WZR` 及完整周围语义再验证，任意 NOP 不算已修。

当前内部 `put_character_sequence` 与 session `toString` 身份从此 ELF 的 mini debug 符号证明。未来输入如果被完全 strip、改变内部实现/编译控制流、引入新的 PLT 形式或函数签名，可能需要更新规则；它会明确拒绝，不保证任意未来版本均通过。允许地址、文件布局、字符串位置和不相关现有修改变化的范围已测试。

## 产物

权威候选（391720 字节）：

`/root/op13-log-repairs-20261108/coordinator/audio-hal/candidate/vendor/lib64/libbluetooth_audio_session_aidl_qti.so`

Windows 交付目录保留模块、测试及证据，不放可以直接当成保持 Linux 元数据的候选。第一次尝试将候选直接导出到 `/mnt/e/.../candidate/...` 时，DrvFS 未保持输入 mode，被 `write_candidate` 安全检查拒绝；未削弱检查，已改用上述 Linux 候选。没有生成输入库备份、快照、摘要或镜像。

`evidence/candidate-report.json` 记录本次实际地址和修改字节，**仅作当前构建证据**：当前 guard VA/file offset 为 `0x3dee8`，原指令 `865c0094`，候选 `e0031f2a`。执行代码无这两个定位地址。

## 实际验证

- `evidence/unit-results.json`：23 项真实当前 ELF 内存变体测试全通过。覆盖一条指令以外字节不变、patch→patch、guard/ctor ERROR、未知 call target、ADRP 覆写/控制转移、零/多函数/字符串调用、NOP 误幂等、未知原子写、W/X 指针截断、errno 写入宽度、乘数与输出字段破坏及现有无关编辑共存。
- 迁址测试包含 VA 增加 `0x40000`；单独文件偏移增加 `0x4000`；目标字符串移至另页；组合 VA 增加 `0x80000`、文件偏移增加 `0x8000` 加字符串迁移，仍成功且幂等。测试修改 ELF 头、段/节映射、符号/GOT 重定位、mini debug 与必要字符串引用；这是识别器兼容性 fixture，不是可部署的新 ROM。
- `evidence/emulation-results.json`：Unicorn 执行当前函数真实机器指令，外部函数受控替身。16 组前后比较全通过：本地 latency 0/1/37/65535 ms，各自开启/关闭原 INFO；输出、session 内容、errno、true 返回相同，只去除目标 log/ShouldLog。远程成功/失败、session 未就绪、原日志开关组合保持相同返回、数据和输出。
- 模拟器跳过相同未改动的 PACIASP/AUTIASP，将 libc++/Binder/日志外部调用设受控替身；不证明真实 binder、audio HAL、PAC/CFI、设备播放或 logd CPU。
- `evidence/integration-results.json`：真实 `/root/oneplus13-hyperos4-work/port/tools/tools.sh` 在 `/root/op13-log-repairs-20261108/coordinator/audio-hal` 小型隔离工程执行 9 次，全达到预期。DNA_config/config 两套 profile 的修改与第二次幂等通过，mode/uid/gid/xattrs/metadata 保持；第二次 inode 不变。缺失目标 warn/skip；目录/符号链接/未知 ELF 非零拒绝；CLI 解析失败不改已有 candidate/report，且不打印 traceback。
- `evidence/source-checks.json`：`bash -n`、ShellCheck、8 个 Python AST、空白/缓存检查通过。导出目录没有 `.git`，`git diff --check` 实际 exit 129，**不是 Git 校验通过**。
- `evidence/execution.json` 汇总实际命令和最终退出状态，包括已修正的首次 Windows 导出失败。

未执行 ADB、安装、重启、IMG 构建/读回，也未操作受损的人脸 smali 缓存。真机部署与相同播放条件的日志/CPU 前后测量由本轮负责人统一安排。
