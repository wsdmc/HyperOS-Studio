# 原生 runtime 与 r8 的对应关系

本目录仅实现启动方式和运行目录迁移。CPU/GPU/DDR 档位、QTI 有限句柄、混合请求、UAH 模式映射、实际回读、拒绝未知 QoS/RTG 的策略均沿用 r8。

| r8 模块运行项 | 原生运行项 |
| --- | --- |
| KSU service.sh 启动 UniPerf | init 服务 op13-uniperf，root UID，hal_uniperf_default 域 |
| 模块 bin/scheduler-moded | /system_ext/bin/scheduler-moded，root UID，op13_scheduler_mode 域 |
| 模块 mode-observer.jar | /system_ext/framework/op13-scheduler-observer.jar，通过 app_process 在模式域运行 |
| 模块 state/mode-state.txt / requested-mode / effective-mode | /data/system/op13_scheduler 下同名文件 |
| 模块 state/daemon.lock | /data/vendor/op13_scheduler/daemon.lock |
| module qesd-start.sh 的一次 fallback | /system_ext/bin/op13-qesd-start；APK 原 boot receiver 仍为主路径 |
| FIFO 与 scheduler-logd 有界文件日志 | Android logd 的 SchedulerBridge / SchedulerMode / SchedulerQesd 标签 |
| disable/remove/stopped-this-boot 退出文件 | init 管理生命周期；daemon 收到 SIGTERM/SIGINT 时沿用恢复/释放逻辑 |

两个 RC 使用 disabled + oneshot，并在 sys.boot_completed=1 时各启动一次。退出后不自动反复重启。post-fs-data 创建锁和状态目录，把 requested/effective 初始值写为 -1，避免上一轮启动残留被当作当前状态。应用模式由 PowerKeeper/Settings 的现有观察器实际读数更新。

init 的强制停止行为不承诺总能完成 UAH 优雅恢复；如需在运行中单独停止模式桥并恢复先前模式，先向 daemon 发送 SIGTERM 并等待退出。进程意外死亡时没有新的永久 CPU/GPU/DDR 锁：原厂 QTI 仍有有限租约；UAH 是全局模式，不伪称为自动到期租约。此边界与 r8 杀进程时相同。

mode daemon 参数：

```text
/system_ext/bin/scheduler-moded --state-dir /data/system/op13_scheduler --observer-jar /system_ext/framework/op13-scheduler-observer.jar
```

原生启动仍使用 r8 的 system-local Binder stability，只接现有系统侧 UniPerf 客户端；原生化不顺便改变为可被任意 vendor 客户端调用的 HAL。

QESD fallback 使用当前系统 service manager 查询，已注册就退出。否则调用原包 QesdkSysService 一次，启动命令最多等待 15 秒，最多再观察 10 秒；不重启原厂 vendor 服务，不做签名或路径身份判断。

不新增或删除任何系统 prop；属性安装由插件主入口负责保留 r8 system.prop 及既有依赖。运行代码只保留本来所需读取行为。

## 实际构建与验证

运行 build.py，显式传入 --ndk、--android-jar、--d8。Android 三个二进制均为 ARM64、最大页对齐 16384，observer JAR 由当前 Java 源码编译。输出 prebuilt 按最终分区路径组织。

tests/runtime/build/report.json 保存实际构建命令与退出结果。主机 ASan/UBSan core/ordinal 已通过；mode_lifecycle_test.py 运行真实 daemon，仅替换平台入口为独立假 UAH 与不响应 SIGTERM 的 observer，覆盖：

- 性能 → 省电 → 性能，退出恢复原模式。
- 设置性能失败时 desired=2、actual=0 分开记录。
- 重复写入进程被现有文件锁拒绝。
- 不合作 observer 的关闭有界。
- 原生显式参数不完整时失败。

没有运行手机、修改 ROM 或真实移植脚本。原生 SELinux、init 实际启动、provider 权限及重启验证仍由主任务完成，不能用 r8 的 KSU 测试结果替代。
