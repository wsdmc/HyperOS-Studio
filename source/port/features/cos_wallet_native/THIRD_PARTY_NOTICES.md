# Third-party files / 第三方文件

根目录 MIT License 仅适用于本项目有权授权的自有源码与文档，不覆盖第三方作品。本项目与 OPPO、OnePlus、ColorOS、Xiaomi、UnionPay 等品牌无官方从属关系。

## ROM / wallet binaries

以下文件来自本项目现有工作副本或历史固化产物；并非由本仓库 Kotlin/Java 源码构建出来：

| 文件或组件 | 本地来源/用途 | 许可状态 |
| --- | --- | --- |
| `sources/lsp/oplus-fwk.jar` | 原 LSP 工程 `app/src/main/assets/oplus-fwk.jar`，按用户指定原样复用，供钱包加载 | 未在工作副本发现明确再分发许可；非 MIT |
| FinShellWallet | C17 FinShell 5.50.9 一次性适配后的 APK 与同版原生库 | 原权利人许可；未核实再分发条款；非 MIT |
| TasWallet | 同一固化包中的系统卡包 APK 与原生库 | 同上 |
| HeytapHTMS | 同一固化包中的业务组件 APK 与原生库 | 同上 |
| UPTsmService | 同一固化包中的银联组件 APK 与原生库 | 同上 |
| EidService | 同一固化包中的 eID 服务 APK | 同上 |

历史 APK 可能经过项目适配处理，不应被宣称为未经修改的官方原包。本次发布保留现有二进制字节，没有重新签名或还原。内嵌 SDK 和原生库可能分别受其他条款约束，原有包内通知保持不变。

本插件来源记录见 `sources/prepared/provenance.json`、`sources/FinShellWallet/provenance.json` 与 `sources/lsp/provenance.json`。未计算 MD5/SHA。上述二进制不是纯 MIT 内容。

## Build tooling and dependencies

- Gradle Wrapper：从原工程原样保留 wrapper 脚本及 JAR，保留其内嵌版权/许可通知。项目地址：https://github.com/gradle/gradle 。
- Xposed API 82：`de.robv.android.xposed:api:82`，仅 `compileOnly`，从原工程声明的 Maven 源解析；其 API 与运行框架遵循各自许可。项目地址：https://github.com/rovo89/XposedBridge 。
- Android Gradle Plugin、Kotlin、Foojay resolver 与 Android SDK：由构建工具下载或使用开发者本地安装，不包含在此仓库；各自的许可不受本项目 MIT 影响。

发布者应处理第三方权利或移除请求；使用者在再次分发或商业使用前应核实对应条款。这里的清单用于如实标识来源，不构成第三方授予的许可。
