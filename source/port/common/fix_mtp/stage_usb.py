"""Stage current USB repairs and metadata before publishing any ROM file."""
from __future__ import annotations
import argparse
import concurrent.futures
import filecmp
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def ordinary(path, *, directory=False, missing=False):
    if (not path.is_absolute() or path != path.resolve(strict=False)
            or any(p.is_symlink() for p in (path, *path.parents))):
        raise ValueError(f'Unsafe USB path: {path}')
    if missing and not path.exists():
        return path
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError(f'Expected regular {"directory" if directory else "file"}: {path}')
    return path


def preserve(source, destination):
    if hasattr(os, 'chown'):
        info = source.stat()
        os.chown(destination, info.st_uid, info.st_gid)
    # chown can clear set-ID bits/capabilities, so restore them afterwards.
    shutil.copystat(source, destination)  # Includes supported xattrs.


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def stale_paths(target):
    paths = [target.with_name(target.name + suffix) for suffix in
             ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta')]
    for path in paths:
        ordinary(path, missing=True)
    directories = [target.parent / 'oat']
    if target.suffix == '.jar':
        directories += [target.parent / arch for arch in ('arm', 'arm64', 'x86', 'x86_64')]
    for directory in directories:
        ordinary(directory, directory=True, missing=True)
        if directory.exists():
            for parent, dirs, files in os.walk(directory, followlinks=False):
                for name in dirs:
                    ordinary(Path(parent) / name, directory=True)
                for name in files:
                    path = ordinary(Path(parent) / name)
                    if target.suffix != '.apk' and path.name.startswith(target.stem + '.'):
                        paths.append(path)
        if target.suffix == '.apk':
            paths.append(directory)
    return paths


def validate_metadata(metadata, path, kind, targets, project):
    rows = metadata.read_lines(path)
    metadata.normalize_lines_for_write(path, rows, kind)
    for target in targets:
        relative = target.relative_to(project).as_posix()
        key = '/' + relative if kind == 'contexts' else relative
        matches = [line for line in rows if metadata.metadata_key(line, kind) == key]
        if not matches or len({tuple(line.split()[1:]) for line in matches}) != 1:
            raise ValueError(f'Missing/conflicting {kind} entry: {key}')
        fields = matches[0].split()
        if kind == 'fsconfig':
            if len(fields) < 4:
                raise ValueError(f'Incomplete fsconfig: {key}')
            int(fields[1]); int(fields[2]); int(fields[3], 8)
        elif not re.fullmatch(r'u:object_r:[A-Za-z0-9_]+:s[0-9]+(?::c[0-9]+(?:[.,]c[0-9]+)*)?', fields[-1]):
            raise ValueError(f'Invalid SELinux context: {key}')
    return rows


def prepare(project, port, work, contexts, fsconfig, report, mode):
    for path in (project, port, work):
        ordinary(path, directory=True)
    if work.is_relative_to(project) or project.is_relative_to(work):
        raise ValueError('USB temporary directory overlaps ROM project')
    if report.is_relative_to(project) or project.is_relative_to(report):
        raise ValueError('USB report directory overlaps ROM project')
    ordinary(report, directory=True, missing=True)
    module = port / 'common/fix_mtp'
    metadata = load_module('usb_partition_metadata', port / 'tools/partition_metadata.py')
    relatives = (['system/system/etc/init/hw/init.usb.configfs.rc', 'system/system/framework/services.jar']
                 if mode == 'usb' else
                 [f'system/system/priv-app/{name}/{name}.apk' for name in ('MtpService', 'DownloadProvider')])
    selected = []
    for relative in relatives:
        metadata.validate_relative_path(relative)
        target = ordinary(project / relative, missing=True)
        if not target.exists():
            print(f'! WARN: 当前目标缺失，仅跳过：{relative}', flush=True)
            continue
        selected.append((target, stale_paths(target) if target.suffix in ('.apk', '.jar') else []))
    if not selected:
        report.mkdir(parents=True, exist_ok=True)
        result = {'mode': mode, 'changed_files': [], 'metadata_changed': [],
                  'removed_stale': [], 'runtime_verified': False,
                  'source': 'current_project', 'prepared': True, 'all_targets_missing': True}
        (work / 'copies.tsv').write_text('', encoding='utf-8')
        (work / 'removals.txt').write_text('', encoding='utf-8')
        (report / 'prepared.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        return result
    for path in (contexts, fsconfig):
        ordinary(path)
        if not path.is_relative_to(project):
            raise ValueError('USB metadata is outside project')
    tables = [(contexts, 'contexts'), (fsconfig, 'fsconfig')]
    rows = {kind: validate_metadata(metadata, path, kind, [t for t, _ in selected], project)
            for path, kind in tables}
    rc_result = None
    for target, _ in selected:
        if target.suffix != '.rc':
            continue
        patcher = load_module('usb_configfs', module / 'patch_usb_configfs.py')
        carriers = []
        directory = ordinary(project / 'vendor/etc/init', directory=True)
        for path in sorted(directory.rglob('*.rc')):
            text = ordinary(path).read_text(encoding='utf-8')
            if 'vendor.usb.use_ffs_mtp' in text and '/functions/ffs.mtp' in text and '/functions/ffs.ptp' in text:
                carriers.append(path)
        if len(carriers) != 1:
            raise ValueError('Current vendor FunctionFS carrier is missing or ambiguous')
        vendor = carriers[0]
        order = patcher.validate_import_order(target, vendor)
        base_text = None
        base = os.environ.get('OP13_COLOROS_ROOT')
        if base:
            base_file = ordinary(Path(base) / target.relative_to(project), missing=True)
            if base_file.exists():
                base_text = base_file.read_bytes().decode('utf-8')
            else:
                print('! WARN: 当前底包无对应 RC，跳过底包独立动作恢复', flush=True)
        else:
            print('! WARN: OP13_COLOROS_ROOT 未提供，跳过底包独立动作恢复', flush=True)
        updated, detail = patcher.transform(target.read_bytes().decode('utf-8'),
                                            vendor.read_bytes().decode('utf-8'), base_text, import_order=order)
        rc_result = (updated, detail)
    report.mkdir(parents=True, exist_ok=True)
    _sh_path = (lambda p: p.as_posix()) if os.name == 'nt' else str
    prebuild_env = os.environ.get('OP13_USB_APK_PREBUILD_DIR')
    prebuild_dir = None
    if mode == 'apk' and prebuild_env:
        cand_dir = Path(prebuild_env)
        if cand_dir.is_dir() and (cand_dir / 'ready.json').is_file():
            prebuild_dir = cand_dir

    def _stage_one(item):
        index, (target, stale) = item
        candidate = work / f'{index}-{target.name}'
        if target.suffix == '.rc':
            shutil.copy2(target, candidate)
            candidate.write_bytes(rc_result[0].encode('utf-8'))
            (report / 'usb-configfs.json').write_text(json.dumps(rc_result[1], indent=2) + '\n', encoding='utf-8')
        elif target.suffix == '.jar':
            shutil.copy2(target, candidate)
            subprocess.run(['bash', _sh_path(module / 'patch_services_jar.sh'), _sh_path(candidate), _sh_path(report / 'framework')], check=True)
        else:
            reused = False
            if prebuild_dir is not None:
                pb_orig = prebuild_dir / f'{target.stem}.orig'
                pb_cand = prebuild_dir / f'{target.stem}.candidate'
                if pb_orig.is_file() and pb_cand.is_file() and filecmp.cmp(target, pb_orig, shallow=False):
                    shutil.copy2(pb_cand, candidate)
                    if target.stem == 'DownloadProvider':
                        pb_rep = prebuild_dir / 'downloadprovider-report'
                        if pb_rep.is_dir():
                            shutil.copytree(pb_rep, report / 'downloadprovider', dirs_exist_ok=True)
                    reused = True
            if not reused:
                shutil.copy2(target, candidate)
                apk_module = port / 'common/fix_mi_mtp_kill_self'
                script = 'patch_mtp_service_apk.sh' if target.stem == 'MtpService' else 'patch_downloadprovider_apk.sh'
                command = ['bash', _sh_path(apk_module / script), _sh_path(candidate)]
                if target.stem == 'DownloadProvider':
                    command.append(_sh_path(report / 'downloadprovider'))
                subprocess.run(command, check=True)
        return target, stale, candidate

    indexed = list(enumerate(selected))
    if len(indexed) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(2, len(indexed))) as pool:
            staged_items = list(pool.map(_stage_one, indexed))
    else:
        staged_items = [_stage_one(item) for item in indexed]

    copies, removals, changed = [], [], []
    for target, stale, candidate in staged_items:
        if filecmp.cmp(candidate, target, shallow=False):
            continue
        preserve(target, candidate)
        copies.append((candidate, target))
        changed.append(target.relative_to(project).as_posix())
        for stale_path in stale:
            relative = stale_path.relative_to(project).as_posix()
            for _, kind in tables:
                rows[kind] = metadata.remove_prefix(rows[kind], kind, '/' + relative if kind == 'contexts' else relative)
            if stale_path.exists():
                removals.append(stale_path)
    if any(t.suffix in ('.apk', '.jar') for _, t in copies):
        for index, (path, kind) in enumerate(tables):
            normalized = metadata.normalize_lines_for_write(path, rows[kind], kind)
            rendered = ('\n'.join(normalized) + '\n').encode('utf-8')
            if rendered != path.read_bytes():
                candidate = work / f'metadata-{index}'
                shutil.copy2(path, candidate)
                candidate.write_bytes(rendered)
                preserve(path, candidate)
                copies.append((candidate, path))
    for path in [p for pair in copies for p in pair] + removals:
        if any(c in str(path) for c in '\t\r\n'):
            raise ValueError('Control character in USB publication path')
    (work / 'copies.tsv').write_text(''.join(f'{_sh_path(a)}\t{_sh_path(b)}\n' for a, b in copies), encoding='utf-8')
    (work / 'removals.txt').write_text(''.join(_sh_path(p) + '\n' for p in removals), encoding='utf-8')
    result = {'mode': mode, 'changed_files': changed,
              'metadata_changed': [str(b.relative_to(project)) for a, b in copies if a.name.startswith('metadata-')],
              'removed_stale': [p.relative_to(project).as_posix() for p in removals],
              'runtime_verified': False, 'source': 'current_project', 'prepared': True}
    (report / 'prepared.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return result


def prebuild_apks(project, port, work):
    for path in (project, port, work):
        ordinary(path, directory=True)
    if work.is_relative_to(project) or project.is_relative_to(work):
        raise ValueError('USB prebuild directory overlaps ROM project')
    relatives = [f'system/system/priv-app/{name}/{name}.apk' for name in ('MtpService', 'DownloadProvider')]
    targets = []
    for relative in relatives:
        target = ordinary(project / relative, missing=True)
        if target.exists():
            targets.append(target)
    _sh_path = (lambda p: p.as_posix()) if os.name == 'nt' else str
    apk_module = port / 'common/fix_mi_mtp_kill_self'

    def _build_one(target):
        orig = work / f'{target.stem}.orig'
        candidate = work / f'{target.stem}.candidate'
        shutil.copy2(target, orig)
        shutil.copy2(target, candidate)
        script = 'patch_mtp_service_apk.sh' if target.stem == 'MtpService' else 'patch_downloadprovider_apk.sh'
        command = ['bash', _sh_path(apk_module / script), _sh_path(candidate)]
        if target.stem == 'DownloadProvider':
            command.append(_sh_path(work / 'downloadprovider-report'))
        subprocess.run(command, check=True)
        return target.stem

    if len(targets) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            built = list(pool.map(_build_one, targets))
    else:
        built = [_build_one(t) for t in targets]
    result = {'prebuilt': built}
    (work / 'ready.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('project', 'port', 'work'):
        parser.add_argument('--' + name, type=Path, required=True)
    for name in ('contexts', 'fsconfig', 'report'):
        parser.add_argument('--' + name, type=Path)
    parser.add_argument('--mode', choices=('usb', 'apk'))
    parser.add_argument('--prebuild-apks', action='store_true')
    args = parser.parse_args()
    try:
        if args.prebuild_apks:
            print(json.dumps(prebuild_apks(args.project, args.port, args.work), indent=2))
        else:
            missing = [n for n in ('contexts', 'fsconfig', 'report', 'mode') if getattr(args, n) is None]
            if missing:
                parser.error('Missing required arguments: ' + ', '.join('--' + n for n in missing))
            print(json.dumps(prepare(args.project, args.port, args.work, args.contexts, args.fsconfig, args.report, args.mode), indent=2))
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'USB staging failed before publication: {error}\n')


if __name__ == '__main__':
    main()
