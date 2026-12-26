# 补齐小米账号、支付与安全环境资源

## 改动分区

| 分区 | 改动 |
| --- | --- |
| `odm` | 从 `mi_odm` 按清单复制资源，并转换、合并 ODM contexts 与 fsconfig。 |
| `vendor` | 从 `mi_vendor` 按清单复制资源，并转换、合并 vendor contexts 与 fsconfig。 |

`mi_odm`、`mi_vendor` 只作为原包来源，不是最终分区。

## 模块说明

模块按 `config/mi_odm_sources.tsv` 与 `config/mi_vendor_sources.tsv` 动态提取账号、支付及安全环境资源，把源路径和 metadata 转换到真实的 `odm`、`vendor` 目标。来源目录、清单文件、contexts 或 fsconfig 权限条目缺失时会在首次写入前失败，不回退到模块内二进制载荷。

模块同时维护 mtd、mtd_check、mtkeysoter 与 idmanager 的二进制、rc、VINTF 和启动契约，并在本目录中提供独立域的最小 CIL，以及 `/data/vendor/images`、精确 property 和 AIDL service contexts bundle。账号安全链已拥有原包 `vendor_deviceid_prop`，因此这里同时恢复 `persist.vendor.radio.imei`、`persist.vendor.radio.meid`、`persist.vendor.eid.record` 与对应只读 OEM 标识键，并允许 `rild` 按原包契约读写该类型；idmanager 另外恢复 `ro.vendor.oem.sno`、`ro.vendor.oem.psno`、CTACODE 和 idmanager attestation 状态键，使用独立 `vendor_sno_prop`，不使用宽泛前缀或 `vendor_default_prop`。其中 `libidprovision.so` 直接依赖的 `libEseUtils.so` 与 `libprovisioner_qti.so` 都列入 bundle requirement，防止生成只有 idmanager 主二进制却缺少其 provisioning 依赖的半套交付；后者所依赖的 `libmodem_device_ids.so` 则保留目标底包版本，不跨 modem/QMI ABI 替换。`apply.sh` 不直接修改最终 vendor policy；它只要求当前文件交付形成完整 bundle，随后由 `common/fix_vendor_avc` 在同一事务中统一合并 normal/debug vendor CIL 与七类 contexts 目标。

当前移植中 `/odm/bin/idmanager` 曾被兼容清单错误映射为 `hal_allocator_default_exec`，而原包使用 `hal_idmanager_default_exec`。本模块现在将其恢复为独立 executable/domain/service 契约；原包另有名为 `idmanager` 的 legacy coredomain，但没有 executable、init service 或 contexts 消费者，不能与实际 HAL 进程混同，因此不迁移。截至 2026-08-25，目标 DSU + Enforcing 实机已确认 IMEI 恢复，但 SN 仍未恢复；后续应继续追踪 idmanager 的 SN 返回链与 `ro.vendor.oem.sno`/`ro.vendor.oem.psno`，不能把 IMEI 已恢复或 idmanager 域已正确建立当作 SN 已修复。

目标设备没有 `/dev/block/by-name/secinfo`，因此本模块不迁移原包的 MiSys Core 服务、`hal_misyscore_*` 策略或 `secinfo_block_device` contexts/allow。`libsecid.so` 仍保留其直接依赖的 `vendor.xiaomi.hardware.misys.core-V1-ndk.so` 接口库，以满足 ELF 链接；缺少 secinfo 时由原库自身的错误路径处理，补丁不伪造分区节点，也不把该路径当作 IMEI 来源。

2026-08-21 在一加 15 DSU 的 Enforcing 复现中，手动启动 one-shot `vendor.mtd_check` 会稳定命中 `hal_mtdservice_check -> self:qipcrtr_socket create`，并触发 updatable-crashing；本模块因此只为该独立域补充 `create` 权限。设备当时没有可执行的 `ksud` userspace，无法临时注入规则验证修复后行为；永久 CIL 仍需下一次未污染 DSU 冷启动确认。

2026-08-22 的 Enforcing DSU 中，`*#06#` 入口无法取得 IMEI，而 Permissive 下正常。电话、设备标识与 radio 服务均已注册，当前内核没有 `radio`/`rild` AVC；原包策略对照确认目标缺少上述精确 property contexts，以及 `rild -> vendor_deviceid_prop` 的读写权限，相关属性在当前启动中均为空。由于 property contexts 与电话进程启动缓存不能在当前启动中等价重载，本修补仅完成静态固化，仍须下一次未污染 DSU 软重启验证 IMEI。

半套 requirement、未知目标、缺失类型、重复 key、内容不匹配或非幂等结果都会失败。DisplayFeature 显示链由独立桥模块处理。

## 执行顺序

```bash
bash port_main.sh common/fix_mi_account common/fix_vendor_avc
```

如果由组合入口分步调用，必须保证 `common/fix_vendor_avc` 位于本模块之后。

## OnePlus 13 / OS4.0.27.0.XEOCNXM 适配

继续使用原 replace 清单语义及复制、contexts、fsconfig、bundle 流程。正式版 fidoca/mlipay/tida/mikeybag/vsim 位于 vendor；idmanager RC 改为 idmanager_qcom；缺失的 mtd_check/mtkeysoter 不伪造，mtd RC 自身创建 images 数据目录。若底包缺少 split runtime file contexts，`tools/runtime_file_contexts.py` 在来源与 metadata 校验后，从框架选定的当前分区 contexts 生成非空的 `etc/selinux/{part}_file_contexts`；已有 runtime 文件保留。新增文件按 root/root 0644 登记 fsconfig，SELinux 标签使用当前 `etc/selinux` 目录的 metadata 标签，并同步去重整个 metadata 文件；不复制 `mi_odm` 的整份 contexts 或创建空占位文件。

正式版 vendor ABI 与 ColorOS17 不一致，缺失依赖见 research/account-dependencies-20261103。五个不兼容公共库使用独立 libmiacct_* 名称，只修改账号链 DT_NEEDED/对应私有 SONAME；原始 ROM 保持只读，账号目标仍按上游逐文件替换。APK、程序指令和签名未改变。此项是本次正式版适配，并非上游原有实现。


### 2026-11-03 TEE 调用链修正

fidoca、mlipayd 与 vendor.xiaomi.hardware.mikeybag-service 的旧精确覆盖仍指向 hal_allocator_default_exec；libselinux 实际匹配确认该条目优先于后面的原包通配规则。当前 normal/debug vendor policy 已有 hal_mfidoca_default、hal_mlipay_default、hal_mikeybag_default 的类型和 init 转换，故恢复这三个原包 executable 标签，并同步打包 metadata 与 vendor/odm runtime contexts。完整账号补丁现在在写入前检查 normal/debug 的对应域和转换，缺少时报告前置策略未合并，不再借用 allocator 域。

本次已有工程仅应用上述 contexts 增量，未重新复制已修 ABI 的库；文件路径、owner/mode 和 fsconfig 不变。未新增 permissive/allow。该修复只恢复服务所属域，不能替代私有 TA、FID、Fido/KeyBag 协议或安全芯片；真机功能仍待验证。来源及逐文件补丁见 research/tee-sol-session-20261103。
