"""Measured synthetic copy/overlay and deferred/sequential EROFS comparison.

Only fresh, owned test disks are mounted. No source ROM, shared work disk,
existing delivery IMG, digest, or generated IMG readback is used.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('op13_space_test_helpers', HERE / 'test_guest_integration.py')
test = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = test
spec.loader.exec_module(test)
guest = test.guest


class SpaceSampler:
    def __init__(self, work, host):
        self.work = work
        self.host = host
        self.initial = self.used()
        self.peak = self.initial
        self.peak_combined_delta = 0
        self.samples = 0
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.poll, daemon=True)

    def used(self):
        info = os.statvfs(self.work)
        return (info.f_blocks - info.f_bfree) * info.f_frsize

    def take(self):
        used = self.used()
        images = guest.tree_usage(self.host / 'out/images')['allocated_bytes']
        self.peak = max(self.peak, used)
        self.peak_combined_delta = max(self.peak_combined_delta, used - self.initial + images)
        self.samples += 1
        return {'disk_used_bytes': used, 'disk_delta_bytes': used - self.initial,
                'host_image_allocated_bytes': images,
                'combined_delta_bytes': used - self.initial + images}

    def poll(self):
        while not self.stopping.wait(0.1):
            self.take()

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.stopping.set()
        self.thread.join(timeout=3)
        self.take()
        return {'initial_disk_used_bytes': self.initial,
                'peak_disk_used_bytes': self.peak,
                'peak_job_disk_delta_bytes': self.peak - self.initial,
                'peak_job_plus_host_img_allocated_bytes': self.peak_combined_delta,
                'samples': self.samples, 'poll_interval_seconds': 0.1}


def command(arguments, log):
    with log.open('a', encoding='utf-8') as output:
        output.write(json.dumps(list(map(str, arguments))) + '\n')
        output.flush()
        result = subprocess.run(list(map(str, arguments)), stdout=output,
                                stderr=subprocess.STDOUT,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        output.write('exit_code=' + str(result.returncode) + '\n')
        if result.returncode:
            raise RuntimeError('Space sample command failed; see ' + str(log))


def original_order():
    module = test.guest.Worker
    # Production guest reads PHASE_ORDER from AST. Use its exact method here.
    dummy = Path(tempfile.mkdtemp(prefix='inventory-', dir=test.TEST_ROOT))
    with test.host_server(dummy / 'host', {'action': 'build', 'job_id': 'space-order'}, b'') as host:
        worker = module(guest.Transport('http://127.0.0.1:' + str(host.server_port), 'abcd'),
                        dummy / 'work', test.FRAMEWORK)
        worker.initialize(host.job)
        phases = worker.phase_order
    shutil.rmtree(dummy)
    return phases


def baseline(root, fixture, phases):
    host_root = root / 'baseline-host'
    host_root.mkdir()
    log = root / 'baseline-commands.log'
    result = {'method': 'actual original assemble rsync + five real EROFS retained until export',
              'synthetic_phase_bodies_only': True, 'stages': {}}
    with test.dedicated_test_mount(root, 'baseline-work') as work:
        sampler = SpaceSampler(work, host_root).start()
        try:
            # Synthetic source fixture only; never a ROM backup.
            shutil.copytree(fixture, work / 'inputs', symlinks=True)
            result['stages']['imported'] = dict(sampler.take(),
                                              inputs=guest.tree_usage(work / 'inputs'))
            device = test.FRAMEWORK / 'devices/oneplus13'
            command([sys.executable, '-B', device / 'assemble_baseline.py',
                     '--base', work / 'inputs/base', '--donor', work / 'inputs/donor',
                     '--project', work / 'project', '--record-dir', work / 'records/assemble'], log)
            result['stages']['assembled'] = dict(sampler.take(),
                                                inputs=guest.tree_usage(work / 'inputs'),
                                                project=guest.tree_usage(work / 'project'))
            blob = work / 'project/system/system/binary-payload.bin'
            os.chmod(blob, 0o640)
            result['metadata_change'] = {'logical_bytes': blob.stat().st_size,
                'project_blob_allocated_bytes': blob.stat().st_blocks * 512,
                'input_blob_allocated_bytes': (work / 'inputs/donor/system/system/binary-payload.bin').stat().st_blocks * 512}
            (work / 'records/allow-display').write_text('space sample')
            adapter = HERE / 'test_sample_adapter.py'
            for phase in phases:
                command([sys.executable, '-B', adapter, 'phase', '--port', test.FRAMEWORK,
                         '--work', work, '--name', phase], log)
            command([sys.executable, '-B', device / 'pack_partitions.py',
                     '--project', work / 'project', '--out', work / 'out',
                     '--policy-record', work / 'records/entry/policy/policy-installed.json',
                     '--record-dir', work / 'records/pack'], log)
            result['stages']['all_five_packed'] = dict(sampler.take(),
                images=guest.tree_usage(work / 'out/images'))
            with test.host_server(host_root, {'action': 'build', 'job_id': 'space-baseline'}, b'') as host:
                host.work = work
                transport = guest.Transport('http://127.0.0.1:' + str(host.server_port), 'abcd')
                for part in guest.IMAGE_PARTS:
                    transport.upload(work / 'out/images' / (part + '.img'),
                                     'out/images/' + part + '.img', lambda: None)
                    sampler.take()
                result['exports'] = list(host.image_peaks)
                result['stages']['all_five_exported_guest_retained'] = sampler.take()
        finally:
            result['peaks'] = sampler.stop()
        result['unique_tree_before_cleanup'] = {
            name: guest.tree_usage(work / name) for name in ('inputs', 'project', 'records', 'out')}
        result['disk_file_before_cleanup'] = {
            'logical_bytes': (root / 'baseline-work.ext4').stat().st_size,
            'allocated_bytes': (root / 'baseline-work.ext4').stat().st_blocks * 512}
        for name in ('inputs', 'project', 'out'):
            shutil.rmtree(work / name)
        trim = subprocess.run(['fstrim', '-v', str(work)], capture_output=True, text=True)
        result['cleanup_trim'] = {'exit_code': trim.returncode, 'output': trim.stdout.strip()}
        result['disk_file_after_cleanup'] = {
            'logical_bytes': (root / 'baseline-work.ext4').stat().st_size,
            'allocated_bytes': (root / 'baseline-work.ext4').stat().st_blocks * 512}
        shutil.copytree(work / 'records', root / 'baseline-records', symlinks=True)
    (root / 'baseline-work.ext4').unlink()
    shutil.rmtree(host_root)
    return result


def optimized(root, archive):
    host_root = root / 'optimized-host'
    result = {'method': 'production guest single lower/metacopy + per-part original pack/PUT200/delete/trim',
              'synthetic_phase_bodies_only': True}
    with test.dedicated_test_mount(root, 'optimized-work') as work:
        with test.host_server(host_root, {'action': 'build', 'job_id': 'space-optimized',
                'resume': False, 'retain_work': True, 'transfers': {}}, archive) as host:
            host.work = work
            worker = guest.Worker(guest.Transport('http://127.0.0.1:' + str(host.server_port), 'abcd'),
                                 work, test.FRAMEWORK)
            worker.initialize(host.job)
            (work / 'records/allow-display').write_text('space sample')
            host.job['resume'] = True
            sampler = SpaceSampler(work, host_root).start()
            try:
                process, output = test.subprocess_worker(host, work)
                code = process.wait(timeout=180)
                output.close()
                if code:
                    raise RuntimeError('Optimized space sample exited ' + str(code))
                result['exports'] = list(host.image_peaks)
                result['images'] = dict(host.transfers)
                result['unique_tree_before_cleanup'] = {
                    name: guest.tree_usage(work / name) for name in ('lower', 'upper', 'records', 'out', 'cache', 'tmp')}
                # Additional metadata-only operation after pack, on an intact lower binary.
                worker.job.update(resume=True, transfers=dict(host.transfers))
                worker.mount_project()
                try:
                    blob = work / 'project/system/system/binary-payload.bin'
                    os.chmod(blob, 0o640)
                    upper = work / 'upper/system/system/binary-payload.bin'
                    xattr = os.getxattr(upper, 'trusted.overlay.metacopy')
                    result['metadata_change'] = {'logical_bytes': blob.stat().st_size,
                        'upper_blob_allocated_bytes': upper.stat().st_blocks * 512,
                        'metacopy_xattr_present': True, 'metacopy_xattr_hex': xattr.hex(),
                        'input_blob_allocated_bytes': (work / 'lower/system/system/binary-payload.bin').stat().st_blocks * 512}
                finally:
                    worker.unmount_all()
            finally:
                result['peaks'] = sampler.stop()
            result['disk_file_before_cleanup'] = {
                'logical_bytes': (root / 'optimized-work.ext4').stat().st_size,
                'allocated_bytes': (root / 'optimized-work.ext4').stat().st_blocks * 512}
            worker.job['retain_work'] = False
            worker.cleanup_success()
            result['disk_file_after_cleanup'] = {
                'logical_bytes': (root / 'optimized-work.ext4').stat().st_size,
                'allocated_bytes': (root / 'optimized-work.ext4').stat().st_blocks * 512}
            result['phase_space'] = [json.loads(line) for line in
                                    (work / 'records/space.jsonl').read_text().splitlines()]
            result['trim_results'] = [json.loads(line) for line in
                                     (work / 'records/trim.jsonl').read_text().splitlines()]
            shutil.copytree(work / 'records', root / 'optimized-records', symlinks=True)
    (root / 'optimized-work.ext4').unlink()
    shutil.rmtree(host_root)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report-root', type=Path, default=HERE.parent / 'reports')
    parser.add_argument('--payload-megabytes', type=int, default=8)
    args = parser.parse_args()
    test.TEST_ROOT.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='space-', dir=test.TEST_ROOT))
    fixture = test.create_fixture(root / 'synthetic-source', args.payload_megabytes)
    archive = test.archive_tree(fixture)
    report = {'sample_only': True, 'full_rom_patch_verified': False,
              'generated_img_readback_performed': False, 'hashes_calculated': False,
              'scope': 'Two fresh dedicated 2GiB ext4 loop disks; synthetic incompressible inputs; real original assemble/pack',
              'root': str(root), 'input_source': guest.tree_usage(fixture), 'phase_order': list(original_order())}
    report['baseline'] = baseline(root, fixture, report['phase_order'])
    report['optimized'] = optimized(root, archive)
    old = report['baseline']['peaks']['peak_job_disk_delta_bytes']
    new = report['optimized']['peaks']['peak_job_disk_delta_bytes']
    old_combined = report['baseline']['peaks']['peak_job_plus_host_img_allocated_bytes']
    new_combined = report['optimized']['peaks']['peak_job_plus_host_img_allocated_bytes']
    report['comparison'] = {'job_disk_peak_reduction_bytes': old - new,
        'job_disk_peak_reduction_percent': round(100 * (old - new) / old, 2),
        'job_plus_host_image_peak_reduction_bytes': old_combined - new_combined,
        'job_plus_host_image_peak_reduction_percent': round(100 * (old_combined - new_combined) / old_combined, 2),
        'real_rom_40gb_target_verified': False}
    assert old > new and old_combined > new_combined
    assert all(row['guest_images']['inodes'] == 2 for row in report['optimized']['exports'])
    assert all(row['guest_images']['inodes'] == 6 for row in report['baseline']['exports'])
    report['status'] = 'passed'
    args.report_root.mkdir(parents=True, exist_ok=True)
    destination = args.report_root / 'guest-space-benchmark.json'
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    shutil.rmtree(fixture)
    print(json.dumps({'status': 'passed', 'report': str(destination), **report['comparison']}))


if __name__ == '__main__':
    main()
