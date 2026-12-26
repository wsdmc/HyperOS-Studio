"""Keep current Windows delivery instructions separate from historical evidence."""
from pathlib import Path

MATERIALS_PARENT = Path(__file__).resolve().parent.parent
ROOT = MATERIALS_PARENT if (MATERIALS_PARENT / "source/app/Cargo.toml").is_file() else MATERIALS_PARENT / "windows-source"
README = r"""# HyperOS Studio Windows 完整源码与离线重建材料，2026-11-19

本包对应修复版 Windows guest16，build ID 为 `op13-rust-runtime-20261119-zstd-guest-16`。运行资源继续放在历史目录 `runtime/op13-rust-runtime-20261117-zstd-guest-10/`，实际版本以该目录的 manifest 和 guest marker 为准。

此次修复保留原有补丁顺序、固定 APK/JAR 相机素材、签名材料和工具。Windows 宿主统一规范路径比较，拒绝输入、输出和缓存互相包含；跨版本恢复先检查已确认的阶段记录，再要求新 guest 验证保留盘，完成后才提交新的运行版本。PowerShell 5.1 离线重建现在以真实退出码判定 Cargo 结果，正常 stderr 警告可保存在日志中。

Windows 宿主的 47 项测试已通过，离线 Build、正式 guest16 封包和 WHPX 实际诊断退出码均为 0。本次原始输入的完整 Windows 流程退出码为 0（4277.156 秒）：20 阶段补丁、最终 normal/debug 策略编译写回、五分区 EROFS 打包、HTTP 200 输出确认和临时盘清理全部通过。验收绑定真实 CLI 进程记录，见 `verification/windows-full-rom-acceptance.json` 和根 inventory 的当前字段。guest16 修复最终策略加载相机属性列表的导入方式，缓存诊断校验真实 marker。各 build ID 使用独立缓存目录，历史结果保留原版本。

U 盘当前程序为 `G:/自动做包/HyperOS Studio Windows repaired 20261119.exe`，完整源码为 `G:/自动做包/HyperOS Studio Windows complete source repaired 20261119.zip`。Windows 与 Linux 的五分区 IMG 均已实际构建验收成功。Linux IMG 已按用户要求删除；Windows IMG 的释放操作被自动审批审核拒绝，文件仍在，实际状态以 `verification/windows-output-release-20261119.json` 为准。软件源码、程序和小记录保留。Linux 原生工具已按修复版同步，更新及清理 receipt 单独保留。

空间清理的真实状态：E 盘本次输入删除被自动审核阻止，仍占 30,391,619,976 字节；Windows 五 IMG 仍保留 11,914,866,688 字节；G 盘运行缓存清理被阻止，仍保留 10,023,475,270 字节。自动做包目录旧条目删除也被审核拒绝：最后记录仍有 18 个旧文件，三个旧目录已由不明外部操作移出或删除，不能归为本程序清理成功。准确结果分别见 `verification/windows-input-cleanup-result.json`、`verification/windows-output-release-20261119.json`、`verification/g-task-cleanup-20261119.json` 和 `verification/usb-old-versions-cleanup-20261119.json`；原始 receipt 同时保存在 E 盘修复目录。

最终 EXE 已加入实际完整验收 metadata，并用新的缓存目录在 WHPX 中重新诊断，退出码 0（15.422 秒），15 组缓存测试和 5 项集成检查通过，临时盘清理完成。实际相机安装、权限生成、属性名单和最终策略报告审核未发现新增问题；最终分区文件内容未读回，范围见 `verification/windows-final-camera-check.json`。源码中的 runtime manifest 与该最终 EXE 保持一致。

manifest 的 `validation`、旧 `cache_diagnostic_identity_repair` 等字段记录历史检查；当前 Windows 完整结果以 `current_windows_full_rom_acceptance`、`current_windows_full_rom_execution` 和 `current_windows_diagnosis` 为准。最终 EXE 和源码保留同一已验收 manifest，后续空间清理状态通过本包说明及 receipt 记录。

| 位置 | 内容 |
|---|---|
| `source/app/` | Windows Rust GUI/CLI、Cargo.lock、字体、动画 atlas、本地修改的 egui_glass 与 tiny_http |
| `source/guest/` | Linux appliance worker、流水线适配桥、恢复校验及阶段测试 |
| `source/port/` | 完整移植模块和固定素材，保留已有 APK/JAR/ZIP、相机 helper、TSV、签名流程及策略来源 |
| `source/runtime-build/`、`source/runtime-repairs/`、`source/validation-tools/` | 运行环境构建实现、历史修复和验证入口 |
| `runtime/op13-rust-runtime-20261117-zstd-guest-10/` | guest16 manifest、SquashFS、Linux kernel/initrd、Windows QEMU、许可证及工具 |
| `offline-build/rust-toolchain/`、`offline-build/mingw64/` | Windows GNU Rust 1.100.0 与所需 MinGW/binutils |
| `offline-build/cargo-vendor/` | 锁文件对应的 440 个 registry 包，本地修改依赖另存于 app/vendor |
| `source/ui-assets/` | 用户原 GIF、模型、来源说明和已生成 PNG atlas |
| `BACKUP-INVENTORY.json`、`THIRD_PARTY.md`、`licenses/` | 文件元数据、实际构建结果和第三方材料说明，不计算摘要 |

在 Windows x86_64 保留本包目录结构，用 PowerShell 执行：

```powershell
& '.\rebuild-windows.ps1' -Action Check
& '.\rebuild-windows.ps1' -Action Build -OutputDirectory 'D:\HyperOS-build'
& '.\rebuild-windows.ps1' -Action Test -OutputDirectory 'D:\HyperOS-build'
& '.\rebuild-windows.ps1' -Action Package -OutputDirectory 'D:\HyperOS-package'
```

`Check` 检查必需材料和 runtime 版本。`Build`、`Test` 使用包内 cargo/rustc 和相对 vendor 路径，以 `--locked --offline --target x86_64-pc-windows-gnu` 执行；结束恢复调用进程原环境。`Package` 编译宿主，再把本包 runtime 嵌入新 `HyperOS Studio rebuilt.exe`，结果记录在指定输出的 `rebuild-result.json`。封包目标需是新文件；可用 `-PackageOutputPath 'D:\HyperOS Studio.exe'` 指定不同卷上的新文件，避免额外大副本。GUI 宿主通过 Process.WaitForExit 等待真实封包结束。

ROM 输入由使用者提供，软件读取已解包分区、contexts、fsconfig 和原 UUID/options。Linux 符号链接可使用现有 UTF-16-LE Cygwin marker；NTFS 上只有实际发生大小写碰撞的目录需要启用大小写区分。exFAT 无法同时保存 `ES-Vodafone` 与 `es-vodafone`。本次临时 Windows 输入从原始 Linux lower 导出到 `E:/MIO/HyperOS-Studio-validation-20261119/inputs`；验收成功后请求清理，但自动审批审核阻止实际删除，输入仍保留 30,391,619,976 字节。原始来源、程序与完整源码保留，本包不包含 ROM 输入。

跨版本继续作业只接受 manifest 明确允许的旧版本和阶段边界。已经开始后续补丁或打包的现场，仍需要对应版本完成；新 guest 在确认真实状态前不改变旧版本归属。保留盘和作业目录由程序自身标记，继续作业使用原输入。

SquashFS 保存 Linux 权限、符号链接和 NDK/JDK/Python/GNU 工具闭包。Windows 解压 `source/port/` 不会自动恢复所有 Linux 元数据，Linux 源码恢复需按 inventory 处理。改 guest/PORT 后需要重建 rootfs、更新 build ID 和 manifest；Windows 重建入口只重编宿主并封装随包资源。

第三方预制运行工具与固定 APK/JAR 保留各自来源和许可。本包不承诺全部第三方产物可从源码字节一致重建。动画宿主构建复用已生成 PNG，重新生成模型输出所需 Python/ncnn/Vulkan 环境不属于 Windows Rust 离线编译依赖。详见 `source/REBUILD.md` 与 `THIRD_PARTY.md`。

本次验证仅为离线构建；手机启动、硬件功能和 SELinux 运行结果需真机确认。
"""
REBUILD = r"""# 完整源码的重建入口

本说明对应 Windows guest16 修复版及完整离线材料。原精选源码说明保留在 `REBUILD-selected-source-final10-original.md`；历史构建脚本中的版本和电脑路径是其来源记录，执行前按实际环境调整。

包根 `rebuild-windows.ps1` 使用 Rust 1.100.0 / Windows GNU 工具链、随包 MinGW/binutils 和 440 crate vendor。宿主源位于 `app/`，相对 Cargo 配置指向 `../../offline-build/cargo-vendor`，保留 app/vendor 两个本地修改依赖和 static CRT 参数。

```powershell
& '..\rebuild-windows.ps1' -Action Check
& '..\rebuild-windows.ps1' -Action Build -OutputDirectory 'D:\HyperOS-build'
& '..\rebuild-windows.ps1' -Action Test -OutputDirectory 'D:\HyperOS-build'
& '..\rebuild-windows.ps1' -Action Package -OutputDirectory 'D:\HyperOS-package'
```

`Build` 和 `Test` 使用 `--locked --offline --target x86_64-pc-windows-gnu`，Cargo 的 warning 与 stderr 可重定向，真实非零退出仍使脚本失败。Package 封装兼容路径 `../runtime/op13-rust-runtime-20261117-zstd-guest-10/` 中的 guest16 资源；manifest 的完整 build ID 是 `op13-rust-runtime-20261119-zstd-guest-16`。`-PackageOutputPath` 可直接指定其它卷的新 EXE，封包使用 Process.WaitForExit 和 Windows 原生参数转义，支持空格、中文和尾反斜杠路径。

`port/` 是完整模块和固定素材树，保留相机 compat ZIP、aapt2、baseline/helper、TSV、extensionless contexts 以及已有签名材料。`guest/` 负责安全导入、OverlayFS 阶段、策略、五个 EROFS IMG、输出确认和最小恢复现场。此次跨版本恢复校验先读取 host 已确认的导出记录，再由新 guest 核对真实保留盘，成功 ready 后才提交版本归属。

runtime 的 SquashFS 原生保留 Linux inode 元数据、NDK r25c、OpenJDK21、Python 和 GNU/ELF 依赖闭包。Windows 源码恢复不等于恢复全部 Linux 权限，需使用根 inventory 的 mode/uid/gid/symlink 记录。改 guest 或 PORT 后应在 Linux staging 中更新源码、重建 SquashFS 和 manifest，并使用新 build ID。Windows 离线入口不自动重建 Linux rootfs 或所有第三方预制工具。

ROM 输入需独立提供。本次从实际 Linux lower 导出 13 个所需分区及完整 metadata，符号链接使用现有 guest 支持的 Cygwin UTF-16-LE marker。三处大小写碰撞的父目录在 NTFS 上启用区分，文件名和内容保留；G 盘 exFAT 用于输出与 runtime 缓存。该临时导出的删除请求被自动审核拒绝，实际输入仍在；来源、metadata 和拒绝结果保留在小记录中。

`ui-assets/original-logo.gif` 是用户原素材，app 的七页 PNG 和帧表可直接重编宿主。重新跑模型须另准备历史 prepare-logo.py 要求的 Python/ncnn/Vulkan 环境。第三方预制工具与固定 APK 的来源、已取得源码及重建限制见 `../THIRD_PARTY.md`。

当前 Windows 完整实际作业退出码为 0，20 阶段和五 IMG、最终策略写回及双端清理均验收成功。真实进程记录和验收在 `../verification/windows-guest16-full-rom.json`、`../verification/windows-full-rom-acceptance.json`，根 inventory 保留当前字段及注明版本的历史结果。Linux 同来源 IMG 验收后按用户要求释放，软件源码与程序保留。本次不计算 MD5/SHA256，不读回、解码或挂载 IMG，不做手机操作。
"""

(ROOT / "README.md").write_text(README, encoding="utf-8")
(ROOT / "source/REBUILD.md").write_text(REBUILD, encoding="utf-8")
print("Updated current Windows README and rebuild instructions")
