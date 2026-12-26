"""Mutate a port-owned decoded session, record exact DEX/Manifest entries, never package/sign."""
import argparse
import json
import os
import sys
from pathlib import Path
from zipfile import ZipFile

from apk_io import apk_info, manifest_info, patch_version, MAX_VERSION
from patch_profiles import Tree


def _apply_profiles(profile, decoded, package, tree=None):
    if profile in ('misight', 'market', 'aicr', 'wmsvc', 'hypercomm', 'registration'):
        raise ValueError('Withdraw-only profile cannot apply a forward patch: ' + profile)
    elif profile == 'trust':
        import patch_trust_environment
        results = [patch_trust_environment.apply(decoded, tree=tree)]
    elif profile == 'guard':
        import patch_guard
        results = [patch_guard.apply(decoded, tree=tree)]
    elif profile == 'installer':
        import patch_installer_privacy
        results = [patch_installer_privacy.apply(decoded, tree=tree)]
    elif profile == 'msa':
        results = []
    else:
        import patch_profiles
        results = [patch_profiles.apply(profile, decoded, tree=tree)]
    if profile in ('guard', 'security', 'msa'):
        import patch_telemetry
        results.append(patch_telemetry.apply(decoded, package, tree=tree))
    names = {
        'guard': ('patch_scanning', 'patch_guard_cache'),
        'security': ('patch_xsof', 'patch_scan_scheduling', 'patch_app_category',
                     'patch_security_risk', 'patch_security_engine', 'patch_security_sign',
                     'patch_security_completion', 'patch_security_battery_ui',
                     'patch_security_video', 'patch_security_game_features'),
        'msa': ('patch_msa_privacy',),
        'analytics': ('patch_analytics_queue', 'patch_analytics_ingress'),
        'trust': ('patch_trust_reporting',),
    }
    import importlib
    for name in names.get(profile, ()):
        results.append(importlib.import_module(name).apply(decoded, tree=tree))
    return results


def _save_prepatch_backup(decoded, original, source, initial_files, tree):
    session_dir = decoded.parent
    if not (session_dir / 'original.archive').is_file():
        return
    prepatch_dir = session_dir / 'prepatch-smali'
    if prepatch_dir.exists() or prepatch_dir.is_symlink():
        return
    files_dir = prepatch_dir / 'files'
    modified = []
    added = []
    removed = []
    for path, text in tree.files.items():
        orig = initial_files.get(path)
        if orig is None:
            added.append(path.relative_to(decoded).as_posix())
        elif orig is not text and orig != text:
            rel = path.relative_to(decoded).as_posix()
            modified.append(rel)
            dst = files_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(orig, encoding='utf-8', newline='\n')
    for path, orig in initial_files.items():
        if path not in tree.files:
            rel = path.relative_to(decoded).as_posix()
            removed.append(rel)
            dst = files_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(orig, encoding='utf-8', newline='\n')
    with ZipFile(original) as zf:
        dex_crcs = {d: [zf.getinfo(d).CRC, zf.getinfo(d).file_size] for d in source['dex_entries']}
    prepatch_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        'schema': 1,
        'original_size': original.stat().st_size,
        'original_dex_crcs': dex_crcs,
        'modified': sorted(modified),
        'added': sorted(added),
        'removed': sorted(removed),
    }
    manifest_path = prepatch_dir / 'manifest.json'
    tmp_path = prepatch_dir / f'manifest.json.tmp-{os.getpid()}'
    try:
        tmp_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                            encoding='utf-8', newline='\n')
        os.replace(tmp_path, manifest_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def run(profile, original, decoded, output, verify_only=False, version_mode='max',
        migration_evidence=None, skip_first_replay=False):
    configs = json.loads((Path(__file__).parent / 'profiles.json').read_text(encoding='utf-8'))['profiles']
    config = configs[profile]
    original = Path(original).resolve()
    decoded = Path(decoded).resolve()
    source = apk_info(original)
    if source['package'] != config['package']:
        raise ValueError('Wrong source package for ' + profile)
    current, _ = manifest_info((decoded / 'AndroidManifest.xml').read_bytes())
    if current['package'] != source['package']:
        raise ValueError('Decoded package differs from source')
    import fresh_evidence
    tree = Tree(decoded)
    initial_files = dict(tree.files)
    evidence = fresh_evidence.read_from_tree(tree, profile, source['package'])
    evidence_source = 'current-apk' if evidence else None
    if evidence is None and migration_evidence is not None:
        migration = json.loads(Path(migration_evidence).read_text(encoding='utf-8'))
        if fresh_evidence.migration_matches(decoded, migration, profile, source['package'], tree=tree):
            evidence = migration
            evidence_source = 'one-time-recorded-method-evidence-migration'
    import selective_withdrawal
    if evidence is None and profile in selective_withdrawal.WITHDRAW_ONLY:
        # A fresh OTA carries no patch owned by this plugin. Leave its bytes,
        # version and caches intact; an unknown evidence class already failed read.
        _save_prepatch_backup(decoded, original, source, initial_files, tree)
        record = {'schema': 3, 'release': '0.5.1', 'profile': profile, 'source': str(original),
                  'original': source, 'patched_manifest': current, 'results': [], 'changed_entries': [],
                  'version_mode': 'keep', 'new_signature': False, 'runtime_verified': False,
                  'method_evidence': {'schema': fresh_evidence.SCHEMA, 'source': 'withdraw-only-no-owned-evidence',
                                      'entry': None, 'changed': False, 'current_methods_verified': False},
                  'scope_policy': selective_withdrawal.POLICY}
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(record, ensure_ascii=False, indent=2)+'\n', encoding='utf-8', newline='\n')
        output.with_suffix('.entries').write_text('', encoding='utf-8')
        print(json.dumps({'profile': profile, 'entries': [], 'versionCode': current['versionCode'],
                          'methods': 0, 'mode': 'withdraw-only-no-owned-evidence'}))
        return record
    previous_evidence = None
    import privacy_recipe_upgrade
    if evidence is not None and selective_withdrawal.is_legacy(evidence, profile):
        previous_evidence = evidence if evidence_source == 'current-apk' else None
        evidence, results = selective_withdrawal.apply(decoded, evidence, profile, source['package'], tree=tree)
        evidence_source = 'current-input-selective-withdrawal'
    elif evidence is not None and privacy_recipe_upgrade.needs_upgrade(evidence, profile, source['package']):
        previous_evidence = evidence if evidence_source == 'current-apk' else None
        evidence, results = privacy_recipe_upgrade.apply_upgrade(decoded, evidence, profile, source['package'], tree=tree)
        evidence_source = 'current-input-recipe-upgrade'
    elif evidence is not None:
        results = fresh_evidence.replay_from_tree(tree, evidence, profile, source['package'])
    else:
        results = _apply_profiles(profile, decoded, source['package'], tree=tree)
        evidence = fresh_evidence.collect(profile, decoded, source['package'])
        if not skip_first_replay:
            fresh_evidence.replay_from_tree(tree, evidence, profile, source['package'])
        fresh_evidence.compact_session_states(decoded, evidence)
        evidence_source = 'current-input-semantic-plan'
    evidence_entry, evidence_changed = fresh_evidence.write(decoded, evidence, previous_evidence=previous_evidence, tree=tree)
    _save_prepatch_backup(decoded, original, source, initial_files, tree)
    manifest_path = decoded / 'AndroidManifest.xml'
    raw = manifest_path.read_bytes()
    changed, after = patch_version(raw, version_mode == 'max')
    if version_mode == 'max' and after['versionCode'] != MAX_VERSION:
        raise ValueError('Maximum version was not set')
    if changed != raw:
        manifest_path.write_bytes(changed)
    # An already patched fresh input changes only its evidence DEX on initial
    # migration. Subsequent verified runs preserve every current smali method.
    entries = sorted({entry for result in results for entry in result['changed_entries']}) if evidence_source in ('current-input-semantic-plan', 'current-input-recipe-upgrade', 'current-input-selective-withdrawal') else []
    if evidence_changed and evidence_entry not in entries:
        entries.append(evidence_entry)
    if version_mode == 'max' and source['versionCode'] != MAX_VERSION:
        entries.append('AndroidManifest.xml')
    record = {'schema': 3, 'release': '0.5.1', 'profile': profile, 'source': str(original), 'original': source,
              'patched_manifest': after, 'results': results, 'changed_entries': entries,
              'version_mode': version_mode, 'new_signature': False,
              'method_evidence': {'schema': fresh_evidence.SCHEMA, 'source': evidence_source,
                                  'entry': evidence_entry, 'changed': evidence_changed,
                                  'current_methods_verified': True},
              'semantic_locator': 'full decoded multidex strings+prototype+calls+branch assertions; reject ambiguous/missing',
              'scope_policy': selective_withdrawal.POLICY, 'runtime_verified': False}
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    output.with_suffix('.entries').write_text('\n'.join(entries) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps({'profile': profile, 'entries': entries, 'versionCode': after['versionCode'],
                      'methods': sum(len(r['changes']) for r in results)}, ensure_ascii=False))
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('guard', 'security', 'analytics', 'systemhelper', 'msa', 'installer', 'trust', 'misight', 'market', 'aicr', 'wmsvc', 'hypercomm', 'registration'), required=True)
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--decoded', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    parser.add_argument('--version-mode', choices=('max', 'keep'), default='max')
    parser.add_argument('--migration-evidence', type=Path,
                        help='One-time migration from recorded methods; every current method must match')
    parser.add_argument('--skip-first-replay', action='store_true',
                        help='Skip redundant first-run in-process replay when immediately followed by a fresh verification pass')
    args = parser.parse_args()
    try:
        run(args.profile, args.original, args.decoded, args.record, version_mode=args.version_mode,
            migration_evidence=args.migration_evidence, skip_first_replay=args.skip_first_replay)
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        parser.exit(2, 'REVIEW REQUIRED: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
