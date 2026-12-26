"""Small, independent orchestration tests; builders and verification are explicit fakes.

Only temporary directories beneath this tests directory are written. No APK source,
shared framework, ROM, image or device is modified.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent
PLUGIN = Path(os.environ.get('PRIVACY_REVIEW_PLUGIN', ROOT.parent))
sys.path.insert(0, str(PLUGIN))
SOURCE = (PLUGIN / 'build_project.py').read_text(encoding='utf-8')


def module(candidate=False):
    value = types.ModuleType('independent_publish_module')
    value.__file__ = str(PLUGIN / 'build_project.py')
    proposed = SOURCE
    exec(compile(proposed, value.__file__, 'exec'), value.__dict__)
    return value


class PublishTests(unittest.TestCase):
    candidate = False

    def setUp(self):
        self.bp = module(self.candidate)
        self.tmp = tempfile.TemporaryDirectory(prefix='fixtures-', dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.project, self.record, self.port = [self.root / name for name in ('project', 'record', 'port')]
        self.project.mkdir()
        (self.port / 'tools').mkdir(parents=True)
        (self.port / 'tools/apk_patcher.sh').write_text('# fixture prerequisite\n')
        self.configs = json.loads((PLUGIN / 'profiles.json').read_text())['profiles']
        self.targets = []
        for index, relative in enumerate(self.configs['misight']['paths'], 1):
            target = self.project / relative
            target.parent.mkdir(parents=True)
            target.write_bytes(('source-misight-' + str(index)).encode())
            self.targets.append(target)
        self.args = types.SimpleNamespace(project=self.project, record=self.record, port=self.port,
                    apktool=self.root / 'unused.jar', zipalign=self.root / 'unused.zipalign',
                    profiles='misight', install=False)
        self.events = []
        self.fail_second = False
        self.equal_candidate_targets = set()
        self.after_first_install = None
        self.before_cleanup = None
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {'PYTHONDONTWRITEBYTECODE': '1'}, clear=False).start()
        for name in ('APK_PATCHER_SESSION_DIR', 'SESSION_DIR'):
            patch.dict(os.environ, {}).start()
            os.environ.pop(name, None)
        patch.object(self.bp, 'apk_info', side_effect=lambda p: {
            'package': 'com.miui.misightservice', 'versionCode': 1, 'dex_entries': ['classes.dex']}).start()
        patch.object(self.bp, 'recipe_sources', return_value={'fixture': 'current-source'}).start()
        patch.object(self.bp, 'companion_metadata', side_effect=self.metadata).start()
        patch.object(self.bp.subprocess, 'run', side_effect=self.fake_run).start()
        # Test only publication order and drift, not APK implementation.
        patch('verify_candidate.verify', return_value={'status': 'static-contract-passed'}).start()

    def fake_run(self, command, **kwargs):
        if command[0:2] == ['bash', '-c']:
            target, candidate = Path(command[-3]), Path(command[-2])
            self.events.append(('install', str(target.relative_to(self.project))))
            shutil.copyfile(candidate, target)
            if self.after_first_install:
                callback, self.after_first_install = self.after_first_install, None
                callback()
            return types.SimpleNamespace(returncode=0)
        profile, target, work = command[3], Path(command[4]), Path(command[5])
        self.events.append(('build', str(target.relative_to(self.project))))
        if self.fail_second and target == self.targets[1]:
            return types.SimpleNamespace(returncode=7)
        (work / 'session').mkdir(parents=True)
        shutil.copyfile(target, work / 'session/original.archive')
        # Ordinary publication/drift cases require actual candidate byte changes.
        # Only the explicit no-op cases opt into preserving the input bytes.
        suffix = b'' if target in self.equal_candidate_targets else b'-candidate'
        (work / 'candidate.apk').write_bytes(target.read_bytes() + suffix)
        (work / 'patch-result.json').write_text('{}')
        (work / 'verification.json').write_text(json.dumps({
            'status': 'static-contract-passed', 'actual': self.bp.apk_info(target)}))
        (work / 'class-verification.json').write_text(json.dumps({
            'status': 'all-classes-and-current-evidence-passed'}))
        return types.SimpleNamespace(returncode=0)

    def metadata(self, project, port, removals, path, action):
        self.events.append(('metadata', action))
        if action == 'apply':
            if self.before_cleanup:
                self.before_cleanup()
            for relative in removals:
                (project / relative).unlink()

    def prepare(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.bp.execute(self.args)

    def cache(self, target=None, name='base.vdex'):
        path = (target or self.targets[0]).parent / 'oat/arm64' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'old-oat')
        return path

    def test_two_misight_independent_registry_sessions_and_subset_replay(self):
        manifest = self.prepare()
        self.assertEqual(len(manifest['items']), 2)
        self.assertEqual(len(manifest['registry']), 2)
        self.assertEqual(len({item['input_snapshot'] for item in manifest['items']}), 2)
        self.assertEqual(len({item['candidate'] for item in manifest['items']}), 2)
        for item in manifest['items']:
            shutil.copyfile(item['candidate'], item['target'])
        # Both artifacts still own their own exact match when rerun.
        again = self.prepare()
        self.assertTrue(all(i['status'] == 'already-patched-exact-artifact-match' for i in again['items']))
        self.assertEqual(len([event for event in self.events if event[0] == 'build']), 2)
        # A legacy profile key migrates only to its recorded path.
        first = manifest['items'][0]
        legacy = self.bp.artifact_registry({'registry': {'misight': first}})
        self.assertEqual(set(legacy), {first['artifact_id']})
        self.assertNotIn(manifest['items'][1]['artifact_id'], legacy)

    def test_second_build_failure_publishes_nothing(self):
        before = [target.read_bytes() for target in self.targets]
        self.fail_second = True
        self.args.install = True
        with self.assertRaisesRegex(RuntimeError, 'failed with exit 7'):
            self.prepare()
        self.assertEqual(before, [target.read_bytes() for target in self.targets])
        self.assertFalse(any(event[0] == 'install' for event in self.events))

    def test_both_candidates_prepared_before_serial_publication(self):
        self.args.install = True
        result = self.prepare()
        self.assertEqual([e[0] for e in self.events if e[0] in ('build', 'install')],
                         ['build', 'build', 'install', 'install'])
        self.assertEqual(len(result['installed_artifacts']), 2)

    def test_last_target_drift_rejected_before_first_publication(self):
        manifest = self.prepare()
        original_first = self.targets[0].read_bytes()
        self.targets[1].write_bytes(b'external-apk-edit')
        with self.assertRaisesRegex(ValueError, 'Source APK changed'):
            self.bp.install_prepared(manifest, self.project, self.port, self.record)
        self.assertEqual(self.targets[0].read_bytes(), original_first)
        self.assertFalse(any(event[0] == 'install' for event in self.events))

    def test_drift_between_serial_publications_keeps_later_external_apk(self):
        manifest = self.prepare()
        self.after_first_install = lambda: self.targets[1].write_bytes(b'external-apk-edit')
        with self.assertRaisesRegex(ValueError, 'Source APK changed'):
            self.bp.install_prepared(manifest, self.project, self.port, self.record)
        self.assertEqual(self.targets[1].read_bytes(), b'external-apk-edit')
        failure = json.loads((Path(manifest['run']) / 'install-failure.json').read_text())
        self.assertEqual(failure['completed_profiles'], [manifest['items'][0]['artifact_id']])

    def test_new_or_changed_oat_between_preparation_and_publish_rejected(self):
        cache = self.cache()
        manifest = self.prepare()
        cache.write_bytes(b'new-external-compiler-output')
        with self.assertRaisesRegex(ValueError, 'inventory changed'):
            self.bp.install_prepared(manifest, self.project, self.port, self.record)
        cache.unlink()
        with self.assertRaisesRegex(ValueError, 'inventory changed'):
            self.bp.install_prepared(manifest, self.project, self.port, self.record)
        self.assertFalse(any(event[0] == 'install' for event in self.events))

    def test_exact_repeat_keeps_current_cache_when_apk_bytes_unchanged(self):
        self.args.install = True
        self.prepare()
        cache = self.cache(name='fresh-after-first-run.vdex')
        before = [target.read_bytes() for target in self.targets]
        result = self.prepare()
        self.assertTrue(all(i['status'] == 'already-patched-exact-artifact-match' for i in result['items']))
        self.assertEqual(before, [target.read_bytes() for target in self.targets])
        self.assertEqual(result['stale_companions'], [])
        self.assertEqual(result['removed_companions'], [])
        self.assertEqual(cache.read_bytes(), b'old-oat')
        self.assertIn(cache.relative_to(self.project).as_posix(), result['companion_inventory'])

    def test_candidate_built_with_equal_bytes_keeps_current_cache(self):
        self.equal_candidate_targets = set(self.targets)
        self.args.fresh_decode = True
        self.args.install = True
        cache = self.cache(name='fresh-current.vdex')
        before = [target.read_bytes() for target in self.targets]
        result = self.prepare()
        self.assertTrue(all(i['status'] == 'candidate-built' for i in result['items']))
        self.assertEqual(before, [target.read_bytes() for target in self.targets])
        self.assertEqual(result['stale_companions'], [])
        self.assertEqual(result['removed_companions'], [])
        self.assertEqual(cache.read_bytes(), b'old-oat')
        self.assertIn(cache.relative_to(self.project).as_posix(), result['companion_inventory'])

    def test_mixed_equal_and_changed_candidates_clear_only_changed_cache(self):
        self.equal_candidate_targets = {self.targets[0]}
        self.args.install = True
        keep = self.cache(self.targets[0], 'current-unchanged.vdex')
        remove = self.cache(self.targets[1], 'stale-changed.vdex')
        before = [target.read_bytes() for target in self.targets]
        result = self.prepare()
        self.assertEqual(self.targets[0].read_bytes(), before[0])
        self.assertNotEqual(self.targets[1].read_bytes(), before[1])
        self.assertEqual(keep.read_bytes(), b'old-oat')
        self.assertFalse(remove.exists())
        self.assertEqual(result['stale_companions'], [remove.relative_to(self.project).as_posix()])
        self.assertEqual(set(result['companion_inventory']), {
            keep.relative_to(self.project).as_posix(), remove.relative_to(self.project).as_posix()})

    def test_unchanged_candidate_companion_drift_still_blocks_publication(self):
        self.equal_candidate_targets = set(self.targets)
        cache = self.cache()
        manifest = self.prepare()
        self.assertEqual(manifest['stale_companions'], [])
        cache.write_bytes(b'external-new-compiler-output')
        with self.assertRaisesRegex(ValueError, 'inventory changed'):
            self.bp.install_prepared(manifest, self.project, self.port, self.record)
        self.assertEqual(cache.read_bytes(), b'external-new-compiler-output')
        self.assertFalse(any(event[0] == 'install' for event in self.events))

    def test_earlier_installed_target_drift_does_not_report_success(self):
        manifest = self.prepare()
        self.after_first_install = lambda: self.targets[0].write_bytes(b'external-apk-edit')
        with self.assertRaisesRegex(ValueError, 'Published APK changed'):
            self.bp.install_prepared(manifest, self.project, self.port, self.record)

    def test_private_oat_all_naming_variants_both_architectures(self):
        self.cache(name='base.vdex')
        self.cache(name='split_feature.odex')
        self.cache(name='MiSightServiceCn.art')
        arm = self.targets[0].parent / 'oat/arm/base.odex'
        arm.parent.mkdir(parents=True)
        arm.write_bytes(b'arm-oat')
        values = self.bp.stale_companions(self.targets[0], self.project)
        self.assertEqual(len(values), 4)
        self.assertTrue(any('/arm/' in value for value in values))

    def test_same_record_lock_already_blocks(self):
        with self.bp.project_record_lock(self.project, self.record):
            with self.assertRaisesRegex(RuntimeError, 'Another privacy'):
                with self.bp.project_record_lock(self.project, self.record):
                    pass

    def test_different_record_cannot_bypass_project_lock(self):
        with self.bp.project_record_lock(self.project, self.record):
            with self.assertRaisesRegex(RuntimeError, 'Another privacy'):
                with self.bp.project_record_lock(self.project, self.root / 'second-record'):
                    pass

    def test_upstream_exported_session_dir_blocks_unfinalized_session(self):
        session = self.root / 'upstream-session'
        session.mkdir()
        (session / 'ready').touch()
        (session / 'changed.entries').write_text('classes.dex\n')
        with patch.dict(os.environ, {'SESSION_DIR': str(session)}):
            with self.assertRaisesRegex(ValueError, 'Finish the upstream APK session'):
                self.bp.check_framework_session(self.record)

    def test_both_session_variables_checked_when_different(self):
        pending, completed = self.root / 'pending', self.root / 'completed'
        pending.mkdir(); completed.mkdir()
        (pending / 'ready').touch()
        (completed / 'ready').touch(); (completed / 'finalized').touch()
        with patch.dict(os.environ, {'APK_PATCHER_SESSION_DIR': str(completed), 'SESSION_DIR': str(pending)}):
            with self.assertRaisesRegex(ValueError, 'Finish the upstream APK session'):
                self.bp.check_framework_session(self.record)


class CompanionCheckerTests(unittest.TestCase):
    def test_same_current_inventory_passes_changed_or_symlink_fails(self):
        import check_companion
        with tempfile.TemporaryDirectory(prefix='companion-', dir=ROOT) as tmp:
            project = Path(tmp)
            relative = 'product/app/Current/oat/arm64/base.vdex'
            path = project / relative
            path.parent.mkdir(parents=True)
            path.write_bytes(b'current-compiler-output')
            value = path.stat()
            inventory = project / 'inventory.json'
            inventory.write_text(json.dumps({relative: [value.st_dev, value.st_ino,
                value.st_size, value.st_mtime_ns, value.st_ctime_ns,
                value.st_mode, value.st_uid, value.st_gid]}))
            check_companion.check(project, inventory, relative)
            path.write_bytes(b'new-external-output')
            with self.assertRaisesRegex(ValueError, 'changed before removal'):
                check_companion.check(project, inventory, relative)
            if os.name != 'nt':
                destination = project / 'other.bin'
                destination.write_bytes(b'keep')
                path.unlink()
                path.symlink_to(destination)
                with self.assertRaisesRegex(ValueError, 'symlink'):
                    check_companion.check(project, inventory, relative)


if __name__ == '__main__':
    unittest.main(verbosity=2)
