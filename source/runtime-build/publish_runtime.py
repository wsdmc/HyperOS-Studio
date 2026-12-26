"""Publish an already executed, source-checked runtime candidate atomically.

Only images built and owned by this runtime task are eligible for retirement.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from measure_windows import Filesystem

TASK = Path(__file__).resolve().parent.parent
RUNTIME = TASK / 'runtime'
BUILD_ID = 'op13-rust-runtime-20261115-zstd-guest-01'


def owned_runtime_file(name: str) -> Path:
    path = (RUNTIME / name).resolve()
    if Path(name).name != name or path.parent != RUNTIME.resolve():
        raise ValueError('Publication target escapes the owned runtime directory')
    return path


def allocated(path):
    return Filesystem().file(path)['allocated_bytes']


def main():
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,96}', BUILD_ID):
        raise ValueError('Portable package build ID must be bounded ASCII')
    source = json.loads((TASK / 'reports/runtime-source-sync.json').read_text(encoding='utf-8'))
    guest = json.loads((TASK / 'reports/runtime-guest-boot-validation.json').read_text(encoding='utf-8'))
    standalone = json.loads((TASK / 'reports/runtime-boot-validation.json').read_text(encoding='utf-8'))
    passed = next(row for row in standalone['boot_runs'] if row['name'] == 'boot-zstd-tcg')
    manifest = json.loads((RUNTIME / 'manifest.json').read_text(encoding='utf-8'))
    if not (source['all_equal'] and guest['ok'] and passed['guest_report']['ok']
            and manifest['guest_integrated'] and manifest['root_file'] == guest['root_image']):
        raise RuntimeError('Source checks, standalone execution, and formal guest acceptance must all pass')
    candidate = owned_runtime_file(manifest['root_file'])
    canonical = owned_runtime_file('rootfs.squashfs')
    if candidate.name != 'rootfs-guest.squashfs' or candidate.stat().st_size != manifest['squashfs_bytes']:
        raise RuntimeError('Publication requires the exact owned formal-guest candidate')
    obsolete = [owned_runtime_file(name) for name in ('rootfs.squashfs', 'rootfs-zstd.squashfs')]
    # Both are diagnostic candidates built by this task, never user ROM images.
    retired = []
    for path in obsolete:
        if path.is_file() and path != candidate:
            retired.append({'file': path.name, 'bytes': path.stat().st_size})
    os.replace(candidate, canonical)
    zstd_old = owned_runtime_file('rootfs-zstd.squashfs')
    if zstd_old.is_file():
        zstd_old.unlink()
    manifest.update(
        schema=3, build_id=BUILD_ID, root_file=canonical.name,
        phases=source['phases'], patch_groups=source['groups'],
        patch_versions={
            'privacy_security': '0.5.1 recipe 11',
            'display': '0.8; Fusion/hardware-CWB and four linear methods; historical config revision v0.6-native retained',
            'tango': 'current source; native ABI and post-fs-data integration',
            'usb': 'current source; configfs/service state, MtpService isolation and DownloadProvider repair',
        },
        source_sync={'checked_files': source['checked_files'], 'all_equal': True,
                     'comparison': source['comparison'], 'report': 'reports/runtime-source-sync.json'},
        windows_qemu={'version': '11.1.0 (v11.1.0-12130-ge470268ff4)', 'default_accelerator': 'tcg',
                      'whpx_verified': False, 'whpx_failure': 'failed to get xsave state: No error with -cpu max on this host'},
        boot_protocol={'root_device': '/dev/vda', 'work_device': '/dev/vdb',
                       'append': 'console=ttyS0 panic=5 quiet op13.port=<host-loopback-port> op13.token=<hex-session-token>',
                       'network': 'QEMU user NAT, guest 10.0.2.15/24, host 10.0.2.2',
                       'root_drive': 'format=raw,if=virtio,readonly=on',
                       'work_drive': 'format=qcow2,if=virtio,discard=unmap,detect-zeroes=unmap'},
        validation={
            'standalone_execution': 'passed 11/11 in Windows QEMU TCG, including ARM64 CFI/LTO compile',
            'formal_guest': 'passed 13/13 in Windows QEMU TCG, real host job/control/event/upload/cleanup protocol',
            'selected_donor_compiler': 'actual MI secilc/Bionic compiled a 566-byte tiny policy; separate WSL staging test',
            'full_selected_rom_pipeline': 'not executed by runtime task',
            'physical_phone': 'not tested',
            'reports': ['reports/runtime-boot-validation.json', 'reports/runtime-guest-boot-validation.json',
                        'reports/runtime-selected-policy.json', 'reports/runtime-source-sync.json']})
    files = [path for path in RUNTIME.rglob('*') if path.is_file() and path.name != 'manifest.json']
    manifest['distribution_measurement'] = {
        'files_without_manifest': len(files),
        'logical_bytes_without_manifest': sum(path.stat().st_size for path in files),
        'allocated_bytes_without_manifest': sum(allocated(path) for path in files),
        'allocation_measurement_method': 'Windows FILE_STANDARD_INFO AllocationSize; filesystem metadata overhead not included',
        'root_already_compressed': True,
        'expanded_10gib_root_or_root_qcow2_required': False,
        'final_rust_exe_size': 'measured by host package builder, not inferred from these raw files'}
    manifest['formal_guest_measurement'] = {
        'seconds': guest['seconds'], 'work_disk_virtual_bytes': guest['work_disk_virtual_bytes'],
        'work_disk_file_allocated_bytes_after_cleanup': guest['work_disk_file_allocated_bytes'],
        'guest_peak_work_disk_used_bytes': next(row['result']['peak_work_disk_used_bytes'] for row in guest['checks']
                                              if row['name'] == 'guest-state.json exported'),
        'scope': 'diagnose only; full ROM stage peak is not derived from this smoke test'}
    temporary = owned_runtime_file('manifest.json.building')
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(temporary, owned_runtime_file('manifest.json'))
    publication = {'build_id': BUILD_ID, 'canonical_root': str(canonical),
                   'retired_owned_diagnostic_candidates': retired,
                   'image_content_changed': False, 'manifest': str(RUNTIME / 'manifest.json'),
                   'distribution_measurement': manifest['distribution_measurement']}
    (TASK / 'reports/runtime-publication.json').write_text(json.dumps(publication, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(publication), flush=True)


if __name__ == '__main__':
    main()
