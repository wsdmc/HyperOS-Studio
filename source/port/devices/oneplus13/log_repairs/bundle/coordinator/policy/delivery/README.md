# logd 属性读取规则交付

只交规则与既有框架接口，不在日志修复入口直接写最终 CIL 或单独编译。

`sepolicy.rule` 供现有 Maga `ExtraRules` 的额外规则入口读取，格式为 Magisk 风格的一行 allow；实际接口是合并请求的 `extra` 文件路径、`format: "auto"`。已有额外规则来源应继续保留，不能用本单条文件替换整个原额外规则集。等价的 `logd-bluetooth-prop.cil` 供自动移植脚本的 SELinux bundle 读取。权限仅 `logd → bluetooth_prop:file { getattr map open read }`，不新增 permissive、标签、类型或其它进程授权。

当前框架已在 `devices/oneplus13/scheduler_native/policy/postboot-audit.cil` 提供同一规则；该 provider 已注册到 `common/fix_vendor_avc/config/selinux_bundles.tsv`。保留现有 provider 时直接由统一流程合入，不需要再注册一份同规则。当前设备是否已加载相应最终策略，仍需真机核实。

若未来组合没有启用 scheduler provider，可把本 delivery 内容作为独立策略资源目录，利用现有 `config/selinux_bundle.tsv` 静态 `policy` 记录接入 `common/fix_vendor_avc`。该 manifest 声明当前 `system/system/bin/logd` 为 require，符合现有 loader 的启用条件；`policy` 行消费的是 CIL，不是 Magisk rule 文本。资源目录需要由现有 registry 显式登记，单独放入 `.rule` 不会自动加载。此处只交付资源，不改共享 registry、entry.py 或生产文件。最终仍由现有 `policy_merge.py → Maga → 小米 secilc` 统一处理，ABI 适配与去重由它们负责。

同一 CIL 授权已在 `../builds/current-01/result.json` 的当前 normal/debug 策略通过实际编译，原 allow/allowx/permissive 保留。实际沿用原流程 `-N`，没有执行 neverallow 检查。规则文本另用当前框架的 `ExtraRules` 解析器验证与 CIL 等价，bundle 用当前 `tools.sh` 加载验证；结果见 `../evidence/rule-delivery.json`。

这只是规则交付和离线输入验证，不代表已刷入或已消除手机 AVC/CPU 占用。
