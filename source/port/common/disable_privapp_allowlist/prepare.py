"""Plan the user-selected privileged permission mode from current property files."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys

KEY = 'ro.control_privapp_permissions'
PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')
CANONICAL = 'system/system/build.prop'
MODES = {'enforce', 'log', 'disable'}


def safe_file(project, path):
    if not path.is_relative_to(project):
        raise ValueError('Property path escapes project: ' + str(path))
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError('Property path contains symlink: ' + str(item))
        if item == project:
            break
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('Property target is not a regular single-link file: ' + str(path))
    if any(char in str(path) for char in '\t\r\n\0'):
        raise ValueError('Unsupported property path')


def plan(project):
    project = project.resolve(strict=True)
    targets = {}
    warnings = []
    for part in PARTS:
        root = project / part
        if root.is_symlink():
            raise ValueError('Partition must not be a symlink: ' + str(root))
        if not root.exists():
            continue
        for directory, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(name for name in dirs if not (Path(directory) / name).is_symlink())
            for name in sorted(names):
                if not name.endswith('.prop'):
                    continue
                path = Path(directory) / name
                # Partition aliases are not additional property sources.
                if path.is_symlink():
                    continue
                data = path.read_bytes()
                if KEY.encode() not in data:
                    continue
                safe_file(project, path)
                text = data.decode('utf-8')
                if '\0' in text:
                    raise ValueError('NUL in property file: ' + str(path))
                found = []
                for number, raw in enumerate(text.splitlines(), 1):
                    line = raw.strip()
                    if not line or line.startswith('#'):
                        continue
                    if not re.match(re.escape(KEY) + r'(?:\s|=|$)', line):
                        continue
                    key, separator, value = line.partition('=')
                    value = value.strip()
                    if not separator or key.strip() != KEY or value not in MODES:
                        raise ValueError(f'Unsupported permission mode at {path}:{number}')
                    found.append(value)
                if len(found) > 1:
                    raise ValueError('Duplicate permission mode in ' + str(path))
                if found:
                    targets[path] = found[0]
    system = project / CANONICAL
    if system.exists() or system.is_symlink():
        safe_file(project, system)
        targets.setdefault(system, None)
    else:
        warnings.append('缺少 system/system/build.prop，仅跳过 system 新增属性；已有声明继续修改')
    if not targets:
        warnings.append('没有可用的属性目标，跳过特权权限模式子步骤')
    return project, targets, warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    project, targets, warnings = plan(args.project)
    args.output.mkdir(parents=True, exist_ok=True)
    rows = [{'path': str(path), 'relative': path.relative_to(project).as_posix(),
             'before': before, 'after': 'disable'} for path, before in sorted(targets.items())]
    (args.output / 'props.tsv').write_text(
        ''.join((path.as_posix() if os.name == 'nt' else str(path)) + '\t' + KEY + '\tdisable\n'
                for path, _ in sorted(targets.items())),
        encoding='utf-8', newline='\n')
    (args.output / 'plan.json').write_text(json.dumps({'properties': rows, 'warnings': warnings}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for warning in warnings:
        print('! ' + warning)


if __name__ == '__main__':
    try:
        main()
    except (OSError, UnicodeError, ValueError) as exc:
        print('! 特权权限属性预检失败：' + str(exc), file=sys.stderr)
        raise SystemExit(1)
