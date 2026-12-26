"""Exercise the real port loader, metadata helpers, and current Analytics build.

Only --root is written. The supplied port and source APK are read-only inputs.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import build_project as bp
from test_integration import fixture_apk


def assert_current_evidence_reverified(item):
    """An older registry forces verification of the current APK-owned methods."""
    assert item['status'] == 'candidate-built'
    result = json.loads(Path(item['patch_result']).read_text(encoding='utf-8'))
    evidence = result.get('method_evidence', {})
    assert evidence.get('source') == 'current-apk'
    assert evidence.get('current_methods_verified') is True
    assert evidence.get('changed') is False
    assert result['changed_entries'] == []
    assert result['results'] and all(stage.get('status') == 'already-patched-fresh-method-verified'
                                     for stage in result['results'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--analytics-source', type=Path, required=True)
    args = parser.parse_args()
    root, port = args.root.resolve(), args.port.resolve()
    root.mkdir(parents=True, exist_ok=False)
    results = []
    # Use a small framework facade with original tools and loader, plus this
    # candidate module. No production source or shared checkout is modified.
    facade = root / 'port'
    facade.mkdir()
    (facade / 'common').mkdir()
    shutil.copytree(bp.HERE, facade / 'common/privacy_cloud_patch', ignore=shutil.ignore_patterns('evidence', '__pycache__'))
    for name in ('tools', 'host_tools'):
        (facade / name).symlink_to(port / name, target_is_directory=True)
    for name in ('port_main.sh', 'local.properties'):
        shutil.copyfile(port / name, facade / name)
    project = root / 'rom'
    relative = 'product/app/RenamedAnalytics/renamed.apk'
    target = project / relative
    target.parent.mkdir(parents=True)
    shutil.copy2(args.analytics_source, target)
    target.chmod(0o640)
    os.setxattr(target, 'user.privacy.integration', b'preserved')
    before_stat = target.stat()
    record = root / '.rom-privacy-cloud-record'
    companion = target.parent / 'oat/arm64/renamed.odex'
    companion.parent.mkdir(parents=True)
    companion.write_bytes(b'stale-current-apk-compiler-output')
    unrelated = companion.with_name('other.odex')
    unrelated.write_bytes(b'preserve-other-application')
    metadata = {}
    for profile, names in [('DNA_config', ('product_contexts.txt', 'product_fsconfig.txt')),
                           ('config', ('product_file_contexts', 'product_fs_config'))]:
        directory = project / profile
        directory.mkdir()
        rel = companion.relative_to(project).as_posix()
        ctx = '/' + rel.replace('.', '\\.') + ' u:object_r:system_file:s0\n'
        fs = rel + ' 0 0 0644\n'
        values = ('# retain metadata comment\n' + ctx + ctx + '/product/keep u:object_r:system_file:s0\n',
                  '# retain metadata comment\n' + fs + fs + 'product/keep 0 0 0644\n')
        metadata[profile] = []
        for name, value in zip(names, values):
            path = directory / name
            path.write_text(value)
            path.chmod(0o640)
            metadata[profile].append((path, path.read_bytes(), path.stat().st_mode))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    for name in ('PRIVACY_PATCH_RECORD', 'PRIVACY_PATCH_PROFILES', 'APK_PATCHER_SESSION_DIR'):
        env.pop(name, None)
    command = ['bash', str(facade / 'port_main.sh'), '--project-dir', str(project), 'common/privacy_cloud_patch']

    def invoke(name, expected=0, extra=None):
        log = root / (name + '.log')
        with log.open('w') as stream:
            result = subprocess.run(command, env=dict(env, **(extra or {})), stdout=stream, stderr=subprocess.STDOUT)
        assert result.returncode == expected, (name, result.returncode, log.read_text()[-3000:])
        results.append({'test': name, 'exit_code': result.returncode, 'log': str(log)})

    try:
        contexts = metadata['DNA_config'][0][0]
        missing = contexts.with_suffix('.not-selected')
        contexts.rename(missing)
        invoke('missing-cleanup-metadata-rejected-before-build', 1)
        assert bp.same_bytes(args.analytics_source, target) and companion.is_file()
        missing.rename(contexts)
        companion.unlink()
        companion.symlink_to(unrelated)
        invoke('companion-symlink-rejected-before-build', 1)
        assert bp.same_bytes(args.analytics_source, target) and unrelated.read_bytes() == b'preserve-other-application'
        companion.unlink()
        companion.write_bytes(b'stale-current-apk-compiler-output')
        invoke('real-build-DNA-priority')
        first = json.loads((record / 'latest.json').read_text())
        assert first['status'] == 'project-apk-replacements-completed'
        assert first['missing'] == ['guard', 'security', 'systemhelper', 'msa', 'installer']
        assert first['items'][0]['relative_path'] == relative
        assert first['items'][0]['patched']['versionCode'] == 2147483647
        assert first['removed_companions'] == [companion.relative_to(project).as_posix()]
        assert not companion.exists() and unrelated.read_bytes() == b'preserve-other-application'
        for path, old, mode in metadata['DNA_config']:
            assert path.stat().st_mode == mode and b'renamed' not in path.read_bytes()
            assert b'# retain metadata comment' in path.read_bytes() and b'keep' in path.read_bytes()
        for path, old, mode in metadata['config']:
            assert path.read_bytes() == old and path.stat().st_mode == mode
        after_stat = target.stat()
        assert (after_stat.st_mode, after_stat.st_uid, after_stat.st_gid, after_stat.st_mtime_ns) == (
            before_stat.st_mode, before_stat.st_uid, before_stat.st_gid, before_stat.st_mtime_ns)
        assert os.getxattr(target, 'user.privacy.integration') == b'preserved'
        assert bp.same_bytes(args.analytics_source, Path(first['items'][0]['input_snapshot']))
        invoke('repeat-default-record')
        repeat = json.loads((record / 'latest.json').read_text())
        assert repeat['items'][0]['status'] == 'already-patched-exact-artifact-match'
        assert not repeat['installed_profiles']
        (project / 'DNA_config').rename(project / 'inactive-metadata')
        companion.write_bytes(b'new-stale-output')
        invoke('repeat-config-profile-removes-companion')
        for path, _, mode in metadata['config']:
            assert path.stat().st_mode == mode and b'renamed' not in path.read_bytes()
        session = root / 'shared-session'
        session.mkdir()
        (session / 'ready').touch()
        invoke('unfinished-shared-session-rejected', 1, {'APK_PATCHER_SESSION_DIR': str(session)})
        assert 'Finish the upstream APK session' in (root / 'unfinished-shared-session-rejected.log').read_text()
        (session / 'finalized').touch()
        invoke('finished-shared-session-accepted', extra={'APK_PATCHER_SESSION_DIR': str(session)})
        invoke('record-inside-temporary-session-rejected', 1, {
            'APK_PATCHER_SESSION_DIR': str(session), 'PRIVACY_PATCH_RECORD': str(session / 'record')})
        assert 'separate trees' in (root / 'record-inside-temporary-session-rejected.log').read_text()
        with ZipFile(args.analytics_source) as archive:
            manifest = archive.read('AndroidManifest.xml')
        duplicate = project / 'system_ext/app/Second/second.apk'
        fixture_apk(duplicate, manifest)
        invoke('duplicate-package-rejected', 1)
        assert 'Multiple APKs for analytics' in (root / 'duplicate-package-rejected.log').read_text()
        duplicate.unlink()
        # An old registry cannot supply the cache fast path. Recipe 5 verifies
        # current APK-owned method evidence even without old session state.
        saved = json.loads((record / 'latest.json').read_text())
        saved['recipe'] = 3
        bp.atomic_json(record / 'latest.json', saved)
        invoke('older-recipe-reverifies-current-apk-evidence')
        reverified = json.loads((record / 'latest.json').read_text())
        assert reverified['recipe'] == bp.RECIPE
        assert_current_evidence_reverified(reverified['items'][0])
        assert bp.same_bytes(target, Path(first['items'][0]['candidate']))
        report = {'status': 'passed', 'tests': results, 'project_written': str(project),
                  'production_rom_written': False, 'runtime_verified': False, 'digests_computed': False,
                  'build_verification': first['items'][0]['verification']}
    except Exception as error:
        report = {'status': 'failed', 'tests': results, 'error': str(error)}
        raise
    finally:
        bp.atomic_json(root / 'RESULT.json', report)
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
