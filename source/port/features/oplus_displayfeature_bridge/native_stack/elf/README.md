# 显示栈 ELF 候选生成

`patch.py` 从当前项目读取 SF、MiSF 和 libsensorservice，在独立输出目录生成候选。它不写项目、不安装、不触碰设备，也不包含整份预改 ROM 库。

```sh
python3 -B patch.py --project PROJECT --output ISOLATED_OUTPUT --toolchain NDK_LLVM_BIN
```

Python API：`generate(project, output, toolchain=None) -> dict`。`--toolchain` 指向包含 `clang`、`ld.lld`、`llvm-objcopy` 的目录；省略时使用 PATH。执行器使用 Python 标准库，生产阶段不需要 pyelftools、Capstone、Unicorn 或 QEMU。已在 Linux/WSL 的 Android NDK r25c 验证。

返回值及 `OUTPUT/elf-manifest.json` 包含：

- `targets`：项目相对目标路径 → 候选绝对路径，供上层框架完成原子安装及现有 metadata 流程。
- `reports`：按相对路径给出状态、已解析符号、字节改动窗口、前置与后置契约。传感器另给跳板符号、BSS 槽和 runtime 导出依赖。
- `skipped`：不存在的既有目标。缺失组件只跳过该组件；类型错误、符号歧义、未知代码和未知 mapper 均失败。

目标查找只支持显式分区布局：SF/MiSF 位于 `system_ext/lib64` 或 `system/system_ext/lib64`；传感器位于 `system/system/lib64` 或 `system/lib64`。同一组件出现两个真实候选路径时拒绝。SF 必须有当前 `vendor/lib64/hw/mapper.qti.so`，用于核对防窥与 metadata 10055 的前置条件；mapper 不产生修改。

## 修改范围与契约

SF 保留已验证的六项行为：省略不支持的防窥请求，避免不支持的 metadata 10055 读取，P3 实际 advertised intent 配对，普通 SDR selector，专家 force 的 HDR 排除，以及首次真实 HDR 状态通知的比较缓存 NaN 哨兵。MiSF 只取消游戏进入/退出覆盖当前 CDS 基础选择的存储指令；mode19 转发、状态、校验和 repaint 保留。

传感器从实际输入生成完整 AIDL connect、pollFmq、activate/disable、batch 和 prepareForReconnect 接点。跳板运行库安装名仍为 `/system/lib64/libop13_cwb_runtime_v2.so`，要求导出 `op13_cwb_runtime_after_aidl_v3` 与 `op13_cwb_runtime_control_aidl_v3`。运行库本身由上层构建，不在这里提供替代产物。控制派发的 LDAR、CBZ 和 BR 均使用 X16；保留 PAC/BTI 与完整连接、断开、订阅和错误回退语义。

`contracts.json` 仅包含经过审查的函数、数据表和 mapper 分节比较契约。接点通过动态符号定位；函数内相对位置只在完整函数及其外部跳转、PC 相对地址关系通过后使用。PLT 通过实际 JUMP_SLOT/GOT 指令解析。跳板从本次 ELF 的可执行段、段间空隙及 TLS/BSS 边界生成并重定位，无固定 ROM 来源或历史绝对 VA 的回退。符号剥离、代码变化、表变化、外部绑定变化或未知段布局会拒绝；这不是对任意新版本 ABI 的自动推断。

二进制修补是必要的，因为这些行为位于已编译的系统函数中，配置与资源不能替换上述控制路径。每处输出只改声明窗口，原文件大小、非目标内容、ELF notes、GNU BTI/PAC 属性和原 build-id note 保留。保留的 build-id 属于原库，不宣称为新内容标识。传感器已知旧 X8 跳板仅在其完整生成内容一致时接受，并升级三处寄存器字段；未知/不完整跳板拒绝。所有输入完成验证后才发布候选；同目录重跑仅接受相同内容。

## 验证

```sh
python3 -B test_patch.py --project PROJECT --toolchain NDK_LLVM_BIN --report REPORT_JSON
python3 -B test_bti.py --sensor PROJECT/system/system/lib64/libsensorservice.so --toolchain NDK_LLVM_BIN --report BTI_REPORT_JSON
```

第一项使用真实项目只读输入，在临时目录测试幂等、无关字节保留、未知函数/mapper 拒绝、歧义目标拒绝、缺失目标跳过、部分跳板拒绝、v0.5 三字节升级和 ELF 符号整体移动。第二项额外需要 Linux `qemu-aarch64`，从当次生成候选抽取真实转换器和生命周期指令，保留 `PT_GNU_PROPERTY`，测试两种装载地址和 BTI C/PACIASP 两种入口：新 X16 成功、旧 BR X8 触发 SIGILL，关闭夹具 BTI 后旧版成功。

这套离线检查不替代 ART、真实 AIDL/SSC、面板或 CWB 补偿效果验证。没有新增温控、LTPO 或 HBM 策略。

来源：v0.6 `logs/display-stack-module-build-v06.json` 对应的 `scripts/build_unified_sf_patcher.py`、`scripts/build_toolbox_misf_v04.py`、`candidate/cwb-runtime-v3-bti-fix/hook/aidl_seam.S` 及其 GNU-property 回归夹具。已将所需源码与比较契约纳入本目录；运行时不访问研究目录。
