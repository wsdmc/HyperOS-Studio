# 原生 Fusion 当前 ROM 加载候选

保留用户提供模块的官方算法/校准输入，重新生成与执行当次 sensor ELF 匹配的加载适配。未安装或真机验证，不能直接将离线编译通过当作上线许可。

## 生成入口

```bash
PYTHONDONTWRITEBYTECODE=1 python3 build.py \
  --sensor CURRENT_RESTORED_LIBSENSORSERVICE \
  --sensor-api CURRENT_ROM_LIBSENSOR \
  --extension AUDITED_LIBSENSORSERVICEEXTIMPL \
  --cwb AUDITED_LIBCWB_CLIENT \
  --libcxx CURRENT_ROM_SYSTEM_LIBCXX \
  --ndk ANDROID_NDK_DIRECTORY \
  --entry-symbols PRIVATE_PAYLOAD_REPORT_JSON \
  --roi-backend hardware-cwb \
  --output ISOLATED_BUILD_DIRECTORY
```

参数全部来自本轮输入；不硬写 ROM 文件路径或 VA。sensor 输入需先完成旧 CWB seams 迁移/其它 ABI修改，生成 contract 和依赖 patch 均针对这同一版本。ROM里的 `libsensorservice.so` 必须以当前文件现场patch；此入口仅新增 bootstrap，原sensor ELF patch归上层独立步骤。

## Sensor HAL OTA 兼容边界

`hardware_inputs.py` 以当前 ELF 中的唯一方法符号验证有限事件协议，不再要求每条 ARM64 指令的全部操作数字节与单一旧构建完全相同。它仍逐项检查导入 ABI、方法和完整指令数、控制流/分支目标、调用目标、事件与控制立即数；只归一化链接地址、内部内存位移、libc++ 标记字符串容量比较，以及 LTO 将新的 `std::vector::length_error` 特化别名到同一函数体的情况。这样允许 OTA 改变私有对象布局、地址和 STL 布局，同时对事件码、调用或控制流漂移继续失败关闭。

这属于有限静态兼容契约，不保证任意未来 Sensor HAL、强导入或消息布局兼容，也不证明真机加载与事件分发。新增事件码、方法、调用目标、分支或导入时需要重新审查当前输入；不会按版本字符串或历史文件偏移自动放行。`python3 -B test_hardware_inputs.py` 覆盖布局/地址变化的接受边界和事件码、分支、调用变化的拒绝边界。

输出：`libop13fusionbootstrap.so`、`current_sensor_contract.inc`、`sensor-contract.json`、`extension-contract.json`、`client-lifecycle-contract.json`、`event-contract.json`（传sensor-api）、`build.log`、`build-result.json`。正式上层必须提供当前 `--sensor-api` 或另行执行 `verify_event_contract`，覆盖当前process/event/shared_ptr/Sensor身份API完整有限契约；不以仅导出存在替代。构建不可写源码根，拒绝输出与输入路径的 symlink 组件。对缺失/改变的 ABI明示错误。

新增库的 DT_NEEDED 是 binder_ndk/log/dl/current libc++/m/c；__1 C++ ABI、16KiB PT_LOAD、BTI/PAC、RELRO/BIND_NOW/DF_1_GLOBAL，不引入 libc++_shared 或 LD_PRELOAD。`--entry-symbols` 接收私有依赖报告里的原→新 factory 导出映射（也接受纯 mapping JSON）。默认私有路径是 `/system_ext/lib64/op13fusion/libop13fusion_sensorserviceextimpl.so` 与 `libop13fusion_cwb_client.so`，可用 `--extension-runtime-path` / `--cwb-runtime-path` 指定经审计绝对路径。

正式默认 `hardware-cwb`：保留真实 CwbClient→vendor CWB→DSPP postprocess capture，不安装 CWB hook 或启动 NBI。`native-sampling` 仅是显式实验分支，不能代表面板最终色彩。`--no-undefined` 针对链接依赖；运行时 dlsym 的接口另由 finite preflight 验证，仍需设备加载验收。

## 有限验证

`native_preflight.py` 验证 rawlist104stride、singleton GOT、稳定导出；`verify_extension_abi.py` 验证官方 ctor 接口及current VirtualSensor有限前缀。其含义是本轮识别结构一致，不能保证任意未来 Android/STL/SensorService ABI。

实际 host可重复测试：

```bash
g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined hook_engine_test.cpp -o OUT/hook_engine_test
OUT/hook_engine_test
# near_hook_test maps deterministic distant VMAs; run without ASan shadow conflicts.
g++ -std=c++17 -Wall -Wextra -Werror near_hook_test.cpp -o OUT/near_hook_test
OUT/near_hook_test
g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined fusion_control_test.cpp -o OUT/fusion_control_test
OUT/fusion_control_test
g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined fusion_registration_test.cpp -o OUT/fusion_registration_test
OUT/fusion_registration_test
g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined screen_lifecycle_test.cpp -o OUT/screen_lifecycle_test
OUT/screen_lifecycle_test
g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined client_lifecycle_test.cpp -o OUT/client_lifecycle_test
OUT/client_lifecycle_test
g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined sensor_selection_test.cpp -o OUT/sensor_selection_test
OUT/sensor_selection_test
```

Hook 仅在初始化阶段安装，全部入口/trampoline和远入口 BTI landing 先准备。当 replacement 超出 ARM64 B 的 ±128MiB 范围时，使用保留 LR/参数的 LDR x16 + BR x16 远入口；只接受 BTI c/jc 或 PACIASP/PACIBSP landing。trampoline 从当前 ELF 可执行页做文件支持 RX/BTI 近处映射，返回原函数中部仍是检查过范围的直接 B。ThreadRun 使用近处 BL shim 捕获 x8/x19；入口部分写入失败恢复完整 20 字节，预检失败不提交入口。当前文件页偏移由本次 `generate_contract.py` 解析 PT_LOAD 产生，不存入固定源码。

2026-11-23 的 v0.9.1 最小 bootstrap 已在 OS4.0.31.0.XEOCNXM 真机重启后确认 Fusion1001/RGB1008 注册、ABC 选择 Next Gen、CWB RGB 更新；用户实测深/白页面无亮度跳变。7 项 host near-hook/lifecycle 测试和实际 >128MiB 远 hook 的 42→43→42 恢复/非法 landing 拒绝均通过。此结果只适用于已测输入；每次自动入口仍必须从当前 ELF 重新生成并进行有限契约验证。任意未来版本和热 hook 并发窗口仍不作保证；设备需保留现有 `/proc/self/mem` 权限和 SELinux 约束。本修复不修改 device XML、HDR、HBM 或 SELinux。

`generate_contract.run_seam_contract(sensor)` 输出 current onFirstRef 唯一 Thread::run 调用窗口；初始化将当前 BLR x8 单指令改为直接 BL shim，传递实际 run 目标和已验证 service register。alias 在 run 前恢复，再 onSensorFound/register/检查 handle1001、type5 与精确 Next Gen name；原 Thread run 返回值保持。与入口 hook 同事务预检、rollback，不能在 onFirstRef 返回后补注册，因为 threadLoop 首次启动会缓存 virtual sensor 数量。磁盘 sensor `.text` 无需改动，本次窗口 VA 只进入同次 build contract；loader DT_NEEDED/patchelf 后必须重新生成。

`java/src/research/fusion/FusionSystemObserver.java` 是纯事件 helper：当前 SensorService.onBootPhase 既有 registerDeviceStateCallback 后 attach(getContext())，注册 DisplayManager 并读取一次初态；真实 Display.getState 映射 OFF/DOZE/ON/DOZE_SUSPEND→0/1/2/3，经 JNI 只调用已注册 NextGen 算法 static setScreenMode(0,state)。System.load 路径 `/system/lib64/libop13fusionbootstrap.so`；不调用旧 onScreenChanged，不传旧 SensorService 对象，不包含 Java 亮度/色彩补偿。注册前真实事件保留最后state，1001确认后主动apply；已失败注册回报-ENODEV，提交失败不更新applied状态，下次真实同state事件仍可重试。主框架需现场验证API及所有 DEX 引用，编译并合并该 helper，合同见 `java/lifecycle-contract.json`。

实验 NBI 协议保留了 generation门控与失败缓存修复，尚无 fake Binder端到端测试或真机 NBI再注册/死亡恢复证据。正式硬件路径不依赖这个实验协议。

## 当前 UID/privacy 与连接退役

当前 native UID/disabled policy绕过 public activate，调用 updateSensorActivationsForIdentLocked 直接下HAL；Fusion1001必须跟随其真实disabled map。候选 hook当前update和notifyConnectionDestroyed，两者原native功能先执行，hook仅排队；独立native线程等待真实事件，先锁查询原isClientDisabled并释放device lock，再取Fusion锁下发官方batch/activate。没有timer/补偿公式，也不在已持有device lock的callback中重新激活raw sensor。当前policy callgraph、锁和特殊BTI/CBZ prologue由 `verify_client_lifecycle.py` 明确核验，未知结构拒绝构建。

Fusion保留desired clients/config及独立suspended状态，disabled后只从effective聚合移除，resume恢复配置；destroy无论硬件返回都清退desired/config。队列只追踪最多128个Fusion opaque identity，generation防复用地址收到旧destroy，复用在新请求之前清旧配置，且不解引用已销毁connection。策略提交失败不篡成功applied状态，同事件最多即时再试2次，下一真实事件或控制操作仍可reconcile；无定时重试。永久HAL错误必须报告，不能假称物理传感器已关闭。已通过聚合/身份host tests，实际Android多线程和HAL错误恢复仍需设备验收。

## 上层合入顺序

1. 输入/分区/metadata/ABI完整预检；旧Java观察器和native CWB seams在事务候选中同步退役。
2. 复制审过的官方 libs/config（保留原字节）；当前ROM载体按当前输入patch，不覆盖旧JAR/旧sensor整库。
3. 先完成最终候选 sensor DT_NEEDED/私有依赖 patchelf，再针对同一最终 ELF 生成 bootstrap；沿用框架 Stage 写入与 metadata 事务。
4. 所有候选完成后核 DT_NEEDED/STL/APEX namespace、官方VirtualSensor前缀、init/props/SELinux。失败不提交半成品。
5. 真机验收Fusion1001 run前 registration、raw/alias共存、真实 screen-power回调、专家/护眼/工具箱同时切换、自动亮度暗亮内容不干扰、HBM/Doze/manualmax与vendor CWB postprocess取样。用户未授权重启时不重启。

依赖和重定位核验见 [private-payload.md](private-payload.md)，旧 CWB 精确撤销见 [cwb-migration.md](cwb-migration.md)。每次执行的结果保存在入口指定记录目录的 `result.json`、`native-fusion-bootstrap/` 和 `private-payload.json`；生成地址只属于这一次输入。HDR/LTPO/亮度温控不由该适配层随意改动。

2026-11-13 已完成当前 ROM 整套准备和临时 Linux 工程安装：75 个输出，实际文件模式/属主与 metadata 一致，旧 helper 精确退出，无关文件内容/权限保持；第二次安装全字节幂等，第二遍 Java 无 changed entries。私有库及 bootstrap 依赖闭包、最终 loader 重定位与有限事件 ABI 通过，6 组 host sanitizer 通过。当前所需内存访问 SELinux allow 已存在，新增规则为 0；整体策略编译仍由设备入口后续 upstream-policy/policy 阶段负责。本轮未写生产 ROM、未操作手机或构建 IMG。
