# HyperOS Studio Windows 完整源码与离线构建（guest25）
版本 `op13-rust-runtime-20261211-zstd-guest-26`，上个发布版本为 guest24。本版使用同包离线工具链重编 Rust 宿主与更新后的软件运行根；旧作业不允许跨版本恢复。
本版新增 6 项一加 13 HyperOS 4 运行时与充电修复：（1）Wi-Fi `cnss2` 与全 `remoteproc` 子系统崩溃转 SSR 软恢复防死机（不改动任何 Wi-Fi `.ko`）；（2）开机完成后自动静音 `oplus_chg_v2` `-524` `dmesg` 刷屏；（3）`vendor_modprobe.sh` 幂等屏蔽孤立 `oplus_sys_hans`（`millet` 原封不动）；（4）DexKit 风格动态定位修补 `CneApp.apk` 未注册网络回调解绑崩溃并无损保留原厂签名块；（5）双开微信（`user 999`）通知渠道关闭后重进页面自动重开修复（反射 + 动态语义定位）；（6）纯 `NETLINK_KOBJECT_UEVENT` 事件驱动 0 待机耗电守护进程 `/vendor/bin/op13_shell_tempd`（真实机身温度减 2.0℃ 动态喂入 `/proc/shell-temp` 改善 PPS 快充功率）。同时完整保留 `camera_c17` 动态画幅放行、安全补丁日历自定义日期、`privacy_cloud_patch`、`fix_nci_nfc` 等全部既有能力。完整细节以 `source/port`、`source/app` 与冻结清单为准。

在 Windows NTFS 目录解开完整 ZIP，于包根运行 `.\rebuild-windows.ps1 -Action Check` 确认工具链与运行根；`-Action Test` 运行 Rust 单元测试；`-Action Package -OutputDirectory D:\op13-build` 从当前源码用离线 Rust/MinGW 与 Cargo vendor 真实编译宿主并封装 EXE。单独从当前源码重放软件根，以及由上个发布版本生成新交付，见 `source/runtime-repairs/windows-source-delta/README.md`。Rust 重编不承诺逐字节复现。

成品 WHPX、实际嵌入宿主与软件根核对记录在 verification/windows-current-*.json。
