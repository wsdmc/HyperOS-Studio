#!/usr/bin/env python3
"""Preflight TouchFeature's current APK, exact stale paths and fresh outputs."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import shutil
import stat
import sys

SUFFIXES = ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta')
RELATIVE = Path('system_ext/app/PowerKeeper/PowerKeeper.apk')


def safe_path(value):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('Absolute path required: ' + str(path))
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError('Symlink path/ancestor: ' + str(item))
    if path != path.resolve():
        raise ValueError('Noncanonical path: ' + str(path))
    return path


def within(path, parent):
    return path == parent or parent in path.parents


def independent_regular(value):
    path = safe_path(value)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('Expected independent regular file: ' + str(path))
    return path


def stale_paths(target):
    paths = [Path(str(target) + suffix) for suffix in SUFFIXES]
    for arch in ('arm', 'arm64'):
        for suffix in ('.odex', '.vdex', '.art', '.odex.fsv_meta', '.vdex.fsv_meta', '.art.fsv_meta'):
            paths.append(target.parent / 'oat' / arch / (target.stem + suffix))
    return paths


def check_tree(path, *, directory):
    safe_path(path)
    if not path.exists():
        return
    if not directory:
        independent_regular(path)
        return
    if not path.is_dir():
        raise ValueError('Expected oat directory: ' + str(path))
    for child in path.rglob('*'):
        safe_path(child)
        if child.is_file():
            independent_regular(child)
        elif not child.is_dir():
            raise ValueError('Unsupported oat member: ' + str(child))


def check_metadata(project, port, contexts, fsconfig, paths):
    tool = independent_regular(port / 'tools/partition_metadata.py')
    spec = importlib.util.spec_from_file_location('touch_metadata', tool)
    metadata = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = metadata
    spec.loader.exec_module(metadata)
    for source, kind in ((contexts, 'contexts'), (fsconfig, 'fsconfig')):
        source = independent_regular(source)
        if not within(source, project):
            raise ValueError('Metadata outside project: ' + str(source))
        lines = metadata.read_lines(source)
        target_key = ('/' if kind == 'contexts' else '') + RELATIVE.as_posix()
        own = [line for line in lines if metadata.metadata_key(line, kind) == target_key]
        if len(own) != 1:
            raise ValueError('Current APK metadata must have one exact entry: ' + str(source))
        fields = own[0].split()
        if kind == 'contexts':
            if len(fields) != 2 or not re.fullmatch(r'u:object_r:[A-Za-z0-9_]+:s0(?:[:][^\s]+)?', fields[1]):
                raise ValueError('Invalid current APK context entry: ' + str(source))
        else:
            if len(fields) < 4 or not all(re.fullmatch(r'[0-9]+', value) for value in fields[1:3]) or not re.fullmatch(r'[0-7]{3,4}', fields[3]):
                raise ValueError('Invalid current APK fsconfig entry: ' + str(source))
        for path in paths:
            prefix = ('/' if kind == 'contexts' else '') + path.relative_to(project).as_posix()
            metadata.validate_prefix(kind, prefix)
            lines = metadata.remove_prefix(lines, kind, prefix)
            metadata.normalize_lines_for_write(source, lines, kind)


def check(project, port, record, heavy, contexts=None, fsconfig=None):
    project, port, record, heavy = map(safe_path, (project, port, record, heavy))
    if not project.is_dir() or not port.is_dir():
        raise ValueError('Project/port directories must exist')
    if record.exists() or not record.parent.is_dir():
        raise ValueError('Record output must be fresh with an existing parent')
    module = Path(__file__).resolve().parent
    for protected in (project, port, module):
        if within(record, protected) or within(protected, record):
            raise ValueError('Record/work output overlaps protected input: ' + str(protected))
    target = safe_path(project / RELATIVE)
    selected = target.exists()
    paths = stale_paths(target)
    if selected:
        independent_regular(target)
        independent_regular(heavy)
        for script in ('build_touch.sh', 'reopen_touch.sh', 'touch_hidl.py', 'verify_touch.py'):
            independent_regular(module / script)
        independent_regular(port / 'tools/apk_patcher.sh')
        for path in paths:
            check_tree(path, directory=False)
        # Reject unsafe descendants even where they are unrelated and retained.
        check_tree(target.parent / 'oat', directory=True)
        if contexts is None or fsconfig is None:
            raise ValueError('Selected APK requires both metadata files')
        check_metadata(project, port, Path(contexts), Path(fsconfig), paths)
    # All temporary artifacts live in this fresh persistent record output.
    outputs = [record / name for name in ('work', 'first', 'verify.json', 'summary.json')]
    for output in outputs:
        safe_path(output)
        if output.exists() or not within(output, record):
            raise ValueError('Unsafe temporary output: ' + str(output))
    return {'selected': selected, 'target': RELATIVE.as_posix(),
            'stale_prefixes': [path.relative_to(project).as_posix() for path in paths],
            'record': str(record), 'source_stat': ({'device': target.stat().st_dev, 'inode': target.stat().st_ino,
                'size': target.stat().st_size, 'mtime_ns': target.stat().st_mtime_ns,
                'mode': stat.S_IMODE(target.stat().st_mode)} if selected else None),
            'framework_state': 'hold_bootclasspath_lifecycle_unresolved'}


def cleanup_work(project, port, record, work):
    project, port, record, work = map(safe_path, (project, port, record, work))
    if work != record / 'work' or not within(work, record):
        raise ValueError('Cleanup requires the exact owned record/work directory')
    for protected in (project, port, Path(__file__).resolve().parent):
        if within(work, protected) or within(protected, work):
            raise ValueError('Work cleanup overlaps protected input')
    if work.exists():
        check_tree(work, directory=True)
        shutil.rmtree(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('port', type=Path)
    parser.add_argument('record', type=Path)
    parser.add_argument('heavy', type=Path)
    parser.add_argument('--contexts', type=Path)
    parser.add_argument('--fsconfig', type=Path)
    args = parser.parse_args()
    try:
        result = check(args.project, args.port, args.record, args.heavy, args.contexts, args.fsconfig)
        args.record.mkdir(mode=0o700)
        (args.record / 'preflight.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(result))
    except (OSError, ValueError) as error:
        print('TouchFeature preflight: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
