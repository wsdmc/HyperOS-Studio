# 原生插件与 r8 模块的等价性审核

结论：已把 r8 调度模块的生产功能与独立 CHRE 路径模块的全部实际属性纳入原生插件。核心算法和已知配置可逐项对应，原生启动、文件/策略安装及离线构建已实现；**不能据此宣称原生版已经取得与模块版相同的真机结果**。手机当前未连接，新 init 路径、专属模式域和首次启动仍待装入最终 ROM 后验证。

本审核基线是 `ksu-test-r8/module` 与 `chre-path-r1/module` 的实际文件，不以旧版 README 或仅有设计意图代替清单。机器可读清单见 [comparison.json](comparison.json)。

## 调度行为

| 项目 | r8 模块 | 原生插件 | 审核结论 |
| --- | --- | --- | --- |
| CPU 三档 | 原厂 QTI 下限请求，大小核独立资源 | 使用相同 bridge.cpp / frequency_ordinal.h | 源文件逐字节相同 |
| GPU 三档 | min_pwrlevel 0/3/6，对应1100/900/660 MHz | 同算法、同资源 | 源文件逐字节相同；不是删减硬件频率表 |
| DDR 三档 | boost_freq 4761000/4224000/3686000 kHz | 同算法、同资源 | 源文件逐字节相同 |
| 混合、更新、释放 | 一次原厂有限句柄，原厂仲裁，多句柄强弱回退 | 同 Engine 和 Backend | 核心源码相同，host测试通过；r8真机结果不冒充新域结果 |
| duration=0 | 原有场景以3000ms有限租约兜底，可提前释放 | 同上 | 保持 |
| CPU 场景兼容 | 启动/滚动及既有早期/状态栏请求；省电关闭额外场景下限 | 同RC启用 experimental-cpu-fallback，读 requested-mode | 保持；并非全部小米私有场景均已移植 |
| Binder 稳定性 | system-local，仅系统侧客户端 | 同参数和协议 | 原生化没有扩大vendor客户端范围 |
| 线程 QoS/RTG、异步UX | 未整合，仅已有原厂/Android默认分派 | 保持返回原来unsupported/default | 有意保持，不新增强制线程标记 |
| 狂暴、Hans/Millet、内核 | 未新增改动 | 未新增改动 | 保持用户范围 |

`bridge.cpp`、`bridge.h`、`frequency_ordinal.h` 和 `mode_policy.h` 已直接字节比较为相同；没有计算文件摘要。服务外层变化为名称、日志与原生路径，不改请求规划/租约算法。

## 模式、QESD 与界面

| 项目 | 原生实现与等价边界 |
| --- | --- |
| 性能/均衡/省电 | 仍观察PowerKeeper与Settings，UAH rule200仍映射2/0/1；实际回读与请求值分开保存。Java观察器仅把错误输出移到logd。 |
| 模式恢复 | 正常SIGTERM退出保留r8“只恢复自己仍持有的模式”判断，子进程关闭有界。init强制停止或进程崩溃不保证UAH恢复；UAH全局模式不是QTI有限租约，不能声称它自动到期。 |
| 初始状态 | 原生post-fs-data把requested/effective写为-1，避免旧启动残留；观察器读取成功后更新。模块的state目录迁移为/data/system/op13_scheduler。 |
| QESDSys APK | `sources/FrameworksUtilsSysService.apk` 与r8模块APK字节相同，保留用户指定原签名、V4实现与priv-app路径。权限XML内容也相同，仅文件名去掉test。 |
| QESD启动 | 原APK boot receiver仍是主机制；原生fallback先查service，未注册才调用一次原QesdkSysService，命令15秒上限、注册确认最多10秒，无永久重试和vendor服务重启。移除模块安装路径身份检查，不移除真正service检查。 |
| QESD声明 | 已有正确manifest保留；缺少时补framework manifest。service/seapp标签与vendor_qesdk_app专属域保留，不能以空类型替代原基础app策略。 |
| 手机管家刷新率 | 当前输入APK中语义识别LowFpsPowerMode路径，进入/退出省电不改user_refresh_rate、peak_refresh_rate、miui_refresh_rate或smart FPS。保留其他现有应用改动。 |
| 手机管家开机崩溃 | 语义定位重复authority、父子继承与query委托，只移除冗余父Provider声明；原URI和派生Provider保留。 |
| 手机管家版本 | 当前Manifest及apktool元数据设2147483647，原versionName保留。防普通低版本覆盖，不声称阻止强制降级/同版本安装。 |
| miui-services亮度 | 当前输入JAR七个目标方法和三个helper保持r7/r8修复：省电额外上限移除；thermal/battery/HDR/OPR/whitelist的cap必须有限且>0。有效温控和主动关屏0/-1行为保留。 |
| 系统省电调暗 | r8仍保留系统约10%调暗；原生插件不移除framework.jar里的原行为。没有修改framework.jar。 |
| APK/JAR构建 | 使用当前工程载体解码和语义补丁，登记实际DEX/Manifest条目，经未修改上游finalizer回插原Signing Block，未创建新签名、未塞入旧DEX。保留原签名材料不等于新内容被原私钥重新签过。 |

## 全部 prop 与设备 feature

两个模块的 `system.prop` 合计只有以下两条有效赋值，插件 `config/properties.json` 全部保存：

| 属性 | 原值/插件值 | 原生位置及启动方式 |
| --- | --- | --- |
| persist.sys.power_mode_support | true | system_ext build.prop；另在ro.persistent_properties.ready=true后setprop true，防既有持久值覆盖默认值，保持模块每boot应用的行为 |
| vendor.chre.preloaded_nanoapps.path | /apex/vendor.oplus.chre.continuity/etc/chre/qcom/sm8750,/vendor/lib/rfsa/adsp | vendor build.prop，保留sm8750目录及完整ADSP后备目录 |

`vendor.qesdk.ready`、init.svc等是原服务发布的运行状态，不是模块写入配置，插件不会把它们硬编码为“就绪”。库本身读取的其他prop继续由原ROM提供，未重写型号/平台身份。独立CHRE模块只有属性和诊断Action，没有遗漏需要迁移的后台程序或二进制；路径纠正仍不等于已证明Oplus Continuity nanoapp加载或性能提升。

**设备feature是用户指定的有意差异**：模块直接覆盖测试XML为true；原生插件读取框架提供的当前设备XML，仅唯一顶层 `support_power_mode=false` 改true。已经true、其他值、缺项或重复项均保持原字节，不补造缺项，不覆盖整份旧设备XML。

框架约定：build.prop或既有APK/JAR缺失时该子步骤告警跳过，其他独立步骤继续。出现这些跳过的具体工程不能宣称属性/功能完整等价，必须查看prepare/installed记录中的warnings和actual值。正常完整工程的两条属性均应实际写入。

## 每个模块文件如何处理

| 模块文件/类别 | 原生去向 |
| --- | --- |
| system/vendor/bin/scheduler-uniperf-r1 | 同vendor运行路径，由init启动 |
| bin/scheduler-moded、mode-observer.jar | system_ext/bin和framework原生路径 |
| system/system_ext/priv-app/FrameworksUtilsSysService/... | 同system_ext priv-app路径，APK内容相同 |
| system/system_ext/etc/permissions/privapp-permissions-qesdsys-test.xml | 等内容privapp-permissions-op13-qesdsys.xml |
| system/product/priv-app/MIUISecurityCenter/... | 对当前APK应用相同功能补丁，不携带旧完整APK覆盖 |
| system/system_ext/framework/miui-services.jar | 对当前JAR应用相同功能补丁，不覆盖其它集成 |
| system/product/etc/device_features/madrid.xml | 变为当前feature的false→true补丁，有意不复制madrid整表 |
| config.conf | r8默认qcom=1/scene fallback=1固化到init命令行；不保留模块shadow调试开关 |
| service.sh、common.sh | init RC、原生状态目录和C++进程生命周期 |
| qesd-start.sh | op13-qesd-start C++单次fallback |
| log-reader.sh、bin/scheduler-logd | Android logd有界缓冲；不再提供模块日志文件轮换 |
| sepolicy.rule | 原生bundle/CIL/contexts，KSU/adb文件规则改为init/专属data标签 |
| customize.sh | prepare/apply/metadata和原生post-fs-data；下列缓存/sidecar动作已单独核对 |
| bin/uniperf-test-client | 测试工具，不是生产运行依赖；原生ROM不自动安装它 |
| action.sh、control.sh、uninstall.sh、module.prop、README | 模块管理/诊断入口退出生产载荷；由插件文档、dumpsys/logcat与init管理替代，回退须重建/恢复ROM，不能再靠禁用模块卸载 |
| CHRE module system.prop/action.sh/module.prop/README | prop完整迁移；Action只是getprop/dumpsys诊断，未迁移为后台服务 |

## 缓存、权限与启动环境

- r8用mountify whiteout隐藏 `.fsv_meta`、`.prof`、`.prof.fsv_meta` 及目标oat伴随文件。原生prepare在工程中精确移除这些目标伴随文件并同步metadata；不保留whiteout/KSU挂载依赖。r8安全中心oat glob范围更宽，原生仅删除同archive stem文件；本次已知实际odex/vdex均命中。
- r8安装时删除过 `/data/system/package_cache/*/MIUISecurityCenter-*`。审核时发现原生缺少该动作，现已补：post-fs-data同步执行 `op13-qesd-start --invalidate-securitycenter-cache`，在zygote/PackageManager启动前以system:system运行；仅unlink一级版本目录中的普通MIUISecurityCenter-*文件，不跟随symlink、不删其他包缓存、不清应用数据。真实命名证据来自r6 `security-cache-path.txt`。
- r8 APK/JAR不改路径和属主；原生新增文件、目录、exec、RC、权限XML和contexts由现有metadata工具写明确mode/label。runtime contexts覆盖两个data目录。APK的专属app进程域靠seapp selector，不是仅给APK文件打标签。
- 模块非KSU/adb_data_file SELinux规则均保留。6条KSU/adb启动与FIFO规则用init transition、专属运行目录及logd权限替换，不把KSU通用root权限移到system_app等共享域。
- 新mode域包含app_process/ART、PowerKeeper与Settings provider、UAH的hal_urcc服务通路；新增cache动作只给该域所需system_data_file权限。SELinux类型粒度覆盖范围较路径大，实际删除范围由上述原生代码收紧，不声称SELinux能按文件名前缀限制。
- init三个服务均disabled+oneshot，boot_completed启动，不形成崩溃重启循环。原生启动顺序不再因等待QESD而拖延调度daemon，启动后实际业务路径相同；仍需真机检查后端服务是否已就绪。

## 已验证与尚待验证

已完成：核心源文件/静态载荷直接对应；全部两条prop清单对应；native三个ARM64/16KiB二进制与observer JAR实际构建；host ASan/UBSan core/ordinal；mode成功/失败/恢复及有界关闭；缓存只删目标普通文件并保留symlink/目录/其它包；APK/JAR语义补丁与重入测试；原框架bundle/Maga离线normal/debug策略编译和幂等测试。入口注册补丁在隔离fixture验证，未修改真实移植脚本。

新增cache权限后，实际插件安装工程的普通/debug策略均已通过原框架合并和Maga/小米secilc最终编译，108条allow全部保留。完整prepare/apply退出0；修正Apktool版本号提取判断后，完整重复执行的APK/JAR均already-patched且不重编。具体结果见交付根目录RESULTS.md与records；早期compile_probe不作为这些结论的依据。

尚未完成：不依赖KSU时的init首次启动、op13_scheduler_mode域ART/provider/UAH通行、QESD boot receiver/fallback时序、带旧data的PackageManager缓存失效、实际持久prop加载顺序、原生三模式及GPU/DDR真机读数。手机当前断开，不能用r8已通过的结果填充这些项目。

因此交付状态应写为“已实现原生接入并完成离线验证；原生真机等价性待验证”，不能写“已完全等价且日用稳定”。
