# SELinux 自动化来源与合并

目标为已拼接的一加13 ColorOS17 vendor/odm + 小米正式版system/system_ext/product。C17策略完整放在sources/policy/coloros17，target自身保留C17设备规则；追加小米原包→旧C16移植OS4→DNA_origin→相机rule→内置伴生rule→runtime delta。嵌套ABI mapping和plat_sepolicy_vers.txt必须随sources一起保留。

入口 `entry.py apply --references` 先调用原仓库common/fix_vendor_avc，然后 policy_merge.py 调用Maga-King原Java算法。沿用其公开audit、转换/冲突规则处理，原流程使用-G -N；不得宣称neverallow检查通过，也不使用旧strict-retention替代。两份规则只按用户要求排除7条KSU，见excluded-ksu.json。

policy_tools/xiaomi-runtime保留小米正式版secilc；QEMU运行，normal/debug最后编译。vendor最后删全部dontaudit/dontauditx，包括多行，保存原表达式到policy-installed.json。实际source skip/filter/冲突都在逐stage audit.jsonl、summary.json；不能把编译exit0描述为所有来源规则无损加入。

最终配置使用上游partition_metadata.py合并按路径覆盖/去重；system运行路径/system/...转换到镜像内层/system/system/...；不将/data或/dev路径错误写入system分区打包metadata。新增policy/context文件补fsconfig，旧precompiled_sepolicy按Maga删除记录或最终CIL变化删除，并同步删除metadata。

TEE会话已修正Fido、支付、MiKeyBag三程序exec标签，当前工作树和临时账号模块复跑都通过真实libselinux lookup，normal/debug转换存在。标签delta不新增allow/permissive，故复用原已编译策略；私有TA/FID不会因标签修正自动恢复。

runtime delta只包含已取证的ready属性、qsguard访问；不新增untrusted_app*/isolated_app*宽容。原Maga来源扩展以audit为准，不额外声称原算法没有用户应用规则。

本轮测试和完整编译结果见session_evidence/automation-integration-20261103。设备AVC、domain切换、账号行为须在新IMG启动后采集；此处旧策略阶段未执行设备更新；后续硬件热测见runtime-feedback-20261104/FIXES.md。所有阶段均未做IMG读回校验。


## 2026-11-04 Native delta

native/native-policy.cil 聚合5个精确来源：fix_oplus_ltpo/native/config/loader.cil、oplus_micharge_bridge/config/micharge-oplus.cil、oplus_mi_haptics/config/haptics-policy.cil、oplus_ifaa_native/config/runtime.cil、fix_oplus_double_tap_wake/native_policy/config/runtime.cil。entry把此显式路径传给policy_merge.py；未安装native时不自动加入。

KO唯一加载器使用op13_fixko_loader独立域，module_load限定op13_fixko_file，具SYS_MODULE；不是init全局permissive。触控、slider proc、panel服务、MiCharge、原振动文件仅所需访问。IFAA target36使用platform_app_36，只加实际fingerprintpay服务和Binder权限，不增加TEE设备权限。

首次合入后的Xiaomi secilc normal/debug均exit0，原Maga标签校验通过，用户要求完整复跑后还会重新执行upstream-policy→Maga全参考→最终normal/debug。历史结果见full-pipeline-20261104/policy/policy-installed.json；本次runtimefix最终结果以feedback-delivery-pipeline-20261104/policy/policy-installed.json为准。-G -N仍沿用原流程，不宣称neverallow检查通过；实际source过滤见audit.jsonl。


上游重跑现已支持Maga输出的同名多段typeattributeset，既有base表达式不改写；跨来源ABI导入仍受原检查限制。property_contexts按(name, exact/prefix)区分，AVC只覆盖负责的选择器，保留更宽的前缀与原bool/int类型限制。相关测试与实际两份CIL的属性保留、幂等检查已通过，具体失败/修复/续跑日志保留于full-pipeline-20261104。

小米原生更具体属性标签按实际split CIL的类型声明与读取契约验证后保留，例如persist.vendor.mi_sf.dynamic.log的sf_dynamic_log_prop及exact int；没有仅为通过旧检查而重标或新增allow。


## 2026-11-04 15:00历史阶段实际结果

base/display/services/runtime/native/upstream-policy/policy均已实际成功。前五阶段记录full-entry-142735.log；上游AVC兼容修复后的续跑resume-policy-144223.log exit0。六个Maga来源阶段均通过，最终小米secilc normal/debug再次exit0并写回。42条native策略在normal/debug中完整保留，三个账号exec标签分别在vendor打包、vendor运行、odm运行contexts中实际lookup正确。所有失败尝试保留日志，未将失败尝试计作成功。

原Maga在小米来源阶段拒绝了两条与目标冲突的新增虚拟机域转换（normal/debug共4次记录），保持目标转换；未因修正上游兼容器而删除允许规则。其它来源跳过/筛选详见逐阶段audit.jsonl和summary.json。原Maga使用-G -N，仍不宣称neverallow检查通过。


最终打包完成：2026-11-04T15:00:49+0800，12线程，system/system_ext/product/vendor/odm五项mkfs.erofs及pack入口均exit0。实际命令、大小、耗时和日志见交付目录partition_build.json。没有IMG读回、挂载、解码、摘要或设备写入。


## 当前runtimefix交付

`session_evidence/feedback-delivery-pipeline-20261104` 已完整执行 base → display → services → runtime → native → upstream-policy → policy，于2026-11-04 18:39:27 +0800退出0。包含作者主页卡片、五状态8px圈、速启生命周期与内置动画路径修复。27个模块、38条native命令和6个Maga来源阶段均退出0，最终normal/debug编译并写回成功。

六个追加来源依次为小米、旧C16移植、DNA、相机、伴生、runtime/native；实际跳过与冲突处理见此记录的policy目录。最终fixko四个关键路径再次用libselinux确认均为op13_fixko_file，保持boot_completed后的参考加载时序。原Maga的-G -N保持不变，不宣称neverallow检查通过。五分区pack已于2026-11-04T18:44:21+0800完成，全部mkfs.erofs与pack入口退出0，最终IMG保留待用户刷机验收；证据为本轮pack-process-result.json与输出partition_build.json。
