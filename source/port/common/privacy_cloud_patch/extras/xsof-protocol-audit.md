# 历史 XSOF device_trust 签名协议复核

后续范围更新：用户明确只需手机管家本地 `SafetyDetectClient response success`。本版 XSOF v2 保留本地声明权限、请求格式与包名匹配，通过后直接回调空字符串/0；没有恢复下面讨论的 Trust/HAL 路径。以下是此前签名协议审计，不能替代本版实际回调实现说明。

审阅源：`E:/MIO/MI/product/priv-app/MIUISecurityCenter/MIUISecurityCenter.apk`（13.6.6-260928.0.1，40001366）与当前 MiTrustService 原包；仅静态读取。以下混淆符号是本次证据位置，不是自动补丁的固定定位键。

1. SecurityCenter `smali_classes4/ko/j.smali` 的 `p(String)String`（日志 `getAppStatus:`）读取**请求方应用**的包名、版本码及证书摘要，构成 `package_name`、`version_code`、`certificate_SHA256` JSON。这里没有可清零的“环境风险位”。未运行该代码或计算任何摘要。
2. 同类 `u(Lzn/a;)V` 将不同请求类型分发。device_trust 的普通分支调用上面的应用身份 JSON 构造器及 `r()[B`，后者提供原协议的两字节值 `ff 80`，再进入 `v(task,String,byte[],Lco/i;)V`。
3. `v` 对真实 Trust Binder 做存活检查，调用 `IMiTrustService.n8(String,byte[],String)String`。第三参数来自请求对象；返回非空且不含 `error_code` 时，原响应字符串原样传给任务回调、code=0。空响应和异常走原错误回调，不能用一个随意非空字符串证明成功语义。
4. MiTrustService `smali/com/xiaomi/trustservice/j.smali` 的实际原型为 `getTrustStatus(Ljava/lang/String;[BLjava/lang/String;)Ljava/lang/String;`。它校验调用进程包名、JSON 格式，初始化 mrm 服务，再调用 `vendor.xiaomi.hardware.mrm.IMrm.getStatusByAuth(byte[],byte[],byte[])`。JSON bytes、ASCII nonce 和原授权 bytes 传入 HAL；返回经状态解析后原样交回上层。
5. 当前 APK 证据没有给出 HAL 内部签名数据格式、设备状态来源和“正常结果”的合法生成分支。对 Java 层上面的应用身份 JSON 做改动，不能可靠改变 HAL 检测结果；伪造证书、授权值、nonce 或返回 JSON 也不满足原协议。
6. 用户给的旧版 dispatcher 示例，在当前版本将任务发给风险应用 manager（查询 Guard 的 risk-app 数据），与 device_trust 的 Trust 路径不同。截图改法不能作为当前环境正常化实现。

审计当时的 v1 `patch_xsof.py` 在七个专用 Binder API 更早返回原不可用码 `1013`，服务 `onCreate/onDestroy` 只保留 super，未启动采集线程或绑定 Trust。原 dispatcher 不可达。后续 v2 已把 device_trust 按本地检查通过后返回空串/0；其他 API 和事件截断保留。

签名链没有恢复。此前 Trust 指定环境方法返回原正常分支值 `4` 的修改属于独立的连续互联环境协议，继续保留，但不能与此硬件签名协议混同。本版按用户最终要求实现本地成功回调，没有生成硬件签名正文，也未修改 HAL/TEE。

这份历史审计只说明签名协议的证据边界。本地回调的实现与验证见 `feature-reviews/xsof-local-callback-audit.md`，不能用历史 v1 结论判断当前 v2 行为。
