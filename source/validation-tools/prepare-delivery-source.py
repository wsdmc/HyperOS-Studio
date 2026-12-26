"""Collect source and actual evidence; never copy ROM trees or decode images."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
DELIVERY = Path('/mnt/e/MIO/out/OnePlus13-HyperOS4-Rust-Desktop')
PORT = Path('/root/op13-rust-runtime-build/root/root/oneplus13-hyperos4-work/port')
SOURCE = DELIVERY / 'source'
EXCLUDE = {'.git', '__pycache__', '.gradle', '.idea', 'node_modules', 'target',
           '.analysis-build', 'research', 'session_evidence', 'evidence',
           'verification', 'cache', 'decoded', 'candidates', 'intermediate',
           'archives', 'tmp', 'backup', 'backups', 'boot-guest-tcg', 'boot-xz-tcg',
           'boot-xz-whpx', 'boot-zstd-tcg'}
CODE = {'.py', '.sh', '.ps1', '.rs', '.cpp', '.cc', '.c', '.h', '.hpp', '.java',
        '.json', '.xml', '.rc', '.props', '.prop', '.rule', '.cil', '.md', '.txt',
        '.cmake', '.mk', '.toml', '.lock', '.wgsl', '.pl', '.conf', '.cfg', '.ini',
        '.patch', '.diff', '.map', '.S', '.s', '.ld', '.te', '.ko.metadata'}
NAMES = {'LICENSE', 'COPYING', 'NOTICE', 'Makefile', 'CMakeLists.txt', '.gitignore',
         'Cargo.lock', 'file_contexts', 'fs_config', 'build.prop'}


def save(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def copy_one(origin: Path, relative: Path, records):
    destination = SOURCE / relative
    if destination.exists() or destination.is_symlink():
        raise RuntimeError('Source delivery already has file: ' + str(relative))
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origin, destination)
    records.append({'path': relative.as_posix(), 'bytes': destination.stat().st_size})


def tree(origin: Path, prefix: Path, records, filtered=False):
    for directory, subdirectories, files in os.walk(origin, followlinks=False):
        subdirectories[:] = sorted(name for name in subdirectories
                                   if name not in EXCLUDE and not (Path(directory) / name).is_symlink())
        for name in sorted(files):
            path = Path(directory) / name
            if path.is_symlink() or name.endswith(('.pyc', '.pyo')):
                continue
            relative = path.relative_to(origin)
            if filtered:
                if path.suffix not in CODE and name not in NAMES and not name.startswith(('LICENSE', 'COPYING', 'NOTICE')):
                    continue
                # Runtime outputs are not patch implementation/source.
                if {'out', 'output', 'dist'}.intersection(relative.parts):
                    continue
            copy_one(path, prefix / relative, records)


def main():
    if SOURCE.exists():
        raise RuntimeError('Use an empty source delivery; do not overwrite existing files')
    if not DELIVERY.is_dir() or PORT.resolve() != PORT or not PORT.is_dir():
        raise RuntimeError('Expected isolated staging and delivery roots')
    manifest = json.loads((TASK / 'runtime-candidate-verifier/manifest.json').read_text(encoding='utf-8'))
    if manifest['build_id'] != 'op13-rust-runtime-20261116-zstd-guest-06':
        raise RuntimeError('Unexpected final runtime source identity')
    records = []
    for name in ('src', 'assets', 'vendor', 'examples', '.cargo'):
        tree(TASK / 'app' / name, Path('app') / name, records)
    for name in ('Cargo.toml', 'Cargo.lock'):
        copy_one(TASK / 'app' / name, Path('app') / name, records)
    tree(TASK / 'guest', Path('guest'), records, filtered=True)
    tree(TASK / 'runtime-build', Path('runtime-build'), records, filtered=True)
    # This is the exact private-staged implementation, including the one-line
    # verifier delta. Binary fixed payloads remain inside the executable runtime.
    tree(PORT, Path('port'), records, filtered=True)
    for relative in ('runtime-tools-repair-20261116/build_candidate.py',
                     'runtime-openssl-repair-20261116/build_candidate.py',
                     'runtime-privacy-recipe11-20261116/build_candidate.py',
                     'runtime-verifier-repair-20261116/build_candidate.py',
                     'runtime-verifier-repair-20261116/test_float_default.py'):
        origin = TASK / 'validation' / relative
        if origin.is_file():
            copy_one(origin, Path('runtime-repairs') / relative, records)
    for name in ('integrate-runtime-tools.ps1', 'integrate-runtime-openssl.ps1',
                 'integrate-runtime-recipe11.ps1', 'integrate-runtime-verifier.ps1',
                 'collect-host-licenses.ps1', 'verify-host-licenses.py',
                 'portable-cli-tests.ps1', 'gui-tests.ps1',
                 'gui-appearance-tests.ps1', 'gui-diagnose-tests.ps1',
                 'start-real-rom-background.ps1', 'run-real-rom.ps1'):
        copy_one(TASK / 'reports' / name, Path('validation-tools') / name, records)
    report = {'runtime_build_id': manifest['build_id'], 'files': len(records),
              'logical_bytes': sum(row['bytes'] for row in records),
              'records': records, 'contents_compared_by_digest': False,
              'rom_inputs_or_images_copied': False, 'private_reference_copied': False,
              'official_wallpaper_client_copied': False,
              'source_scope': 'Application/assets/local vendor, guest/runtime builders, staged patch text and validation commands. Large binary patch materials are retained only in the executable runtime and are not copied as another tree.'}
    save(TASK / 'reports/delivery-source-inventory.json', report)
    print(json.dumps({key: value for key, value in report.items() if key != 'records'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
