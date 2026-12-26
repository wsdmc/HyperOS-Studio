# Native wallpaper 日志补丁最终复核

2026-11-08，reviewer `/root/runner_review`。最终源码复核通过，可由本诊断负责人接入既有模块流程并安排已授权的 DSU 验证。

## 已关闭的问题

任意 NOP、暂时改写 tag/format 后恢复、任意局部调用，不再构成已修状态的证明。原始 BL 与已修 NOP 都验证同一条精确后继路径：第一处到达动态发现的第二格式函数，第二处到达实际 PLT relocation 指向的 SkRuntimeEffect::makeShader。两处寄存器、栈参数、分支去向及可选原子引用计数 helper 都受约束；栈参数必须保持到指定消费调用。48 字节 helper 的两条路径均验证，其 feature flag 使用可读 PT_LOAD 的 p_memsz 覆盖，包含 BSS。

公共控制流分类器拒绝未建模、PAC 和异常转移；跨 executable LOAD 的 B、BL 和条件转移入口检查已覆盖。W 读截断到 32 位、W 写零扩展，未知 MOVK 不保留地址推断。

CLI 在目录或文件写入前共同验证 input/output/report，拒绝同路径、硬链接、软链接/重解析点及祖先冲突；读取核对身份，完整临时产物用 os.replace 发布。普通单链接 mktemp 输出与已有报告受支持。该检查覆盖本次实际别名问题，不宣称可抵御任意并发文件系统修改。

这是当前指令与寄存器/栈布局的窄契约；已验证跨首条独立 load 移动调用，未知未来布局明确失败。

## 最终证据

复用了 owner 最终 `ui-logs/native-rendering/tests/consumer-regression-results.json`（43 项全通过）、`consumer-cli-path-results.json`（21 项全通过）及 `existing-candidate-consumer.json`。第三份报告说明：既有候选在最终源码下保持 no-op，两处都能证明已修状态；当前生产输入的内存转换与既有候选一致，候选字节、大小和 mtime 未改变。这是 owner 的已有只读证据，本 reviewer 没有新读生产输入。

独立差分检查共 10 项：

1. 既有隔离候选字节不变，两处均为 already_patched。
2. tag 保存、临时栈写、恢复后再调用 logger 的原始反例被拒绝。
3. 针对 format 的相同反例被拒绝。
4. 第一处到消费调用前晚恢复栈参数被拒绝。
5. 第一处改成错误消费调用被拒绝。
6. 第二处到消费调用前晚恢复栈参数被拒绝。
7. 第二处改成错误消费调用被拒绝。
8. report=input 在 transform 前拒绝，输入未改变。
9. output 硬链接到 input 在 transform 前拒绝，输入未改变。
10. 普通预建 mktemp 输出与已有报告成功，输入未改变。

组合记录在 `final-delta-results.json`。前 7 项已在 exec session 17653 完成；随后 reviewer 测试脚本错误使用 unittest.mock.object，进程退出 1。修成 mock.patch.object 并拆出 CLI 后，仅执行剩余 3 项，命令 `python -X utf8 -B coordinator\evidence\ui-native-review\final_delta_check.py --cli-only` 返回 0。前 7 项按工具输出及顺序断言记入 `final-native-delta-observed.json`，CLI 结果在 `final-cli-delta-results.json`；没有把该过程记成一次完整 exit 0。

历史 `REVIEW.md`、`followup-probes.json` 和 `cli-alias-probes.json` 保存原缺陷，以本最终结论为准。owner 的旧 14/32 项及临时全拒绝 NOP 报告不代表最终状态。owner HANDOFF/status 已对齐最终 43+21 项证据。

## 接入建议

入口为 `ui-logs/native-rendering/module/apply.sh`，由已有 port_main/tools 环境 source，使用 init_port_env、port_dir、project_dir 与 replace_file_if_different。在该环境中的入口示例：

```bash
source /mnt/e/MIO/OnePlus13-HyperOS4-work/research/merge-review-20261108/diagnostics/repairs-20261108/ui-logs/native-rendering/module/apply.sh "${1:-}"
```

每次消费当时的 `$project_dir/system_ext/lib64/libsurfaceflinger.so`，放在既有 SurfaceFlinger 功能补丁之后、system_ext 打包之前。可用 OP13_UI_LOG_RECORD_DIR 指定隔离报告目录，保留 mode/uid/gid，不增加 metadata 修改。本 reviewer 未执行生产入口。

既有候选 `ui-logs/native-rendering/candidate/system_ext/lib64/libsurfaceflinger.so` 只把两个 DEBUG 调用改为 NOP：`drawWallpaperAnim name=%s, enableWallPaperAnim=%d process=%f` 和 `Wallpaper-Anim: progress=%f shaderName=%s`。skip-reason、真实错误、渲染和 shader 构造保持。Binder 81/82 的 bool/status 问题另列，三个用户排除项未包含。

## 验证边界

本 reviewer 未重建或写入 ELF 候选、未读写生产输入、未修改 owner 源码、未重复 owner 整套测试、未操作手机。实机由根负责人统一执行，参考 `RUNTIME_HANDOFF.md`：比较同场景目标日志和 logd CPU，观察壁纸、锁屏、流体云、亮灭屏与渲染稳定性。替换磁盘文件不等于已映射进程加载新字节，不宣称 CPU 峰值已解决。

侧栏复核已经负责人接受，证据在 `coordinator/evidence/sidebar-review/`，本次未重开。生产 framework/SystemUI 事故恢复由其他代理处理，本项未消费相关载体或人脸旧缓存。
