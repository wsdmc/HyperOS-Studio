# 隐私与安全中心功能自动补丁 0.5.1

当前配方为 **recipe 11**，默认扫描 13 个 profile；其中 7 个保留正向修复，6 个仅用于撤回既有新增补丁。选择性撤回范围见 [SCOPE-0.5.1.md](SCOPE-0.5.1.md)。插件从当前 APK 全部 DEX 重新定位经审阅的专用分支，沿用原移植脚本的回编译与签名材料流程。缺失、歧义或未支持的行为变化停止该包，不用旧 DEX 覆盖新版本。

本轮保留 0.4.0 隐私补丁和已接入的安全中心功能，选择性撤回其余 Hyper 0.9.8 新增项；安全中心范围见 [SECURITY-FEATURES-0.5.0.md](SECURITY-FEATURES-0.5.0.md)。最终 APK 构建、重新解包核验与 ZIP 验证以实际接入报告和 verification 清单为准。旧发行或子代理测试不证明本次产物已通过，也不构成真机、零上传或省电结论。

## 接入与运行

将本目录整体放入移植脚本的 `common/privacy_cloud_patch/`。在 mi_ext 合并、其他目标 APK 修改完成并提交事务之后，打包分区之前运行。每个目标仍须满足本配方完整语义条件，不保证任意第三方补丁都可叠加。

在 Debian / Linux 移植脚本根目录执行，替换示例绝对路径：

```bash
PRIVACY_PATCH_RECORD=/absolute/path/out/privacy-record-05 \
bash port_main.sh --project-dir /absolute/path/project common/privacy_cloud_patch
```

`apply.sh` 由 `port_main.sh` 加载，不单独执行。它先准备并验证所有候选，再通过原工具替换**指定项目工作树**；`--install` 在这里指安装到项目，不是刷手机。只希望构建候选时直接运行 `build_project.py` 并省略 `--install`：

```bash
python3 common/privacy_cloud_patch/build_project.py \
  --project /absolute/path/project --port /absolute/path/port-script \
  --record /absolute/path/out/privacy-record-05 \
  --apktool /absolute/path/apktool_3.0.3.jar \
  --zipalign /absolute/path/zipalign --fresh-decode
```

`PRIVACY_PATCH_RECORD` 必须在项目树之外；每个项目使用独立记录。默认目录是解析后项目目录的同级 `.<项目名>-privacy-cloud-record`，不随总入口的时间戳变化。`PRIVACY_PATCH_PROFILES` 可指定逗号分隔子集；默认值为：

```text
guard,security,systemhelper,analytics,msa,installer,trust,misight,market,aicr,wmsvc,hypercomm,registration
```

依赖原仓库 `tools/tools.sh`、`tools/apk_patcher.sh`、`tools/toolchain.sh`、`tools/apk_signing_block.py`，以及 Java、Python 3.10+、Apktool、zipalign、zip/unzip 与 GNU 文件工具。使用原 Apktool 3.0.3 JAR/zipalign 路径，不修改共享 `local.properties`；Linux Java 不能直接使用 Windows 盘符路径。

## 13 个 profile 与保留边界

| profile | 包名 | 修改范围 |
|---|---|---|
| guard | `com.miui.guardprovider` | 既有 AI 云采集/判定、应用信息与样本/报告、查杀/规则、OneTrack 与专用历史缓存截断 |
| security | `com.miui.securitycenter` | 既有 XSOF、相关本地事件新写入、扫描调度/规则、分类/风险/SIGN 上传，以及原结果与界面完成语义修复 |
| systemhelper | `com.mobiletools.systemhelper` | 运营商专用初始化、监听、调度、采集、历史补发和 HTTP/HTTPS 发送 |
| analytics | `com.miui.analytics` | 原三类事件规则，叠加 13 个明确来源包的入口/队列过滤与指定 Wi-Fi 事件过滤 |
| msa | `com.miui.systemAdSolution` | 保留原 14 项广告请求与 OneTrack；恢复新增 3 个开屏 Intent 入口 |
| installer | `com.miui.packageinstaller` | 保留原 13 项安装专用截断；撤回新增 8 项 selected OneTrack；PUI 不适用 |
| trust | `com.xiaomi.trustservice` | 单独授权的一个环境判定方法返回正常值 `4`，另有 7 个专用 reporter 截断点 |
| misight | `com.miui.misightservice` | 仅撤回本插件拥有的新增方法；无证据的新原包保持原样 |
| market | `com.xiaomi.market` | 仅撤回本插件拥有的新增方法；无证据的新原包保持原样 |
| aicr | `com.xiaomi.aicr` | 仅撤回本插件拥有的新增方法；无证据的新原包保持原样 |
| wmsvc | `com.miui.wmsvc` | 仅撤回本插件拥有的新增方法；无证据的新原包保持原样 |
| hypercomm | `com.xiaomi.hypercomm` | 仅撤回本插件拥有的新增方法；无证据的新原包保持原样 |
| registration | `com.xiaomi.registration` | 仅撤回本插件拥有的新增方法；无证据的新原包保持原样 |

方法数以每次 `patch-result.json` 为准；表内数量只描述当前经审阅变体，不能用于推定任意新版完全覆盖。

四款输入法 `com.baidu.input_mi`、`com.sohu.inputmethod.sogou.xiaomi`、`com.iflytek.inputmethod.miui`、`com.xiaomi.type` 全部排除：不修改它们的 APK，也不新增它们的 Analytics 来源过滤。以前已授权的全来源 `onetrack_installed_app`、`onetrack_usage`、`onetrack_app_stat` 规则继续生效。

Registration 在 recipe 11 中只恢复本插件新增的联网自注册方法；不删除 APK，不修改普通短信或卫星注册。Analytics 仍完整保留包括该来源在内的入口与队列过滤，不能描述为所有组件统计全部恢复。

Trust 的正常返回 `4` 不代表真实设备安全状态已被认证。证书验证、硬件状态获取和普通连续互联保持原逻辑；7 个 reporter 方法另外阻断线程、计时记录、组包和上报。

MSA 三个新开屏 Intent 入口在 recipe 11 中恢复；旧 14 个专用请求和 OneTrack 继续截断。其余六个新增 profile 的 APK 方法恢复原逻辑，但 Analytics 对它们的来源防线按用户要求仍保留。

此前用户已选择停止本地病毒查杀、病毒库/相关规则及反诈本地事件的新记录。必要回调沿用原不可用、失败或取消语义，不伪造 clean。旧库、缓存、表结构不清除；普通电话、截图/录屏/共享、隐私遮挡、AppOps/权限、SIM/账号与紧急定位不作全局删除。保留的原维护仍可能改变数据，不能理解成数据库永不变化。

本轮用户另外明确要求手机管家 `device_trust` 本地返回成功：XSOF v2 仅将此 Binder API 改为本地权限、请求解析与包名匹配通过后，经原安全回调返回 `"" / 0`，对齐所提供截图的 `response success`；不恢复 Guard/Trust 查询、采集或云鉴权。其余六个 XSOF API 保持不可用回调。这不是签名环境证明，要求完整正文的客户端仍可能拒绝；当前 Hunter 显示未做真机观察。

## 包身份、MiSight 与安装器

路径只是发现提示，以 APK Manifest 包名决定 profile。当前 ROM 有 12 个不同支持包、13 个 APK 变体：MiSight 有两版；installer 不适用。

MiSight CN 是 `product/app/MiSightServiceCn/MiSightServiceCn.apk`，另版是 `system_ext/app/MiSightService/MiSightService.apk`，两者均为 `com.miui.misightservice`，当前原包本身同时包含两者。插件仅允许这一已审双路径组合，各自从当前输入构建，使用 profile 与相对路径组成的独立事务、日志和缓存键，全部通过后串行发布；不删除或任选其中一版。不符合已审组合的重复包仍拒绝。KSU 历史交付的单版本布局不决定原生 ROM 的布局。

本 ROM 的 `product/priv-app/MIUIPackageInstaller/MIUIPackageInstaller.apk` 实际为 `com.android.packageinstaller`（17 / 37），不是旧小米安装器，必须跳过。旧 `com.miui.packageinstaller` SDK 契约只证明对应旧来源变体；不允许以文件名相同为由套用。

PUIInstaller 即使改成 `com.miui.packageinstaller`，其 Manifest application `com.panl.installer.InstallerApp` 仍被 `build_project.py` 明确排除。它有自己的源码/安装逻辑，不应用小米安装器补丁。仅从包名不能推出代码相同。

## recipe 11、当前证据与升级/撤回

采用类似 DexKit 的多条件全 DEX 定位，但不调用 DexKit 原生库。字符串、原型、实例/静态、接口、调用者、任务创建、分支和返回值消费者共同约束；新阶段再比较完整经审阅指令契约。保留真实寄存器/宽值/invoke-range 参数关系；只接受已定义的等价表示和有限方法符号变化。电池/界面与 XSOF 不自动泛化字段名、所属类和类型，避免将未初始化或用途不同的同型字段当作原字段。未支持的字段重命名、编译优化和已审依赖变化要求复审，不保证未来 ROM 自动通用。

每个被处理方法单独记录 `before` / `after` 与必要见证，不用整个旧类/DEX恢复新输入。当前方法必须与其记录的结果相符，再只在内存恢复原方法、重算该阶段计划，并与记录比较；实际文件保留当前代码。单个方法已经与预期结果相同，或某个规则审定无需变化，都不能作为跳过整包其他阶段的依据。状态、配方或 MAX 版本都不是代码已经正确修改的证明。

成功的 APK 携带无执行行为的 `org.oneplus13.port.privacy.VerifiedMethodEvidenceV1` 数据类，存放压缩分片的方法证据。载体没有构造器、方法、组件注册或初始化逻辑，写入已有 DEX；不新增可执行服务。重新解包后核验包名、profile、阶段集合/顺序、各 stage 版本及全部当前目标/见证，再运行完整语义重放。`--fresh-decode` 可要求重新解码当前 APK；证据相同则不靠重复回写制造变化。

旧配方不能视为完整结果。`privacy_recipe_upgrade.py` 保留已审的 Security 9 阶段与 Analytics 2 阶段升级：先验证旧目标和见证，再在内存重放原语义，生成缺少的保留阶段；Security 的旧 XSOF 41 方法中只允许已授权 device_trust 输出变化，其余 40 个输出须保持。全套新证据通过后才写当前解码会话，不恢复旧 DEX/旧类。未知阶段、版本或同方法冲突停止。battery stage 已升为 2；已带旧 0.5.0 battery stage 1 的输入目前明确拒绝，不能删证据绕过。

`selective_withdrawal.py` 只认证已审的旧完整阶段并恢复被撤回方法；MSA/Installer 的原保留阶段不升级到被撤回阶段。纯撤回 profile 无本插件证据时完全不写 APK；已撤回输入须验证数据类中明确 withdrawal 策略及每个恢复方法，不能凭空 stages 跳过。旧正向模块仍在包内仅用于语义认证。详细限制见 [SCOPE-0.5.1.md](SCOPE-0.5.1.md)。

Analytics 已审旧版本的 26 个方法逐一验证后，精确扩展四个队列 SQL 的过滤谓词并添加 6 个来源入口目标。旧三个事件过滤保持，加入已选非输入法来源及 Wi-Fi 事件过滤；不通过忽略 action、notes 或方法差异来接受旧证据。实际匹配以当前输入为准。

项目与记录目录分别持锁，同一项目换记录目录也不能并行发布。配方源码、契约全文与输入/候选变化会使旧缓存失效；当前配方绑定 recipe 11。旧单 profile 缓存只迁移到其记录的确切相对路径，不传播到另一 MiSight。缺包报告后跳过，全缺退出；未知重复包、目标损坏、危险链接、未完成 APK session 或输入漂移会拒绝。发布前后复查所有目标；外部修改者仍须遵守串行工作约定。无关日志修复只有不影响目标/见证时才可共存。

## 原构建与签名材料流程

```text
apk_patcher_open
→ patch_decoded.py（当次语义计划 + 方法证据）
→ 再次 patch_decoded.py（核验/重放）
→ apk_patcher_record_entry（实际变更 DEX / Manifest）
→ apk_patcher_finalize
→ verify_candidate.py
```

解码、回编译、精确条目回写、zipalign、原 META-INF 保留与 Signing Block 回插均沿用上游工具。项目替换通过原 `replace_file_if_different` 保留约定属性，不替换共享脚本。修改 APK 低位 `versionCode=2147483647`，保留 versionName 与原有 versionCodeMajor；不能保证阻止 OTA、强制安装或更高 major。

**保留原证书/签名材料不等于修改后的 APK 通过原厂密码学验签。** 不重签、不换证书、不新增签名绕过；记录保留 `stock_signature_valid=false`、`runtime_verified=false`。能否加载依赖目标 ROM 既有环境，须通过实际设备观察另行确认。

只处理该 APK 同名 `.fsv_meta`、`.prof/.bprof` 及其 verity 文件，以及该 APK 私有 `oat/` 下各架构、base/多 DEX 命名的编译文件。准备时固定路径与 stat 清单，发布和逐文件删除前复查；变化、链接或 metadata 缺失停止。通过原 `remove_path_if_exists`、contexts/fsconfig 路径接口及 `remove_part_metadata_prefix` 同步清单，不删除整个 OAT 目录或其他 APK。stat 与删除之间仍有操作系统时序窗口，不保证抵抗不合作的外部并发写入。

每次新候选回编后重新解包成品，比较当前输入全部原类、非目标方法、声明、DEX 归属，并将所有成品方法与已验证会话输出比对；随后重放成品内完整方法证据。未知方法、异常处理、声明和新增类变化均停止。此为静态核验，不替代 ART 或真机功能测试。

无需 ROM 输入的可移植检查为 `tests/test_project_review.py`、`tests/test_class_preservation.py`、`tests/test_recipe_migration.py`。`tests/test_security_battery_ui.py` 是真实 ROM 样本测试，须通过 `PRIVACY_BATTERY_FIXTURE` 显式提供经审阅的 29 类原始解码样本；缺样本时明确报告 skipped，不能计入通过数量。Java 读取测试由 `build_helpers.ps1` 编译运行，硬件单位契约见上述一加 13 说明。

SystemHelper 位于 mi_ext 时应先走原 merge_mi_ext；合并后目标是 `/system/priv-app/com.mobiletools.systemhelper/com.mobiletools.systemhelper.apk`。不要把源目录层级照搬成错误的 `system/mi_ext/system/...`。KSU 载荷用 `system/priv-app/...`。

所有候选准备后才替换项目，但逐包替换不是多文件原子事务；中途 I/O 失败可能已有部分完成，结果记录在 `install-failure.json`。事务的 `original.archive` 仅为原流程构建基准，不另建全树快照、回滚 IMG 或额外原包备份；不计算 MD5/SHA256 摘要。

## 验证范围与 KSU 交付

`verify_candidate.py` 核对真实包名、MAX 版本、Manifest 非版本字段、原 Signing Block 和未声明修改的 ZIP 条目字节，并要求声明变化的 DEX 实际变化。最终 APK 重新解包后的 fresh replay 核验所有目标方法、见证与生成 helper。这两项本身不证明其余 DEX 方法完全不变；本轮安全中心交付另由隔离构建的 `review_changed_classes.py` 对全部原有类、声明和非目标方法作比较，最终结果列入交付说明。当前验收不证明反射/native/动态代码全部覆盖。

旧 0.5.0 的 KSU 交付沿用用户已有 Mountify，纯 `module.prop` + `system/` APK 载荷，不加安装/启动版本、来源或挂载检测，不加 post-fs-data、post-mount、service 或 action 脚本。CN/system_ext 两个 MiSight 主模块各只选一版、各 12 APK；插件自身不修改 hosts。Mountify v2.0.5 源码会跳过含 `system/etc/hosts` 的整个模块，因此已批准的 `detection-aigc.engine.miui.com` 单域名规则由 `extras/optional-ai-hosts-fragment.txt` 独立提供，不放 APK 模块，不批量封混合用途服务。

源码 ZIP 与差异用于叠加到现有 `common/privacy_cloud_patch` 目录；运行依赖齐全，共享目录已有旧测试文件不在本次 ZIP 中，也不由差异删除。它不是要求清空旧目录后替换的文件镜像。

当前最终文件名、每包构建/版本/签名材料、fresh replay 和模块成员结果由随交付的 `INTEGRATION-NOTES.md` / 最终清单填写。本说明描述源码行为；每次实际项目写入与静态验证以对应接入报告为准，`apply.sh` 按参数写入指定项目。没有本轮真机运行、耗电测量或长期网络抓包结论。

历史 0.3.0 说明见 [RELEASE-0.3.0.md](RELEASE-0.3.0.md)，旧构建材料见 [evidence](evidence/)。其中旧方法数、测试或设备观察仅对应各自制品，不作为 0.5.0 新包已通过的证据。完整差异、保留边界和分项审阅随交付的集成说明提供。

## 来源与许可

依据用户提供的 Hyper 隐私卫士 0.9.8 差异与当前 APK 调用链审阅；不把社区传言当作本机已上传或每次通话必定录屏的证据，也不把未知仓库冒充该 APK 的确定源码。

原移植流程来源：<https://github.com/yangFenTuoZi/OnePlus15-Port-Script>；本地使用 OnePlus13-Port-Script 派生树。`vendor/apk_signing_block.py` 是原工具副本供只读验证，实际回插使用原仓库。许可见 [vendor/UPSTREAM-LICENSE.txt](vendor/UPSTREAM-LICENSE.txt)：禁止直接商业盈利，引用保留来源。本交付不是上游官方发布。

电池显示 helper 的修改源码、四个 smali 模板、构建脚本及 OP13HyperOSFix 的 AGPL-3.0 许可随包提供，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。三组新增功能的审阅与测试边界见 [feature-reviews](feature-reviews/)；测试所用的有限原包片段保留在隔离贡献目录，不随插件分发。
