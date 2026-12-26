# Mimd V2 独立复核 PASS_OFFLINE

最终对象 `thermal-power/freeze/artifacts-mimd-v2/system_ext/framework/miui-services.jar`，
真实 run `/root/op13-log-repairs-20261108/thermal-power/freeze/run.ufe_y20p`。

**当前受支持输入及修正后的自动 patch 拒绝边界可离线放行，未发现剩余源码 blocker。**
这条结论覆盖本审查的 V1 两项问题及 V2 新增 UID setter admission；旧 V1 与旧 Mimd+SLA/EMPTY
候选继续禁用。只读 owner/产物，仅写本审查目录和独立 Linux 审查目录，无 ADB、生产、owner、
registry 或 IMG 操作。

V2 新增 UID setter matcher 的最终修正只收窄未知输入接纳，不改变当前输入输出。
它验证真实 eight-instruction setter、p0/p1 参数身份、局部 register 配置、lock/store/rethrow、
catchall 的 instruction-index 范围/目标与字段声明，拒绝额外控制流/操作或不可访问字段。

两条独立最小命令均实际 exit 0：

```sh
wsl.exe -d Ubuntu-26.04 -u root -- python3 -B /mnt/e/MIO/OnePlus13-HyperOS4-work/research/merge-review-20261108/diagnostics/repairs-20261108/coordinator/evidence/mimd-review/probe_setter_admission.py
wsl.exe -d Ubuntu-26.04 -u root -- python3 -B /mnt/e/MIO/OnePlus13-HyperOS4-work/research/merge-review-20261108/diagnostics/repairs-20261108/coordinator/evidence/mimd-review/probe_v2.py
```

- Setter：4 正例通过（真实字段、UID字段重命名、锁字段重命名、register/label迁移）；12 反例
  被拒绝（p0/p1 改写、branch、额外 invoke/store、monitor/rethrow/catch改变、缺/重复/static/private字段）。
- 原先实际 `patch.run` 接受并写 decoded 的 p1=0 反例现在在写前 Unsupported；fixture 源保持。
- V1 caller catchall 反例和 monitor/throw、旧 helper 被拒绝。
- 原目录副作用反例现在连续失败两次每次重试 name，无 UID/policy/swap/procs。
- Mapped swap/mapped UniReclaim/unmapped UniReclaim 恢复成功均通过；旧 UID 为 0、99123、10123
  分别验证恢复注册、非零旧 UID 改为当前 UID、已匹配 UID 不重复注册。相关已有目录每次仍有 name gate。
- 当前 export=Linux candidate=fresh decode carrier；当前输入=真实 original.archive；仅 classes.dex
  变化，其余8归档成员及顺序保持。
- 当前输入 transform 输出与实际 fresh 每个 Mimd 方法的指令/异常 graph 相等，fresh 为 already_applied。
  Setter admission 修正后这些证据重新最小验证仍一致，**无需再次构建**。

记录 `setter-admission.json`、`v2-review.json`；原错误记录保存在 `v2-before-setter-fix.json`，
V1 原审查在 HANDOFF.md/status.json，V2 过程记录在 V2_HANDOFF.md，不改写历史失败为通过。
已通知根协调员与温控 owner。未重复全suite/build，也未把 owner 原 21 项测试/两轮公共入口当成本次重复执行。

离线通过仍不等于 ART verifier/boot、legacy name-before-registration 内核协议、实际 Millet/freezer 后端、
freeze 功能或日志/CPU/功耗运行时通过；这些边界留给根/owner 后续设备验证。
