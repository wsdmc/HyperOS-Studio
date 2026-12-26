"""Attach unchanged resources to the independently built guest08 root."""
from datetime import datetime
import json
import os
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
PREVIOUS = TASK / 'runtime-candidate-dolby107'
CANDIDATE = TASK / 'runtime-candidate-usb'
RECORDS = TASK / 'validation/runtime-usb-repair-20261116'
BUILD = 'op13-rust-runtime-20261116-zstd-guest-08'


def main():
    result = json.loads((RECORDS / 'result.json').read_text(encoding='utf-8'))
    manifest = json.loads((PREVIOUS / 'manifest.json').read_text(encoding='utf-8'))
    if (result['exit_code'] != 0 or result['runtime_build_id'] != BUILD
            or any(row['exit_code'] for row in result['fixtures'])
            or manifest['build_id'] != 'op13-rust-runtime-20261116-zstd-guest-07'):
        raise RuntimeError('Guest08 source freeze or bundled fixtures did not pass')
    if (CANDIDATE / 'manifest.json').exists() or (CANDIDATE / 'rootfs.squashfs').stat().st_size != result['root_bytes']:
        raise RuntimeError('Candidate manifest already exists or root size differs')
    linked = []
    for source in PREVIOUS.rglob('*'):
        if source.is_symlink() or (getattr(source.lstat(), 'st_file_attributes', 0) & 0x400):
            raise RuntimeError('Reparse source resource')
        if source.name in {'manifest.json', 'rootfs.squashfs'}:
            continue
        destination = CANDIDATE / source.relative_to(PREVIOUS)
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif source.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.link(source, destination)
            linked.append(source.relative_to(PREVIOUS).as_posix())
    manifest.update(build_id=BUILD, built_at=datetime.now().astimezone().isoformat(),
                    squashfs_bytes=result['root_bytes'], build_seconds=result['build_seconds'],
                    root_measurement=result['root_measurement'], port_measurement=result['port_measurement'])
    manifest['patch_versions']['usb_configfs'] = 'Exact current ramdump disable normal MTP / enable diagnostic branch partition; old supported output preserved'
    manifest['resume_compatible_builds'] = ['op13-rust-runtime-20261116-zstd-guest-07']
    manifest['resume_requires_unstarted_stages'] = ['patch:upstream-policy', 'patch:policy']
    manifest['resume_compatibility_basis'] = (
        'Only guest07 may upgrade to guest08 before both policy stages start. The USB repair extends only '
        'previously rejected mutually exclusive ramdump MTP branches; accepted legacy behavior is unchanged. '
        'Failed USB stages retry naturally while completed prior stages and one-time import remain. '
        'Completed Dolby 1.0.7 keeps its original guest07 applied report and stage provenance; '
        'new guest08 Dolby executions record the immutable guest08 runtime marker. '
        'No shared port source, signature flow, payload, phase order or input layout was changed.')
    manifest['source_sync'] = {
        'checked_files': result['selected_sources'], 'all_equal': False,
        'unchanged_shared_source_files': result['shared_source_matches'],
        'comparison': 'Direct normalized source text, no digests',
        'report': 'validation/runtime-usb-repair-20261116/source-freeze.json',
        'authorized_private_differences': [
            'common/privacy_cloud_patch/verify_classes.py: static positive F 0.0f normalization',
            'common/fix_mtp/patch_usb_configfs.py: exact mutually exclusive current ramdump MTP branches']}
    manifest['usb_repair_integration'] = result
    manifest['root_measurement_basis'] = 'Fresh staging metadata after USB parser and runtime provenance integration'
    manifest['formal_guest_measurement'] = {'status': 'pending actual final05 + guest08 diagnostic'}
    manifest['validation']['formal_guest'] = 'Pending final05 + guest08 diagnostic; historical results retained separately'
    manifest['validation']['full_selected_rom_pipeline'] = 'Pending real guest08 USB/policy/five IMG ACK/cleanup completion'
    manifest['validation']['reports'] += ['validation/runtime-usb-repair-20261116/result.json',
        'validation/runtime-usb-repair-20261116/usb-fixture-result.json',
        'validation/runtime-usb-repair-20261116/dolby-fixture-result.json']
    files = [p for p in CANDIDATE.rglob('*') if p.is_file()]
    manifest['distribution_measurement'].update(files_without_manifest=len(files),
        logical_bytes_without_manifest=sum(p.stat().st_size for p in files))
    target = CANDIDATE / 'manifest.json'
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    evidence = {'runtime_build_id': BUILD, 'manifest': str(target), 'root_bytes': result['root_bytes'],
                'resources_hardlinked_from_guest07': linked,
                'resource_bytes_excluding_manifest': sum(p.stat().st_size for p in files),
                'shared_sources_written': False, 'img_contents_read': False}
    (RECORDS / 'assembly.json').write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key:value for key,value in evidence.items() if key != 'resources_hardlinked_from_guest07'}))


if __name__ == '__main__':
    main()
