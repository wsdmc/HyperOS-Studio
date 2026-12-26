# 2026-11-11 Tango post-fs-data

旧 Tango 改动已从当前真实工程局部撤销：system 全局 ABI 三项、vendor 两开关、ODM 三项、注册时机、translator 与原 gid。其他 prop（包括 privapp disable）、PUI 和既有功能保持当前内容。

新 Python/Shell 插件在当前 C17 + MI 4.0.0.29 原件构造的临时工程验证了两套 metadata profile、旧改动撤销、新时机接入、重复执行内容/mtime 不变、外来注册器拒绝和属性异常拒绝。9 项测试通过。

原生 helper 使用框架 NDK r25c/API33 从源码编译，为 634,232 字节的静态 ARM64 EXEC，LOAD 按 16 KiB 对齐。24 项 Bionic/QEMU 离线记录通过，覆盖属性更新、异常拒绝、binfmt 条件注册及 socket 兜底。测试源码见 tests/，对应记录见 verification/native-offline-results.json。

真实工程已接入。最终 normal/debug 均经当前所选小米 secilc 编译，通过策略结构、contexts、roundtrip 和各 33 组有效权限检查（含 root DAC_OVERRIDE 与 init 创建 MI 开关的 property_service set）。init 保持 enforcing；新增权限只有 init 对 init_exec 的 execute_no_trans。附 verification/tango-normal.json 和 tango-debug.json。

两份框架同步。新 IMG 的冷启动、Zygote 与 ARM32 应用运行仍待刷机验收；此前热修改测试不等同于此次冷启动验证。本轮未操作手机。

## 2026-11-11 ABI 扫描修复与本次交付

18 项动态 DEX/寄存器/标签语义检查、8 项暂存与 metadata 场景、5 项精确
fsv_meta/cache 场景全部通过。实际 APKTool 回编译→重新解码→再次执行结果为
already-patched，未重写候选。当前工程按相同流程生成，所有 JAR 成员与热测候选一致。

DSU 独立探针使用修复 JAR 后，Lyra 默认 ABI 推导成功；原代码同样参数返回 -131。
tmpfs 热挂载并重启 Android 框架后，Lyra 注册、phone/isub 服务和双卡 LOADED 恢复；
用户确认信号及移动网络设置恢复。ARM32-only 探针安装和启动也通过。

此次 qcril 为用户指定的原始三件占位替换，不将其扫描/运行作为修复结果。
未将研究过的签名适配、QSPA 属性或 RC 合入任何最终插件或镜像。
当前策略 CIL 未变；新的 system_ext 打包 metadata 已用小米 secilc normal/debug
重验，3703 个上下文均有效。system/system_ext 镜像实际构建退出 0，冷启动待用户验收。
