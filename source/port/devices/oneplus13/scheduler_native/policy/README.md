# 原生调度 SELinux 接入

策略通过自动 patch 框架已有的 `policy_generator` bundle 接入，不直接拼接最终 ROM CIL，也没有自建策略合并器。

生成入口：

```sh
python3 policy/generate.py --project PROJECT --output FRAGMENT.cil --report RECORD.json
```

对应 bundle 行为 `policy_generator vendor_policy policy/generate.py`（字段使用 Tab）。注册到 `common/fix_vendor_avc/config/selinux_bundles.tsv` 后，由现有 `load_selinux_bundle_manifest` 载入、`tools/selinux_merge/selinux_merge.py merge-policy` 处理 ABI/声明/去重，再通过原 `devices/oneplus13/policy_merge.py` 的 Maga HostWorker 和小米原 secilc 完成最终合并编译。插件只提供片段与标签。

## 域与状态路径

- `/vendor/bin/scheduler-uniperf-r1` 沿用 `hal_uniperf_default_exec → hal_uniperf_default`，由 init 直接启动。锁与运行文件放 `/data/vendor/op13_scheduler`，专属 `op13_scheduler_vendor_state_file`。
- `/system_ext/bin/scheduler-moded` 和单次 QESD fallback 使用 `op13_scheduler_mode_exec → op13_scheduler_mode`。它是专属 core domain，UID root 用于现有 Android provider 调用，不依赖 KSU 或 Magisk。
- observer 的 app_process 保持该专属域，读取 APK/JAR/系统库及 Settings/PowerKeeper provider。UAH 通路使用真机确认的 `hal_urcc_service → hal_urcc_default`。
- `/data/system/op13_scheduler` 使用 `op13_scheduler_state_file`。模式进程负责写，UniPerf 只读；init 建目录并 restorecon。
- QESDSys 继续使用原 `vendor_qesdk_app` 域、原 `vendor_qesdk_service` 服务类型。原 appdomain 基础策略来自既有旧 C16 来源合并，不通过新建空类型冒充完整依赖。
- 开机前定向清理安全中心 package parse cache 使用同一专属域、system:system UID/GID。原包该目录继承 `system_data_file`，只增加目录遍历/删除名称和普通文件 getattr/unlink；原生程序只删一级版本目录中的 `MIUISecurityCenter-*` 普通文件。无需 dac_override，不跟随符号链接。

The original scheduler-native.cil retains the non-KSU/adb_data_file grants described by module-rule-equivalence.json. The complete authorized post-boot audit delta is described below.

## 标签接入

`file_contexts` 的 vendor exec 与 `/data/vendor` 行应放 vendor 运行时 contexts；system_ext exec 与 `/data/system` 行放 system_ext contexts。运行时标签与打包 metadata 都由上游工具处理。

`service_contexts` 保留 QESDSys/UniPerf 原类型。已有同键相同标签可保持；不得制造冲突标签。

`seapp_contexts` 是原包确认的完整 selector。上游专用 API 为 `tools/selinux_merge/selinux_merge.py::merge_contexts(target, source, 'vendor_seapp_contexts')`。该 filename 参数只选择 seapp 解析规则，返回文本可写入真实 `system_ext_seapp_contexts`；它按完整 selector 去重，不能用 metadata 工具按首字段 `user=system` 合并。

`persist.sys.power_mode_support` 已匹配平台 `persist.sys. → system_prop`，不需要新增 property type 或改标签。平台原 `allow init property_type property_service set` 支持原生 RC 在持久属性加载后恢复 true。`property_contexts` 仅记录这个事实，不需要合并空片段。厂商 ready 属性应由原服务自己发布。

## 验证边界

`compile_probe.py` 是早期追加片段编译诊断，不能代表框架接入。实际框架验证入口为 `framework_validation.py`：复制仅必要 SELinux/metadata 输入到本隔离目录，原项目只读；调用未修改的框架 merge-policy 两次，检查普通/debug幂等；使用原 metadata 和 seapp API；最后执行原 policy_merge.py/Maga。

最终记录使用 `framework-final/`，`framework-run/` 是发现单权限规则遗漏前的中间记录。原 Maga 流程使用 `-G -N`，未声称检查 neverallow。

策略编译与标签检查只能证明离线输入有效。新专属 mode domain 的 ART/provider/UAH 运行权限仍需在装入最终策略后的真机验证；r8 在 KSU 域中的运行结果不能冒充原生域运行验证。若出现 AVC，应按真实标签补专属域的必要权限，不改共享域为 permissive。

## 2026-11-05 complete post-boot audit integration

By explicit user authorization, postboot-audit.cil preserves the complete hotfix.cil from op13-native-postboot-selinux.zip: 197 allow statements, 5 allowx statements, and one typepermissive for op13_scheduler_mode. This includes all 108 init-to-mode class grants and the 77 observed groups for other system/vendor services. No rules were trimmed, and no other domain is made permissive by this delta. Source evidence and the complete classification are retained in postboot-evidence.json.

The existing policy_generator emits the base scheduler fragment plus the complete audit fragment. The existing bundle/Maga/Xiaomi secilc pipeline applies it to normal and debug policy. The generator checks every concrete source type before emitting output; missing source types fail clearly instead of creating replacement declarations or changing attribute mappings. The existing contexts, metadata, XML, and path preflight behavior are retained.

The dedicated mode domain being permissive is the explicit behavior of this authorized policy. Compilation does not prove least privilege or neverallow compliance: the original compiler flags remain -G -N. The ZIP evidence covers a DSU hot policy and mode/frequency tests; the next boot with permanent policy has not been verified. Its raw GPU/DCVS request gaps and unloaded Oplus CHRE nanoapp remain independent functional limitations.
