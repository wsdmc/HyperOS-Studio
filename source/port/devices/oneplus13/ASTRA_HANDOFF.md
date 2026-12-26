# 独立 Astra XHIGH 大任务交接

用户明确要求你作为**真正独立会话 gpt-6-astra，xhigh**自主执行本任务，创建后主会话不监督你。先读 E:\MIO\AGENTS.md 和 /root/oneplus13-hyperos4-work/port/AGENTS.md，然后读 port/devices/oneplus13/README.md、FIXES.md、SELINUX_MERGE.md。更早指令有冲突，以用户最新要求和本文为准。

## 环境与当前工程

优先Debian WSL：`wsl.exe -d Debian -u root --exec ...`。W=`E:\MIO\OnePlus13-HyperOS4-work`；R=`/root/oneplus13-hyperos4-work`；修改脚本R/port（没有.git），工程R/project。自动化已收进W/automation/OnePlus13-Port-Script，旁边tar.gz保Linux属性；R/port为可执行权威工作目录。

ROM已经解包和拼接。OnePlus13 C17 `PJZ110_17.0.0.103(CN01)` sun/SM8750内核6.6 vendorABI202404为vendor/odm主体；Xiaomi18 Pro Max madrid/M154FF `OS4.0.27.0.XEOCNXM` Android17 SDK37为system/system_ext/product主体。**system两层，所有系统修改落project/system/system/...。** 输入目录只读。

保持五分区身份跟小米，ODM无PJZ110；硬件参数跟一加13。两面板ID4630946756802996883和4630946983774026899同亮度XML。全局UI两档DPI按OS3：2K640/1080p480，MIUI density_v2=600，vendor1440备用560；指纹物理基准1440x3168、中心720/2353、尺寸221。保留现有已确认正确overlay，其状态栏padding按OS3 70px。

完整runtime五EROFS IMG已经实际打包并更新过停用DSU；UI delta尚未写手机。TEE独立会话新exec标签vendor/odm delta已经打包在out/..._20261103_tee/images，未写手机。不要把旧runtime vendor/odm当新标签包。

**当前ROM仍可能含历史错误LHDC、一加15指纹动画/震动DEX/APEX补丁。自动化调用已正确删除，但包内旧patch没有撤销。** 新功能涉及相同载体时从小米官方文件开始，按仓库流程重放正确修改，避免叠在坏DEX上。

用户已保存回滚，今后不自动保存回滚IMG、全工作树快照或额外旧文件备份；必需source assets不是回滚备份。减少无意义检查；禁止MD5/SHA、重复ls/stat存在检查、重复旧APK审计、IMG读回/挂载/解码校验。保留必要构建错误、精确语义/metadata验证、日志和真实退出码。不要擅自重启/写主系统/DSU userdata；有两台手机，ADB固定serial3B1F4UE5MS13HQRR，设备可能已回主系统，先辨别DSU。已有授权可读原系统和停用DSU更新，不重复问。

APK/JAR严格按 https://github.com/yangFenTuoZi/OnePlus15-Port-Script 的Apktool、ZIP目标条目、zipalign和原Signing Block处理，**不重签**。上游commit dc3e1f63484a75b98c2eed56078913ba4b6e0c87。不要加载6.12/6.18 KO到6.6，不改boot/init_boot/vendor_boot/TZ/DLKM；真需要6.6 KO放system内层独立路径并init insmod。

## 你要完成的大活：非LSP，ROM内置，自动patch模块

先检索并读真实仓库 https://github.com/Maga-King/COS-OS4-Device-Params-LSPosed ，尽量离线分析本地ROM，再参考公开教程/工具。所有功能融合到ROM内置组件，做成一键移植脚本的模块，**不是Magisk模块，也不依赖LSPosed**。可以用REA逆向；先发现可用工具，不编造仓库、命令或接口。以下全部逐项推进并实际构建变化IMG：

1. 低功耗双击亮屏，包含AOD防误触，听系统开关。
2. 显示更多通知设置项，包括通知管理0–6图标。
3. 指纹动画与速启，重新正确适配，不能复用旧一加15坏patch。
4. 移动、口袋、抬起、步数传感器。
5. 三段式静音。
6. LHDC V5，真正重新适配；旧补丁调用已删除，ROM残留必须处理。
7. LTPO恢复：**之前1Hz改回60Hz，避免偏色**。智能最高120，手动选哪个就是哪个，不套旧C16复杂游戏锁60策略。
8. 充电与电池：**不要抄HOOK手机管家安全服务的电池显示部分**，那是当时没battery overlay，现在已有原power_profile。快充识别显示、小数点等需要抄；优先REA逆向MiCharge HAL/Oplus Charge HAL，做HAL兼容。
9. 澎湃震动增强：逆向小米震动和一加HAL，研究用户LSP模块的震动补全与精调，尽量HAL实现。保留开启linear的prop/rc；不能沿用旧强制动画/OP15映射。
10. 支付宝指纹。
11. 云备份修复；换机官方新版已修，暂不做换机。
12. AOD一二段亮度衔接：用户记得源码有但README没写，要查源码完整覆盖。

**PATCH必须为未来ROM变化准备**：按类/方法/调用/命名资源语义与能力检测定位，不写死DEX号、字节偏移或小米18机型；对版本差异实际适配，不加无用安全限制/重复校验。每项留编号、现象/证据、分区文件、方案/命令patch、验证结果、撤销精确修改方法与状态。源策略、固件、工具、overlay等必需输入记得放自动化目录，不能依赖散落Downloads路径。

最终交付变化分区EROFS IMG；用户取消super和刷机包，只要IMG。构建满可用线程，真实命令exit/日志/manifest；未完成明确阻塞，不用长报告冒充功能。你可以分阶段构建，不能只给计划停下。

## 自动化已接入与剩余

统一entry.py apply/pack/inventory：base/display/services/runtime/upstream-policy/policy。默认runtime→policy；--references加上游AVC和原Maga完整来源合并。sources中已放小米/C17/旧C16/DNA策略（包括ABI mappings）、两rule（伴生精确排除7KSU）、账号prepared62文件/私有ABI计划、OS3属性和padding参考、一加power_profile、wrapper、feature等。policy_tools带Maga与小米secilc，host_tools带Apktool/zipalign；从新原包拼接脚本assemble_baseline.py，不能直接跑OP15_port.sh硬件参数。

已接入：五分区身份、双档DPI、FP feature/物理基准、光感wrapper、双面板亮度、vendor去my挂载、manual刷新、thermal缺节点日志限流、kernel ready门控、qsguard规则、电池power_profile、padding、linear prop/rc；已有Settings分辨率/显示metadata、face/NFC/audio/MTP等原流程保留。Fido/支付/MiKeyBag三程序已从allocator恢复正确exec标签，工作树libselinux实际匹配与临时完整账号重跑通过，normal/debug init转换存在。不能把标签修正说成私有TEE恢复。

现存未解：CameraMR新版锚点、Millet6.6、qesdsys provider sharedUID原签名兼容、gralloc metadata10055/privacy AIDL日志、TEE私有TA/FID、指纹变薄独立任务、旧坏patch撤销。双卡最终卡松，插稳后正常；FUSE最终metadata Dolby模块，用户禁用后正常；不加radio/StorageManager伪patch。AI通话调查已取消。

## 两个其它独立会话：不要监督/重复工作

TEE独立thread01a1a1b5-3c36-75d3-a718-ccefa5eaa4ba；FOD thread01a1a1b5-3c78-79e0-ad7a-745e0f64c162。用户明确这两个交给独立会话，主会话不管理，你也避免抢同一文件；如果它们修改了共享树，保留改动。

最后已知TEE：原TEESimulator ARM64构建成功未安装；libteesim_mtd.so/teesim-mtdctl候选成功构建，软件KeyMint兼容；cardapp/QSEE/FIDO/KeyBag私有接口仍不覆盖。keybox在C:\Users\a1510\Desktop\keybox.xml，用户明确可用来本机模拟TEE/构建/集成，不回显私钥、不上传。Downloads有TEESimulator-dev.zip。TEE会话刚修正账号标签，正确，已经反映在共享port和project；应保留。

最后已知FOD：OS3/旧C16/当前素材和静态绘制一致；厚主要密度。独立会话拟5个静态资源density440→503，仅resource table缩放，bitmap/DEX不动，视觉约7/8，全局640/480和触摸中心不变。不要称同档OS3代码回归。该交接不是完成确认。

本会话已清理14个确认用完的WSL临时目录；不要删TEE/FOD目录、sources、SDK/NDK/DDK或用户备份。所有验证状态及交付路径查devices/oneplus13/session_evidence和W/research；无需重复哈希或重新解所有APK。
