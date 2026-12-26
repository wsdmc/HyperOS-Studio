# 统一合并 vendor SELinux 策略

## 改动分区

| 分区 | 改动 |
| --- | --- |
| `vendor` | 合并原包 vendor SELinux 文件、normal/debug CIL、file/property/service contexts 及 vendor metadata contexts。 |
| `odm` | 更新 precompiled file/property/service contexts 与 ODM metadata，并删除 stale precompiled policy 及其 metadata。 |

`mi_vendor`、`system` 与 `system_ext` 只提供策略输入和 ABI 校验依据，不会被本模块写入。

## 模块说明

这是 SELinux 的下游统一落盘入口。模块通过 `common/selinux_merge` 合并原包 vendor 策略；版本或 ABI 不兼容时，只导入底包原生类型可以承载的 contexts。随后统一加入本模块基于当前一加 15 DSU AVC、服务拒绝和 Enforcing 热补丁复测整理的受控规则，以及已启用模块提供的策略片段与完整 SELinux bundle。

当前可选输入包括：

- 已安装的 `features/oplus_displayfeature_bridge` 服务及其策略片段。
- `common/fix_mi_account` 完整交付的 mtd 策略与 contexts bundle。
- `features/fix_nci_nfc` 验证过 NXP HAL 契约后交付的 ANR signal、NFC 属性策略与 contexts bundle。
- `features/oplus_displayfeature_bridge` 交付的 RGB/色温属性 contexts bundle。
- `features/fix_oplus_double_tap_wake` 完整交付的 TouchFeature bridge bundle。
- `features/fix_ultrasonic_fingerprint` 交付的 FOD 与实机 AVC 指纹属性策略及 contexts bundle。
- `features/oplus_millet_core_bridge` 交付的 Millet netlink 补充规则。
- `common/fix_oplus_avc` 交付的实际 reserve 块节点 context，以及由 Enforcing 启动 AVC 证明所需的 ueventd 精确创建规则。
- `common/coloros_display` 交付的 ColorOS 显示属性 contexts，以及 dmesg 证明所需的 CWB、显示 debug 和视频 dump 精确权限。
- `common/fix_oplus_avc` 交付的 DSU `dmesg.log` 精确 Binder/zygote/property setter 规则；其中 `crash_dump -> init` 的 `ptrace` 拒绝因目标平台 `neverallow` 明确不导入。

bundle 注册表只声明可消费模块；目录和清单必须使用安全相对路径，并在解析后仍位于当前 `port` 与对应 bundle 目录内。只有 requirement 完整满足时才会启用。半套 requirement、未知 contexts 目标、缺失类型、同一逻辑目标内跨 bundle 的重复 key（转义形式视为同一 key）、非幂等结果或 normal/debug 结果不一致都会在落盘前失败。业务策略归各模块所有，不会下沉到通用 merger。

contexts 类型可由最终 vendor CIL、目标 `plat_pub_versioned.cil` 或平台 CIL 提供；统一入口只复用完整 split policy 中已存在的公共类型，不会为了通过校验重复声明平台类型。

模块还会精确重标 MI-SF/DFPS 的 `vendor_display_prop` contexts，保留 qguard/BSG 标签处理，并同步 vendor/ODM 早期 contexts。删除 ODM 中旧 `precompiled_sepolicy*` 会迫使 init 基于当前 split CIL 重新编译完整策略。

当前 normal/debug 完整 split CIL 已按 Android 16 init 的开机参数静态编译通过；NFC 候选相对各自基线均只新增一条 signal allow，二次合并字节一致。额外启用 neverallow 的基线/候选对照只命中移植前已经存在的跨分区冲突，加入 NFC 片段前后的规范化诊断完全一致，也未命中账号或 TouchFeature bridge 新类型。账号、TouchFeature bridge 等新增独立域是否实际进入仍须在下一次 DSU 冷启动复核，不能仅凭静态合并结果视为实机确认。

## 执行顺序

应先安装会提供策略或 bundle 的业务模块，再执行统一入口：

```bash
bash port_main.sh common/fix_mi_account \
  features/fix_nci_nfc \
  features/oplus_displayfeature_bridge \
  features/fix_oplus_double_tap_wake \
  features/fix_ultrasonic_fingerprint \
  common/coloros_display \
  common/fix_vendor_avc
```

只传入实际适用于目标设备的业务模块。

## OnePlus 13 当前正式版

ODM file contexts 使用 split 路径 odm_file_contexts。底包缺少该文件时，复用 `tools/runtime_file_contexts.py` 从框架解析的当前 ODM metadata 生成非空 runtime contexts，并同步新文件 root/root 0644 的 fsconfig 与当前 SELinux 目录标签；现存文件保持原内容，缺少有效 metadata 或不安全链接仍失败。bundle 按真实已安装 requirement 选择，未安装或半套一加15专属模块不启用，其既有 CIL 不删除。merge-vendor/merge-policy/normalize-contexts沿用上游入口并补齐合法累加属性与exact/prefix重跑语义；一加15证据规则的符号前提须由当前策略满足。

本底包 vendor ABI202404（genfs 标记缺失，系统默认202404），小米 ABI202604。显式使用 --contexts-only，直接复用上游 existing-type contexts fallback；不伪造或改写版本标记。完整 CIL 三来源合并由后续 Maga 原软件处理。

完整重跑兼容：保留Maga既有多段属性表达式，跨来源base_typeattr仍检查ABI。属性按名称和exact/prefix分别处理，保留值类型。更具体的小米原生属性标签（例如sf_dynamic_log_prop）仅在split CIL证明类型与三个显示消费者的读取权限存在时保留，否则仍报告冲突；不为通过检查添加allow。

property bundle 的 merge、片段 validate、应用结果 verify 和跨 bundle ownership 统一复用 `selinux_merge.context_key/context_value`：选择器为属性名与 `exact/prefix`，省略匹配方式等价于 `prefix`；标签与属性值类型独立比较。同名 `prefix` 与 `exact` 可共存，bundle 只覆盖相同选择器；同一选择器跨 bundle 重复、目标重复冲突、类型缺声明、标签或值类型不一致仍失败。vendor 与 ODM 两个临时 property 输出在安装前执行严格检查，安装后再检查。

2026-11-09 r11 重跑失败原因：ODM 的 `persist.radio.oplus.qcrild_start` 同时包含 `radio_prop` 隐式 prefix 和 `radio_control_prop exact int`，后者由此前 Maga 来源合并保留。属性合并正确保留两种选择器，旧 verify 却仅按属性名计数并要求两字段，从而误报“未唯一应用”。已修正校验及相关片段预校验、ownership 判键；保留 exact 的标签与 int 类型。临时测试及当前 vendor/ODM 各六个 property bundle 的内存合并、验证和幂等检查通过，尚不代表最终流程或真机已验证。

2026-11-05 联合验证修正：file contexts 比较使用归一后的路径与独立的标签/文件类型字段；同标签仅转义写法不同的条目在原生区、已有托管块和新增来源之间统一去重，保留选中条目的原始表达及注释。目标自身同路径不同标签或文件类型仍失败；来源冲突仍记录并保留目标。property contexts 的隐式 prefix 与显式 prefix 同义，exact/prefix 及属性值类型继续分别校验。

2026-11-05 真冲突证据归一：reconcile_file_contexts.py 仅处理具体 vendor/odm 路径的重复不同标签。存在文件必须由当前打包 metadata 与当前底包唯一标签共同确认；失效条目仅在工程和当前底包均无文件、工程无打包条目且底包唯一标签属于当前候选时统一。未证实、底包歧义、metadata矛盾、宽正则及路径/符号链接越界仍失败，不裁剪allow或服务。SELINUX_CONTEXT_BASE_ROOT由机型组合入口指定当前底包，common不写机型绝对路径。预处理只操作临时SELinux候选，通过全部原校验后再统一提交，并记录原冲突、选中表达和证据理由。

归一报告直接保存在 OP13_RUNTIME_RECORD_DIR/selinux-context-reconciliation.json；没有运行记录目录时保存在工程 config/selinux-context-reconciliation.json。报告不属于策略合并输出，也不进入临时清理列表，成功及拒绝冲突时均保留。
