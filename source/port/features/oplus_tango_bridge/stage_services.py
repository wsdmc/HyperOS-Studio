"""Stage the current services.jar repair and stale ART metadata before ROM writes."""
from pathlib import Path
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys


def ordinary(path, kind, missing=False):
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError(f'Unsafe path: {path}')
    if missing and not path.exists():
        return
    if not (path.is_dir() if kind == 'dir' else path.is_file()):
        raise ValueError(f'Expected {kind}: {path}')


def copy_preserving(source, target):
    shutil.copy2(source, target)
    if hasattr(os, 'chown'):
        info = source.stat()
        os.chown(target, info.st_uid, info.st_gid)


def prepare(project, port, stage, contexts, fsconfig, rollback_only=False):
    for path in (project, port, stage):
        ordinary(path, 'dir')
    if stage.is_relative_to(project) or project.is_relative_to(stage):
        raise ValueError('Services staging directory overlaps project')
    target = project / 'system/system/framework/services.jar'
    ordinary(target, 'file', missing=True)
    if not target.exists():
        print('! WARN: 当前工程缺少 services.jar，只跳过 Tango ABI 修补', file=sys.stderr)
        return {'state': 'skipped-missing-services', 'changed_entries': []}
    for path in (contexts, fsconfig):
        ordinary(path, 'file')
        if not path.is_relative_to(project):
            raise ValueError('System metadata is outside the project')
    stale = []
    framework = target.parent
    jar_integrity = target.with_name('services.jar.fsv_meta')
    ordinary(jar_integrity, 'file', missing=True)
    if jar_integrity.exists():
        stale.append(jar_integrity)
    for arch in ('arm', 'arm64', 'x86', 'x86_64'):
        for folder in (framework / arch, framework / 'oat' / arch):
            ordinary(folder, 'dir', missing=True)
            for suffix in ('.art', '.oat', '.odex', '.vdex'):
                for extension in (suffix, suffix + '.fsv_meta'):
                    item = folder / ('services' + extension)
                    ordinary(item, 'file', missing=True)
                    if item.exists():
                        stale.append(item)
    spec = importlib.util.spec_from_file_location('tango_services_metadata', port / 'tools/partition_metadata.py')
    metadata = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(metadata)
    planned = []
    for path, kind in ((contexts, 'contexts'), (fsconfig, 'fsconfig')):
        rows = metadata.read_lines(path)
        for item in stale:
            key = item.relative_to(project).as_posix()
            rows = metadata.remove_prefix(rows, kind, '/' + key if kind == 'contexts' else key)
        rows = metadata.normalize_lines_for_write(path, rows, kind)
        planned.append((path, rows))
    work = stage / 'services'
    work.mkdir()
    candidate = work / 'services.jar'
    copy_preserving(target, candidate)
    record = work / 'patch.json'
    _bp = (lambda p: Path(p).as_posix()) if os.name == 'nt' else str
    command = ['bash', _bp(Path(__file__).parent / 'patch_services.sh'), _bp(port),
               _bp(candidate), _bp(work / 'session'), _bp(record)]
    if rollback_only:
        command.append('--rollback-only')
    subprocess.run(
        command,
        cwd=port,
        check=True,
        env={**os.environ, 'APK_PATCHER_TARGET_CLASSES': 'Lcom/android/server/pm/PackageAbiHelperImpl;'},
    )
    result = json.loads(record.read_text(encoding='utf-8'))
    cleanup = bool(result['changed_entries']) or result['state'] == 'already-patched'
    if cleanup:
        copies = [(candidate, target, 'preserve')] if result['changed_entries'] else []
        for index, (path, rows) in enumerate(planned):
            if not stale:
                continue
            output = work / f'metadata-{index}'
            copy_preserving(path, output)
            text = '\n'.join(rows) + '\n'
            if text != path.read_text(encoding='utf-8'):
                output.write_text(text, encoding='utf-8', newline='')
                copies.append((output, path, 'preserve'))
        with (stage / 'copies.tsv').open('a', encoding='utf-8', newline='') as stream:
            for source, destination, mode in copies:
                stream.write(f'{_bp(source)}\t{_bp(destination)}\t{mode}\n')
        (stage / 'services-removals.txt').write_text(''.join(_bp(p) + '\n' for p in stale), encoding='utf-8', newline='\n')
    result['stale_artifacts'] = [p.relative_to(project).as_posix() for p in stale] if cleanup else []
    result['source'] = target.relative_to(project).as_posix()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('project', 'port', 'stage', 'contexts', 'fsconfig'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--rollback-only', action='store_true')
    args = parser.parse_args()
    try:
        result = prepare(**vars(args))
        report = args.stage / 'report.json'
        data = json.loads(report.read_text(encoding='utf-8'))
        data['services_native_abi'] = result
        report.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Tango services staging failed: {error}\n')


if __name__ == '__main__':
    main()
