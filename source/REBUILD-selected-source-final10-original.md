# 源码与重建

宿主源位于 `app/`，当前交付为 final10；运行时仍为 `op13-rust-runtime-20261116-zstd-guest-08`。使用 Rust 1.100.0、`x86_64-pc-windows-gnu` 和相应 GNU 链接工具。Cargo 锁文件、本地修改依赖、字体及既有 guest08 文本源保留。 单 EXE 为 2,545,332,931 B，冻结宿主为 40,426,496 B；40/40 release tests 通过，release build 和封包均退出 0。运行不需预装 WSL、Python、Java 或联网补工具。 本轮更新宿主全景跟随、光照范围、外观控制与紧凑布局，继续使用既有标志超分资产。运行组件与 ROM 保持历史来源；真实 ROM 全流程成功记录属于历史 final05/guest08。

安装相应 Rust 工具链及 GNU 链接工具后，在 `app/` 执行：

```powershell
cargo build --release --locked
cargo test --release --locked
```

依赖已缓存时可加 `--offline`。交付没有再次复制整个 Cargo/toolchain 缓存，因此第一次从源码构建通常需要下载依赖。最终应用运行不受此开发依赖影响。GNU 构建的 raw-dylib 还要求 `dlltool`/`as`，应使用与工具链兼容的 binutils。

只重建宿主时，可以复用交付 EXE 的已验证运行组件：

```powershell
& '..\HyperOS Studio.exe' extract --cache '.\rebuild-cache'
& '.\app\target\release\op13-desktop.exe' package --source '.\rebuild-cache\op13-rust-runtime-20261116-zstd-guest-08' --output '.\HyperOS Studio rebuilt.exe'
```

封包目标必须是新文件。解包缓存内含 `manifest.json`、SquashFS、kernel、initrd、Windows QEMU 和运行组件；它们不是 ROM 输入。宿主 `--runtime '<组件目录>'` 可直接开发运行。按实际目录调整以上相对路径。

`guest/` 是正式适配桥，调用 `port/devices/oneplus13/run_port_modules.py` 和原模块入口。guest07 加入杜比 1.0.7 的一次性 guest06→guest07 阶段迁移；guest08 的 helper 将该历史迁移描述与实际执行 runtime 分开。`dolby_migration.py`、`guest.py`、`pipeline_adapter.py` 及精确内容为 guest08 ID 加换行的 `runtime-build-id` 必须一起放进运行时；build marker 位于 `/opt/op13/runtime-build-id`，模式 0644。本次真实杜比已由 guest07 attempt 2 完成，guest08 恢复只验证其 stage、迁移 marker 和 numbered applied report，不重新执行或改写来源；guest08 新执行才记录 guest08。

当前 guest08 manifest 仅接受 guest07 升级，并要求 `patch:upstream-policy` 和 `patch:policy` 的 stage key 均不存在，failed/cancelled 也不算未开始。它不直接接收 guest06。失败 USB 以新 attempt 自然重试，保留此前成功阶段和一次输入导入；兼容判断由宿主读取最新完整 ACK 的 guest-state 完成，不应人工修改状态。

`port/` 是本次私有暂存里的文本实现。杜比四个源文件仍为已审查的 1.0.7，管理器和固定载荷仍为原来源。相对共享 port，guest08 有两处明确私有差异：`common/privacy_cloud_patch/verify_classes.py` 仅增加 `F` 的精确 `0.0f` 正零默认值归一；`common/fix_mtp/patch_usb_configfs.py` 使用本次隔离 USB 修复版。没有改负零、其它类型、方法验证、APK 签名材料、固定 payload 或补丁 recipe11。guest08 比较 315 个选定文本源，313 个与共享源一致；实际 staging 三路径 delta、bundled fixture 和最终 parser 确认见 `../evidence/validation/runtime-usb-repair-20261116/`，不能称为共享源码全同。

USB parser（28,215 B）与其验证 test（34,818 B）来自隔离 `validation/usb-configfs-repair-20261116/source/common/fix_mtp/`，不能用旧共享 parser 覆盖交付 source。修复只识别精确互斥的 `ro.boot.ramdump=disable` 普通 MTP 与完整 enable/selector 0、1 诊断分支，保留诊断 raw text；未知、重叠、不完整及额外破坏性 action 仍拒绝。旧支持布局的输出和 report 保持一致，签名、阶段顺序和 production import 预检保持原流程。实际 bundled Linux USB fixture 为 22 tests / 164 checks / 142 subtests、exit0，杜比为 31 tests / 69 checks、exit0；Windows USB 一项 symlink 负例曾跳过，bundled Linux 已覆盖。

`runtime-repairs/usb-configfs-guest08/` 保留旧 parser 基线、完整五份小型 RC fixture 与修复 diff/说明，供临时工程验证；这些 RC 是测试输入，不能作为生产替换模板。可在独立临时目录运行验证，或按实际位置修改路径：

```powershell
python -B '.\port\common\fix_mtp\test_patch_usb_configfs.py' `
    --patcher '.\port\common\fix_mtp\patch_usb_configfs.py' `
    --baseline-patcher '.\runtime-repairs\usb-configfs-guest08\baseline_patch_usb_configfs.py' `
    --report '.\usb-fixture-result-new.json' `
    --current-system '.\runtime-repairs\usb-configfs-guest08\fixtures\current-system.rc' `
    --current-vendor '.\runtime-repairs\usb-configfs-guest08\fixtures\current-vendor.rc' `
    --current-base '.\runtime-repairs\usb-configfs-guest08\fixtures\current-base.rc' `
    --current-root-rc '.\runtime-repairs\usb-configfs-guest08\fixtures\current-root-rc.rc' `
    --current-importer '.\runtime-repairs\usb-configfs-guest08\fixtures\current-importer.rc'
```

`runtime-build/`、`runtime-repairs/` 和 `validation-tools/` 保留实际构建及验收命令，包括 `build-guest08-runtime.py`、`assemble-guest08-runtime.py` 和历史 wrapper/finalizer。历史收尾脚本不属于本轮 UI 更新入口。builder/assembly 使用本次冻结 guest07 前驱、新 candidate、原私有 staging 和 fixture 路径；assembly 以硬链接附加未变运行资源，源码树不另复制这些 payload。重建最小 Linux 前，先调整 `build_root.py` 的 `TASK/STAGE/PORT/NDK/PACKAGES/RELEASE` 和各集成脚本路径，备齐源工具与固定载荷；不要直接在用户已有目录上重放历史修复脚本。旧 `prepare-delivery-source.py`、`refresh-delivery-final05.py`、`sync-delivery-final-tools.py` 保留 guest06/guest07 的当时输入及固定路径，不能用于当前 guest08 同步。guest08 历史文本源同步为 `refresh-delivery-guest08.py`，清单见 `../evidence/reports/delivery-guest08-source-sync.json`。本轮 final10 宿主 UI 的精选同步使用 `validation-tools/ui-delivery-sync.py`，最终清单见 `../evidence/reports/ui-delivery-sync-result.json`。上述开发脚本不是新电脑一键重建入口。

全新 Linux 运行时使用 glibc 依赖闭包、只读 zstd SquashFS 和独立 ext4 工作盘；直接用 musl 替换不能保证现有 JDK/NDK/Linux/Android ELF 兼容。本次 runtime 使用的 appliance kernel 与目标手机 kernel 是两件事：appliance 为 `7.0.0-43-generic`，手机模块 ABI 由每次底包的实际内核参数决定。

固定二进制模块、源 APK、ROM 树、私有设计参考和 Wallpaper Engine 客户端没有复制到文本 source 树。固定模块材料仍在交付 EXE 的只读 root 内，完整 ROM 构建时按原源码和来源生成当次候选。需要重建 root 时可在独立 Linux 目录解包已提取的 SquashFS，再应用明确的源码改动和重封包；修改后重新确认 manifest 和兼容边界，不要把改动后的 root 沿用旧 build ID 供缓存或旧作业恢复。

`../licenses/corresponding-sources/qemu/` 保存精确供应商源码、已取得的子模块和本地 Windows UTF-8 资源修改脚本；四份旧固件模板/FCode revision、部分更深独立工具/测试来源、供应商当次 MSYS2 包锁定和构建日志仍未取得。现有材料不能证明整个第三方预编译运行时可作字节一致重建。详见 `../evidence/reports/runtime-qemu-corresponding-source.md`。

本轮标志生成源码位于 `ui-assets/prepare-logo.py`，生成后的七页 PNG、`logo-frames.json`、`logo-pages.rs` 位于 `app/assets/`。本次选用的 CUnet `scale2.0x_model.param/.bin` 保留在 `ui-assets/models-cunet/`，仅用于开发期资产重建。原用户 GIF 和 Python 依赖不会加入此精选源码树；应用 EXE 已嵌入生成资产，直接重建宿主可以复用这些资产。重新生成时准备标志超分报告记录的模型、Python/ncnn 版本与原 GIF，在独立目录执行参数化命令：

```powershell
python -B '.\ui-assets\prepare-logo.py' `
    --source '<原用户 GIF 路径>' `
    --dest '<独立候选 app/assets 目录>' `
    --evidence-dir '<独立资产证据目录>' `
    --model-dir '<记录提交的 models-cunet 目录>' `
    --ncnn-libs '<ncnn 1.0.20261020 Python 库目录>' `
    --gpu 1
```

`--gpu 1` 是本机本次 Vulkan 设备编号，应按复现环境选择；`--gpu -1` 可使用 CPU，无法据此承诺 GPU/CPU 位级结果一致。超分先对原 562×562 内容裁切执行实际 CUnet 到 1124×1124；恢复原 alpha 后以预乘 alpha 过滤生成目标尺寸，仅在不透明内部施加有界亮度细节增强。27 帧与原延时保留，七页边长均不超过 2048。模型来源、工具许可证及权重条款见 [标志超分报告](../evidence/ui-final10/logo-superresolution.md)；原始 notice 在 `ui-assets/notices/`。

单 EXE 为 2,545,332,931 B，冻结宿主为 40,426,496 B；40/40 release tests 通过，release build 和封包均退出 0。运行不需预装 WSL、Python、Java 或联网补工具。

[final10 便携验收](../evidence/ui-final10/portable.json)：最终单 EXE 在空 PATH、无外部运行时变量和中文/空格/emoji 目录下通过；首次展开 4.761 秒，缓存复用 0.120 秒，WHPX 8.995 秒、TCG 56.846 秒。两种 guest 均成功清理工作盘，无归属目录清理按预期拒绝。

[native-review](../evidence/ui-final10/native-review/result.json)：final10 深紫/深色 WGPU 启动截图6帧，覆盖应用100/125/150%、紧凑主界面和外观首屏。root 已查看全部6张 PNG，目录按钮和资源数值完整，两条滑杆有主题色及独立数值。未新自动点击缩放、切输入页或滚动高级/外观面板；截图位于滚动视口时不代表完整内容验收。 [packed-gui](../evidence/ui-final10/packed-gui/result.json)：final10 单 EXE 在空 PATH、无外部运行时变量下启动深紫/深色 WGPU GUI 并正常退出0；root 已查看1650×925实际 framebuffer。

本轮 final10 的实际 GUI metadata 记录原生系统 DPI、应用 zoom、鼠标/点光和渲染器；PNG 需要实际视觉审阅。历史空 PATH、便携运行、缓存复用、WHPX/TCG 与清理证据保留其原版本来源。图片、视频、裁切、图片/视频 MPKG、独立主题恢复与媒体重启验收属于历史 final08，本轮未重新执行这些媒体验收。

全景映射以保存的 `Crop` 为基准，先计算基础裁切，再用独立 overscan 预留全景移动余量。调整跟随强度保留裁切基准，crop 达到边缘时仍可双向移动；`parallax = 0` 关闭跟随与额外余量。预览使用完整玻璃材质、独立背景映射及自身 clip，显示跟随；拖动 crop 时暂停跟随。

光照设置新增 `light_radius`，默认 110、范围 1..150 逻辑像素，表示亮度减半处的半径。范围同时调节玻璃面散射与动态亮边；点光位置来自真实鼠标坐标，圆角轮廓保持原定义。鼠标离窗时冻结最后 center，仅 fade alpha，动态 intensity 最终为 0；重入即更新到当前鼠标位置。“恢复光照默认”恢复范围、高度、强度和粗糙度；旧配置缺字段时使用默认值。外观首屏的全景跟随与光照范围使用两条全宽滑杆、独立数值输入和主题色轨道。目录选择按钮宽 40 逻辑像素并使用固定行布局；source scroll 设置 AlwaysVisible、关闭 floating，紧凑布局减少空白。八主题、16 个独立媒体/裁切槽、每套主题独立 reset 与七页标志 atlas 保留。当前实际验收见上面的版本化 GUI/行为报告；历史 final08 成功不计作本轮复验。

[final07 native-review](../evidence/ui-history/final07/native-review.json)：历史 final07 原生 GUI 收集成功：48 帧覆盖八主题明暗、系统 125% 显示缩放、应用 100/125/150%、窗口/最大化与玻璃内外边界；记录的鼠标与点光物理坐标误差为 0。它不覆盖 final08 新光照范围及恢复按钮。 [final07 portable](../evidence/ui-history/final07/portable.json)：历史 final07 封包在空 PATH、中文/空格/emoji 目录下实际通过首次展开、缓存复用、WHPX/TCG、成功清理及无归属目录拒绝；不计作 final08 便携验收。 [final07 packed-gui](../evidence/ui-history/final07/packed-gui.json)：历史 final07 单 EXE 的原生 GUI 启动退出 0，WGPU/Vulkan/RTX4050 framebuffer 为 1650×925；不计作 final08 最终封包验收。 [final07 theme-reset-failed](../evidence/ui-history/final07/theme-reset-failed.json)：历史 final07 主题恢复 harness 的实际结果为失败，11 项均未通过，不能作为恢复主题或持久化验收成功；后续修复与 final08 完整用例成功结果单独保留。 [final08 interaction-review](../evidence/ui-history/final08/interaction-review.json)：历史 final08 的12个完整主题重置、媒体、MPKG、裁切、范围默认与重启用例；不计作 final10 范围1–150的原生输入验收。 [final08 native-review](../evidence/ui-history/final08/native-review.json)：历史 final08 全48帧 UI 验收；旧版 EXE 与重复缓存已按用户授权清理，源码、JSON、PNG、日志保留。 [final09 pointer-controls-prior-build](../evidence/ui-history/final09/pointer-controls-prior-build.json)：历史 final09 在轨道改色前的全景、范围60/110/420、保存重启及四边离窗/重入完整成功；后续改轨道颜色并收窄范围1..150，光标、淡出、轮廓和全景算法保持。不是 final10 新自动输入。 [final09 pointer-controls-final-failed](../evidence/ui-history/final09/pointer-controls-final-failed.json)：final09 轨道改色后的完整首屏/半径用例通过，四边重入被真实用户鼠标移动打断；保留原始失败结果。 [final09 radius-pixel-analysis](../evidence/ui-history/final09/radius-pixel-analysis.json)：历史 final09 的60/110/420同点 PNG 线性绿色差分面积单调增加，量化和通道饱和限制已披露；不计作 final10 新范围暗色像素验收。

完整真实 ROM 二十阶段、策略、五 IMG、双方 ACK 与清理成功属于历史 final05/guest08；本轮不重跑 ROM 或旧 finalizer。本轮最终文档与精选同步没有读取 IMG、计算摘要或操作手机；没有新的关机授权，旧关机交接不适用于本轮。
