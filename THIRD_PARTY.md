# 第三方材料

本次完整备份除原精选源码/条款外，加入 guest08 完整 PORT 固定二进制输入、runtime237 原运行组件、原 GIF、Windows Rust/MinGW 工具树及 Cargo vendor。它们保留原条款与权利，不统一改标 MIT。本包根离线入口只重编译 Windows Rust 宿主并复用原 runtime，不承诺所有第三方工具可作字节一致源码重建。

`offline-build/cargo-vendor/` 实际保存 440 个 registry 包，与 frozen Cargo.lock 的 440 项 name/version 全部对应；这是全锁文件源码供应数量，不是最终 Windows EXE 的链接数量。`source/app/vendor/egui_glass`、`tiny_http` 为本地修改依赖，单独完整保留。原 Cargo vendor metadata 原封保留，本次没有计算其摘要。`licenses/RUST-DEPENDENCIES.md` 的 200 项仍指历史 Windows解析图，不用440替换其既有链接/条款范围。

Rust 1.100.0 工具链直接复制已有 `stable-x86_64-pc-windows-gnu`，保留 `offline-build/rust-toolchain/share/doc/rust/COPYRIGHT*.html`、Cargo LICENSE 和 rustlib manifest。`rust-mingw` 自带 GCC 仅供链接，原 `GCC-WARNING.txt` 已保留；本包另保存已有 MinGW/binutils 与其 `share/licenses/`、package来源记录，不宣称新的完整 C/C++ 编译器交付。

`runtime/op13-rust-runtime-20261116-zstd-guest-08/` 原树含 QEMU、glibc Linux appliance、kernel、initrd 与 staged NDK/JDK/Python 等工具及原 runtime notices。`source/port/` 完整保留用户既定流程的 ZIP/APK/JAR/native/policy/signing 材料；文件名、大小、mode、uid/gid/symlink记录不替代原材料权利。

应用自己的 Rust 源码采用 MIT，正文见 `source/app/LICENSE`。Cargo、字体、shader、运行组件分别保留原条款，不把它们统一改标为应用的许可证。

Windows Cargo 解析图包含 200 个第三方依赖（保守包含构建依赖），383 份选取 notice；所选条款没有未补齐项。详细版本、原条款与替代条款选择见 `licenses/RUST-DEPENDENCIES.md`、`cargo-index.json`、`cargo-coverage.json` 和各 `licenses/cargo/` 子目录。Jam3 Gaussian MIT 和字体的 OFL/Ubuntu/Unicode 等独立条款保留。本轮 Cargo.toml/Cargo.lock 与此前交付一致，UI 源码和资产变化没有引入新的 Cargo 依赖。

运行时许可证见 `licenses/runtime-external-notices/` 和 EXE 解包缓存中的各组件 `COPYING/LICENSE` 文件。QEMU 精确供应商提交为 `e470268ff446ec56728215a987ed166d5ed8fb64`；34 份对应源码归档共 152,401,170 字节，保存于 `licenses/corresponding-sources/qemu/`。15/15 顶层 gitlinks 和两份 EDK2 的直接依赖已取得。剩余旧固件来源、深层独立工具/测试源、MSYS2 当次包锁定和构建资料的缺口如实列在 `evidence/reports/runtime-qemu-corresponding-source.md`，不声称完整对应源码或字节一致重建已证明。

玻璃基于保留 MIT notice 的 egui_glass；vivo 光效与 Aster 全景用于研究材质和交互，实际桌面实现与其运行系统不同。私有 Nyako 仓库未加入交付；Aster 和 GPL unmpkg 实现没有复制或链接进 MIT 应用。Wallpaper Engine 官方素材只用于本地格式验证，未加入产品。

用户给定 logo 以原 27 帧生成 CUnet 超分 atlas。离线生成采用 `nihui/waifu2x-ncnn-vulkan` 提交 `a86cfb043e6482b5f08778a114df9b5faf6e73b7` 的 `models-cunet/scale2.0x_model`，以 Tencent/ncnn `1.0.20261020`、提交 `7e36d25cb153092ba87a60530455c7376fedf452` 执行纯 2 倍缩放与 8 路 TTA。应用仅嵌入生成后的 PNG，不嵌入模型或 Python 推理工具。

实际保留的条款包括 waifu2x-ncnn-vulkan 的 MIT notice、原 waifu2x 的 nagadomi MIT notice，以及 ncnn wheel 的 BSD-3-Clause 和随附组件原条款。选用的 CUnet .param/.bin 来自上述固定提交的仓库 models/models-cunet/；标志超分来源报告将其记为仓库 MIT，并同时保留原项目来源。此次未另取得 CUnet 单独的权重条款文件；具体来源与条款证据见该报告和 sources.json，不增加独立权重许可声明。RealCUGAN 仅用于比较，其包装 MIT notice 单独标为研究材料，未推定 bilibili 原模型的独立许可。

工具 notice、模型来源、权重适用条款的证据和复现命令以 [标志超分报告](evidence/ui-final10/logo-superresolution.md) 为准；保留 notice 位于 `source/ui-assets/notices/`。MIT 应用许可不会改变用户 logo 或模型权重的原有权利。原用户 GIF 现保存在 `source/ui-assets/original-logo.gif`。新电脑需要重新生成资产时，按 [source/REBUILD.md](source/REBUILD.md) 准备 Python/ncnn/Vulkan 工具；Windows host离线重编译可以直接复用已生成资产。
