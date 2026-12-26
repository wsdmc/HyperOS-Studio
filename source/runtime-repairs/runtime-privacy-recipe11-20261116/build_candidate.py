"""Refresh only the explicitly authorized recipe11 source delta in private staging.

Never alter the shared port, inputs, work disk, existing runtime candidates or
signing materials. Preserve all remaining stage files and guest protocol bytes.
"""
from __future__ import annotations

import ast
import argparse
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
WINDOWS = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/automation/OnePlus13-Port-Script')
MODULE = Path('common/privacy_cloud_patch')
RECORDS = TASK / 'validation/runtime-privacy-recipe11-20261116'
CANDIDATE = TASK / 'runtime-candidate-recipe11'
PUBLICATION = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/research/hyper098-withdrawal-20261116/source-publication.json')
CHANGED = {'README.md', 'apply.sh', 'build_project.py', 'fresh_evidence.py',
           'patch_decoded.py', 'privacy_recipe_upgrade.py', 'profiles.json',
           'verify_classes.py', 'tests/test_recipe_migration.py'}
ADDED = {'selective_withdrawal.py', 'withdrawal_original_registers.json', 'SCOPE-0.5.1.md'}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def save(name, value):
    (RECORDS / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--continue-applied', action='store_true',
                        help='Continue the recorded fixture-start failure after the exact delta was applied')
    args = parser.parse_args()
    if not ROOT.is_dir() or CANDIDATE.exists():
        raise RuntimeError('Requires existing private stage and absent candidate output')
    publication = json.loads(PUBLICATION.read_text(encoding='utf-8'))
    if publication['recipe'] != 11 or set(publication['changed']) != CHANGED | ADDED:
        raise RuntimeError('Authorized source publication delta changed')
    helpers = module('op13_stage_snapshot', TASK / 'validation/runtime-tools-repair-20261116/build_candidate.py')
    sources = module('op13_source_inventory', TASK / 'runtime-build/source_manifest.py')
    build = module('op13_private_build', TASK / 'runtime-build/build_root.py')
    staged_port = ROOT / str(PORT).lstrip('/')
    staged_module = staged_port / MODULE
    expected_recipe = 11 if args.continue_applied else 10
    if f'RECIPE = {expected_recipe}' not in (staged_module / 'build_project.py').read_text():
        raise RuntimeError('Unexpected predecessor stage recipe')
    if args.continue_applied:
        failure_bytes = (TASK / 'reports/runtime-recipe11-build.log').read_bytes()
        failure = failure_bytes.decode('utf-16' if failure_bytes[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig')
        if "No such file or directory: '/usr/sbin/chroot'" not in failure:
            raise RuntimeError('Continuation requires the exact recorded fixture-start failure')
    guest_names = ('opt/op13/guest.py', 'opt/op13/pipeline_adapter.py', 'sbin/op13-init')
    guest_before = {name: (ROOT / name).read_bytes() for name in guest_names}
    canonical_manifest = (TASK / 'runtime/manifest.json').read_bytes()
    before = helpers.files_snapshot(ROOT)
    before_measurement = build.measure(ROOT)
    prepared = {}
    for name in sorted(CHANGED | ADDED):
        native = PORT / MODULE / name
        windows = WINDOWS / MODULE / name
        destination = staged_module / name
        for path in (native, windows):
            if path.is_symlink() or not path.is_file():
                raise RuntimeError('Source is not a plain current file: ' + str(path))
        content = native.read_bytes()
        if content.replace(b'\r\n', b'\n') != windows.read_bytes().replace(b'\r\n', b'\n'):
            raise RuntimeError('Windows/Ubuntu recipe11 source mismatch: ' + name)
        if destination.is_symlink() or destination.exists() != (args.continue_applied or name in CHANGED):
            raise RuntimeError('Unexpected staged delta boundary: ' + name)
        same = destination.exists() and destination.read_bytes().replace(b'\r\n', b'\n') == content.replace(b'\r\n', b'\n')
        if args.continue_applied and not same:
            raise RuntimeError('Previously applied exact source delta drifted: ' + name)
        if not args.continue_applied and name in CHANGED and same:
            raise RuntimeError('Published changed file is already identical: ' + name)
        if native.suffix == '.py':
            ast.parse(content.decode('utf-8'), filename=str(native))
        prepared[name] = (native, content, stat.S_IMODE(native.stat().st_mode))
    for name, (source, content, mode) in prepared.items():
        if args.continue_applied:
            continue
        destination = staged_module / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        destination.chmod(mode)
        source_stat = source.stat()
        os.utime(destination, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
    if 'RECIPE = 11' not in (staged_module / 'build_project.py').read_text():
        raise RuntimeError('Recipe11 marker missing after exact source refresh')
    after = helpers.files_snapshot(ROOT)
    prefix = staged_module.relative_to(ROOT).as_posix() + '/'
    added = sorted(set(after) - set(before))
    changed = sorted(name for name in before if after.get(name) != before[name])
    expected_added = set() if args.continue_applied else {prefix + name for name in ADDED}
    expected_changed = set() if args.continue_applied else {prefix + name for name in CHANGED}
    if set(added) != expected_added or set(changed) != expected_changed:
        raise RuntimeError('Unexpected whole-stage changes: ' + repr({'added': added, 'changed': changed}))
    all_paths = sorted(set.union(*(sources.sources(path) for path in (WINDOWS, PORT, staged_port))))
    differences = []
    for relative in all_paths:
        data = [sources.text(path / relative) for path in (WINDOWS, PORT, staged_port)]
        if not data[0] == data[1] == data[2]:
            differences.append(relative.as_posix())
    if differences or any((ROOT / name).read_bytes() != data for name, data in guest_before.items()):
        raise RuntimeError('Selected sources or guest protocol preservation failed: ' + repr(differences))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PATH='/usr/sbin:/usr/bin:/sbin:/bin')
    save('staging-delta.json', {'authorized_changed_paths': sorted(prefix + name for name in CHANGED),
         'authorized_added_paths': sorted(prefix + name for name in ADDED),
         'whole_stage_changes_this_attempt': changed, 'whole_stage_additions_this_attempt': added,
         'continuation_after_recorded_chroot_path_error': args.continue_applied,
         'first_attempt_exact_delta_guard_passed_before_fixture_start': args.continue_applied,
         'selected_sources_equal': not differences, 'selected_source_files': len(all_paths),
         'root_measurement_at_attempt_start': before_measurement})
    test = [shutil.which('chroot', path=env['PATH']), str(ROOT), '/usr/bin/python3', '-B',
            str(PORT / MODULE / 'tests/test_recipe_migration.py'),
            '--plugin', str(PORT / MODULE), '--output', '/tmp/op13-recipe11-fixtures.json']
    started = time.monotonic()
    # A chroot fixture writes only its own temporary /tmp; remove that exact file
    # after preserving the result outside staging. No ROM patch runs here.
    with (RECORDS / 'recipe-migration.log').open('wb') as stream:
        result = subprocess.run(test, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=60, check=False)
    fixture_path = ROOT / 'tmp/op13-recipe11-fixtures.json'
    if fixture_path.exists():
        shutil.copyfile(fixture_path, RECORDS / 'recipe-migration-result.json')
        fixture_path.unlink()
    if result.returncode:
        raise RuntimeError('Bundled-python recipe11 migration fixture failed; see recipe-migration.log')
    # Existing temporary directory metadata is not part of the file snapshot.
    if helpers.files_snapshot(ROOT) != after:
        raise RuntimeError('Recipe fixture left or changed a staged file')
    measurement = build.measure(ROOT)
    CANDIDATE.mkdir()
    shutil.copytree(TASK / 'runtime-candidate-openssl/licenses', CANDIDATE / 'licenses')
    command = ['mksquashfs', str(ROOT), str(CANDIDATE / 'rootfs.squashfs'),
               '-noappend', '-all-root', '-comp', 'zstd', '-b', '1048576',
               '-processors', '6', '-no-progress', '-no-exports', '-no-recovery',
               '-Xcompression-level', '9']
    save('build-command.json', command)
    build_started = time.monotonic()
    with (RECORDS / 'mksquashfs.log').open('wb') as stream:
        image_result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=False)
    if image_result.returncode:
        raise RuntimeError('Recipe11 root image build failed: ' + str(image_result.returncode))
    if helpers.files_snapshot(ROOT) != after or (TASK / 'runtime/manifest.json').read_bytes() != canonical_manifest:
        raise RuntimeError('Stage or canonical manifest drifted during image build')
    report = {'exit_code': image_result.returncode, 'candidate': str(CANDIDATE),
              'image_bytes': (CANDIDATE / 'rootfs.squashfs').stat().st_size,
              'build_seconds': round(time.monotonic() - build_started, 4),
              'recipe': 11, 'privacy_version': '0.5.1',
              'changed_paths': sorted(prefix + name for name in CHANGED),
              'added_paths': sorted(prefix + name for name in ADDED),
              'other_existing_stage_files_unchanged': True,
              'guest_three_files_unchanged': True, 'selected_sources_equal': True,
              'selected_source_files': len(all_paths), 'source_differences': differences,
              'root_measurement_at_attempt_start': before_measurement, 'root_measurement': measurement,
              'continued_after_fixture_start_path_failure': args.continue_applied,
              'recipe_fixture_exit_code': result.returncode,
              'recipe_fixture_seconds': round(build_started - started, 4),
              'shared_sources_written': False, 'input_or_work_disk_touched': False,
              'signing_materials_changed': False, 'canonical_runtime_unchanged': True,
              'digests_computed': False, 'image_mount_readback': False,
              'full_rom_completion': 'pending preserved job resume'}
    save('result.json', report)
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
