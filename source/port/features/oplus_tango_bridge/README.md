# Tango 原生 post-fs-data 接入

2026-11-11 按用户要求废弃此前合用两份参考的实现。功能仅参考 `一加13-hyperos-tango转译.zip` v1.0 的 `post-fs-data.sh` 与 `service.sh`；属性机制使用 AOSP/Bionic 源码，不依赖 Magisk、KSU 或 resetprop。

## 当前行为

先从本次选择的 ColorOS/Xiaomi 原件逐项撤销旧 Tango 改动，保留其它功能对同文件的修改：

- 撤销全局/分区 ABI 的强制改写和 `ro.zygote=zygote64_32` 强制统一。当前 ODM 恢复原生 `zygote64`、ARM64 单一声明；system 中旧插件新增的全局 ABI 三项删除。
- 撤销 vendor 中旧插件追加的两个 MI 开关。
- MI `mi-32bit-trans.rc` 的注册块恢复原包 `early-init`，其余当前内容保留；使用当前 Xiaomi 原生 translator 和源 metadata，不再复制 C17 translator。
- 独立 `op13-tango-postfs.rc` 到 `post-fs-data` 才初始化缺失的两个开关，再同步执行从源码构建的 ARM64 helper。helper 只允许 ABI 三项及 MI 两个开关，共五个固定属性，更新已分配的只读属性，不调用属性 Add，不使用任意 key/value 参数。
- 同阶段按 ZIP 设置固定目录/设备权限、挂载并条件注册 binfmt；已存在 handler 时不重复注册。
- `class late_start` 异步 oneshot 运行唯一 `--fallback` 模式，只在 secondary socket 缺失时请求启动原有 `zygote_mi_secondary`。不增加新的 Zygote/socket 所有者。

冷启动前的全局 ABI 保持原生派生值；更新发生在 `post-fs-data`，晚于 early-init/init/late-fs，早于 `zygote-start`。不等待 boot_completed，不随意 sleep。同步 helper 不连接 init property/ctl socket；两个缺失开关由 init builtin 在同一阶段创建，避免外部进程分配属性树。

## 输入与元数据

来源读取工程 `.port-sources.json`；独立调用可显式传入 `OP13_COLOROS_ROOT` 和 `OP13_XIAOMI_ROOT`。NDK 由现有 `toolchain_resolve_ndk` 选择，每次从 `native/` 源码编译，兼容 16 KiB 页，不携带旧 translator 或固定系统版本补丁。

源/目标 metadata 均通过 `tools.sh` profile 接口解析，支持 `DNA_config` 和 `config`。helper 为 root:root 0755、`init_exec`；RC 为 0644、`system_file`。运行时 file_contexts 和 EROFS metadata 同步。`/data/tango` 三个目录先由 init builtin mkdir/restorecon，避免继承错误根目录标签。

复用 `init` 域。现有属性、binfmt、socket、目录权限经编译策略审查满足；唯一新增 `(allow init init_exec (file (execute_no_trans)))`。通过 `config/selinux_bundle.tsv` 注册到框架 `common/fix_vendor_avc`，继续走原合并器和小米 normal/debug 编译流程。没有新增 permissive。

## 执行与验证边界

默认入口仍是 `--phase tango`（runtime 后、策略前）。独立执行：

```sh
bash port_main.sh --project-dir <project> features/oplus_tango_bridge
```

`OP13_TANGO_ROLLBACK_ONLY=1` 仅用于本轮撤销先前已知补丁；它不是任意版本回滚框架。未知属性改值、注册参数、Zygote 链或不安全路径会停止，不按固定偏移盲改。缺失源属性文件只警告跳过该属性恢复。

Bionic 原始属性区设计采用单写者；helper 不分配树节点且只在启动阶段更新已存在的 ro 键，但仍不能把离线并发样本视为形式上的无竞争保证。布局变化、未知值和读回失败会报错退出，服务无 critical/reboot_on_failure，不因 helper 失败主动重启。

旧 live resetprop+重启 Zygote 的测试不覆盖冷启动 early-init/init 阶段。此次新时机完成离线测试后仍需新镜像冷启动验收，详见 RESULTS.md 和 native/RESULTS.md。

## 2026-11-11 转译 ABI 与双卡修复

本模块现在还会从当前 `system/system/framework/services.jar` 动态定位
`PackageAbiHelperImpl.getNativelySupportedAbis`。仅在 `ro.vendor.mi_fake_32bit_support=true`
时，将 ARM 转译 ABI 排除在“原生 ABI 全覆盖”要求之外；全局 ABI、ARM32 安装能力、
ART ISA 和 post-fs-data 五属性时机保持原样。不能用 `ro.dalvik.vm.isa.arm=arm64`
替代此修正，它会影响 ART 输出 ISA。

已在本机当前 Android 17 / 4.0.29 复现：Lyra 共享库因多架构检查返回 -131，
导致 TeleService 整组共享库依赖丢失，继而出现 YellowPage 类加载异常。
修补只插入 9 条受属性保护的指令，不复制旧方法/DEX，不增加寄存器数量；
DEX 文件、寄存器、标签从当前包发现。未知结构或不安全编码明确拒绝。

JAR 经既有 apk_patcher 工具回编译，仅回插实际变更 DEX，其它条目保留。
回编译后根据指令语义识别已补状态，重复执行不重写，rollback-only 删除该精确片段。
JAR/metadata 全部在临时目录准备后才写 ROM；JAR 有变更或已识别为已补状态时，
清除精确对应的 services.{art,oat,odex,vdex} 及其 .fsv_meta、services.jar.fsv_meta
和对应 metadata。已补 JAR 本身不重写，无残留缓存则不改 metadata，不删除整个 framework/oat。
目标 JAR 缺失警告跳过这一项，未知布局停止；不会携带预改 services.jar。

18 项语义兼容检查、实际 APKTool build/decode/repeat、真机独立 ABI probe 均通过。
2026-11-11 tmpfs 热挂载此 JAR、重启 Android 框架后：Lyra 已注册，phone/isub 服务正常，
两卡均 LOADED。热测时尚未替换 qcril，因此已分离本次根因。新镜像冷启动仍待验收。
