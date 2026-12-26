# 当前 Windows 软件根重建
本目录包括 `security_release.py`、其本地模块 `appliance_format.py`、冻结清单 `release-files.json`、各路径的实际属主/模式记录 `effective.json`。
在装有 squashfs-tools 的 Linux 上，以 root 运行 `python3 -B security_release.py replay --bundle /path/to/extracted-source --workspace /fresh/linux/work --out /fresh/rebuilt.squashfs`。workspace 预先建在 ext4 等原生文件系统；不得与源码包重叠。
该命令从当前包内的软件根解出完整工具/系统，从 source/port 与 source/guest 重放本次涉及的工作者文件，检验删除路径和重新生成的软件根。不需前一版、手机或 ROM。改动宿主用主目录离线 Rust 命令。软件根的压缩字节不保证完全复现。

升级构建的工作步骤：先用随包 appliance_format.py 的 prep 子命令和上一版本配对的 EXE/ZIP，得到独立 Linux 工作目录的 candidate。将上一版本源码包的 offline-build、source/app、source/guest、runtime 及 rebuild-windows.ps1 解在 Windows NTFS。使用冻结清单和平台覆盖执行 security_release.py stage；runtime 生成新 squashfs、manifest 与离线 PowerShell guard；在 Windows 跑 Test、Package；用 verify、diagnose、archive 核对并生成完整源码；每个子命令的参数见 --help。正式交付 op13-rust-runtime-20261211-zstd-guest-26 的证明见包根 verification。历史记录仅说明历史验收。
