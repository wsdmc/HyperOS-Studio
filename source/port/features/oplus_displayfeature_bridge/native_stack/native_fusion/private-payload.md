官方 FusionLight 私有依赖候选已经完成静态预检；不替换当前 ROM 的 sensorservice、gui、binder、sdmcore、sdmdal 或 CWB 主服务。15个官方算法与其私有接口库通过 Stage 写入候选 `system_ext/lib64/op13fusion/`，当前系统库继续提供公共 ABI。

调用入口：

```python
report = stage_private_payload(stage, payload,
    bootstrap_paths=[new_bootstrap_candidate],
    apex_providers={
        'libstatspull.so': current_statsd_apex_statspull,
        'libstatssocket.so': current_statsd_apex_statssocket,
    }, strict=True)
```

返回 `runtime_paths.extension` 与 `runtime_paths.cwb_client` 为 bootstrap 的绝对装载路径；`entry_symbols` 为扩展库原导出名称到候选导出名称的精确映射。bootstrap 与 `verify_extension_abi` 必须按映射查询，不得继续硬编码原 `createExtendedFactory` 或 ExtendedFactory 方法名。统一prepare可先生成graph（strict=False），再用映射编译bootstrap，最后调用 `finalize_private_audit(stage, report, bootstrap_paths=[final_bootstrap], apex_providers=None, strict=True)`；它从Stage候选重核，不再运行patchelf。随后调用 `stage.validate_inputs()`；本次 preflight 不是对后来输入的授权。

改写与证据：

- 15个库均为 AArch64 LE ET_DYN。每个 SONAME 添加 `libop13fusion_`，全部私有 DT_NEEDED、`.gnu.version_r` provider 同步更新，RUNPATH 为 `$ORIGIN`。patchelf完整argv/exit保留在JSON；GNU version provider核验拒绝漏改。
- 1540个protobuf动态名称，包括vtable、模板和对应UND，改为私有命名；不改变共享libc++、std或allocator导出。537个其它当前strong collisions（嵌入JSON、panel生成接口、capture parcel代码等）依当次当前输入的精确name表改私有名并同步全部私有UND；当前ROM外部UND原调用签名保持。
- ext与guiext的ExtendedFactory创建、析构、vtable及方法组按各DSO独立改名。原同名方法可能经过PLT被已加载current GLOBAL库（如libavenhancements）抢走，故不能只对dlopen文件名隔离。bootstrap从报告取ext独有导出，避免混用另一个factory对象。
- 121组OCenter重复strong definitions分别静态嵌入libocenter和ocenter-aidl-cpp，所有其它私有库无这些名字的UND引用，因此两DSO分别局部命名，保留各自内部实现。若后续包出现第三方UND引用则拒绝，不能猜默认owner。
- 对每个库逐字节比较 `.text/.rodata/.data/.bss` 及全部 `.note.*`，同时检查地址、大小；均保持。Binder descriptor、Parcel序列化、校准、原算法和GNU BTI/PAC note未改。动态符号的name以外value/size/type/bind/visibility/version-hidden保持。patchelf会改ELF布局与动态表，不能称全ELF字节不变。
- 实际交叉核验发现patchelf重排dynsym时未同步Android APS2 packed relocation的symbol index；早期name/version预检不足以发现，早期候选不能使用。现从原输入解码所有APS2 group，保留offset/type/addend并按精确新dynsym身份重编码r_info。同表容量足够则原地写；变长时追加final file-backed nonexec PT_LOAD metadata段，检查其最高mapped地址、无BSS、无相邻load可侵占，同步section header和DT_ANDROID_RELA/RELASZ。普通RELA/REL同样逐symbol identity/offset/type/addend比对。15库已实际通过，finalize会再核。五项契约测试包含grouped/varying APS2 addend与超过旧SLEB字宽的symbol index回归。
- 逐私有库及当前statsd APEX库的每个强UND比对精确name、version与provider SONAME：missing=0、unresolved=0。current libbinder_ndk包含所需LIBBINDER_NDK36；不是拿旧binder_ndk覆盖。最终current strong collision=0，private strong duplicate=0。
- 静态dlopen扫描只有guiext额外引用 `libupsextension.so`，当前常规系统目录没有它。这是可选UPS扩展的静态literal，尚不等于本次CWB执行会调用它。不能因此复制旧libgui/UPS主栈，也不能把缺失说成已验证无影响；需要运行观察有无UPS失败影响native CWB画面采样。
- 当前system `etc/linker.config.pb`含libstatspull和libstatssocket条目；当前statsd APEX导出满足所有依赖。生成的 `/linkerconfig/ld.config.txt` 与system_server实际namespace仍待设备验证。不调用未确认导出的hidden namespace API，不加入旧APEX库。
- 新SO标记system_lib_file，新system_ext目录标记system_file，权限644/目录755，经框架metadata API合并；既有current文件元数据保持。Stage仅写候选和metadata，未写project。

每次入口指定记录目录中的`private-payload.json`保存完整边、symbol version匹配、初始与最终碰撞、factory maps、算法段及每库relocation核验，`result.json`保存Stage候选和metadata清单。本轮私有依赖6项契约测试通过，其中包含bootstrap自身DT_NEEDED/强UND漏检回归；配置7项通过，覆盖两个物理panel全部10alias的Fusion精确选源和其它校准数据保持。

这是一套对当前输入闭包通过的候选，不能宣称未来每一版ROM ABI或手机实际功能已经通过。未来任一provider缺少version/strong symbol、factory布局改变、包出现新的私有duplicate imports，整体prepare应拒绝，并指出需要更新的contract。回滚使用事务前原有plugin输入与旧CWB路径重新生成，不覆盖任何ROM主库或删除无关库；当前离线候选无设备回滚操作。
