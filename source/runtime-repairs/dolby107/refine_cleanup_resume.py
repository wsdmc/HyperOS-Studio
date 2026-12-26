"""Refine the unpublished guest07's completed-cleanup resume boundary."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('guest07_builder', HERE / 'build_candidate.py')
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
helpers = b.module('guest07_refine_snapshot', b.TASK / 'validation/runtime-tools-repair-20261116/build_candidate.py')
measure = b.module('guest07_refine_measure', b.TASK / 'runtime-build/build_root.py')
target = b.ROOT / 'opt/op13/dolby_migration.py'
old = target.read_text()
new = (b.TASK / 'guest/dolby_migration.py').read_text()
needle = "        project = self.worker.owned(self.worker.work / 'project').resolve(strict=True)"
replacement = """        # A completed job may have released project before the host's final
        # acknowledgement failed. Its retained applied report still binds to
        # this original path; pending/finish reject released inputs separately.
        project = self.worker.owned(self.worker.work / 'project').resolve(
            strict=not self.worker.state.get('temporary_data_released', False))"""
if old.count(needle) != 1 or old.replace(needle, replacement) != new:
    raise RuntimeError('Cleanup refinement source delta differs')
result = json.loads((HERE / 'result.json').read_text())
manifest_path = b.CANDIDATE / 'manifest.json'
manifest = json.loads(manifest_path.read_text())
if manifest['build_id'] != 'op13-rust-runtime-20261116-zstd-guest-07':
    raise RuntimeError('Only the unpublished guest07 candidate can be refined')
fixture = b.ROOT / 'tmp/op13-dolby-migration-fixture.py'
fixture_result = b.ROOT / 'tmp/dolby-migration-fixture.json'
image = b.CANDIDATE / 'rootfs.squashfs.building'
if fixture.exists() or fixture_result.exists() or image.exists():
    raise RuntimeError('Unexpected preexisting refinement temporary file')
fixture_data = (b.TASK / 'guest/test_dolby_migration.py').read_bytes()
before = helpers.files_snapshot(b.ROOT)
target.write_text(new)
after = helpers.files_snapshot(b.ROOT)
delta = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
if delta != ['opt/op13/dolby_migration.py']:
    raise RuntimeError('Unexpected staging delta')
fixture.write_bytes(fixture_data)
try:
    with (HERE / 'migration-fixture.log').open('wb') as output:
        tested = subprocess.run(['chroot', str(b.ROOT), '/usr/bin/python3', '-B',
            '/tmp/op13-dolby-migration-fixture.py', '--guest-source', '/opt/op13',
            '--report', '/tmp/dolby-migration-fixture.json'], stdout=output, stderr=subprocess.STDOUT,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'), check=False)
finally:
    fixture.unlink()
if fixture_result.is_file():
    (HERE / 'migration-fixture-result.json').write_bytes(fixture_result.read_bytes())
    fixture_result.unlink()
if tested.returncode or helpers.files_snapshot(b.ROOT) != after:
    raise RuntimeError('Refined bundled fixture failed or changed unrelated staging')
command = ['mksquashfs', str(b.ROOT), str(image), '-noappend', '-all-root', '-comp', 'zstd',
           '-b', '1048576', '-processors', '6', '-no-progress', '-no-exports', '-no-recovery',
           '-Xcompression-level', '9']
started = time.monotonic()
with (HERE / 'mksquashfs-refined.log').open('wb') as output:
    built = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=False)
if built.returncode or helpers.files_snapshot(b.ROOT) != after:
    raise RuntimeError('Refined runtime compression failed')
os.replace(image, b.CANDIDATE / 'rootfs.squashfs')
refinement = {'staged_delta': delta, 'fixture_exit_code': tested.returncode,
              'build_exit_code': built.returncode, 'build_seconds': round(time.monotonic()-started,3),
              'root_bytes_before': result['root_bytes'],
              'root_bytes': (b.CANDIDATE / 'rootfs.squashfs').stat().st_size,
              'reason': 'Allow same-version report validation after completed temporary cleanup; pending migration still forbidden.',
              'command': command, 'img_contents_read': False, 'shared_sources_written': False}
result.update(root_bytes=refinement['root_bytes'], root_measurement=measure.measure(b.ROOT),
              cleanup_resume_refinement=refinement)
manifest.update(squashfs_bytes=result['root_bytes'], root_measurement=result['root_measurement'],
                dolby107_integration=result)
files = [p for p in b.CANDIDATE.rglob('*') if p.is_file() and p.name != 'manifest.json']
manifest['distribution_measurement'].update(files_without_manifest=len(files),
    logical_bytes_without_manifest=sum(p.stat().st_size for p in files))
manifest['validation']['reports'].append('validation/runtime-dolby107-20261116/cleanup-resume-refinement.json')
for name, value in [('result.json', result), ('cleanup-resume-refinement.json', refinement)]:
    (HERE / name).write_text(json.dumps(value, indent=2)+'\n')
manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
print(json.dumps(refinement))
