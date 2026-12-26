# 侧栏修正复审

2026-11-08，原四项自动化缺陷及后续混合 v/p range 缺陷均已关闭。此结论针对已读取的 `ui-logs/sidebar/module` 修正版；没有修改 owner 文件、APK 或生产，也没有重建历史候选。生产 framework.jar 的事故恢复继续由负责人安排，本次没有消费该输入。

| 问题 | 已确认修正与证据 |
| --- | --- |
| 既有候选硬链接写穿 | build 要求 record 为空，候选采用 `open('xb')` 独占创建。owner fixture 同时覆盖既有 hardlink 和空目录检查后插入的 hardlink，均在写穿前拒绝。新增 source 祖先链接、record 在 project 内也拒绝。 |
| 已修状态仍清理旁文件 | 已修只 open 一次，写 `publish_required=false` 即返回；publication.py 校验明确状态，apply 的 unchanged 分支在替换和删除之前返回。owner 的真实 shell 流程加 archive stub 验证 APK、oat、prof 和 metadata 全部保留。 |
| 回边 scratch 存活 | `require_dead_scratch` 遍历循环后继、正常退出、异常 handler，遇读取及未知/wide 指令拒绝。该检查也在 already_patched 分支之前运行。 |
| metadata `../` 越界 | 解析实际路径后验证项目范围、拒绝 `..`，并保留词法祖先链接检查；在导入/读取 metadata 前拒绝越界。合法 metadata fixture 保持只读。 |
| 新发现的混合 invoke/range | `.locals`/`.registers` 与 p0/p1 统一映射为物理寄存器，完整展开 v-to-p、p-to-p 区间，拒绝越界/倒置/静态方法。原 `{v1 .. p0}` 漏读 v3 的复现现在明确拒绝。 |

复用 owner `evidence/review-fix-status.json` 和 `review-regression.log`：18 个 review 测试、原 6 个行为测试共 24 项通过；混合 range 有 36 个 subcase；AST、bash -n、ShellCheck、空白检查 exit 0。本审查未再次运行该全套。

仅新增两条必要验证：

1. 原 `{v1 .. p0}` 实际复现对新源码返回 `Scratch read before overwrite`，记录 `mixed-range-recheck.json`。
2. 新 transform 作用于现成 `decoded-source` 目标类，生成的 diff 与既有成功 `current-build/sidebar.diff` 完全一致；重复 transform 返回 already_patched，文本不变，记录 `current-text-recheck.json`。这验证修正未改变已知当前补丁文本；不是新 APK/ART 运行验证。

建议负责人在可信当前框架输入恢复后，使用既有 port_main/tools 环境加载 `ui-logs/sidebar/module/apply.sh`，顺序为既有 SecurityCenter 补丁之后、product 打包之前。按届时输入重新语义定位；不要用历史候选覆盖之后已修改的 APK。记录根可用 `OP13_SIDEBAR_RECORD_DIR`，无新共享入口改动。

动态定位仍有明确支持范围；此结论没有保证未知未来 APK 均兼容。候选真机侧栏开关、息屏/唤醒、横竖屏、hidden API/ART 访问及原错误保留待负责人统一验证。未用日志静态修改推断 logd CPU 已下降。
