# MTP 与 DownloadProvider 候选修订

本候选只处理当前 APK 已取证的进程隔离、开机空闲自杀链和最大版本码。外层 `apply.sh` 由集成方处理 metadata 与 sidecar；本目录没有生产写入入口改动。

MtpService 校验包名 `com.android.mtp`、共享 UID `android.media`、唯一 application、唯一 USB_STATE receiver 和 MANAGE_USB service。application 与明确指定 media 进程的组件迁移至 `android.process.mtp`；其余组件继承 application 或已经明确使用该进程。未知 process、multiprocess/isolatedProcess、归一后组件名冲突和无效 activity-alias 目标均失败。alias 必须继承真实 activity 的进程，不接受不起作用的 alias process 属性。

DownloadProvider 从当次解码的全部 DEX 发现 `boot_kill_timeout` 的 getLong/putLong、开机 HandlerThread、clock/log/self-termination 关系及 DownloadService lifecycle caller。保留 getter 返回 -1、kill-period 返回 false 和 boot-idle check 立即返回的原防自杀功能。setter 在实际 putLong 的宽寄存器入口前写 -1，验证 Editor 的生产方法定义、dispatch、receiver、结果流、key 参数、宽寄存器配对、无别名和 apply/commit 结果续接。未知指令、分支、标签或多候选在 decoded 文件写入前失败。旧参数前缀 guard 在升级时移除，避免它影响 Editor/参数语义；其余方法与共享崩溃处理的 killSelf 保留。

两个包的 versionCode 均为 `2147483647`，保留 versionName。当前输入版本必须在 Android 正整数范围内；manifest 与 Apktool 版本冲突或非零 versionCodeMajor 拒绝。最大版本阻止普通较低版本升级，不阻止同版本替换、强制降级或删除后重装。

构建继续调用现有仓库 Apktool、apk_patcher/ZIP 增量写入、zipalign 和 apk_signing_block.py。原 META-INF 与 Signing Block 原样保留，没有新签名、测试签名或证书替换。内容改变仍会使原 v1/v2/v3 内容签名校验失效；保留证书材料不等于内容签名有效。

验证记录位于本候选上级 `apk/validation/`；38 项当前输入派生测试和原7项语义回归覆盖未知结构拒绝、旧 guard 升级、宽参被原代码覆盖、range/寄存器别名、类/方法更名与 DEX 迁移、组件有效进程与重复执行。真实 APK 从生产 project 只读复制到验证目录，build 后再次重新解码，重复执行要求零 APK 写入。当前 APK 通过不代表未来所有版本都受支持。

2026-11-14 已接入两份框架并运行到当前 ROM 工程，手机与 IMG 未更新。两模块共享 common/fix_mtp/stage_usb.py 与 transaction.sh：所有候选和 metadata 预检成功才发布，重复无变化保留 sidecar，仅内容变化才清理本 APK 的编译缓存与元数据。默认最终 usb 阶段执行；显式选择 services 也补 usb。真机 MTP/下载行为与开机稳定性仍待设备验证。回退使用用户已有产物或输入重建，不自动保存回滚 APK/IMG。
