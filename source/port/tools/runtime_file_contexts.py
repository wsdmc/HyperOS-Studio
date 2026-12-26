#!/usr/bin/env python3
"""Prepare missing split runtime file contexts from current partition metadata."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys
import tempfile

from partition_metadata import (MetadataError, keyed_patch, merge_metadata,
                                metadata_key, prefix_matches, read_lines, write_lines)


def safe_path(project: Path, path: Path) -> Path:
    path = path.absolute()
    if not path.is_relative_to(project):
        raise MetadataError(f"路径不属于当前工程：{path}")
    for component in (path, *path.parents):
        if component == project.parent:
            break
        if component.is_symlink():
            raise MetadataError(f"不支持符号链接：{component}")
    if path.exists() and not path.is_file():
        raise MetadataError(f"文件类型无效：{path}")
    return path


def checked_rows(path: Path, kind: str) -> list[str]:
    lines = read_lines(path)
    seen = {}
    for line in lines:
        key = metadata_key(line, kind)
        if key is None:
            continue
        fields = line.split()
        if kind == 'contexts':
            valid = len(fields) in (2, 3) and re.fullmatch(r'u:object_r:[A-Za-z0-9_-]+:s0', fields[-1])
            valid = valid and (len(fields) == 2 or re.fullmatch(r'-[bcdpfls-]', fields[1]))
        else:
            valid = len(fields) >= 4 and fields[1].isdigit() and fields[2].isdigit()
            valid = valid and re.fullmatch(r'0?[0-7]{3,4}', fields[3])
        if not valid or (key in seen and seen[key] != fields[1:]):
            raise MetadataError(f"元数据格式或重复路径冲突：{path}: {line}")
        seen[key] = fields[1:]
    return lines


def prepare(project: Path, partition: str, contexts: Path, fsconfig: Path,
            *, apply: bool = False) -> Path:
    if project.is_symlink() or not project.is_dir():
        raise MetadataError(f"工程不是普通目录：{project}")
    project = project.absolute()
    contexts = safe_path(project, contexts)
    fsconfig = safe_path(project, fsconfig)
    target = safe_path(project, project / partition / 'etc/selinux' / (partition + '_file_contexts'))
    if not target.parent.is_dir():
        raise MetadataError(f"SELinux 目录不存在：{target.parent}")
    if target.is_file():
        checked_rows(target, 'contexts')
        return target
    source_rows = checked_rows(contexts, 'contexts')
    fs_rows = checked_rows(fsconfig, 'fsconfig')
    parent_key = '/' + partition + '/etc/selinux'
    parent_context = keyed_patch(source_rows, 'contexts').get(parent_key)
    parent_fs = keyed_patch(fs_rows, 'fsconfig').get(parent_key[1:])
    if parent_context is None or parent_fs is None:
        raise MetadataError(f"生成 runtime contexts 缺少当前 SELinux 目录 metadata：{parent_key}")
    context_fields = parent_context.split()
    if len(context_fields) == 3 and context_fields[1] != '-d':
        raise MetadataError(f"SELinux 目录 contexts 文件类型无效：{parent_context}")
    fs_fields = parent_fs.split()
    if fs_fields[1:3] != ['0', '0'] or int(fs_fields[3], 8) & 0o700 != 0o700:
        raise MetadataError(f"SELinux 目录所有者或权限无效：{parent_fs}")
    relative = target.relative_to(project).as_posix()
    context_patch = '/' + relative.replace('.', r'\.') + ' ' + context_fields[-1]
    fs_patch = relative + ' 0 0 0644'
    new_contexts = merge_metadata([context_patch], source_rows, 'contexts')
    new_fsconfig = merge_metadata([fs_patch], fs_rows, 'fsconfig')
    runtime = [line for line in new_contexts
               if metadata_key(line, 'contexts') is None or
               prefix_matches(metadata_key(line, 'contexts'), '/' + partition, regex_boundaries=True)]
    if not any(metadata_key(line, 'contexts') is not None and
               metadata_key(line, 'contexts') != '/' + relative for line in runtime):
        raise MetadataError(f"当前 {partition} metadata 没有可生成的实际分区 contexts")
    if apply:
        descriptor, temporary = tempfile.mkstemp(prefix='.' + target.name + '.', dir=target.parent)
        os.close(descriptor)
        candidate = Path(temporary)
        try:
            write_lines(candidate, runtime, 'contexts')
            os.chmod(candidate, 0o644)
            write_lines(contexts, new_contexts, 'contexts', preserve_from=contexts)
            write_lines(fsconfig, new_fsconfig, 'fsconfig', preserve_from=fsconfig)
            os.replace(candidate, target)
        finally:
            candidate.unlink(missing_ok=True)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--partition', required=True, choices=('odm', 'vendor'))
    parser.add_argument('--contexts', required=True, type=Path)
    parser.add_argument('--fsconfig', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        res = prepare(args.project, args.partition, args.contexts, args.fsconfig, apply=args.apply)
        print(res.as_posix() if os.name == 'nt' else str(res))
        return 0
    except (MetadataError, OSError, ValueError) as error:
        print('runtime contexts 准备失败：' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
