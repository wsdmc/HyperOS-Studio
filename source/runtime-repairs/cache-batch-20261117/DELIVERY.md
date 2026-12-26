# Windows 缓存优化源码增量，2026-11-17

程序：E:\HyperOS Studio Windows optimized 20261117.exe
运行环境：op13-rust-runtime-20261117-zstd-guest-10，单 EXE 2,545,371,955 字节。

这是相对已有完整 Windows 源码 ZIP 的增量包，不能单独当作完整备份。
G 盘完整源码 ZIP 本次没有访问或改写，仍属于旧 guest08 交付。
本包的 source/ 应合并到旧完整包的 source/；其余旧素材、相机素材、工具、
runtime 原始根、Cargo vendor 和离线工具链继续使用完整包原文件。
E:\MIO\out\OnePlus13-HyperOS4-Rust-Desktop\source 仍只是选定源码，
其本次变化与这个增量包完全一致。

仅变化缓存预检及权限记录批处理、guest 诊断和精确新版本身份。
缓存删除规则及原 Bash remove_path_if_exists API 保持；杜比 guest06→guest07
迁移保持，执行白名单精确增加 guest10。未重新运行整份 ROM 构建。

实际 E 根目录 EXE 的 Windows WHPX、只读根和 ext4 工作盘诊断成功，
最终 guest10 的默认诊断通过 15 组边界测试和 5 项完整合成流程，
默认不跑慢算法测速。性能数字来自另存的本次实际 guest09 测速证据：
1699 项合成记录基准通过；guest09 与最终 guest10 的缓存三文件字节一致。
权限记录：76.404036→0.569274 秒，
134.21 倍；预检：28.820650→
0.292495 秒。旧基准在本次同一 guest 内实际执行一次，
不含旧算法反复启动 Python 的额外开销。最终权限文件字节完全一致。
这些数字只代表该合成缓存环节，不代表整包耗时。

首次展开、展开缓存复用、guest completed、结果完整 ACK 及 host 临时盘清理通过。
manifest-at-build.json 的 pending 是封包时状态；之后实际成功证据保存在
windows-package-validation.json 和 actual-windows-guest-cache-result.json。
guest09-benchmark/ 只记录历史测量；不冒称最终 guest10 又跑过1699基准。
如需显式基准，guest 内脚本入口为 /opt/op13/cache_batch_diagnose.py --work /work --benchmark。
Windows EXE 的 diagnose 没有 --benchmark 命令选项。

本次保留的 build-cache-runtime.py 在 guest08 原始源码根的私有 mount namespace
overlay 里生成 guest10，依赖原始 ROOT、runtime-candidate-usb 及 optimization 文件。
完整 ZIP 合并 source 之后，可将这些依赖放到脚本顶部明确位置并执行：
unshare --mount --propagation private python3 -B build-cache-runtime.py
此脚本拒绝已有 candidate，原始 guest08 根不能先改成 guest10。
复用旧已封包宿主执行 package --source <guest10组件目录> --output <新EXE>。
无需为缓存优化重新编译 Rust 宿主。

本次没有访问 G 盘、操作手机、读回/挂载/解码 ROM IMG 或计算 MD5/SHA。
Linux 完整最新版另在 E:\HyperOS Studio Linux tested 20261117.tar.zst。
