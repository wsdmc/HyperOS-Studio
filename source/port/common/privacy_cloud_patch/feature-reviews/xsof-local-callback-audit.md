# XSOF 本地回调审计与 v2 交付

审计日期：2026-11-15。静态输入为当前原版 SecurityCenter 13.6.6-260928.0.1、用户第 6 版同版本参考、已有 MiTrustService 解码结果。最终范围按用户补充收敛为手机管家 `device_trust` 的本地回调；Hunter 2025-05-29 帖子截图中 `SafetyDetectClient response success` 是用户提供的验收示例，括号数字不作为目标常量。本轮没有运行 Hunter 或手机。

## 实现结果

`patch_xsof.py` 的 XSOF profile 升为 VERSION 2，仍为 41 个 target，未新增重复 target。仅 `xsof_api_device_trust` 的输出与 v1 不同；其他 40 个 target 的原文、生成文本、action、identity 和 file 逐项相同。

device_trust 保留原 Binder 入口的纯本地检查：

1. `Binder.getCallingPid()` → 系统 SecurityManager 的 `getPackageNameByPid`。
2. 原 `ACCESS_XSOF` **声明检查**：PackageManager 查询该包 requestedPermissions；这里不是新增授权，也不宣称它等于 Android signature permission 的完整授权判定。
3. 原请求 JSON 解析，要求非空 `PACKAGE_NAME`、`APP_ID`、`APP_KEY`，并使用原 task-type 10 得到 device-trust 请求子类。
4. 原实际调用包名与 `PACKAGE_NAME` 相等检查。
5. 检查通过后通过原 safe callback helper 回调 `("", 0)`，立即返回。

缺少权限声明仍回调 `null,1017`；请求不完整、格式错误、子类不符或包名不一致仍回调 `null,1006`。Helper 原来的 null callback 判断与 `catch Exception` 保留，已失效 callback 只尝试一次。

入口 telemetry 调用及其成功日志构造块移除；包名检查通过后的原 Handler 获取/发送、请求 nonce/mode setter、task constructor、任务入队全部截断。没有恢复 `onCreate/onDestroy` 管理器或 HandlerThread，没有请求 Guard riskData，没有绑定 TrustService，没有调用云 app authorization。

签名材料、普通权限实现、请求 parser/helper 本身以及其错误分支均未修改。这里只移除 XSOF 原 dispatcher 后续的云应用鉴权路径，因为本地回调不再进入 dispatcher；并不生成 APP_KEY/APP_ID 授权记录，也不修改缓存、证书或签名验证。

结果是用户请求的本地 success callback 行为，不是硬件环境证明，空串没有伪装为带签名的 Trust JSON。第三方 consumer 若继续强制解析 device_trust 正文或验签，是否接受空串仍未证明。

## 第 6 版参考逐指令结论

`reference-decoded/安全服务_13.6.6-260928.0.1/smali_classes4/com/xiaomi/security/xsof/MiSafetyDetectService.smali` 的 `n(Object)V` 仅有：

```text
.locals 5
const/4 v2, 0x0
check-cast p1, Lzn/a;
invoke-virtual {p1}, Lzn/a;->b()Z
move-result v0
iget-object v0, p0, ...MiSafetyDetectService;->c:Lao/b;
invoke-virtual {v0, p1}, Lao/b;->b(Lzn/a;)V
return-void
```

取消标志返回值被覆盖，任务类型、频率和 dispatcher 的 app authentication 分支全部不执行，所有任务都交风险应用 manager。但参考 Binder 入口在 dispatcher 之前的权限声明与请求包名检查仍存在，因此 v2 保留这些入口检查更接近参考行为。

参考 `ao/b.c(task)` 与原版该方法全文一致：调用 `content://guard` 的 `getRiskAppData`，然后 `Bundle.getString("riskData", "")`，无论缺值还是异常后的空 Bundle 都以 code `0` 回调。它**不是**写死空串；Guard 若返回非空 riskData，参考会把该正文跨类型传出去。v2 用空串实现同参考缺值分支的本地 callback 成功，不启动 Guard。

确切方法正文与源行号保存在 `protocol-method-evidence.json`；`baseline-v1-plan.json` 保存原 41 target 的有限方法证据，不是 APK/全树备份。

## Trust/消费者证据边界

SecurityCenter `ko/j.v` 仅判定 Trust 返回非空且不含 `error_code`，随后原文 callback/code 0。它没有成功正文 parser 或验签。MiTrustService `getTrustStatus` 检查调用方与应用 JSON 后调用 `IMrm.getStatusByAuth`，剥离 status-first byte envelope 后原样返回。

MiTrustService 另一个 `getStatusByCert` → `verifyStatusByCert` 的连续互联协议确有 `data.unlock_l1/unlock_l2/root_l1/selinux_l1/fr_counter_l1/challenge` 和 `cert.hash/cert_chain`，本地 policy 的正常枚举是 `4`。它是独立协议，不能把该 schema 或 `4` 代入 XSOF Auth callback。

为定位具体 consumer，只读扫描同 ROM 的 415 APK、623 个根 classes*.dex、2,963,225,328 字节 DEX，未解包全树、未执行代码、未计算摘要。`rom-client-marker-scan.json` 记录全部匹配和两项非 ZIP 错误。MiPay、MIUISuperMarket、MIUIThemeManager 含 AIDL/client 标记；MIUIBrowser 仅含 dotted package 标记。该扫描只证明 marker 存在，尚未证明这些客户端的解析行为。任务按用户明确的 Hunter callback 范围收敛后，不以继续全 ROM 深挖阻塞实现。

## 定位与重放约束

生产文件为：

- `patch_xsof.py`：原完整 XSOF 41-target builder，device_trust 单项替换，VERSION 2。
- `xsof_local_success.py`：按 `xsof_device_trust`、原型 `String,String,int,callback`、AIDL callback/helper 关系定位，生成保留本地检查的代码。
- `xsof_local_success_reviewed_contract.json`：本地合同 VERSION 2，34 个已审角色的完整规范化方法合同；其中 entry 为 target，其余 33 个为 witnesses。

合同覆盖入口、safe callback、AIDL callback、直接调用的局部依赖，以及仍执行的 PID 包名 resolver、权限声明 reader、request parser/getter、七个 parser constructor 和 request base constructor。追加 Binder 实例/父 Stub 构造、Service 构造与 onBind、权限失败日志的原有静态属性读取链，并记录保留执行链 10 个 APK-local 类的初始化器存在/缺失与现有初始化器完整正文。规范化只允许元数据、标签名、`.locals/.registers` 等价及参数别名；局部寄存器、具体操作数、分支目的地、catch 范围和未证明的外部 member 引用不抹平。已证明角色的有限方法混淆名字允许一致重命名，未知相同原型 member 改名不会被当作等价。

所有字段引用、字段 owner、字段名、字段类型与声明保留完整字面标识。字段不按出现顺序匿名化，也不以同类型作为等价证据；因此字段改名或 owner/type 改动需复审。Binder 入口与权限函数使用的 outer-Service 字段必须与实例构造中从 p1 初始化的字段一致。type10 确定构造的请求子类，其虚方法包名 getter 必须解析到已审 base getter；新增 override 直接拒绝。

原入口 `.locals 5` 保留，生成代码仅使用其既有寄存器，不增减参数槽，不添加 wide/range 变形。其他六个 API 各自原 v1 callback-register 计算保留，包括 long 参数的模拟点击接口。

repeat 使用当前 body 与 witnesses 验证后，在内存重建原方法再跑完整 builder。fresh decoding 继续使用现有 `fresh_evidence`；不恢复旧 DEX 或写回旧代码。v1 state 与 v2 identity 不混用，已有 v1 交付需从审定 stock 新事务重建。

## 验证结果

`test-results.json`：36/36 通过，包括：

- 合法、权限失败、坏 JSON、缺字段、错包、null callback、dead callback 各分支；合法回调仅一次 `("",0)`。
- 成功方法没有 Handler、task、nonce/mode setter、telemetry、Guard、Trust、queue 或云调用。
- 原版应用、repeat 只读验证、无 sidecar 的 fresh evidence 重放。
- 未知 callee、相同原型换函数、改分支、操作数交换、权限 reader/resolver/parser 改体、遗漏/多重定位、state/v1/body/witness tamper 均拒绝且不写文件。
- 多 DEX 移动、标签和参数别名、API/helper/callback 一致混淆重命名。
- 原版 Apktool 3.0.3 对 26 个选定真实 smali 类装配并重新解码，全部 41 targets 和 witnesses 通过同 builder fresh 重放。
- 同类型新字段替换读取但构造不变、只替换构造初始化字段、整体字段重命名、请求子类新增 getter override、新增 parser class initializer、改动现有 initializer、onBind 新增副作用、patched 状态后新增 initializer，均拒绝。

`full-source-validation.json`：原版 33,002 类、209,448 方法，先在内存执行 security 6-target 和 onetrack 9-target 前序计划，再执行 XSOF v2；41-target 输出与直接 stock 计划完全一致，33 witnesses 与前序变更零重叠；v1/v2 唯一差异为 device_trust。

独立 reviewer 的修后有限复现覆盖 outer-Service field drift、请求 getter override、parser 新增 initializer、现有 Service initializer 新增副作用，以及未知同原型 framework callee。五项全部拒绝，结果由独立贡献 `contributions/xsof_web` 保存。修复加强的是输入契约与证据，生成的 device_trust 指令结果保持不变。旧审计草稿 state 的 23 witnesses 不能套用修后 state；最终交付需以冻结文件从原 stock 新事务构建。

这些为主机静态/有限指令模型证据，不是手机实测。原版文件、插件公共目录、构建事务、设备均由本子任务保持只读；写入仅在 `contributions/xsof_protocol`。

## 集成

父任务复制上述三个生产文件到 plugin；将新增 `.py` 和 `.json` 纳入 recipe 内容依赖。没有新 stage，原 `patch_xsof.make_plan` 与 `fresh_evidence.STAGES['security']` 关系不变。测试、fixture、prepare 脚本和本报告不是运行依赖；可按既有 evidence/review 目录规则携带。
