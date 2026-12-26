"""Fix one proven DEX declaration comparison in the isolated runtime stage."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.dont_write_bytecode = True
TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
ROOT = Path('/root/op13-rust-runtime-build/root')
STAGED = ROOT / 'root/oneplus13-hyperos4-work/port'
SOURCE = Path('/root/oneplus13-hyperos4-work/port')
WINDOWS = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/automation/OnePlus13-Port-Script')
RECORDS = TASK / 'validation/runtime-verifier-repair-20261116'
PREVIOUS = TASK / 'runtime-candidate-recipe11'
CANDIDATE = TASK / 'runtime-candidate-verifier'
RELATIVE = Path('common/privacy_cloud_patch/verify_classes.py')
NEEDLE = "or (descriptor == 'J' and value == '0x0L')"
REPLACEMENT = NEEDLE + "\n                or (descriptor == 'F' and value == '0.0f')"


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def save(name, value):
    (RECORDS / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def main():
    if CANDIDATE.exists():
        raise RuntimeError('Candidate output must be new')
    transcript = (TASK / 'validation/runtime-privacy-failure-20261116/readonly-full-verifier-10/serial-records.log').read_text()
    if '"status": "all-classes-and-current-evidence-passed"' not in transcript:
        raise RuntimeError('Requires the actual full failed-candidate verification evidence')
    helpers = module('op13_snapshot_verifier', TASK / 'validation/runtime-tools-repair-20261116/build_candidate.py')
    build = module('op13_measure_verifier', TASK / 'runtime-build/build_root.py')
    inventory = module('op13_source_verifier', TASK / 'runtime-build/source_manifest.py')
    previous_manifest = json.loads((PREVIOUS / 'manifest.json').read_text())
    if previous_manifest['build_id'] != 'op13-rust-runtime-20261116-zstd-guest-05':
        raise RuntimeError('Unexpected runtime predecessor')
    originals = [(root / RELATIVE).read_bytes() for root in (SOURCE, WINDOWS, STAGED)]
    if len({data.replace(b'\r\n', b'\n') for data in originals}) != 1:
        raise RuntimeError('Verifier sources drifted before the isolated change')
    text = originals[2].decode()
    if text.count(NEEDLE) != 1 or REPLACEMENT in text:
        raise RuntimeError('Unexpected verifier content')
    before = helpers.files_snapshot(ROOT)
    patched = text.replace(NEEDLE, REPLACEMENT)
    (STAGED / RELATIVE).write_text(patched)
    (RECORDS / 'verify_classes.py').write_text(patched)
    after = helpers.files_snapshot(ROOT)
    delta = [name for name in set(before) | set(after) if before.get(name) != after.get(name)]
    expected = 'root/oneplus13-hyperos4-work/port/' + RELATIVE.as_posix()
    if delta != [expected]:
        raise RuntimeError('Unexpected staged delta: ' + repr(delta))
    # Exact byte validation for every selected source, with only this recorded
    # comparison-normalization delta allowed. No patch behavior changed.
    paths = sorted(set.union(*(inventory.sources(root) for root in (SOURCE, WINDOWS, STAGED))))
    differences = []
    for path in paths:
        values = [inventory.text(root / path) for root in (SOURCE, WINDOWS, STAGED)]
        if path == RELATIVE:
            if values[0] != values[1] or values[2] != values[0].replace(NEEDLE.encode(), REPLACEMENT.encode()):
                raise RuntimeError('Unexpected verifier bytes in the exact delta')
            differences.append(path.as_posix())
        elif values[0] != values[1] or values[1] != values[2]:
            raise RuntimeError('Unrelated source changed: ' + str(path))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PATH='/usr/sbin:/usr/bin:/sbin:/bin')
    test_source = (RECORDS / 'test_float_default.py').read_text()
    # Execute the fixture in memory with bundled Python; no source tree copies.
    test = [shutil.which('chroot', path=env['PATH']), str(ROOT), '/usr/bin/python3', '-B', '-c',
            test_source, '--plugin', '/root/oneplus13-hyperos4-work/port/common/privacy_cloud_patch',
            '--output', '/tmp/op13-static-float-default-fixture.json']
    with (RECORDS / 'float-default-fixture.log').open('wb') as output:
        result = subprocess.run(test, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=30, check=False)
    temporary = ROOT / 'tmp/op13-static-float-default-fixture.json'
    if temporary.is_file():
        shutil.copyfile(temporary, RECORDS / 'float-default-fixture-result.json')
        temporary.unlink()
    if result.returncode or helpers.files_snapshot(ROOT) != after:
        raise RuntimeError('Fixture failed or changed an unrelated staged file')
    CANDIDATE.mkdir()
    command = ['mksquashfs', str(ROOT), str(CANDIDATE / 'rootfs.squashfs'), '-noappend', '-all-root',
               '-comp', 'zstd', '-b', '1048576', '-processors', '6', '-no-progress', '-no-exports',
               '-no-recovery', '-Xcompression-level', '9']
    save('build-command.json', command)
    started = time.monotonic()
    with (RECORDS / 'mksquashfs.log').open('wb') as output:
        image = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=False)
    if image.returncode or helpers.files_snapshot(ROOT) != after:
        raise RuntimeError('Runtime image failed or stage drifted during compression')
    report = {'exit_code': image.returncode, 'candidate': str(CANDIDATE),
              'root_bytes': (CANDIDATE / 'rootfs.squashfs').stat().st_size,
              'build_seconds': round(time.monotonic() - started, 4),
              'root_measurement': build.measure(ROOT), 'staged_delta': delta,
              'selected_source_files': len(paths), 'authorized_source_difference': differences,
              'fixture_exit_code': result.returncode, 'guest_protocol_unchanged': True,
              'patch_recipe_unchanged': 11, 'signing_and_fixed_payloads_unchanged': True,
              'shared_sources_written': False, 'source_rom_or_work_disk_written': False}
    save('result.json', report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
