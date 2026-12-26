# 本会话自动化接入修复记录

适用基线与命令见 README；详细历史功能证据在 session_evidence/current-rom-FIXES.md。

## AUTO-001 / 补齐来源与统一入口
- 目标：已落地修复散落脚本，账号来源未传给runner，策略参考仍依赖外部路径。
- 证据：本会话回顾、既有module-results.json/runtime FIXES、实际入口。
- 文件：devices/oneplus13/entry.py、run_port_modules.py、sources、policy_tools、host_tools。
- 方法：加入runtime/policy入口、打包入口、内置账号62文件、四套策略mapping和两rule、identity和硬件素材；配置工具后可搬迁。
- 验证：临时runner成功/模块失败/finalize失败、搬迁、临时回收均通过；该次验证未在真实ROM重跑APK；20261104完整运行已实际重建，见后文。
- 回滚：只撤本项入口/新增目录；用户已有ROM回滚包，不创建新的备份。
- 状态：已接入；未来ROM需更新实际依赖与命名方法锚点。

## AUTO-002 / 保留原仓库APK流程并传播失败
- 目标：共享Settings session没有finalize，模块失败可能吞退出码。
- 文件：run_port_modules.py；runtime_repairs/patch_*.sh；compile_power_profile.sh。
- 方法：每次TemporaryDirectory共享session，成功后原apk_patcher finalize，失败停止；APK资源与JAR均原工具链，不重签。
- 验证：真实stub端到端验证成功、module失败、finalize失败；JAR命名class smali上下文与目标DEX动态发现通过；已有APK不重新审计。
- 回滚：撤新增runner逻辑；不回拷整APK旧版本。
- 状态：已确认入口行为；ART效果待启动。

## AUTO-003 / 最终策略与metadata一致
- 目标：Maga临时target删旧precompiled cache后真实target可能仍残留，运行contexts没有同步打包配置。
- 文件：policy_merge.py、config/DNA_config的contexts/fsconfig、五分区etc/selinux。
- 方法：保留原Maga算法、QEMU小米secilc，最终vendor多行dontaudit去除；同步标签并把system运行路径转换为内层/system/system；删除cache及对应metadata。
- 验证：两个profile临时测试覆盖内层system、非分区路径排除、新文件fsconfig、删除cache、mode保持；完整原Maga测试结果见policy-installed.json。
- 回滚：按记录 changed_paths/deleted_cache_paths 和vendor_dontaudit_removed精确撤销/由原输入重新合成。
- 状态：实现和metadata临时验证已确认；编译以实际日志为准。

## AUTO-004 / 停用错误一加15功能调用
- 目标：用户确认旧LHDC、指纹动画、震动mapping补丁有问题。
- 文件：entry.py/run_port_modules.py/OP15_port.sh；保留源码供研究。
- 方法：移除FOD protocol、Settings haptic、linear mapping、LHDC调用，只启用linear prop/rc。
- 验证：有效组合列表没有4个模块，runner拒绝显式retired调用。
- 回滚：按用户需求重新适配后新建有效模块；不重新启用已失效旧模块。
- 状态：旧入口已停用；本轮native从官方载体重建并安装，已移除所列载体的历史错误代码。

## AUTO-005 / TEE会话三个账号程序标签修正复核
- 问题：精确exec覆盖把fidoca/mlipayd/mikeybag错误标为allocator，优先于正确通配。
- 证据：research/tee-sol-session-20261103/account-contexts-applied.json、image-delivery.json，以及本轮account-label-checks.json。
- 文件：common/fix_mi_account/apply.sh、config/exec_context_overrides.tsv、README；project的vendor打包contexts、vendor/odm运行contexts。
- 方法：fidoca→hal_mfidoca_default_exec、mlipayd→hal_mlipay_default_exec、mikeybag-service→hal_mikeybag_default_exec；保留已有normal/debug init转换；复制和metadata后精确覆盖。
- 验证：libselinux分别实际lookup三份contexts均正确；normal/debug域及init转换存在；完整账号模块在临时工程真实执行exit0；独立TEE会话vendor/odm IMG构建exit0。
- 回滚：按TEE会话project-account-exec-contexts.patch撤本项精确hunk；不拿allocator当兼容方案。
- 状态：脚本、工作树、delta IMG已确认；尚未写手机，私有TA功能未验证。

## AUTO-006 / Debian临时目录清理
- 目标：用户要求清理WSL不用内容。
- 文件：14个本会话已完成decode/candidate目录，具体见wsl-cleanup.json。
- 方法：只按显式清单、解析确认在工作根内后删除；保留项目/输入/工具/独立TEE-FOD/用户备份。
- 验证：清理脚本exit0；没有摘要或重复ls确认。
- 回滚：完成的临时decode可由原输入重新生成；没有修改ROM或用户备份。
- 状态：已完成。


## NATIVE-20261104 / ROM内置适配与统一自动化

目标与编号见 README 的 NATIVE-01–12。新增 native_integration.py、tools/native_smali.py 和对应 features；所有已确认实现接入 entry.py。源码参考实际 OP13HyperOSFix，能力取证自 C17 与同版 Xiaomi。无需LSPosed。

修改路径：system/system/framework/services.jar、system/system/apex/com.android.bt.apex、system/system/fixko、system/system/etc/init/op13_fixko.rc；system_ext 的 Settings/MiuiSystemUI/miui-services；product 的 IFAA/CloudBackup和privapp权限；odm原厂HAL扩展、keylayout；vendor最终策略。不改原厂启动/DLKM镜像。

构建记录分为 native-integration-20261104（逐项集成）和 full-pipeline-20261104（用户要求的完整脚本复跑）。每次失败保留日志；成功以实际 command exit 为准。Settings字段表靠近65535，helper改放余量DEX；修正失败缓存被Apktool误复用，finalize检查生成DEX头与重复class。全流程修复DisplayFeature合法多ABI/累加声明识别和人脸jumbo等价识别。

已做离线检查：ARM64桥接构建、真实LHDC编码组合、HAL Binder mock、加载时序fixture、native脚本metadata双profile、Java/D8/Apktool、刷新率分支、传感器事件转换；真机开机/耗电/手感/支付/亮度未验证。参考的AOD只有feature217，不能宣称已实现新面板亮度档位。

精确撤销：重建同版官方载体的对应DEX/Manifest并重放其他正确修复；仅移除本次helper调用和新增文件/条目，按native-result/commands/patch报告定位；策略按五个native片段撤对应规则，不能整份旧metadata覆盖共享修改。不生成新回滚IMG或全树备份。

两个APK用户指定最高versionCode，已同步Manifest与Apktool versionInfo，保留versionName。自动化重复执行会维持2147483647。


## AUTO-007 / 完整脚本复跑兼容

问题：已有Maga合并策略包含合法的多段属性赋值，原上游合并器误报重复；property_contexts的exact/prefix也被当作同一键。文件：tools/selinux_merge/selinux_merge.py、common/fix_vendor_avc/patch_vendor_avc_policy.py及行为测试。方法：按选择器区分属性标签，保留类型约束；累加属性按成员合并，复杂表达式保留原文；新导入的base_typeattr仍受ABI约束。验证：合并器/AVC测试exit0，实际normal/debug属性全部保留且重跑相同。未删规则来绕过合并报错。精确撤销对应函数与测试改动即可，原输入未修改。

pack_partitions.py改用tools.sh统一解析contexts/fsconfig；config与DNA_config优先级及真实临时inode metadata处理通过。实际分区构建结果由partition_build.json记录，不能以fixture代替镜像构建。


## 2026-11-04 完整脚本实际结果

base/display/services/runtime/native/upstream-policy/policy均已实际成功。前五阶段记录full-entry-142735.log；上游AVC兼容修复后的续跑resume-policy-144223.log exit0。六个Maga来源阶段均通过，最终小米secilc normal/debug再次exit0并写回。42条native策略在normal/debug中完整保留，三个账号exec标签分别在vendor打包、vendor运行、odm运行contexts中实际lookup正确。所有失败尝试保留日志，未将失败尝试计作成功。

原Maga在小米来源阶段拒绝了两条与目标冲突的新增虚拟机域转换（normal/debug共4次记录），保持目标转换；未因修正上游兼容器而删除允许规则。其它来源跳过/筛选详见逐阶段audit.jsonl和summary.json。原Maga使用-G -N，仍不宣称neverallow检查通过。


最终打包完成：2026-11-04T15:00:49+0800，12线程，system/system_ext/product/vendor/odm五项mkfs.erofs及pack入口均exit0。实际命令、大小、耗时和日志见交付目录partition_build.json。没有IMG读回、挂载、解码、摘要或设备写入。
