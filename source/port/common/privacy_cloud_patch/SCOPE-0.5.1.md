# 0.5.1 / recipe 11：选择性撤回

用户 2026-11-16 最新要求：撤回借鉴 Hyper 隐私卫士 0.9.8 后加入的扩展，但完整保留 Analytics、MiTrust 和手机管家。旧隐私补丁及无关 ROM 修复不回退。

- Analytics：全部 32 个目标、来源包与 Wi-Fi 特例、入口与历史队列过滤保留。
- MiTrust：环境结果 4 与 7 个 reporter 截断保留。
- 手机管家：全部 197 个目标保留，包括 XSOF v2、电池、视频和游戏功能。
- Guard、SystemHelper：既有修复保留。
- MSA：保留 OneTrack 与 14 个旧请求截断；仅恢复 3 个新开屏 Intent 入口。
- 原小米安装器：仅取消新增 selected OneTrack 阶段，旧安装修复保留；PUI 根据 Application 身份排除，不修改。
- MiSight 两版、Market、AICR、WMSVC、HyperComm、AutoRegistration：仅撤回本插件拥有的新增方法修补，不删除 APK 或替换整包。

默认仍扫描上述 13 个 profile。后六个 profile 只用于撤回已有修补：无本插件证据的当前 OTA 原包字节不变，不设置最大版本、不移除缓存；显式选择它们也不会执行旧正向 patch。MSA/Installer 新输入只运行保留阶段。

已修改输入必须带有完整、严格惰性形状的 APK 内方法证据。撤回前核对旧完整目标/见证，使用仍在源码内保留的旧 builder 重放并验证 before/after、规则、动作、所有依赖和完整指令契约。旧模块只作认证，不再正向启用。未知集合、方法漂移、依赖变化、空/重复证明或目标重叠拒绝。各 stage 严格按实际 writer 字段检查；MSA 两个保留 stage 的合法旧格式不要求本来不存在的 profile/notes。MSA/Market 的旧规范化契约忽略寄存器数量，因此额外使用独立原方法审查得到的九条 rule/prototype/locals 契约；等价 .registers 可通过，数量变化拒绝。该检查只认证旧撤回证明，不绑定混淆名称或 DEX 序号。

没有 APK 内证据的早期已改输入，只能通过完整旧方法 sidecar 集合做一次迁移，再核对当前全部输出。存在任一撤回 stage 的 sidecar 时必须提供整个旧配方；部分集合、未知字段、损坏 JSON 和当前输出漂移拒绝。只有原保留阶段的 MSA/Installer 不会重启已撤回阶段；全无旧证据的六纯撤回 profile 不能凭空生成外部迁移证明。

仅将要撤回的当前方法恢复到已认证 before；不会复制旧 APK、DEX、Manifest 或整类。数据类更新为明确 withdrawal 策略，保留每个已恢复方法的完整证明，不删除原类，不加入可执行方法或初始化逻辑。fresh decode 与重复运行须再次验证所有恢复方法与保留阶段，不能凭记录/版本号当作完成。

当前已改 APK 继续保留最大 versionCode，versionName/major 不动；无证据的撤回专用 profile 保持输入版本。反向构建仍用原 apk_patcher_open → record_entry → finalize 及 META-INF/Signing Block 流程。所有类、声明、非目标方法、DEX 位置、非目标 ZIP 条目必须保持。签名材料保留不等于修改后的原厂密码学验签仍有效。

每个候选完整构建和验证后才串行发布，发布前检查输入漂移，只有字节改变的 APK 清理自身编译伴随文件与 metadata。项目/记录锁和未完成 session 检查保持；没有新分区迁移或 SELinux 变更。

本次生产预期恢复 94 个方法（六新增 profile 的七物理 APK 共 91 个，MSA 3 个），共改八个 APK。实际结果以本次验证报告为准；无需手机操作或 IMG 构建。实机运行、网络行为与耗电未由离线构建证明。
