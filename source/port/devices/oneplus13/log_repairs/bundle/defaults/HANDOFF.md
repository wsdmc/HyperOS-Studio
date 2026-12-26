# 2026-11-09 S ??? OS3 RC ????????

??????????????????????? prop ?????????????????????????????????????????????

- ? 74 ? W/E/F ????? S????? 533 ???????? 532 ? `log.tag.<tag>` ? 1 ? `persist.log.tag.bluetooth`??? 2026-11-09 12:25 / 16:09 ????????????????????????? `module/log-tags-provenance.json`?
- ????????? `E:/MIO/OS3/system/system/etc/init/bt_trash_log_disable.rc`??? `system/system/etc/init/bt_trash_log_disable.rc`??? OS3 ?????`sys.boot_completed=1` ???? 533 ????????? `log.tag.bluetooth=S`?`persist.log.tag.bluetooth=S`????????? snoop ???????????????????? HAL ?????
- ?? `merge_prop_file` ?? system ?? build.prop??????? `.prop/.rc/.sh`???????? lookup ????? literal ??????? S???????????????????????????????????????
- defaults ???????? RC ?????????? `setprop`??????????? metadata helper ????? `replace_file_if_different`?`merge_contexts_file`?`merge_fsconfig_file` ????? RC ?? uid/gid 0?0644?system_file ????? etc/init ??????????????????????????????? qseelogd ???
- ? build.prop ????????? system ??????? RC????/RC ???????????? com.miui.daemon?qseelogd ????????? APK ?????

?????? Ubuntu namespace ?? Windows `/mnt/e` ? `test_log_tags.py`?11 ????????? metadata profile ??? defaults ?????????/mtime ???RC??????metadata??????W?????????prop???`bash -n`?ShellCheck?Python AST???????????0?Windows??? `.git`???? git diff ?????

??? Ubuntu port??? production????IMG??????? RC ?????????? liblog ?? tag ???????? printk ?????????????????????????@?????????????????? provenance ? `excluded_observed`??? PassBlur-VRI[...]?DynamicRefreshRate recy?DynamicIslandEventCoordinator ERROR?MiuiLowLatMemService low_lat_mem?vendor.qti.bluetooth@1.0-* ? qcom-hv-haptics?`log.tag.PassBlur` ???????????????

???????????? W/E/F????????????????

# defaults 交接

2026-11-08。模块和隔离候选已验证；用户现已批准两个已确认空 APK 的准确路径限定例外，不再由这两项阻塞。例外回归3/3通过；未重扫全量或重构建完整工程。生产工程、共享入口、IMG、手机均未修改。没有签名改造、摘要计算、备份或镜像读回。

## 已实现行为与证据

- 默认精简 com.miui.daemon：当前输入逐个调用现有 APKTool 3.0.3 内 aapt2 解析真实二进制 manifest。原包398个APK中396可解析，当前生产415个中413可解析；已解析范围均未找到此精确包名。两份完整清单见 evidence/audit-original.json 与 evidence/audit-current.json。
- 原包 mi_ext/system/priv-app/SystemHelper/SystemHelper.apk、mi_ext/product/app/messaging/messaging.apk 均0字节；合并后当前工程同样对应 system/system/priv-app/SystemHelper/SystemHelper.apk 和 product/app/messaging/messaging.apk。历史扫描中 aapt2 对它们返回 Invalid file。最新用户明确要求保留并排除这两个空文件，现仅准确四路径且0字节时记录 out_of_scope；非空版本正常解析，其它坏包仍失败。不能推断空文件包名或称它们已精简，也不能把本任务说成当前 CPU 改善。
- qseelogd 根因依据父诊断：小米收集器与一加 TZ 快照组合的无节流 poll/read/write；默认移除已经用户确认。原包/当前生产的专用 RC、true 默认、打包 metadata 与运行时 contexts 已取证，置信度高，见 evidence/qsee_inventory.md/json。本任务没有重新测 CPU。
- 模块移除 system_ext/bin/qseelogd、经内容验证的 system_ext/etc/init/init.qseelogd.rc；默认 persist.sys.qseelogd=true 改 false；清理明确 import/start/stop/restart/enable、专属 mkdir 和 runtime/pack 路径标签。保留 QSEE 通信服务、共享库、原厂 tz_log_dlkm、所有无关属性与日志；不改 CIL。

## 接口、分区与顺序

入口 module/apply.sh PROJECT_DIR，同目录 prepare.py 由 BASH_SOURCE 定位。适配现有 port_main/tools，发布不依赖研究目录路径。用法及环境变量详见 module/README.md。

```bash
source "$PORT/tools/tools.sh"
DEFAULTS_RECORD_DIR="$RUN/output" source "$DEFAULTS_MODULE/apply.sh" "$PROJECT"
```

可选 DEFAULTS_AAPT2 指向已有 aapt2；默认经当前工具解析接口使用 APKTool JAR 内 aapt2。DEFAULTS_RECORD_DIR 记录计划、包名、操作 diff 和结果，未指定用 mktemp 回收。TMPDIR 可设 /root/op13-log-repairs-20261108/defaults。

必须在 mi_ext/mi_product 合并及其它回拷之后、最终 metadata/pack之前执行。最终分区 system、system_ext、product；工程尚保留 mi_ext/mi_product 来源时亦按真实 package 删除并同步其来源 metadata，不能把它们当最终分区。system 使用 system/system 内层；兼容 system/mi_ext/etc 保留属性来源。

删除使用 remove_path_if_exists；metadata 使用 get_part_contexts_path/get_part_fsconfig_path/remove_part_metadata_prefix，运行时 contexts 调用原 partition_metadata API。两种profile都支持，DNA_config优先。先预检全部输入，失败不先删 qseelogd。source在if/条件上下文中也显式传播失败。

## 实际构建/执行与测试

Linux任务目录 /root/op13-log-repairs-20261108/defaults；真实小型候选 /root/op13-log-repairs-20261108/defaults/candidate。它用当前生产8个实际文件/metadata构成，仅用于本模块验证，并非完整ROM镜像。evidence/current-candidate.json记录来源文件、两次真实命令和退出码；两次均0，RC/binary删除、true→false、runtime和打包metadata清理、vendor QSEE两个RC保持、权限保持、第二次字节幂等通过。协调者另有23文件组合候选，同样两次0，证据 ../coordinator/evidence/defaults-integration-current-01.json。

实际命令（路径相对于本defaults目录）：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 tests/current_candidate.py
PYTHONDONTWRITEBYTECODE=1 python3 tests/profile_integration.py
PYTHONDONTWRITEBYTECODE=1 python3 tests/test_edge_cases.py
PYTHONDONTWRITEBYTECODE=1 python3 tests/check_sources.py
bash ../coordinator/run_heavy.sh bash tests/audit_current.sh
```

- 当前候选实际执行：exit0；内部两次模块调用0/0，详细日志 evidence/candidate-first.log、candidate-second.log。
- 两profile集成：exit0，config与DNA_config真实aapt2构建的改名APK清理、元数据去重/转义/注释、mode、DNA优先、二次幂等；专用同名RC完全无关内容且条件source，exit1并保持输入，见 evidence/profile-integration.json。
- Debian真实aapt2行为测试：17/17通过，exit0。覆盖七个输入位置动态APK名、非目标同名、合法android包名、混包目录、另子目录相同stem、不支持/缺失manifest、零/多候选、metadata缺失、符号链接APK/父目录/metadata与越界路径、当前专用RC、混合RC保留、显式import、无关QSEE、未知服务动作、重复属性/值冲突与幂等。
- Python AST、bash -n、ShellCheck均通过，见 evidence/source-checks.json。框架导出无.git，因此用git diff --no-index --check检查本组新增源码，未出现空白错误。
- 原包与当前manifest扫描均完成，单次解析步骤exit1（两个无效输入），不是工具缺失；审计驱动记录各自exit并继续另一来源，驱动exit0。原包396成功/2失败、当前413成功/2失败，均有完整文件记录。
- Windows同工具测试11项通过、2项在创建测试符号链接时报WinError1314；随后Debian13项全部通过。WSL曾短暂0x8007274c，恢复后完成这些测试。此处环境失败不等于实现失败，也不隐藏首次失败记录。

## 仍需验证与交付边界

模块候选可接入隔离统一入口；上述两个空 APK 已按最新用户授权限定排除，不再阻塞。授权后的完整工程没有重跑，不推断其它未来输入已满足预检。没有把已解析413个包扩大为全工程不存在Daemon的断言。不会移除运行时/data更新。

本任务没有构建分区IMG，也没有真机生效/CPU对比；负责人统一集成、打包和设备验证。未来版本以真实manifest精确包名/当前RC命令结构重新判断，不用旧DEX、APK/库整包回放或固定偏移。除已批准准确路径零字节例外外，未知结构保留明确失败。

## RC参数语义复审补充

已修复 setprop persist.sys.qseelogd 第三参数为带引号或转义 true 时未改值的问题。现在定位原文本参数边界，仅第三参数改为 false，并重新解析验证其它参数不变；保留缩进、其它参数原写法、注释与换行。新增7种 true 写法乘3种换行，以及 quoted false、无关属性和无效值回归。Debian15项全部通过 exit0；config/DNA_config 实际入口均验证 quoted/escaped true、注释、其它命令及第二次幂等，exit0/0。AST/bash-n/ShellCheck/空白检查重跑通过。该修订未重新扫描原包或写生产。

## 来源与最终路径隔离复审

已修复仅删除 mi_ext/mi_product 来源 APK 却误清理最终分区运行时 labels 的映射问题。runtime_prefixes 只从已通过预检、实际计划执行的 system/system、system_ext、product 删除操作产生；来源删除只清理其外部打包 metadata，不投射到最终路径。运行时 contexts 只修改最终分区表，保留额外来源表。

新增回归覆盖 mi_ext/product、mi_product/product、mi_ext/system、mi_ext/system_ext 来源存在目标包，而最终相同目录存在非目标包的情况；保留最终 APK 和标签。反向检查实际最终删除仍清理对应标签，来源表保留。Debian edge tests 17/17通过；config/DNA_config 两套实际入口均验证 Mirror 来源删除、最终 keep.apk 与 keep\.apk 标签保留，以及实际最终删除标签清理，首次和重入均 exit0。源码检查通过。完整工程两个0字节 APK 预检限制保持。

## 独立载体写穿检查

收到 UI 构建事故通知后，仅复核本组 module/apply.sh、module/prepare.py、tests/current_candidate.py 和 tests/audit_current.sh 源码，未消费受影响的生产 framework.jar 或 MiuiSystemUI.apk，未重复扫描/构建。defaults 不执行 APK/JAR 回编译或 finalize，也不创建 original.archive。真实小型候选由新建且必须不存在的 candidate 目录承载，用 shutil.copy2 复制明确8文件；没有软链接/硬链接构建载体。manifest 审计仅 aapt2 dump，写入独立 audit 输出。模块的文本暂存来自全新 mktemp 目录；最终修改调用现有原子替换/受控删除及 metadata 接口。既有 APK、目标和 metadata 符号链接预检保持。未发现本组存在同类 archive 写穿路径。本次仅源码检查，不声称新增产物或重复验证。

## 用户授权的空 APK 限定例外

最新用户明确两个空 APK 与本修复目标无关，不处理、不构建且不再阻塞。已在 prepare.py 的 OUT_OF_SCOPE_EMPTY_APKS 中只列出 README 所述四个准确路径（两个最终位置和对应 mi_ext 来源）；普通文件且 size==0 才记录 status=out_of_scope 并保留。非空立即回到当前 manifest 解析；没有按文件名模糊匹配、没有扩大到 mi_product 或任意空 APK。同目录另有目标包时不会连目录删除例外文件。

仅运行新增3项回归，均exit0：四个已知空路径记录/保留（含与真实目标共享目录）；四个路径变为非空目标包仍由真实aapt2解析并计划清理；未知路径空 APK、未授权 mi_product 路径与已知路径非空损坏 APK 均失败。现有工具链只构建临时微型manifest测试夹具，没有构建原包文件、扫描全量或写生产。语法/ShellCheck/空白检查通过。历史审计文件及其中失败记录原样保留，不能把它们改写成已重跑成功。此前各段关于两个空 APK 阻塞的历史描述由本节和开头现行状态覆盖。

## Ubuntu-26.04 本次恢复验证

Debian数据丢失后，原 /root/op13-log-repairs-20261108/defaults/candidate、run-first/run-second、audit 原生工作目录均视为失效历史路径；本任务未重建或声称其仍存在。E盘源码和历史证据保留。本组没有未完成子代理；恢复只做实际需要的工具与入口验证，不重新审核已完成功能。

Ubuntu本次实际完成：
- module/prepare.py AST 与 module/apply.sh bash -n 通过；入口无固定 /root、Debian 或研究路径。
- RC/属性纯源码8项测试通过 exit0，不依赖丢失ROM/工具目录。
- 公共 /root/oneplus13-hyperos4-work/port 当前尚缺 tools.sh、toolchain.sh、partition_metadata.py、APKTool JAR；java与shellcheck缺失，已报根协调员统一恢复，未并发apt。
- E盘现有port导出的同四项文件可读取，JAR内Linux aapt2在Ubuntu运行version成功，输出 Android Asset Packaging Tool (aapt) 2.20-eng.202611。DEFAULTS_AAPT2可用现有工具显式传入，java不是这一分支的执行依赖。
- 用新建最小文本/空文件夹具和E盘保留的原tools实际source module入口两次，exit0/0；验证collector、metadata、4个已批准空文件out_of_scope记录与保留、重入字节幂等。没有消费原ROM、失效候选或受影响framework/SystemUI，没有构建APK。夹具临时目录回收。
- 本次结果 evidence/ubuntu-dependencies.json、ubuntu-export-dependencies.json、ubuntu-entry-smoke.json。历史Debian全套验证不改写为Ubuntu结果。

公共port默认环境分支仍等待根协调员恢复；模块在显式现有aapt2+保留tools上下文下已验证可移植。完整恢复ROM的默认精简执行尚未运行；不把小夹具证明扩大到整ROM或真机。公共工具就绪后由负责人统一接入，本组没有必要再跑全量扫描。

## Ubuntu公共工具恢复收口

根协调员已公布 coordinator/session-control/ubuntu-tools-ready.json，公共port实际路径 /root/oneplus13-hyperos4-work/port，Java/APKTool/ShellCheck等就绪。本组直接按公布路径做默认分支验证，没有重复探测安装版本或全量扫描。新最小夹具清空DEFAULTS_AAPT2，实际经 toolchain_resolve_apktool 选择恢复JAR并提取aapt2，入口执行两次exit0/0；collector/metadata清理、准确空文件例外及字节幂等通过，见 evidence/ubuntu-default-entry-smoke.json。

恢复后ShellCheck 0.11首次指出由init_port_env注入的project_dir/port_dir缺静态赋值；已仅在对应命令处增加有依据的局部SC2154注释，未改变执行逻辑。完整生产工程尚未恢复，本组已完成环境迁移与入口依赖收口，无需重审旧功能或重复旧全套。此前缺公共工具的记录属于恢复过程历史，现已解除。
