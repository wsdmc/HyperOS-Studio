# 旧 CWB 到 ColorOS 原生融合的精确迁移

当前工程同时存在两种旧启动入口：`SensorService.onBootPhase(I)V` 的 Java `CwbSystemObserver.attach`，以及 `libsensorservice` 的六处 AIDL 入口。两者都会加载 `/system/lib64/libop13_cwb_runtime_v2.so`。只跳过观察器，或只停止构建旧库，都不能保证旧 native 补偿停用。旧库构建文件名是 v3，安装名却是 v2，删除时必须按实际安装名。

候选 `cwb_migration.py`：

```python
restored, report = restore_sensor(raw, elf_module, tools, work)
after = transform_sensor_disabled(current_sensor_smali, native_smali)
removals = plan_retire_helpers(session, after, native_smali)
removal_report = retire_helper_library(stage, elf_report, java_migration_report)
```

`restore_sensor` 先运行旧 `patch_sensor` 的全部有限契约检查。仅接受完整已部署的新 X16 dispatch 或完整旧 X8 dispatch，缺一入口、指令改变、gap混入未知内容、segment/BSS不符均拒绝。验证后恢复6个入口原指令、清掉整段旧gap、还原RX filesz/memsz与RW memsz。共9个精确窗口；其它ELF字节、symbols/sections、GNU BTI/PAC notes均保持。恢复后重新生成旧seam必须与原完整校验结果全字节相同；再次恢复不变化。新bootstrap必须以本次恢复后的候选为输入，不能继续拿未迁移project ELF，也不能使用旧备份整库覆盖。

Java只移除原插入的三条指令（getContext、move-result-object v0、attach），由 `registerDeviceStateCallback()` 锚点和调用签名确认。其它onBootPhase指令、debug/label/comment与全部其它方法保留。扫描当前所有DEX后，只退休`Lresearch/cwb/`命名空间，当前恰有7个类；若任何其它类仍引用它则拒绝。helper去除必须按现有`native.record`登记实际DEX changed.entries，保留DEX owner和签名流水线，不直接替换旧DEX。编译器的共享LambdaMethod annotation保留，不删其它feature helper。

`candidate/cwb-migration-edits`中4份当前源码候选与patch：

- `elf/patch.py`: `generate(..., cwb_backend="custom")`。native分支恢复旧sensor而不增加旧seam；SF、MiSF仍处理。
- `java/patch_sessions.py`: `patch_sessions(..., cwb_backend="custom")`。native分支规划撤销和helpers退休；color、manual-max、flicker、settings流程全部保留。helper manifest中保留退役namespace prefix、expectedclasses为空、removed列7个类，这符合现有归档与全类验证器。
- `java/build.py`: `build(..., cwb_backend="custom")`与`build_helpers(..., cwb_backend="custom")`。native分支不编译CWB Java helpers、不要求旧CWB独有 Display hidden API验证；仍编译color/pulse/settings、按当前载体现场patch与全类验证。
- `runtime/build.py`: `--cwb-backend custom|coloros-native`。native分支仅构建HAL+STC，不构建/安装旧CWB SO、不生成旧校准includes；host tests仍跑pulse/plugin/seed，旧CWB独有tests不跑。其它色彩/工具箱/seed协议保持。

上述源码默认custom用于明确保留原分支；设备组合入口应显式选择coloros-native，禁止同一事务同时安装两个所有者。新增helper放`native_stack/native_fusion/cwb_migration.py`。生成脚本`prepare_migration_edits.py`根据当次当前源码唯一语义锚点产出候选，找不到或多候选拒绝，不写共享插件。

根`native_stack/patch.py`统一传递backend到elf/runtime/java，生成native bootstrap和屏幕事件helper。只在全部原生/Java/config验证通过后，调用`retire_helper_library`规划旧SO精确删除与metadata去除。根入口使用`Stage.deletions`统一删除API，不提前删除文件，也不删除既有色彩runtime/HAL。marker记录`cwb_backend:coloros-native`；实际迁移另核指令/引用，marker不能替代检查。更新磁盘marker不会自动停止内存里已启动线程；本轮离线候选未做热验证。

原生migration实际当前工程验证：恢复状态`restored-original-sensor`，9窗口；恢复再生成全字节一致；再次恢复`already-restored`；单指令破坏拒绝。当前services Java含attach，去除后剩余非owned引用为0，7类可退役，重复变换不变化。证据`candidate/cwb-migration-check/migration-check.json`。

完整Java重编译与所有class body核验实际通过：Settings未变；services仅classes3.dex变化并去掉7个owned CWB类；miui-services仅classes.dex为原流程色彩/亮度修复重应用。所有原ROM类的DEX owner保持，未改目标的class body一致，原META-INF/Settings Signing Block保留；color/flicker仍applied，CWB为retired-for-coloros-native，CWB helper没有编译。证据`candidate/cwb-java-build-check/result.json`和实际commands/exit日志。

旧SO精确退休Stage也已验证：dynsym的3个旧CWB导出均唯一函数；仅规划删除实际v2安装名，并去除metadata，重复不新增deletion。runtime backend实际Android HAL与STC构建、pulse/plugin/seed host回归通过；产物恰有两个色彩库，没有旧CWB SO或model includes。2026-11-13 根入口整套准备完成75个输出，临时工程实际安装两遍及第二遍Java无改动通过。上述离线通过不等于手机ART加载和传感器输出已验证。

已验证同一最终SensorService再次进入迁移与loader时全字节幂等：依然执行有限指令契约及重定位/导出/代码检查，DT_NEEDED只保留一份当前bootstrap。找不到旧seam时核对原始入口，不以bootstrap字符串或marker出现跳过审核；下一版本改变指令或ABI仍拒绝。
