# Dolby native patch

Source-driven native integration based on Maga-King/DolbyBuiltinPatcher at
`d571f82b175c98646b55e2eee347dc6f919f6932` (Codec layout update 1.0.7), while preserving
the existing framework adaptations. The fixed payload provenance remains
`92ac0f96c01cd5775631124b4fe11bed1df22616`; no binary asset was updated. This module consumes a local proprietary
payload plus the explicitly configured manager APK; it does not ship either.

`apply.sh` is loaded by port_main.sh. It requires `DOLBY_NATIVE_CONFIG` and
`DOLBY_NATIVE_RECORD`, supplied by the OnePlus13 runner. `patch.py` defaults to
check-only and requires `--apply` to write an explicitly selected extracted ROM.
It reuses upstream native Build payload/configuration stages, discovers the
Qualcomm HAL's actual effects files and Codec2 include graph, checks duplicate
VINTF/init declarations, and preserves existing inode metadata. New entries use
tools.sh profile paths and partition_metadata.py merging. No signing, stock HAL
replacement, backup tree, hash calculation, /metadata access or device operation
is performed by the module's call path.

The fixed manager source is
`E:\MIO\OnePlus13-ColorOS16-plantHyperOS4\my_preload\system_ext\priv-app\LunarisDolby\LunarisDolby.apk`.
The configured source is read for every application; it is not silently replaced
with the payload's bundled APK. The source provenance remains in device config.

`config/selinux_bundle.tsv` supplies file/service contexts and a policy_generator.
`generate_policy.py` reuses upstream symbol/context adaptation and emits only
Dolby delta rules. The existing common/fix_vendor_avc merger deduplicates those
rules; the existing final policy_merge.py validates using Xiaomi secilc. Required
types or permissions missing from a new target fail preflight instead of silently
dropping grants. No permissive domain or wildcard rule is added.

Dependencies: Python 3, pyelftools, Bash, the host framework's tools.sh and
partition_metadata.py. The generic policy_generator bundle extension and the device dolby stage are
integrated in tools.sh, common/fix_vendor_avc and devices/oneplus13/entry.py.
The review package retains the exact integration patch and evidence.

Validation: see the review package's evidence directory. Two temporary applications
produce 104 then 0 changes; normal/debug framework policy compiles with -G -N.
These checks do not verify cold boot, linker namespaces, actual DMS service health,
audio playback, settings persistence or neverallow assertions. Shared automation integration is complete. Application to the production ROM
and device tests are pending.

## 2026-11-05 接入审查修正

服务预检解析当前 init service/interface 与 device VINTF fqname，要求接口集合完整一致，
并检查每个声明的服务为实际 ARM64 ELF。重复 service/interface 检测按 token 比较，
允许空白格式变化；错误 codec instance、非 ELF 服务、重复声明在提交前失败。
这些检查不能证明库符号、linker namespace 或服务实际注册成功，冷启动音效仍待真机验证。

组合差异已经按 2026-11-05 当前共享 entry/run_port_modules 重新生成；
只增加杜比阶段和环境配置，保留当前工程身份来源修正。

## 2026-11-16 Codec 新旧布局兼容

每次按当前输入的 Include 图、QTI 视频 decoder 和 Google 软件音频节点识别布局。
旧版厂商音频叶继续增量合并，保留原有 decoder、encoder 与参数。对于已明确引用但
缺失的 `media_codecs_c2_audio.xml`，只有同时具备上述语义证据才生成仅含 EAC3/AC4
两个杜比 decoder 的新叶；未知缺件、冲突、循环、重复注册仍在写入前拒绝。
该音频 Include 按引用者目录解析，支持旧布局与新 SKU 子目录并存，不绑定机型代号。

新增文件走既有 `stage`、`prepare_metadata` 和 `tools.sh` profile 路径，权限为
0:0 / 0644，标签为 `vendor_configs_file`。固定管理器和 payload、依赖、init RC、
SELinux generator/bundle 均沿用现有版本；不会引入独立工具的 KSU 安装脚本。
来源配置的 `commit` 指代码版本，`payload_commit` 单独记录保留的资产来源版本。

当前已经应用旧杜比的 4.0.0.29 工程用新引擎只读重入，结果为零文件变化。
新旧真实输入配置均通过七入口和原参数保留验证；候选的 41 项 XML、发现、metadata
及策略回归通过。完整接入记录见 `research/dolby-compat-integration-20261116/RESULTS.md`。
上述验证不代表真机冷启动、DMS 调参或 EAC3/AC4 播放已经验收。
