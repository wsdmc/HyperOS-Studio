"""Update the selected Windows source delivery and prepare a small source update ZIP."""
from pathlib import Path
import json
import os
import shutil
import stat

HERE = Path(__file__).resolve().parent
UI = HERE.parent.parent
OPT = UI.parent/'rust-desktop-linux/optimizations/cache-batch-20261117'
SOURCE = Path('/mnt/e/MIO/out/OnePlus13-HyperOS4-Rust-Desktop/source')
ROOT = Path('/root/op13-rust-runtime-build/root')
UPDATE = HERE/'source-update-final'
HISTORY = HERE/'guest09-benchmark'
BUILD = 'op13-rust-runtime-20261117-zstd-guest-10'

def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name+'.cache-update')
    if temporary.exists() or temporary.is_symlink():
        raise RuntimeError('Source update temporary path already exists')
    temporary.write_bytes(data)
    temporary.replace(path)

def plain_ancestors(path):
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise RuntimeError('Source delivery path contains a link')

validation = json.loads((HERE/'windows-package-validation.json').read_text(encoding='utf-8-sig'))
actual = json.loads((HERE/'actual-windows-guest-cache-result.json').read_text(encoding='utf-8-sig'))
performance = json.loads((HISTORY/'actual-windows-guest-cache-result.json').read_text(encoding='utf-8-sig'))
if validation.get('success') is not True or validation.get('runtime_build_id') != BUILD:
    raise SystemExit('Actual packed Windows acceptance required')
if actual.get('status') != 'passed' or actual.get('runtime_build_id') != BUILD or not actual.get('fixtures_cleaned'):
    raise SystemExit('Actual cache diagnostic required')
if actual.get('benchmark_requested') is not False or actual.get('benchmark') is not None:
    raise SystemExit('Final default diagnostic must not rerun the slow benchmark')
if performance.get('status') != 'passed' or performance.get('runtime_build_id') != 'op13-rust-runtime-20261117-zstd-guest-09' or performance['benchmark']['synthetic']['removals'] != 1699 or not performance['benchmark']['equivalent_final_metadata_bytes']:
    raise SystemExit('Separate actual guest09 benchmark evidence required')
plain_ancestors(SOURCE)
if not SOURCE.is_dir() or UPDATE.exists():
    raise SystemExit('Selected source missing or incremental staging already exists')

changes = []
for source in sorted((HERE/'changed-source').rglob('*')):
    if not source.is_file():
        continue
    relative = source.relative_to(HERE/'changed-source')
    label = relative.as_posix()
    if label.startswith('root/oneplus13-hyperos4-work/port/'):
        destination = Path('port')/label.removeprefix('root/oneplus13-hyperos4-work/port/')
    elif label.startswith('opt/op13/'):
        destination = Path('guest')/label.removeprefix('opt/op13/')
    else:
        raise RuntimeError('Unexpected source integration path')
    target = SOURCE/destination
    plain_ancestors(target)
    new = source.read_bytes()
    old = ROOT/relative
    if target.exists():
        if not stat.S_ISREG(target.stat().st_mode):
            raise RuntimeError('Source delivery target is not regular')
        previous = HISTORY/'changed-source'/relative
        accepted = [new] + ([old.read_bytes()] if old.is_file() else []) + ([previous.read_bytes()] if previous.is_file() else [])
        if target.read_bytes() not in accepted:
            raise RuntimeError('Selected source has independent changes: '+str(destination))
    elif old.is_file():
        raise RuntimeError('Existing baseline source unexpectedly missing: '+str(destination))
    atomic(target, new)
    atomic(UPDATE/'source'/destination, new)
    changes.append(destination.as_posix())

evidence_names = ['build-cache-runtime.py', 'cache_batch_diagnose.py', 'package-and-test.ps1',
                  'closeout-source.py', 'source-integration.json', 'build-command.json',
                  'build-result.json', 'windows-package-validation.json',
                  'actual-windows-guest-cache-result.json', 'package-result.json',
                  'inventory-result.json', 'extract-first-result.json', 'extract-reuse-result.json',
                  'diagnose-whpx-result.json']
for name in evidence_names:
    data = (HERE/name).read_bytes()
    atomic(SOURCE/'runtime-repairs/cache-batch-20261117'/name, data)
    atomic(UPDATE/'source/runtime-repairs/cache-batch-20261117'/name, data)
for name in ['make_patch.py', 'test_cache_batch.py', 'smoke_integration.py', 'benchmark_cache_batch.py',
             'cache_batch_metadata.py', 'cache-batch-candidate.patch', 'README.md',
             'benchmark-result.json', 'windows-staged-tests-result.json', 'windows-staged-smoke-result.json']:
    data = (OPT/name).read_bytes()
    atomic(SOURCE/'runtime-repairs/cache-batch-20261117/optimization'/name, data)
    atomic(UPDATE/'source/runtime-repairs/cache-batch-20261117/optimization'/name, data)
for name in ['actual-windows-guest-cache-result.json', 'windows-package-validation.json', 'build-result.json']:
    data = (HISTORY/name).read_bytes()
    atomic(SOURCE/'runtime-repairs/cache-batch-20261117/guest09-benchmark'/name, data)
    atomic(UPDATE/'source/runtime-repairs/cache-batch-20261117/guest09-benchmark'/name, data)
for relative in ['root/oneplus13-hyperos4-work/port/devices/oneplus13/log_repairs/boot_cache.py',
                 'root/oneplus13-hyperos4-work/port/devices/oneplus13/log_repairs/boot_cache.sh',
                 'root/oneplus13-hyperos4-work/port/devices/oneplus13/log_repairs/cache_batch_metadata.py']:
    if (HERE/'changed-source'/relative).read_bytes() != (HISTORY/'changed-source'/relative).read_bytes():
        raise RuntimeError('Final cache algorithm differs from the benchmarked guest09')
manifest = (UI/'runtime-candidate-cache-final/manifest.json').read_bytes()
atomic(SOURCE/'runtime-repairs/cache-batch-20261117/manifest-at-build.json', manifest)
atomic(UPDATE/'source/runtime-repairs/cache-batch-20261117/manifest-at-build.json', manifest)

timings = performance['benchmark']['metadata_read_filter_write']
preflight = performance['benchmark']['preflight_filter']
readme = f'''# Windows 缓存优化源码增量，2026-11-17

程序：E:\\HyperOS Studio Windows optimized 20261117.exe
运行环境：{BUILD}，单 EXE {validation['executable_bytes']:,} 字节。

这是相对已有完整 Windows 源码 ZIP 的增量包，不能单独当作完整备份。
G 盘完整源码 ZIP 本次没有访问或改写，仍属于旧 guest08 交付。
本包的 source/ 应合并到旧完整包的 source/；其余旧素材、相机素材、工具、
runtime 原始根、Cargo vendor 和离线工具链继续使用完整包原文件。
E:\\MIO\\out\\OnePlus13-HyperOS4-Rust-Desktop\\source 仍只是选定源码，
其本次变化与这个增量包完全一致。

仅变化缓存预检及权限记录批处理、guest 诊断和精确新版本身份。
缓存删除规则及原 Bash remove_path_if_exists API 保持；杜比 guest06→guest07
迁移保持，执行白名单精确增加 guest10。未重新运行整份 ROM 构建。

实际 E 根目录 EXE 的 Windows WHPX、只读根和 ext4 工作盘诊断成功，
最终 guest10 的默认诊断通过 15 组边界测试和 5 项完整合成流程，
默认不跑慢算法测速。性能数字来自另存的本次实际 guest09 测速证据：
1699 项合成记录基准通过；guest09 与最终 guest10 的缓存三文件字节一致。
权限记录：{timings['original_repeated_seconds']:.6f}→{timings['batch_seconds']:.6f} 秒，
{timings['speedup']:.2f} 倍；预检：{preflight['original_seconds']:.6f}→
{preflight['batch_seconds']:.6f} 秒。旧基准在本次同一 guest 内实际执行一次，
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
Linux 完整最新版另在 E:\\HyperOS Studio Linux tested 20261117.tar.zst。
'''
atomic(UPDATE/'README.md', readme.encode('utf-8'))
atomic(SOURCE/'runtime-repairs/cache-batch-20261117/DELIVERY.md', readme.encode('utf-8'))
atomic(UPDATE/'source/runtime-repairs/cache-batch-20261117/DELIVERY.md', readme.encode('utf-8'))
rebuild = SOURCE/'REBUILD.md'
original = rebuild.read_text(encoding='utf-8')
addition = f'''# 2026-11-17 缓存优化更新

当前新版 EXE 为 `E:\\HyperOS Studio Windows optimized 20261117.exe`，
运行环境 `{BUILD}`。本选定源码中的 port 三文件和 guest 九文件已同步。
最终 guest10 实际 Windows WHPX 的 15 组测试、5 项流程与最终清理通过。
1699 项性能证据属于本次 guest09；缓存三文件字节保持一致。
详见 `runtime-repairs/cache-batch-20261117/DELIVERY.md` 及实际 JSON。
本目录不是完整备份；完整旧 Windows ZIP 配合本次增量使用。
以下先前版本说明属于基线与历史验收。

'''
atomic(rebuild, (addition+original).encode('utf-8'))
atomic(UPDATE/'source/REBUILD.md', rebuild.read_bytes())
report = {'success': True, 'runtime_build_id': BUILD, 'selected_source': str(SOURCE),
          'changed_source_files': changes, 'incremental_staging': str(UPDATE),
          'incremental_is_full_backup': False, 'original_full_USB_archive_accessed': False,
          'original_frozen_windows_root_written': False, 'sources_match_incremental': True}
atomic(HERE/'source-delivery-result.json', (json.dumps(report, ensure_ascii=False, indent=2)+'\n').encode())
print(json.dumps(report, ensure_ascii=False), flush=True)
