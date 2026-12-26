# 一加 13 原生调度插件

将已验证的 r8 KSU 调度桥接入现有自动移植框架。此目录是插件源码和原生载荷，不是 KSU 模块，也不是分区镜像。当前交付在隔离工程验证；新 init 服务与专属 SELinux 域尚未真机开机验证。

## 接入

将此目录放到脚本树的 `devices/oneplus13/scheduler_native`，配合交付根目录 `integration/scheduler-registration.patch` 注册入口和 SELinux bundle。完整步骤见该目录 README。现有 native 阶段之后运行 scheduler，随后运行 `common/fix_vendor_avc` 和原 `policy_merge.py`；仅执行本目录 `apply.sh` 不会编译最终策略。

通过框架入口执行：

```bash
python3 -B devices/oneplus13/entry.py apply \
  --project /path/to/mixed/project --record /path/to/records/scheduler --phase scheduler
```

输入工程应已拼好一加 vendor/odm、小米 system/system_ext/product，以及既有原厂策略依赖。插件使用框架集中传入的 `PORT_SOURCE_DEVICE_FEATURE_FILE`，不再识别机型。`DNA_config` 与 `config` 的选择、文件名均交给原 `tools.sh`；两者都有时遵循框架优先级。

## 功能及来源

- UniPerf CPU/GPU/DDR 请求转为原厂 QTI 有限时长请求，保留 r8 的混合请求、覆盖更新、到期释放和强弱请求处理。
- 观察现有 PowerKeeper/Settings 模式，映射一加 UAH：性能 2、均衡 0、省电 1；保留实际回读和省电退出后的模式恢复。
- 使用原 FrameworksUtilsSysService APK 注册 IQesdSys，保留原签名材料、原域、权限与接口；开机 fallback 只尝试一次且有超时。
- 当前工程手机管家按代码语义定位省电刷新回调，不固定混淆类名；去掉重复 Provider 注册；versionCode 设为 2147483647。
- 当前 `miui-services.jar` 去掉省电额外亮度上限，过滤非正数或非有限上限，继续尊重有效温控上限。`framework.jar` 不在补丁范围。
- 手机管家与 JAR 的真实解码、回编译、选定 ZIP 条目替换、zipalign 和原 Signing Block 回插，均使用原 `tools/apk_patcher.sh`。不重新签名、不拿旧 DEX 覆盖新包。详见 `patches/README.md`。
- CPU/GPU/DDR 对接参数固定于本次一加 13 的已验证原厂接口，因此属于设备插件。保留一加默认线程 QoS/RTG，不接管 Hans/Millet，不修改内核。

`sources/provenance.json` 和 `sources/uah-provenance.json` 记录原厂 APK、UAH 库来源。工程缺 UAH 两库时补齐，已有库保留。编译好的 ARM64 程序与 Java observer 位于 `prebuilt`，对应源码一并提供。

## 属性完整保留

`config/properties.json` 是唯一安装清单：

```properties
persist.sys.power_mode_support=true
vendor.chre.preloaded_nanoapps.path=/apex/vendor.oplus.chre.continuity/etc/chre/qcom/sm8750,/vendor/lib/rfsa/adsp
```

第一项写入 system_ext build.prop，并在持久属性加载后由 init 再设 true，避免旧 data 中 false 覆盖它。CHRE 项写入 vendor build.prop，替换此前错误的 sm8850 路径；已证明路径修正，不宣称 nanoapp 成功加载。

设备 XML 的 `support_power_mode` 只把唯一、明确的 false 改为 true；已经是其他值、缺失或重复条目保持原样。缺失 prop 文件只跳过对应子步骤并警告，不阻止独立文件安装。

## 文件、标签和缓存

原生 init 管理服务，运行状态位于 `/data/system/op13_scheduler` 与 `/data/vendor/op13_scheduler`。日志使用 Android logd 的 `SchedulerBridge`、`SchedulerMode`、`SchedulerQesd` 标签。没有 service.sh、resetprop、su 或模块挂载启动依赖。

新增文件和目录补齐打包 metadata 与运行时标签；既有普通文件、父目录的 metadata 保留。服务标签使用原 SELinux 工具按 Binder 名称合并，seapp 使用完整 selector 合并，避免把其他应用规则误按 `user=system` 去重。

安装时精确移除目标 APK/JAR 的 `.fsv_meta`、profile 和对应 oat 编译附属文件。原生开机在 zygote 启动前定向失效手机管家的 package_cache，以便更新已有 data；不删除应用数据、不清空其他包缓存。

SELinux is emitted by policy/generate.py through the existing tools/selinux_merge and original Maga/Xiaomi secilc flow. The authorized complete 2026-11-05 post-boot audit delta adds permissive only for op13_scheduler_mode; scope and runtime limits are documented in policy/README.md.

## 构建、验证和回退

现成载荷无需在接入时重新构建。需要重建时使用：

```bash
python3 -B build.py --ndk /path/to/android-ndk-r25c \
  --android-jar /path/to/android.jar --d8 /path/to/d8
```

依赖已有框架工具链：Apktool、zipalign、Python、Bash，以及框架配置的 Maga 和小米 secilc。工具路径遵循现有 `local.properties`，插件不写本机工具路径。

交付根目录的验证报告区分主机测试、隔离工程安装、策略编译和真机结果；`EQUIVALENCE.md` 逐项比较模块。r8 的真机表现不能代替新 SELinux 域及 init 的实机验证。

此插件处理的是工程输入，不生成额外 ROM 备份。撤销时从用户保留的原始工程重新执行所需阶段并不选择 scheduler；不要在已修改包上猜测反向 DEX 修改。安装原生版本前应停用旧调度模块和独立 CHRE 覆盖，避免同接口双服务及挂载遮盖；本次没有对手机执行这个切换。

### 联合接入审查修正（2026-11-05）
复制前调用与实际写入相同的 metadata/service/seapp 完整规划检查，拒绝路径逃逸、父符号链接与非普通文件目标。当前专属标签已正确且无重复时保留运行时 contexts 原文本，不重排无关条目。与钱包联合顺序为 native→scheduler→camera→dolby→wallet→upstream-policy→policy。
