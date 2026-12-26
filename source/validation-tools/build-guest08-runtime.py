"""Build the isolated USB parser repair and truthful Dolby execution provenance.

Run under WSL. Shared port, ROM inputs and preserved QEMU work disk stay read-only.
"""
from __future__ import annotations
import argparse
import ast
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time

sys.dont_write_bytecode = True
TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
ROOT = Path('/root/op13-rust-runtime-build/root')
PORT = Path('/root/oneplus13-hyperos4-work/port')
WINDOWS = TASK.parent.parent / 'automation/OnePlus13-Port-Script'
STAGED = ROOT / str(PORT).lstrip('/')
RECORDS = TASK / 'validation/runtime-usb-repair-20261116'
CANDIDATE = TASK / 'runtime-candidate-usb'
USB = Path('common/fix_mtp/patch_usb_configfs.py')
VERIFIER = Path('common/privacy_cloud_patch/verify_classes.py')
BUILD = 'op13-rust-runtime-20261116-zstd-guest-08'


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


def save(name, value):
    (RECORDS / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def checked_private(path, boundary, *, new=False):
    path, boundary = Path(os.path.abspath(path)), Path(os.path.abspath(boundary))
    if not path.is_relative_to(boundary):
        raise RuntimeError('Private output escaped boundary: ' + str(path))
    for parent in (path, *path.parents):
        if os.path.lexists(parent):
            info = parent.lstat()
            if stat.S_ISLNK(info.st_mode):
                raise RuntimeError('Private output traverses a link: ' + str(parent))
    if new and os.path.lexists(path):
        raise RuntimeError('Reserved private output exists: ' + str(path))
    if path.is_file() and path.stat().st_nlink != 1:
        raise RuntimeError('Private output has shared hard links: ' + str(path))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--usb-test', type=Path, required=True)
    parser.add_argument('--fixtures', type=Path, required=True)
    args = parser.parse_args()
    previous = json.loads((TASK / 'runtime-candidate-dolby107/manifest.json').read_text(encoding='utf-8'))
    if previous['build_id'] != 'op13-rust-runtime-20261116-zstd-guest-07' or os.path.lexists(CANDIDATE):
        raise RuntimeError('Guest08 requires the frozen guest07 predecessor and a new candidate path')
    checked_private(CANDIDATE, TASK, new=True)
    checked_private(RECORDS, TASK)
    RECORDS.mkdir(exist_ok=True)
    snapshot = module('usb_snapshot', TASK / 'validation/runtime-tools-repair-20261116/build_candidate.py')
    measure = module('usb_measure', TASK / 'runtime-build/build_root.py')
    inventory = module('usb_inventory', TASK / 'runtime-build/source_manifest.py')
    candidate_parser = TASK / 'validation/usb-configfs-repair-20261116/source' / USB
    replacement = inventory.text(candidate_parser)
    baseline = inventory.text(STAGED / USB)
    if baseline != inventory.text(PORT / USB) or baseline != inventory.text(WINDOWS / USB) or replacement == baseline:
        raise RuntimeError('USB predecessor drift or absent isolated repair')
    ast.parse(replacement.decode('utf-8'), filename=str(candidate_parser))
    helper = inventory.text(TASK / 'guest/dolby_migration.py')
    ast.parse(helper.decode('utf-8'), filename='dolby_migration.py')
    build_marker = (TASK / 'guest/runtime-build-id').read_bytes()
    if build_marker != (BUILD + '\n').encode('ascii'):
        raise RuntimeError('Build marker is not exactly guest08')
    checked_private(STAGED / USB, ROOT)
    checked_private(ROOT / 'opt/op13/dolby_migration.py', ROOT)
    checked_private(ROOT / 'opt/op13/runtime-build-id', ROOT, new=True)
    for name in ('guest.py', 'pipeline_adapter.py'):
        if inventory.text(ROOT / 'opt/op13' / name) != inventory.text(TASK / 'guest' / name):
            raise RuntimeError('Unrelated guest source changed: ' + name)
    if inventory.text(ROOT / 'sbin/op13-init') != inventory.text(TASK / 'guest/appliance-init.sh'):
        raise RuntimeError('Unrelated appliance init changed')
    dolby_sources = {Path(name) for name in (
        'devices/oneplus13/config/dolby_native.json', 'features/dolby_native/README.md',
        'features/dolby_native/upstream/core.py', 'features/dolby_native/upstream/discovery.py')}
    paths = sorted(set.union(*(inventory.sources(root) for root in (PORT, WINDOWS, STAGED))) | dolby_sources)
    positive_zero = b"or (descriptor == 'J' and value == '0x0L')"
    for relative in paths:
        left, right, staged = [inventory.text(root / relative) for root in (PORT, WINDOWS, STAGED)]
        expected = left.replace(positive_zero, positive_zero + b"\n                or (descriptor == 'F' and value == '0.0f')") if relative == VERIFIER else left
        if left != right or staged != expected:
            raise RuntimeError('Unexpected source drift before guest08 staging: ' + str(relative))
    test_data = args.usb_test.read_bytes()
    ast.parse(test_data.decode('utf-8'), filename=str(args.usb_test))
    dolby_test = (TASK / 'guest/test_dolby_migration.py').read_bytes()
    ast.parse(dolby_test.decode('utf-8'), filename='test_dolby_migration.py')
    fixture_names = ('current-system.rc', 'current-vendor.rc', 'current-base.rc', 'current-root-rc.rc', 'current-importer.rc')
    fixture_data = {name: (args.fixtures / name).read_bytes() for name in fixture_names}
    if any(not data or len(data) > 1024 * 1024 for data in fixture_data.values()):
        raise RuntimeError('Invalid text-only USB fixtures')
    temporary = ROOT / 'tmp/op13-guest08-tests'
    checked_private(temporary, ROOT, new=True)
    before = snapshot.files_snapshot(ROOT)
    # All inputs, source boundaries and reserved output paths were checked first.
    (STAGED / USB).write_bytes(replacement)
    (ROOT / 'opt/op13/dolby_migration.py').write_bytes(helper)
    (ROOT / 'opt/op13/runtime-build-id').write_bytes(build_marker)
    (ROOT / 'opt/op13/runtime-build-id').chmod(0o644)
    after = snapshot.files_snapshot(ROOT)
    delta = sorted(key for key in set(before) | set(after) if before.get(key) != after.get(key))
    expected_delta = sorted(['root/oneplus13-hyperos4-work/port/' + USB.as_posix(), 'opt/op13/dolby_migration.py', 'opt/op13/runtime-build-id'])
    if delta != expected_delta:
        raise RuntimeError('Unexpected private staging changes: ' + repr(delta))
    temporary.mkdir()
    (temporary / 'test_usb.py').write_bytes(test_data)
    (temporary / 'baseline_usb.py').write_bytes(baseline)
    (temporary / 'test_dolby.py').write_bytes(dolby_test)
    for name, data in fixture_data.items():
        (temporary / name).write_bytes(data)
    usb_args = ['chroot', str(ROOT), '/usr/bin/python3', '-B', '/tmp/op13-guest08-tests/test_usb.py',
                '--patcher', str(PORT / USB), '--baseline-patcher', '/tmp/op13-guest08-tests/baseline_usb.py',
                '--report', '/tmp/op13-guest08-tests/usb-result.json']
    for option, name in zip(('--current-system', '--current-vendor', '--current-base', '--current-root-rc', '--current-importer'), fixture_names):
        usb_args += [option, '/tmp/op13-guest08-tests/' + name]
    dolby_args = ['chroot', str(ROOT), '/usr/bin/python3', '-B', '/tmp/op13-guest08-tests/test_dolby.py',
                  '--guest-source', '/opt/op13', '--report', '/tmp/op13-guest08-tests/dolby-result.json']
    tests = []
    try:
        for name, command in (('usb', usb_args), ('dolby', dolby_args)):
            started = time.monotonic()
            with (RECORDS / (name + '-fixture.log')).open('wb') as log:
                tested = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                        env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'), check=False)
            row = {'name': name, 'command': command, 'exit_code': tested.returncode, 'seconds': round(time.monotonic() - started, 3)}
            tests.append(row)
            result = temporary / (name + '-result.json')
            if result.is_file():
                (RECORDS / (name + '-fixture-result.json')).write_bytes(result.read_bytes())
            save('fixture-commands.json', tests)
            if tested.returncode:
                raise RuntimeError('Bundled ' + name + ' fixture failed')
    finally:
        # This exact directory was created above, never a user or shared tree.
        shutil.rmtree(temporary)
    if snapshot.files_snapshot(ROOT) != after:
        raise RuntimeError('Fixtures changed private staging beyond the authorized delta')
    freeze = {'staged_delta': delta, 'selected_sources': len(paths), 'shared_source_matches': len(paths) - 2,
              'private_source_differences': [str(VERIFIER), str(USB)], 'guest_runtime_build_id': BUILD,
              'dolby_completed_guest07_provenance_retained': True, 'shared_sources_written': False, 'digests_computed': False}
    save('source-freeze.json', freeze)
    CANDIDATE.mkdir()
    command = ['mksquashfs', str(ROOT), str(CANDIDATE / 'rootfs.squashfs'), '-noappend', '-all-root',
               '-comp', 'zstd', '-b', '1048576', '-processors', '6', '-no-progress', '-no-exports', '-no-recovery', '-Xcompression-level', '9']
    save('build-command.json', command)
    started = time.monotonic()
    with (RECORDS / 'mksquashfs.log').open('wb') as log:
        built = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
    if built.returncode or snapshot.files_snapshot(ROOT) != after:
        raise RuntimeError('Guest08 compression failed or source drifted')
    result = {'exit_code': built.returncode, 'runtime_build_id': BUILD, 'root_bytes': (CANDIDATE / 'rootfs.squashfs').stat().st_size,
              'build_seconds': round(time.monotonic() - started, 3), 'root_measurement': measure.measure(ROOT),
              'port_measurement': measure.measure(STAGED), 'fixtures': tests, **freeze,
              'work_disk_touched': False, 'img_contents_read': False, 'full_rom_completion': 'pending real USB and policy/IMG completion'}
    save('result.json', result)
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
