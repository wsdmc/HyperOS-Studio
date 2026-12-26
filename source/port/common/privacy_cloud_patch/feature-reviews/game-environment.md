# 游戏与传感器资格补丁审计（2026-11-15）

交付独立 `security-game-features` stage：10 个目标方法、95 个完整见证方法、3 个显示引擎关键字段。补丁只写父级提供的工作树，由父级继续原有 APK 构建与签名材料流程。没有写原始 ROM、既有交付、共享自动化或手机；没有执行紧急呼叫、刷机、重启、联网反诈鉴权或额外 APK 摘要计算。

部署必需文件为 `patch_security_game_features.py` 和同目录 `security_game_features_reviewed_contract.json`。标准接口为 `build(tree)`、`apply(decoded)`，`VERSION=1`，`PROFILE=security-game-features`，`PACKAGE=com.miui.securitycenter`，`STATE=.security-game-features-state.json`。依赖既有 `patch_profiles.py` 与 `fresh_evidence.py`，没有修改共享解析器或旧隐私 stage。

## 已落实的行为

| 项目 | 当前原版行为 | 本次变化与保留边界 |
| --- | --- | --- |
| 游戏二倍速启动 / 王者荣耀加速入口 | `debug.game.video.support` 默认为 false；speed 与 boot setter 把传入布尔值先覆盖成 false | support 通过原来的 SystemProperties 写入器真实写 true 后再读取；speed、boot setter 转发原始布尔参数。若属性写入失败，实际读取仍可以是 false。保留用户关闭、退出和原始 5000ms 复位 |
| 准星辅助 | 主用户 + `support_game_gunsight`；另有 `gb_game_gunsight` 包名单及折叠小屏资格 | 去掉机型、包名单、折叠显示资格；保留主用户检查和真实 Joyose 绑定、启停、配置失败路径 |
| 游戏 HDR | 三个入口依赖 `support_displayfeature_gamemode_HDR`；两个运行入口另有真实引擎能力检查 | 去掉三个 FeatureParser 资格阻断；保留 Joyose 每包支持结果、引擎选择、原生能力字段、MTK vendor 属性、异常回退 |
| 晕车缓解 | 地区、平板/机型名单和 FeatureParser 后检查线性加速度与陀螺仪 | 仅去掉地区和型号资格；传感器 10 和 4 必须同时存在 |
| 车祸检测 | 地区、专用传感器与云开关 | 去掉地区、云资格；仍要求专用传感器 `0x1fa28a7`，原有用户开关和隐私同意默认关闭；未自动启用或测试紧急功能 |

“三秒进游戏”是用户期望的性能结果，不能从属性开关的静态分析推导出加载时间。本次恢复原有加速控制链，未加入虚构的三秒计时器，也未把原来 `0x1388`（5000ms）的冷启动加速复位任务缩短成三秒。没有手机/游戏/性能服务运行证据，不能保证性能提升或具体秒数。

晕车设置中另一个 Context→boolean 谓词当前原版直接 false，用于“提醒时机”自动驾驶提醒。这条独立能力未改；尚未确认该移植环境有实际自动驾驶状态提供者。普通手动晕车缓解资格已覆盖。

## 语义定位与可复核证据

所有目标都通过字面锚点、原型和同一类/调用关系在全 multidex 中定位，不依赖下列当前混淆名称。完整原文、调用者和下游证据在 `audited-current-methods.json`、`candidate-plan.json` 与 `feature-evidence-index.json`。

| 角色 | 当前定位结果（仅证据，非硬编码定位键） |
| --- | --- |
| speed_support | `Lcom/miui/gamebooster/utils/o0;->G()Z` |
| speed_switch | `Lcom/miui/gamebooster/utils/o0;->k0(Z)V` |
| speed_boot | `Lcom/miui/gamebooster/utils/o0;->m0(Z)V` |
| gun_device | `Lcom/miui/gamebooster/utils/o0;->h()Z` |
| gun_eligibility | `La9/a;->l(Ljava/lang/String;)Z` |
| hdr_menu | `Lcom/miui/gamebooster/utils/t;->b()Z` |
| hdr_runtime | `Lcom/miui/gamebooster/utils/t;->c()Z` |
| hdr_performance | `Lcom/miui/gamebooster/ui/performancetab/a;->p(Z)Z` |
| motion_eligibility | `Lq6/b;->h(Landroid/content/Context;)Z` |
| car_eligibility | `Lcom/miui/warningcenter/caraccident/CarAccidentUtils;->isSupportCarAccidentDetect(Landroid/content/Context;)Z` |

加速：`GameBoosterService.onCreate` 与用户全局开关都先读 support，再将真实用户布尔值传入 speed；生命周期 dispatcher 的日志锚点是 `setStartSpeedLaunchWhenSupport(speed: %s)`。冷启动路径先 boot=true，调度 `n1$g.run` 在 5000ms 后 boot=false，退出同样 false。这些方法与复位 Runnable 都是完整见证。

准星：`c0.c(Context)` 的直接链为 `c0.d→h0.r`（`persist.sys.muiltdisplay_type == 2`）、`h0.n`（`MiuiMultiDisplayTypeInfo.isFlipDevice`）、`h0.o`（翻折屏状态）与 `c0.a`（Configuration.screenLayout 的 size 掩码与 normal=2）。它是显示形态限制；没有权限、签名或鉴权逻辑。主用户谓词 `m2.v` 比较当前用户编号是否为 0，保持不变。真实服务接口 `IGunSightInterface` 的 `startGunSight`、`stopGunSight`、`setBinder`、`updateGunSightConfig` 及原有异常/绑定路径保持。

HDR：`GameBoxVisionEnhanceUtils.U()` 返回实际字段 d，`X()` 返回实际模式字段 v，运行初始化通过 `IGPUTunerInterface.isSupportGameEnhancePkg` 生成 d。性能页传入的布尔值同样来自该 Joyose 每包接口；MTK 分支真实读取 `ro.vendor.pq.disp_game_HDR_support`。这三个关键字段的声明、全部直接读写方法和必要内部下游都纳入契约。没有将 native 引擎结果或 vendor 硬件属性强制 true。

固定契约保留全部规范指令、分支目的地、异常区域、分配数、数字寄存器操作数、wide 相邻关系和 invoke-range 范围。仅调试元数据、等价标签边界、`.registers`/`.locals` 与参数物理别名可等价。只允许已完整定位的见证方法/目标与三个关键字段按语义角色换名；未知成员引用的 owner、name、prototype 作为不可拆的字面整体保留。陌生 owner、另一已审 owner、陌生成员同原型替换均拒绝。原始新业务、缺失/重复角色或同形歧义都会在写入前停止。

契约捕获工具 `prepare_evidence.py` 是开发审阅辅助，不被 apply/build 调用，也不能在线自动接受新 APK。运行期只比较固定 JSON。重复执行先核对真实当前方法，再仅在内存恢复原方法重走定位/生成计划；状态伪造、删证据或输出/状态一起篡改都会拒绝。

## 参考来源与未照抄的差异

1. 用户指定参考 HyperCeiler，检索到相关 PR 1638：`https://github.com/ReChronoRain/HyperCeiler/pull/1638/files`。审阅的 head commit 为 `3865b194bb4241f9f25e77fe38740bda64870371`，补丁邮件日期为 2026-06-30，已保存在隔离贡献目录的 `hyperceiler-pr-1638.patch`。其 `UnlockGameSpeed.kt` 在模块加载及 GameBoosterService.onCreate 后真实写入 support=true、speed=true。本次使用同一真实属性机制，但静态 APK 改动还保留用户 false 与生命周期复位，不在所有状态下固定 speed/boot=true。PR 没有三秒定时器，也未提供该机型实测三秒证据。
2. `UnlockGunService.kt`、`UnlockCarSicknessRelief.java` 固定到 main commit `0830c5875570e66ae576b9276b0e57033cb6601a`（2026-11-15 检索时 ref；不是声称文件最初引入提交），已各保存一份源文件。前者按 `gb_game_collimator_status` 所在类寻找 boolean(String) 并常量 true；本次补齐当前包的 device gate，同时保留主用户和真实服务。后者使用旧 `is_support_carsick` 锚点并把主资格与提醒时机都常量 true；该旧锚点不适用于当前包，本次按实际 publication/sensor 关系定位且保留真实传感器与未证实的自动提醒限制。
3. 用户提供 ZIP 的解码源为 `reference-decoded/安全服务_13.6.6-260928.0.1`。相同当前 identity 的针对性比较已写入 `audited-current-methods.json`。其中 support/HDR 常将默认 false 改成 true（不能覆盖显式 false），speed/boot 常强制 true，晕车/车祸直接或间接使缺少传感器也返回支持。本次未移植这些行为；用当前原版调用链分别实现可关闭、真实能力保留的资格修改。

公开上游源码用于研究机制，未把 Xposed 实现直接复制进交付 stage。上述 Git object IDs 是来源提供的提交标识；本地没有计算 APK 文件哈希。

## XSOF：明确未支持的部分

后续主集成更新：用户已将目标明确为手机管家本地回调成功。主集成随后增加 XSOF v2 的 device_trust 本地校验后空字符串/0 回调；以下为游戏子阶段交付时的历史状态，不代表最终 XSOF v2 行为。硬件签名证明仍未提供，Trust/HAL 路径未恢复。

当前既有 XSOF 隐私补丁保持原状：七个 Binder API 使用原生安全回调返回 null/1013（`0x3f5`，服务不可用）；两组 Service 生命周期未初始化采集 HandlerThread/manager。采集在 dispatcher 之前已经阻断。**这不是对外返回“设备环境正常”，也不能说与旧截图的正常化路径等效。用户新要求中的 XSOF 正常结果尚未实现。**

当前 `MiSafetyDetectService.n(Object)` 的完整分派先检查任务/取消、频率、鉴权与重试，再按 task10 device_trust、11 risk_app、12 simulated_touch、13–16 fraud 路由。旧截图中强制调用字段 c 的方式不能映射为通用正常结果：当前 c 是 `Lao/b` risk-app manager，读取 `content://guard` 的 `getRiskAppData`/`riskData` 后回调。它不生成 device_trust 的正常结果。

device_trust 的 `Lko/j;->v` 调用 `IMiTrustService.n8(String,[B,String)String`，接收并透传非空、无 `error_code` 的原生结果。Trust 实现在 `BASE/decoded/trust/smali/com/xiaomi/trustservice/j.smali` 的 `getTrustStatus(Ljava/lang/String;[BLjava/lang/String;)Ljava/lang/String;`，包含原有调用者限制，最终通过 `Lvendor/xiaomi/hardware/mrm/IMrm;->getStatusByAuth([B[B[B)[B` 得到原生签名结果。本地 `{}`、空串或数字 4 不能可靠替代这个协议响应。原 XSOF auth 的缓存未命中路径也会重新发起含 appId/appKey/pkgName/timestamp/appSignature 的联网鉴权，不应为“成功”而恢复。

既有 `patch_trust_environment.py` 独立将已审环境谓词（unlock_l1/root_l1/selinux_l1/unlock_l2/Permissive）映射为原生正常值 4，保留证书与 native 回调。该值属于另一条环境位判断，不能冒充 XSOF 的签名字符串。父级继续完成签名前 appStatus/本地 HAL 依赖可行性审计；本 stage 没有恢复 XSOF/HAL/网络入口或修改普通认证、签名、权限执行。

## 验证结果与交付边界

`test-results.json`：29 项测试全部通过，真实当前原版 105 个方法的定向 fixture（含所需声明）用于测试，没有全 APK/全树副本。覆盖 apply/replay、metadata/label/register 等价、跨 DEX 移动、已审方法及关键字段一致换名、引用闭合的已审类改名，缺失/重复目标、陌生调用、常量/分支/register/wide/range 变化、新增 caller、状态篡改拒绝，以及实际输出指令上的有界分支解释。

有界解释器明确模拟方法返回值，不执行设备：验证 speed/boot 的 true/false、support 写后读回失败、晕车任一传感器缺失 false、车祸专用传感器缺失 false、准星主用户 false、HDR native/package false 的回退。Apktool 3.0.3 自带 smali 完成原文→DEX→重解码→apply→DEX→再次解码→fresh replay；HDR 的 try/catch 区间不是空区间且可往返。它证明汇编与静态证据一致，不证明 ART 或硬件运行表现。

`full-source-validation.json`：原版 33,002 类/209,448 方法与既有隐私版 fresh decode 33,006 类/209,469 方法均通过固定契约。10 个目标不与 baseline targets/witnesses 冲突，95 个见证不与 baseline targets 冲突。游戏目标也未与视频 stage 目标重叠，视频目标不命中游戏见证。

父级仍负责全 APK 构建、全 stage 合并核验、versionCode=2147483647 与原签名材料流程；此交付不单独签 APK、不新增签名绕过。真实 Joyose、加速性能服务和传感器在 OnePlus 移植环境是否可用，以及 UI/游戏/紧急功能的真实行为仍需设备端人工验证，不能用本轮静态测试代替。
