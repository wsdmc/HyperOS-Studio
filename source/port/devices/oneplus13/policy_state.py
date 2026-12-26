"""Track local policy freshness without content digests or retained copies."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

PORT = Path(__file__).resolve().parents[2]
LAYOUT = ('system/system/etc/selinux', 'system_ext/etc/selinux',
          'product/etc/selinux', 'vendor/etc/selinux', 'odm/etc/selinux')
PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')


def _resolve_metadata_files(project: Path) -> list[Path]:
    dna = project / 'DNA_config'
    normal = project / 'config'
    if dna.is_dir() and not dna.is_symlink():
        cfg, ctx_t, fsc_t = dna, '{part}_contexts.txt', '{part}_fsconfig.txt'
    elif normal.is_dir() and not normal.is_symlink():
        cfg, ctx_t, fsc_t = normal, '{part}_file_contexts', '{part}_fs_config'
    else:
        raise ValueError('Metadata profile missing DNA_config or config: ' + str(project))
    cfg = cfg.resolve(strict=True)
    result = []
    for part in PARTS:
        result.append(cfg / ctx_t.format(part=part))
        result.append(cfg / fsc_t.format(part=part))
    return result


def require_compiled_variants(validation: dict, candidate: Path) -> None:
    if not isinstance(validation, dict) or set(validation) != {'normal', 'debug'}:
        raise ValueError('Both normal and debug policy compilation results are required')
    for variant, row in validation.items():
        if not isinstance(row, dict) or row.get('compiled') is not True or row.get('contexts_valid') is not True:
            raise ValueError('Policy compilation or contexts are incomplete: ' + variant)
        inputs = row.get('inputs')
        if not isinstance(inputs, list) or not inputs or not all(isinstance(value, str) for value in inputs):
            raise ValueError('Policy compiler inputs are missing: ' + variant)
        if len(inputs) != len(set(inputs)):
            raise ValueError('Duplicate policy compiler input: ' + variant)
        for value in inputs:
            relative = Path(value)
            if relative.is_absolute() or '..' in relative.parts:
                raise ValueError('Unsafe policy compiler input: ' + value)
            regular_file(candidate / relative, candidate)


def regular_file(path: Path, root: Path) -> os.stat_result:
    if not path.is_relative_to(root):
        raise ValueError('Policy state path is outside the project: ' + str(path))
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError('Policy state cannot follow a symlink: ' + str(item))
        if item == root:
            break
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Policy state requires a regular file: ' + str(path))
    return info


def collect_policy_identity(project: Path) -> dict:
    """Detect changed, added or removed policy/packaging inputs via local stat.

    This is local build freshness evidence, not a cryptographic integrity check.
    """
    project = project.resolve(strict=True)
    paths = set()
    for relative in LAYOUT:
        directory = project / relative
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError('Missing or unsafe policy directory: ' + relative)
        for parent, dirs, files in os.walk(directory, followlinks=False):
            for name in dirs:
                if (Path(parent) / name).is_symlink():
                    raise ValueError('Symlink inside policy directory: ' + str(Path(parent) / name))
            paths.update(Path(parent) / name for name in files)
    paths.update(_resolve_metadata_files(project))
    identity = {}
    for path in sorted(paths):
        info = regular_file(path, project)
        identity[path.relative_to(project).as_posix()] = {
            'st_dev': info.st_dev, 'st_ino': info.st_ino,
            'st_size': info.st_size, 'st_mtime_ns': info.st_mtime_ns,
        }
    return identity


def write_policy_state(path: Path, project: Path, state: dict) -> None:
    project = project.resolve(strict=True)
    path = path.absolute()
    if path.resolve().is_relative_to(project):
        raise ValueError('Policy build record must be outside the ROM project')
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError('Policy record path cannot contain symlinks')
    if path.exists() and not path.is_file():
        raise ValueError('Policy record must be a regular file')
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o7777 if path.exists() else 0o644
    fd, temporary = tempfile.mkstemp(prefix='.policy-state-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def invalidate_policy_record(path: Path, project: Path, reason: str) -> None:
    write_policy_state(path, project, {
        'status': 'in_progress', 'compiled': False, 'project_written': False,
        'project': str(project.resolve(strict=True)), 'reason': reason,
    })
