"""Add unchanged runtime resources and a precise manifest to guest07."""
from datetime import datetime
import json
import os
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
PREVIOUS = TASK / 'runtime-candidate-verifier'
CANDIDATE = TASK / 'runtime-candidate-dolby107'
RECORDS = TASK / 'validation/runtime-dolby107-20261116'
BUILD = 'op13-rust-runtime-20261116-zstd-guest-07'
DOLBY = '1.0.7; code d571f82b175c98646b55e2eee347dc6f919f6932; fixed payload 92ac0f96c01cd5775631124b4fe11bed1df22616'


def main():
    result = json.loads((RECORDS / 'result.json').read_text(encoding='utf-8'))
    if result['exit_code'] != 0 or result['migration_fixture_exit_code'] != 0:
        raise RuntimeError('Requires completed guest07 root and fixture')
    if (CANDIDATE / 'manifest.json').exists():
        raise RuntimeError('Guest07 manifest already frozen')
    if (CANDIDATE / 'rootfs.squashfs').stat().st_size != result['root_bytes']:
        raise RuntimeError('Root artifact length differs from its builder result')
    linked = []
    for source in PREVIOUS.rglob('*'):
        if source.name in {'manifest.json', 'rootfs.squashfs'}:
            continue
        destination = CANDIDATE / source.relative_to(PREVIOUS)
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif source.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.link(source, destination)
            linked.append(source.relative_to(PREVIOUS).as_posix())
    manifest = json.loads((PREVIOUS / 'manifest.json').read_text(encoding='utf-8'))
    manifest.update(build_id=BUILD, built_at=datetime.now().astimezone().isoformat(),
                    squashfs_bytes=result['root_bytes'], build_seconds=result['build_seconds'],
                    root_measurement=result['root_measurement'], port_measurement=result['port_measurement'])
    manifest['patch_versions']['dolby'] = DOLBY
    manifest['resume_compatible_builds'] = ['op13-rust-runtime-20261116-zstd-guest-06']
    manifest['resume_requires_unstarted_stages'] = ['patch:upstream-policy', 'patch:policy']
    manifest['resume_compatibility_basis'] = (
        'Only guest06 may upgrade to guest07, and both policy stages must never have started. '
        'Guest rejects packing, IMG transfers and released temporary data before migrating a completed '
        'old Dolby stage. It durably retains the prior row, runs Dolby 1.0.7 with fixed prior payloads, '
        'and verifies its exact applied report before marking the migration complete. '
        'All twenty phases, privacy recipe11 and the authorized positive-float verifier repair remain.')
    manifest['source_sync'] = {
        'checked_files': result['selected_source_files'], 'all_equal': False,
        'unchanged_shared_source_files': result['shared_source_matches'],
        'comparison': 'Direct normalized source bytes; existing selected files plus four reviewed Dolby sources. No digests.',
        'report': 'validation/runtime-dolby107-20261116/source-freeze.json',
        'authorized_private_differences': ['common/privacy_cloud_patch/verify_classes.py: normalize only static positive F 0.0f default']}
    manifest['dolby107_integration'] = result
    manifest['root_measurement_basis'] = 'Fresh private staging metadata after four Dolby sources and guest migration integration.'
    manifest['formal_guest_measurement'] = {'status': 'pending actual final05 + guest07 diagnostic',
                                          'scope': 'Historical earlier runtime diagnostics retained separately'}
    manifest['validation']['formal_guest'] = 'Pending final05 + guest07 actual diagnostic; earlier runtime and GUI evidence retained.'
    manifest['validation']['full_selected_rom_pipeline'] = 'Pending guest07 real Dolby rerun, all twenty phases, policy, five IMG ACKs and successful cleanup.'
    manifest['validation']['reports'].append('validation/runtime-dolby107-20261116/result.json')
    manifest['validation']['reports'].append('validation/runtime-dolby107-20261116/migration-fixture-result.json')
    files = [p for p in CANDIDATE.rglob('*') if p.is_file()]
    manifest['distribution_measurement'].update(files_without_manifest=len(files),
        logical_bytes_without_manifest=sum(p.stat().st_size for p in files))
    destination = CANDIDATE / 'manifest.json'
    destination.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    evidence = {'build_id': BUILD, 'manifest': str(destination), 'unchanged_resources_hardlinked': linked,
                'resource_bytes_excluding_manifest': sum(p.stat().st_size for p in files),
                'root_bytes': result['root_bytes'], 'port_text_version': '1.0.7',
                'canonical_runtime_unchanged': True, 'img_contents_read': False}
    (RECORDS / 'assembly.json').write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in evidence.items() if key != 'unchanged_resources_hardlinked'}))


if __name__ == '__main__':
    main()
