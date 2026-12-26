# XSOF / Trust 静态证据收束（2026-11-15）

用户最新要求仅覆盖手机管家本地正常结果。本分支已停止扩大原生层研究和实施；没有修改 ROM、APK、原生库、插件、构建产物或手机。本目录保留只读反汇编工具和已经取得的证据，供区分本地业务响应与 TEE 证明使用。没有计算 MD5/SHA256，也没有创建原包或原生库副本。

## 手机管家与 Trust 的本地响应边界

审阅输入为现有原包解码树 `implementation/hyperprivacy-0.9.8-audit/nonime-integration/decoded/{security,trust}`。

- Security `smali_classes4/ko/j.smali` 的 `v(task,String,byte[],request)` 调用真实 Trust Binder。空正文返回原错误码 1001；包含 `error_code` 的正文进入错误映射；其余非空正文原样交给 `task.c(body,0)`。这里的 `0` 证明调用完成分支，不证明环境字段正常；此方法没有解析正常环境 JSON 的业务 schema。
- Trust `smali/com/xiaomi/trustservice/j.smali` 的 `getTrustStatus(String,[B,String)` 保留调用者包名检查和 JSON 格式检查，调用 `IMrm.getStatusByAuth(appJsonBytes,nonceAsciiBytes,originalSecondArg)`。HAL 返回的首字节非零时输出 `{"error_code":status}`；首字节零时将其余字节原样转成字符串返回。没有 Java 层的正常环境正文构造器。
- Security 的普通 `device_trust` 请求把 `ff 80` 作为上述第二参数。原生打包诊断称其长度为 `flagsLen`，没有在已审阅 HAL 中解析这两个字节。因此本报告称它为原始 flags，不推断为某种已知格式的鉴权令牌。
- Trust `smali/Y0/h.smali` 确实读取 `data.data` 中的 `unlock_l1`、`unlock_l2`、`root_l1`、`selinux_l1`、`fr_counter_l1` 等字符串，并有环境判定正常返回 `4`。但其调用链是连续互联的 `getStatusByCert` / `verifyStatusByCert` 与 `IMiDeviceStatusCallback`；既有 `patch_trust_environment.py` 已覆盖该判定。它不能作为 XSOF `getStatusByAuth` 正常正文 schema 的证据。

结论：本分支没有新增可确认的 XSOF 非签名正常正文 schema。任意非空 JSON 或把另一业务的风险应用结果跨类型传回，最多能满足此处回调的表面条件，不能由本证据确认其业务语义。手机管家本地风险业务的具体正常结果由并行客户端调查确认，本分支不新增假的 HAL 成功正文或恢复上传。

## 已确认的签名前 daemon 字段

只读输入：`E:/MIO/MI/odm/lib64/libmiriskmanager.so`（167272 字节）。证据见同目录 `status-chain.asm.txt` 和 `ta-command-chain.asm.txt`；下列地址仅为本次审阅位置，不能作为未来版本的固定补丁偏移。

`MiRiskManager::getStatusByAuth`（0x10a4c）把请求交给 `MiRiskManagerUtils::getStatus`（0x119cc），类型为 `0x9201`。共享函数先执行 `collectDaemonProp`（0x117bc），检查长度恰为 27，然后将 daemon 块与原应用 JSON、原 nonce、原 flags 一起打包给 `runCmd`。`getStatusByCert` 使用同一函数，类型为 `0x9102`。

每条 daemon 记录由 little-endian `uint32 length=5`、`uint8 tag`、little-endian `int32 value` 组成，共三条、27 字节。

| 块内记录起点 | tag | 实际来源和映射 | 已确认的正常输入值 |
| --- | --- | --- | --- |
| 0 | 0 | `ro.boot.verifiedbootstate`：`green`→0，`orange`→1，空→-1，其他→-2 | 0 |
| 9 | 3 | `access(/system/xbin/su,0)` / `access(/system/bin/su,0)`：任一成功→1，否则→0 | 0 |
| 18 | 2 | `/sys/fs/selinux/enforce`：前两字节为 `31 00`→1、`30 00`→0；其他可读值→-1，打开/读取失败→-2 | 1 |

SELinux 比较实际采用 16 位读取；不能把 `31 0a`（`1` 加换行）等其他字节也描述成已匹配。

传输请求头在偏移 0 写入类型、偏移 8 写入 64 位载荷长度，偏移 16 起依次为：应用 JSON 长度/正文、daemon 长度/27 字节、challenge 长度/正文、flags 长度/正文。载荷长度为 `43 + appLen + challengeLen + flagsLen`。`runCmd` 使用 `miriskm` TA，此状态路径还加载 `cardapp`；返回状态和正文沿原路径传回。

Java 参数不能覆盖这个独立采集、独立打包的 daemon 块。AIDL `MiRiskManager::updateProp`（0x10434）只记录 `update Fwk prop not support`，输出整数 1，返回 Binder OK；没有调用私有的属性更新函数。另有 `updateDaemonProp` → `updateDaemonUnlockProp(1)` 辅助路径，用命令 `0x8004` 发送 verified-boot 状态；其调用时机和 TA 内缓存作用没有继续研究。

## 证据的实际限制

三项正常输入值是 HAL 本地采集/打包语义，不能证明 TA 自身没有其他环境来源，也不能保证最终签名正文一定正常。TA 内部输出 schema、独立读取项和签名过程尚未获得证据。本地正常返回需求不需要把此研究扩大成原生库补丁；本次不修改上述共享函数，也不改普通鉴权、证书校验、nonce、错误返回或上传阻断。

本目录工具 `native_static.py` 使用 ELF 动态符号与 Capstone 做静态反汇编，不运行目标代码。PLT 符号解析已按本 ELF 的 24 字节项大小修正；字符串注释是辅助信息，以上关键语义复核了实际指令。未进行目标机运行验证。
