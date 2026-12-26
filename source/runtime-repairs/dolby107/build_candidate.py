"""Freeze the reviewed Dolby 1.0.7 source and guest migration in a new runtime.

Only the four authorized port sources and two guest implementation files may
change in private staging. No shared ROM, active job disk or IMG is accessed.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
ROOT = Path('/root/op13-rust-runtime-build/root')
SOURCE = Path('/root/oneplus13-hyperos4-work/port')
WINDOWS = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/automation/OnePlus13-Port-Script')
STAGED = ROOT / 'root/oneplus13-hyperos4-work/port'
RECORDS = TASK / 'validation/runtime-dolby107-20261116'
CANDIDATE = TASK / 'runtime-candidate-dolby107'
COMMIT = 'd571f82b175c98646b55e2eee347dc6f919f6932'
PAYLOAD = '92ac0f96c01cd5775631124b4fe11bed1df22616'
PORT_FILES = ('devices/oneplus13/config/dolby_native.json',
              'features/dolby_native/README.md',
              'features/dolby_native/upstream/core.py',
              'features/dolby_native/upstream/discovery.py')
GUEST_FILES = ('guest.py', 'dolby_migration.py')
VERIFIER = Path('common/privacy_cloud_patch/verify_classes.py')
NEEDLE = "or (descriptor == 'J' and value == '0x0L')"
REPLACEMENT = NEEDLE + "\n                or (descriptor == 'F' and value == '0.0f')"


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


def save(name, value):
    (RECORDS / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def main():
    if CANDIDATE.exists():
        raise RuntimeError('Runtime candidate must be a new output')
    previous = json.loads((TASK / 'runtime-candidate-verifier/manifest.json').read_text())
    if previous['build_id'] != 'op13-rust-runtime-20261116-zstd-guest-06':
        raise RuntimeError('Wrong runtime predecessor')
    publication = json.loads((TASK.parent.parent / 'research/dolby-compat-integration-20261116/source-publication.json').read_text())
    if (publication['code_version'], publication['code_commit'], publication['payload_commit']) != ('1.0.7', COMMIT, PAYLOAD):
        raise RuntimeError('Reviewed source publication differs')
    snapshot = module('op13_dolby_snapshot', TASK / 'validation/runtime-tools-repair-20261116/build_candidate.py')
    measurement = module('op13_dolby_measure', TASK / 'runtime-build/build_root.py')
    inventory = module('op13_dolby_inventory', TASK / 'runtime-build/source_manifest.py')
    before = snapshot.files_snapshot(ROOT)
    old_core = (STAGED / 'features/dolby_native/upstream/core.py').read_text()
    old_config = json.loads((STAGED / 'devices/oneplus13/config/dolby_native.json').read_text())
    if "VERSION = '1.0.6'" not in old_core or old_config['commit'] != PAYLOAD:
        raise RuntimeError('Unexpected prior private Dolby source')
    sources = {}
    for relative in PORT_FILES:
        data = inventory.text(SOURCE / relative)
        if data != inventory.text(WINDOWS / relative):
            raise RuntimeError('Windows/Ubuntu source drift: ' + relative)
        if relative.endswith('.py'):
            ast.parse(data.decode(), filename=relative)
        sources[relative] = data
    config = json.loads(sources[PORT_FILES[0]])
    if config['commit'] != COMMIT or config['payload_commit'] != PAYLOAD:
        raise RuntimeError('New Dolby config revisions differ')
    if "VERSION = '1.0.7'" not in sources['features/dolby_native/upstream/core.py'].decode():
        raise RuntimeError('New core version differs')
    for relative in ('pipeline_adapter.py', 'appliance-init.sh'):
        staged = ROOT / ('opt/op13/pipeline_adapter.py' if relative.endswith('.py') else 'sbin/op13-init')
        if inventory.text(staged) != inventory.text(TASK / 'guest' / relative):
            raise RuntimeError('Unrelated adapter/init source changed')
    verifier = inventory.text(STAGED / VERIFIER)
    shared = inventory.text(SOURCE / VERIFIER)
    if shared != inventory.text(WINDOWS / VERIFIER) or verifier != shared.replace(NEEDLE.encode(), REPLACEMENT.encode()):
        raise RuntimeError('Existing authorized positive float verifier delta differs')
    guest_data = {name: inventory.text(TASK / 'guest' / name) for name in GUEST_FILES}
    for name, data in guest_data.items():
        ast.parse(data.decode(), filename=name)
    descriptor = module('op13_frozen_dolby_descriptor', TASK / 'guest/dolby_migration.py')
    if (descriptor.FROM_BUILD, descriptor.TO_BUILD, descriptor.CODE_VERSION,
        descriptor.CODE_COMMIT, descriptor.PAYLOAD_COMMIT) != (
            previous['build_id'], 'op13-rust-runtime-20261116-zstd-guest-07', '1.0.7', COMMIT, PAYLOAD):
        raise RuntimeError('Guest migration descriptor differs')
    paths = sorted(set.union(*(inventory.sources(root) for root in (SOURCE, WINDOWS, STAGED)))
                   | {Path(name) for name in PORT_FILES})
    for relative in paths:
        left, right = inventory.text(SOURCE / relative), inventory.text(WINDOWS / relative)
        predicted = sources.get(relative.as_posix())
        if predicted is None:
            predicted = inventory.text(STAGED / relative)
        if left != right or predicted != (left.replace(NEEDLE.encode(), REPLACEMENT.encode())
                                          if relative == VERIFIER else left):
            raise RuntimeError('Selected source drift before staging: ' + str(relative))
    fixture_data = (TASK / 'guest/test_dolby_migration.py').read_bytes()
    ast.parse(fixture_data.decode('utf-8'), filename='test_dolby_migration.py')
    fixture = ROOT / 'tmp/op13-dolby-migration-fixture.py'
    fixture_result = ROOT / 'tmp/dolby-migration-fixture.json'
    if fixture.exists() or fixture_result.exists():
        raise RuntimeError('Unexpected existing temporary migration fixture')
    # All preconditions are checked before touching this task's staging.
    for relative, data in sources.items():
        (STAGED / relative).write_bytes(data)
    for name, data in guest_data.items():
        target = ROOT / 'opt/op13' / name
        target.write_bytes(data)
        if name == 'dolby_migration.py':
            target.chmod(0o644)
    after = snapshot.files_snapshot(ROOT)
    delta = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
    expected = sorted(['root/oneplus13-hyperos4-work/port/' + name for name in PORT_FILES]
                      + ['opt/op13/' + name for name in GUEST_FILES])
    if delta != expected:
        raise RuntimeError('Private staged changes exceed the authorized files: ' + repr(delta))
    for relative in paths:
        values = [inventory.text(root / relative) for root in (SOURCE, WINDOWS, STAGED)]
        if relative == VERIFIER:
            if values[0] != values[1] or values[2] != values[0].replace(NEEDLE.encode(), REPLACEMENT.encode()):
                raise RuntimeError('Verifier difference drifted')
        elif not values[0] == values[1] == values[2]:
            raise RuntimeError('Unrelated selected source drift: ' + str(relative))
    save('source-freeze.json', {'staged_delta': delta, 'selected_sources': len(paths),
         'shared_source_matches': len(paths) - 1, 'private_verifier_delta': str(VERIFIER),
         'version': '1.0.7', 'code_commit': COMMIT, 'payload_commit': PAYLOAD,
         'guest_descriptor': {'from': descriptor.FROM_BUILD, 'to': descriptor.TO_BUILD},
         'shared_sources_written': False, 'digests_computed': False})
    # Run the migration fixture using bundled Python and the staged guest.
    fixture.write_bytes(fixture_data)
    test_args = ['chroot', str(ROOT), '/usr/bin/python3', '-B', '/tmp/op13-dolby-migration-fixture.py',
                 '--guest-source', '/opt/op13', '--report', '/tmp/dolby-migration-fixture.json']
    started = time.monotonic()
    try:
        with (RECORDS / 'migration-fixture.log').open('wb') as output:
            tested = subprocess.run(test_args, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'),
                                    stdout=output, stderr=subprocess.STDOUT, timeout=120, check=False)
    finally:
        fixture.unlink()
    if fixture_result.is_file():
        (RECORDS / 'migration-fixture-result.json').write_bytes(fixture_result.read_bytes())
        fixture_result.unlink()
    if tested.returncode or snapshot.files_snapshot(ROOT) != after:
        raise RuntimeError('Bundled migration fixture failed or changed private staging unexpectedly')
    fixture_seconds = time.monotonic() - started
    CANDIDATE.mkdir()
    command = ['mksquashfs', str(ROOT), str(CANDIDATE / 'rootfs.squashfs'), '-noappend',
               '-all-root', '-comp', 'zstd', '-b', '1048576', '-processors', '6',
               '-no-progress', '-no-exports', '-no-recovery', '-Xcompression-level', '9']
    save('build-command.json', command)
    started = time.monotonic()
    with (RECORDS / 'mksquashfs.log').open('wb') as output:
        built = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=False)
    if built.returncode or snapshot.files_snapshot(ROOT) != after:
        raise RuntimeError('Compression failed or frozen source drifted')
    report = {'exit_code': built.returncode, 'candidate': str(CANDIDATE),
              'root_bytes': (CANDIDATE / 'rootfs.squashfs').stat().st_size,
              'build_seconds': round(time.monotonic() - started, 3),
              'root_measurement': measurement.measure(ROOT),
              'port_measurement': measurement.measure(STAGED),
              'staged_delta': delta, 'selected_source_files': len(paths),
              'shared_source_matches': len(paths) - 1, 'private_verifier_delta': str(VERIFIER),
              'migration_fixture_exit_code': tested.returncode,
              'migration_fixture_seconds': round(fixture_seconds, 3),
              'code_version': '1.0.7', 'code_commit': COMMIT, 'payload_commit': PAYLOAD,
              'shared_sources_written': False, 'active_work_disk_touched': False,
              'img_contents_read': False, 'digests_computed': False,
              'full_rom_completion': 'pending real Dolby rerun and remaining phases'}
    save('result.json', report)
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
