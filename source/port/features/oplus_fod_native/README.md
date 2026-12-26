# ROM 内置指纹事件与速启
入口由 devices/oneplus13/native_integration.py 调用 patch.py；Java 辅助类在 ROM 的 SystemUI 内，不依赖 LSPosed。
原有 Xiaomi 动画/认证/速启设置仍由原组件控制。新增受 DEVICE_POWER 保护的指纹按下/抬起广播，来源是 system_server 接收 op13_fod_bridge 输入；记录真实触摸寿命，避免 dismiss 的合成 onTouchUp 丢掉长按状态，并在手指释放后取消过期速启。速启延迟为 350ms。
KO 全部放 system/system/fixko，加载由 fix_oplus_ltpo/native 的唯一 loader 负责：boot_completed 后等待 tp_notify，再 FOD、再 LTPO。
使用当前工程 SystemUI 代码执行补丁，只替换动态定位的 DEX；原签名材料由上游 apk_patcher 保留。以下圈图修订由用户最新指定规格显式启用。
验证：Java/D8 编译和 Apktool 组装通过，输入与 receiver 合约已检查；真实动画、指纹识别和速启仍待设备验证。
撤销：从同版官方代码重新构建目标 DEX，保留其他正确补丁，移除本 helper 调用；仅删除本模块 KO、RC 和精确 metadata/策略条目，不覆盖整个 metadata 文件。

## 指纹圈图片精调

用户将最终目标改为原图 8px，并要求锁屏、AOD、应用内指纹验证和录入保持一致。`patch_ring.py` 提供 `patch_archive(candidate, report, spec_path)`，在 SystemUI DEX finalize 后、安装前处理候选；输入图片直接取当前候选。设备配置由组合入口传入 `config/fod_ring.json`，包含五状态各自几何及 `target_stroke=8`。

| 静态状态资源 | 使用场景 | 画布 | 外径 | 原线宽 | 峰值 alpha |
| --- | --- | --- | --- | --- | --- |
| finger_circle_image_normal | 普通锁屏/深壁纸/密码层 | 158×158 | 150 | 13 | 128 |
| finger_circle_image_light | 浅壁纸锁屏 | 158×158 | 150 | 15 | 128 |
| finger_circle_image_grey | 应用内指纹认证 | 150×150 | 150 | 13 | 255 |
| finger_circle_image_grey_enroll | 录入 | 150×150 | 150 | 13 | 102 |
| finger_circle_image_aod | Dozing 且 Keyguard | 228×228 | 150 | 13 | 128 |

五种资源各有 default/440dpi 两变体，共 10 条 PNG/WEBP。各自外径、中心、画布、颜色和外缘 RGBA 均保持；只减少当前图片的内缘 alpha。AOD 228 画布的 39px 边距不改变圆的150px外径。所有静态圈均由 `getFingerIconResource` 选择，走 `FrameAnimation.draw(I)` → `decodeBitmap(res,false)` → `BitmapFactory.decodeResource`，随后矩阵 scale=1，只居中平移。`resources.arsc` 原样不变，因此 440dpi 图在 640dpi 下外径约 218.18px、8px线宽约11.636px；480dpi下约8.727px。用户这里的8px沿用原图线宽语境。

按当前图片轴向 alpha 与几何识别线宽；当前8px保持，较粗时只削减内缘，低于目标（如历史4.33px）明确拒绝，需要提供对应原图。画布、外径、颜色、几何或资源映射不符时停止。32×32子像素覆盖计算内圆反锯齿，当前五种图的四个轴向 alpha 线宽均精确8.0px。再次处理目标返回 `already_target`，不会重复变细。

依赖 Debian `python3-pil`（包含WebP支持）。资源定位使用仓库配置 Apktool JAR 内置 aapt2，实际 ZIP 路径按资源名和配置读取，不固定混淆路径。要求唯一资源、恰好default/440dpi、没有其它资源共享条目。WEBP使用lossless/exact并回读验证所有RGBA不变；PNG仍为PNG。ZIP更新、zipalign、原Signing Block和非目标条目契约复用仓库流程，不重签，不重新编译资源表。

实际验证记录在 `devices/oneplus13/session_evidence/runtime-feedback-20261104/fod-ring/`：`all-states-8px-build/ring.json`、`all-states-8px-idempotence/ring.json`、`all-states-8px-comparison.png`。最新候选 `MiuiSystemUI-8px.apk`，只有10条图片变化；资源表、全部DEX和其他条目契约通过，原签名块回插成功。前版4.33只改normal的记录是历史，不再作为最终目标。真机效果由主流程热更新后记录。

按压识别动画使用独立 raw 解码和动画缩放，不属于静态指纹圈，不改动这些动画帧。撤销时从同版来源恢复十条静态图并执行相同ZIP/签名块流程，保留当前DEX和其它资源，不整包覆盖SystemUI，不改变metadata路径或权限。

## 速启立即侧滑修订

真实输入证明F5 UP是离开指纹区域，能比屏幕BTN_TOUCH UP早408–1013ms。旧native共用live导致立即侧滑在350ms展示前被误判松手。`FodEvents.java`恢复综合LSP的独立pointer生命周期，F5仅记录区域/控制原指纹触摸；DOWN按Up→Down→catch=true重放。保留官方认证/用户开关/配置门槛和350ms延迟，不凭只有F5的事件强开速启。当前helper增加定点RomFod时序日志；真实helper的6种事件序列回归与javac/D8通过。详细对照及原始时序证据在 `runtime-feedback-20261104/fod-quick-open/lsp-comparison.md`，真机结果由主流程复测记录。

真机时序追加：SystemUI PID11814 的 `fod-quickopen/final-runtime-trace.txt` 已捕获两次核心成功链。17:55:37：F5区域UP在调度后261ms，pointer仍true；366ms展示时allow=true。17:56:57：区域UP在266ms，365ms展示allow=true，987ms才真实pointerUP。另3次在166/187/286ms提前离屏均未观察到showRun，保留了真实松手取消。结构化结果为 `fod-quickopen/runtime-verification.json`。核心误拒问题已获运行日志验证；日志无显式显示状态，不宣称亮屏/两段AOD三状态全部通过，用户主观速启反馈仍待确认。

## 自动化输入与寄存器安全（2026-11-05）

速启门控通过 show 日志和 QuickOpenView 类型定位。插入布尔结果使用新分配的局部寄存器，不再假定原 v3 已不使用；单参数 helper 使用 invoke-static/range。旧的同功能门控按完整指令关系识别后升级，新门控重复执行保持幂等。

tools/native_smali.py 的 reserve_locals 保留原代码所有寄存器的物理编号：原参数先复制到原槽，再把原 pN 操作数变为其 vN 别名，新增 scratch 位于旧总寄存器数之后。调用者必须为新增指令选合适的编码范围，超过安全范围会明确拒绝。

局部验证：当前已验收 QuickOpen runnable、FOD manager 类升级后组装 DEX 通过；寄存器重排、已有 v3 仍活跃、标签变化和幂等均有回归测试。整体 APK 构建与真机效果由组合流程记录，不将这些局部测试当成真机验证。

2026-11-05 DEX 回编复跑：速启门控通过已注入的 helper 调用、紧邻的视图字段加载、结果寄存器和提前返回分支识别；scratch 必须只用于结果及该分支。不会用注释或标签名作为已修复标志。调用/分支受损明确停止，旧固定寄存器门控只在完整匹配后升级。完整类和高寄存器样例均经过 Smali → DEX → 反编译 → 再 patch 验证。
