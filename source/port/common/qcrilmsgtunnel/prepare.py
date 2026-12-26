"""Validate the fixed qcril payload and plan scoped cleanup without ROM writes."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

FILES = ('qcrilmsgtunnel.apk', 'oat/arm64/qcrilmsgtunnel.odex',
         'oat/arm64/qcrilmsgtunnel.vdex')
DIRS = ('', 'oat', 'oat/arm64')
PREFIX = 'system_ext/priv-app/qcrilmsgtunnel'


def ordinary(path: Path, kind: str) -> None:
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError(f'不支持符号链接路径：{path}')
    valid = path.is_file() if kind == 'file' else path.is_dir()
    if not valid:
        raise ValueError(f'路径类型错误或缺失（{kind}）：{path}')


def inventory(root: Path) -> dict[str, str]:
    ordinary(root, 'dir')
    result = {'': 'dir'}
    for child in sorted(root.rglob('*')):
        relative = child.relative_to(root).as_posix()
        if any(c in relative for c in '\r\n\t'):
            raise ValueError(f'不支持控制字符路径：{child}')
        if child.is_symlink():
            raise ValueError(f'不支持目录内的符号链接：{child}')
        kind = 'dir' if child.is_dir() else 'file'
        ordinary(child, kind)
        result[relative] = kind
    return result


def validate_patch(path: Path, kind: str) -> None:
    ordinary(path, 'file')
    expected = {PREFIX + ('/' + p if p else '') for p in DIRS + FILES}
    seen = set()
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        fields = line.split()
        if kind == 'contexts':
            if len(fields) != 2 or fields[1] != 'u:object_r:system_file:s0':
                raise ValueError(f'固定 contexts 格式或标签错误：{path}:{number}')
            key = fields[0].replace('\\', '').removeprefix('/')
            if not fields[0].startswith('/'):
                raise ValueError(f'contexts 缺少前导斜线：{path}:{number}')
        else:
            if len(fields) != 4 or fields[1:3] != ['0', '0']:
                raise ValueError(f'固定 fsconfig 格式错误：{path}:{number}')
            key = fields[0]
            expected_mode = '0755' if key in {PREFIX + ('/' + p if p else '') for p in DIRS} else '0644'
            if fields[3] != expected_mode:
                raise ValueError(f'固定 fsconfig 权限错误：{path}:{number}')
        if key not in expected or key in seen:
            raise ValueError(f'固定 metadata 出现额外或重复路径：{path}:{number}')
        seen.add(key)
    if seen != expected:
        raise ValueError(f'固定 metadata 缺少路径：{path}：{sorted(expected - seen)}')


def prepare(args: argparse.Namespace) -> None:
    project = args.project.absolute()
    ordinary(project, 'dir')
    target = project / PREFIX
    wanted = {p: 'dir' for p in DIRS} | {p: 'file' for p in FILES}
    payload = inventory(args.payload)
    if payload != wanted:
        raise ValueError('固定载荷必须完整包含 APK、ARM64 ODEX/VDEX，且不含额外文件')
    for relative in FILES:
        if not (args.payload / relative).stat().st_size:
            raise ValueError(f'固定载荷为空：{relative}')
    existing = inventory(target)
    for relative, kind in wanted.items():
        if relative in existing and existing[relative] != kind:
            raise ValueError(f'目标类型冲突：{target / relative}')
    for path in [args.contexts, args.fsconfig]:
        ordinary(path, 'file')
        if not path.is_relative_to(project):
            raise ValueError(f'metadata 路径不在工程内：{path}')
    validate_patch(args.contexts_patch, 'contexts')
    validate_patch(args.fsconfig_patch, 'fsconfig')
    # Metadata mutation itself is delegated to tools/partition_metadata.py.
    stale = sorted(set(existing) - set(wanted))
    removals = [p for p in stale if not any(p.startswith(other + '/') for other in stale if other != p)]
    ordinary(args.output, 'dir')
    (args.output / 'removals.txt').write_text(''.join(p + '\n' for p in removals), encoding='utf-8')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['project', 'payload', 'output', 'contexts', 'fsconfig', 'contexts-patch', 'fsconfig-patch']:
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    try:
        prepare(args)
    except (ValueError, OSError) as error:
        print(f'! qcrilmsgtunnel：{error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
