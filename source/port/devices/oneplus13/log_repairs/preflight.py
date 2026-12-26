"""Validate the device-owned current-input repair adapter before mutation."""
from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

MODULES = (
    ('defaults', 'defaults/module/apply.sh', 'DEFAULTS_RECORD_DIR', None),
    ('mimd-capability', 'thermal-power/freeze/module/apply.sh', 'OP13_FREEZE_RECORD_DIR', 'system_ext/framework/miui-services.jar'),
    ('sla-capability', 'coordinator/sla/module/apply.sh', 'OP13_SLA_RECORD_DIR', 'system_ext/framework/miui-services.jar'),
    ('sidebar-lifecycle', 'ui-logs/sidebar/module/apply.sh', 'OP13_SIDEBAR_RECORD_DIR', 'product/priv-app/MIUISecurityCenter/MIUISecurityCenter.apk'),
    ('native-rendering-logs', 'ui-logs/native-rendering/module/apply.sh', 'OP13_UI_LOG_RECORD_DIR', 'system_ext/lib64/libsurfaceflinger.so'),
    ('systemui-clock-logs', 'ui-logs/systemui-wallpaper/module/apply_systemui.sh', 'OP13_RUNTIME_RECORD_DIR', 'system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk'),
    ('mishare-interconnect', 'interconnect/module/apply.sh', 'INTERCONNECT_RECORD', 'product/priv-app/MIShare/MIShare.apk'),
    ('mxbluetooth-lifecycle', 'interconnect/mxbluetooth/module/apply.sh', 'MXBLUETOOTH_RECORD', 'product/app/MiLinkOS4Cn/MiLinkOS4Cn.apk'),
)
EXPERIMENTS = ('framework-ui-logs',)


def safe_path(path: Path, *, regular: bool = False) -> Path:
    path = Path(os.path.abspath(path))
    bad_chars = "'\"" if os.name == 'nt' else "'\"\\"
    if any(c.isspace() or c in bad_chars for c in str(path)):
        raise ValueError(f'路径含不支持的空白/引号/反斜线: {path}')
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError(f'路径包含符号链接: {item}')
    if regular and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError(f'需要独立普通文件: {path}')
    return path


def separate(path: Path, *protected: Path) -> None:
    for root in protected:
        if path.is_relative_to(root) or root.is_relative_to(path):
            raise ValueError(f'输出/锁路径与输入树重叠: {path} / {root}')


def prepare(args: argparse.Namespace) -> Path:
    project = safe_path(args.project)
    port = safe_path(args.port)
    module = Path(__file__).resolve().parent
    bundle = module / 'bundle'
    if not project.is_dir() or not port.is_dir():
        raise ValueError('工程和框架必须是现有目录')
    separate(project, port)
    required_cmds = ('bash', 'flock', 'mktemp', 'cp', 'chmod', 'cmp') if os.name == 'nt' else ('python3', 'bash', 'flock', 'mktemp', 'cp', 'chmod', 'chown', 'cmp')
    for command in required_cmds:
        if not shutil.which(command):
            raise ValueError(f'缺少现有主机命令: {command}')
    for relative in ('tools/tools.sh', 'tools/toolchain.sh', 'tools/partition_metadata.py',
                     'tools/apk_patcher.sh', 'tools/apk_signing_block.py'):
        safe_path(port / relative, regular=True)
    registry = json.loads(safe_path(bundle / 'repair_modules.json', regular=True).read_text())
    declared = [(m['id'], m['entry'], m['record_env']) for m in registry['modules']]
    if declared != [m[:3] for m in MODULES]:
        raise ValueError('当前8项注册表/顺序与adapter不一致')
    manifest = json.loads(safe_path(bundle / 'source_manifest.json', regular=True).read_text())
    for item in manifest['files']:
        relative = Path(item['path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('源码manifest包含越界路径')
        safe_path(bundle / relative, regular=True)
    present = []
    for ident, entry, _, target in MODULES:
        safe_path(bundle / entry, regular=True)
        if target:
            carrier = safe_path(project / target)
            if carrier.exists():
                safe_path(carrier, regular=True)
                present.append(ident)
    if 'native-rendering-logs' in present:
        for package in ('capstone', 'elftools'):
            importlib.import_module(package)
    if 'native-rendering-logs' in present:
        safe_path(port / 'devices/oneplus13/voice_wakeup/native/pal_elf.py', regular=True)
    requested = [x for x in args.experiments.split(',') if x]
    if len(set(requested)) != len(requested) or set(requested) - set(EXPERIMENTS):
        raise ValueError('不支持或重复的framework实验选项')
    if requested:
        for name in ('boot_experiments.py', 'boot_cache.py', 'boot_cache.sh'):
            safe_path(module / name, regular=True)
    metadata = []
    required_parts = {'system', 'system_ext', 'product'}
    required_parts.update(target.split('/')[0] for ident, _, _, target in MODULES
                          if ident in present and target)
    for part, contexts, fsconfig in args.metadata:
        for value in (contexts, fsconfig):
            path = safe_path(Path(value))
            if not path.is_relative_to(project):
                raise ValueError(f'metadata不在当前工程: {path}')
            if path.exists():
                safe_path(path, regular=True)
            elif part in required_parts:
                raise ValueError(f'当前目标缺少metadata: {path}')
        metadata.append({'part': part, 'contexts': contexts, 'fsconfig': fsconfig})
    lock = safe_path(args.lock)
    separate(lock, project, port)
    if not lock.parent.is_dir():
        raise ValueError(f'共享锁父目录不存在: {lock.parent}')
    # O_EXCL creates once; opening an existing stable inode never replaces it.
    try:
        fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
    except FileExistsError:
        pass
    safe_path(lock, regular=True)
    default_tmp = tempfile.gettempdir() if os.name == 'nt' else '/tmp'
    tmp_dir = Path(os.environ.get('TMPDIR') or default_tmp)
    if args.record:
        record = safe_path(args.record)
        separate(record, project, port)
        if set(present) & {'systemui-clock-logs'} or requested:
            separate(record, safe_path(tmp_dir))
        if record.exists() or not record.parent.is_dir():
            raise ValueError('记录必须为不存在的目录，且父目录已存在')
        record.mkdir(mode=0o700)
    else:
        temporary = safe_path(tmp_dir)
        state = safe_path(Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state')))
                          / 'op13-port/log-repairs')
        separate(state, project, port, temporary)
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        record = Path(tempfile.mkdtemp(prefix='run-', dir=state))
    records = []
    for ident, entry, variable, _ in MODULES:
        parent = record / ident
        parent.mkdir()
        entry_path = (bundle / entry).as_posix() if os.name == 'nt' else str(bundle / entry)
        out_path = (parent / 'output').as_posix() if os.name == 'nt' else str(parent / 'output')
        records.append((ident, entry_path, variable, out_path))
    (record / 'plan.tsv').write_text(''.join('\t'.join(row) + '\n' for row in records))
    report = {'schema': 1, 'state': 'preflight_passed', 'project': str(project),
              'port': str(port), 'record': str(record), 'lock': str(lock),
              'order': [m[0] for m in MODULES], 'present': present,
              'experiments': requested, 'metadata': metadata,
              'input': 'current project bytes', 'private_keys_copied': False}
    (record / 'preflight.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    if requested:
        command = [sys.executable, '-B', str(module / 'boot_experiments.py'),
                   '--project', str(project), '--port', str(port),
                   '--record', str(record / 'experiments'), '--preflight-only']
        for experiment in requested:
            command += ['--experiment', experiment]
        subprocess.run(command, check=True, stdout=sys.stderr)
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--record', type=Path)
    parser.add_argument('--lock', type=Path, required=True)
    parser.add_argument('--experiments', default='')
    parser.add_argument('--metadata', nargs=3, action='append', default=[])
    args = parser.parse_args()
    try:
        res = prepare(args)
        print(res.as_posix() if os.name == 'nt' else res)
        return 0
    except (OSError, ValueError, KeyError, ImportError, subprocess.CalledProcessError) as error:
        print(f'log-repairs: 前检失败: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
