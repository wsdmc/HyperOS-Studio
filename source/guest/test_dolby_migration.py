"""Small migration/state fixtures; no ROM, mounts, Cargo, APKs or real IMG."""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

PHASES = ('base', 'display', 'services', 'runtime', 'tango', 'native', 'voice',
          'display-stack', 'scheduler', 'camera', 'xiaomi-camera', 'dolby',
          'wallet', 'privacy', 'native-runtime', 'health', 'log-repairs', 'usb',
          'upstream-policy', 'policy')
guest = migration = None
BACKEND = 'appliance'
EXPECTED_RUNTIME_BUILD = 'op13-rust-runtime-20261220-win-native-02'


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.environment = mock.patch.dict(os.environ, dict(os.environ), clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        if BACKEND in ('linux-native', 'windows-native'):
            os.environ['OP13_BACKEND'] = BACKEND
        self.temporary = tempfile.TemporaryDirectory(prefix='dolby-migration-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.runtime_id_path = self.root / 'runtime-build-id'
        self.runtime_id_path.write_text(migration.TO_BUILD + '\n', encoding='utf-8')
        runtime_path = mock.patch.object(migration, 'RUNTIME_BUILD_ID_PATH', self.runtime_id_path)
        runtime_path.start()
        self.addCleanup(runtime_path.stop)
        self.work = self.root / 'work'
        self.port = self.root / 'port'
        self.work.mkdir()
        self.device = self.port / 'devices/oneplus13'
        self.config_path = self.device / 'config/dolby_native.json'
        self.config_path.parent.mkdir(parents=True)
        self.config = {'schema': 1, 'commit': migration.CODE_COMMIT,
                       'payload_commit': migration.PAYLOAD_COMMIT,
                       'manager_apk': '../sources/dolby/LunarisDolby.apk',
                       'payload_zip': '../sources/dolby/payload.zip'}
        self.config_path.write_text(json.dumps(self.config), encoding='utf-8')
        assets = self.device / 'sources/dolby'
        assets.mkdir(parents=True)
        (assets / 'LunarisDolby.apk').write_bytes(b'synthetic-fixed-manager')
        (assets / 'payload.zip').write_bytes(b'synthetic-fixed-payload')
        core = self.port / 'features/dolby_native/upstream/core.py'
        core.parent.mkdir(parents=True)
        core.write_text('VERSION = ' + repr(migration.CODE_VERSION) + '\n', encoding='utf-8')
        (self.device / 'entry.py').write_text('PHASE_ORDER = ' + repr(PHASES) + '\n', encoding='utf-8')

    def write_bootstrap_security_report(self):
        # The synthetic bootstrap never calls pipeline_adapter. Supply its owned result
        # so migration tests exercise the production worker's required report transport.
        target = '2026-11-01'
        before = {'system': '2026-09-01', 'product': '2026-10-05', 'vendor': target}
        guest.atomic_json(self.work / 'records/entry/security-patch.json', {
            'schema': 1, 'status': 'applied', 'project': str(self.work / 'project'),
            'target': target, 'partitions': {p: {'before': d, 'after': target} for p, d in before.items()}})

    def seed(self, *, privacy_succeeded=False, all_before_policy=False):
        stages = {name: {'status': 'succeeded', 'attempt': 1}
                  for name in ('import-inputs', 'assemble', 'bootstrap')}
        for name in PHASES[:13 if not all_before_policy else 18]:
            stages['patch:' + name] = {'status': 'succeeded', 'attempt': 1,
                                       'started_at': 10, 'finished_at': 20}
        stages['patch:privacy'] = {'status': 'succeeded' if privacy_succeeded or all_before_policy else 'cancelled',
                                    'attempt': 4, 'checkpoint': 'retain-current-privacy-evidence'}
        state = {'schema': 2, 'job_id': 'migration-fixture', 'action': 'build',
                 'phase_order': list(PHASES), 'stages': stages, 'transfers': {}, 'status': 'cancelled',
                 'input_logical_bytes': 30185876087, 'import_entries': 40206}
        (self.work / 'project').mkdir(exist_ok=True)
        guest.atomic_json(self.work / '.op13-guest-owned.json', {'schema': 1, 'job_id': state['job_id']})
        guest.atomic_json(self.work / 'guest-state.json', state)
        self.write_bootstrap_security_report()
        return state

    def worker(self, *, resume=True, adapter_name='pipeline_adapter.py', host_transfers=None):
        fixture = self

        class LightWorker(guest.Worker):
            def __init__(self):
                super().__init__(SimpleNamespace(), fixture.work, fixture.port)
                self.adapter = Path(GUEST_SOURCE) / adapter_name
                self.commands = []
                self.events = []
                self.imports = 0
                self.assemblies = 0
                self.fail_dolby = False

            def event(self, kind, **values):
                self.events.append({'kind': kind, **values})

            def space(self, full=False):
                return {}

            def receive_inputs(self):
                self.imports += 1
                self.begin_stage('import-inputs')
                self.state.update(input_logical_bytes=17, import_entries=3)
                self.end_stage('import-inputs')

            def assemble(self):
                self.assemblies += 1
                (self.work / 'project').mkdir(exist_ok=True)
                self.begin_stage('assemble')
                self.end_stage('assemble')

            def mount_project(self):
                pass

            def command(self, arguments, label, **values):
                action = str(arguments[4])
                name = str(arguments[arguments.index('--name') + 1]) if '--name' in arguments else None
                attempt = int(arguments[arguments.index('--attempt') + 1]) if '--attempt' in arguments else None
                self.commands.append((action, name, attempt))
                if action == 'bootstrap':
                    fixture.write_bootstrap_security_report()
                if name == 'dolby':
                    if self.fail_dolby:
                        raise RuntimeError('synthetic command failure')
                    fixture.write_report(attempt)
                return 0

            def release_successful_phase(self, name):
                pass

            def confirmed_transfer(self, part):
                # Only avoid packing in this state-machine fixture. No transfer,
                # image write or real framework command is executed.
                return True

        worker = LightWorker()
        job = {'action': 'build', 'job_id': 'migration-fixture', 'resume': resume,
               'retain_work': True, 'transfers': host_transfers or {}}
        if BACKEND in ('linux-native', 'windows-native'):
            job['backend'] = BACKEND
        disk = SimpleNamespace(f_blocks=100, f_bfree=90, f_frsize=4096)
        with mock.patch.object(guest.os, 'statvfs', return_value=disk, create=True):
            worker.initialize(job)
        return worker

    def write_report(self, attempt, *, changes=0):
        sources = dict(self.config)
        for name in ('manager_apk', 'payload_zip'):
            sources[name] = str((self.config_path.parent / sources[name]).resolve())
        body = {'mode': 'applied', 'project': str((self.work / 'project').resolve()),
                'upstream_commit': migration.CODE_COMMIT, 'sources': sources,
                'files': [{'path': 'vendor/etc/media_codecs_c2_audio.xml', 'changed': changes > 0},
                          {'path': 'config/vendor_fs_config', 'changed': changes > 1}],
                'changed_count': changes}
        path = self.work / ('records/entry/phases/dolby/attempt-' + str(attempt)
                            + '/runtime/dolby-native/result.json')
        guest.atomic_json(path, body)
        return path, body

    def finish_dolby(self, worker, *, changes=0):
        attempt = worker.begin_stage(migration.STAGE)
        self.write_report(attempt, changes=changes)
        values = worker.dolby_migration.finish(attempt)
        worker.end_stage(migration.STAGE, **values)
        return attempt

    def test_pending_preserves_thirteen_stages_privacy_and_single_input(self):
        original = self.seed()
        worker = self.worker()
        self.assertEqual(worker.state['stages'], original['stages'])
        self.assertEqual(worker.state['input_logical_bytes'], original['input_logical_bytes'])
        self.assertEqual(worker.state['import_entries'], 40206)
        self.assertFalse(worker.completed(migration.STAGE))
        marker = worker.state[migration.STATE_KEY]
        self.assertEqual(marker['status'], 'pending')
        self.assertEqual(marker['previous_stage'], original['stages'][migration.STAGE])

    def test_replay_only_dolby_and_unstarted_policy_without_import(self):
        original = self.seed(all_before_policy=True)
        worker = self.worker()
        worker.execute_build()
        self.assertEqual(worker.commands, [('phase', 'dolby', 2),
                                          ('phase', 'upstream-policy', 1), ('phase', 'policy', 1)])
        self.assertEqual((worker.imports, worker.assemblies), (0, 0))
        for name, old in original['stages'].items():
            if name != migration.STAGE:
                self.assertEqual(worker.state['stages'][name], old)
        self.assertEqual(worker.state['stages'][migration.STAGE]['changed_count'], 0)

    def test_pending_survives_repeated_initialize_without_host_version_field(self):
        self.seed()
        first = self.worker()
        marker = copy.deepcopy(first.state[migration.STATE_KEY])
        second = self.worker()
        self.assertEqual(second.state[migration.STATE_KEY], marker)
        self.assertNotIn('runtime_build_id', second.job)
        self.assertFalse(second.completed(migration.STAGE))

    def test_failed_command_retries_with_fresh_attempt(self):
        self.seed(all_before_policy=True)
        first = self.worker()
        first.fail_dolby = True
        with self.assertRaisesRegex(RuntimeError, 'synthetic'):
            first.execute_build()
        self.assertEqual(first.state[migration.STATE_KEY]['status'], 'pending')
        retry = self.worker()
        self.assertEqual(retry.state['stages'][migration.STAGE]['status'], 'interrupted')
        retry.execute_build()
        self.assertEqual(retry.state['stages'][migration.STAGE]['attempt'], 3)
        self.assertEqual(retry.state[migration.STATE_KEY]['attempt'], 3)

    def test_cancelled_stage_preserves_pending_and_retries(self):
        self.seed()
        first = self.worker()
        first.begin_stage(migration.STAGE)
        first.state['stages'][migration.STAGE]['status'] = 'cancelled'
        first.save_state()
        retry = self.worker()
        self.assertFalse(retry.completed(migration.STAGE))
        self.assertEqual(self.finish_dolby(retry), 3)

    def test_crash_after_report_before_state_commit_replays(self):
        self.seed()
        first = self.worker()
        attempt = first.begin_stage(migration.STAGE)
        self.write_report(attempt)
        first.dolby_migration.finish(attempt)  # deliberately no end_stage/save
        retry = self.worker()
        self.assertEqual(retry.state[migration.STATE_KEY]['status'], 'pending')
        self.assertFalse(retry.completed(migration.STAGE))
        self.assertEqual(self.finish_dolby(retry), 3)

    def test_completed_row_and_marker_are_saved_in_one_state(self):
        self.seed()
        worker = self.worker()
        self.finish_dolby(worker)
        saved = json.loads((self.work / 'guest-state.json').read_text(encoding='utf-8'))
        row, marker = saved['stages'][migration.STAGE], saved[migration.STATE_KEY]
        self.assertEqual(row['status'], 'succeeded')
        self.assertEqual(marker['status'], 'completed')
        for field in ('attempt', 'revision', 'code_version', 'payload_commit',
                      'runtime_build_id', 'report', 'changed_count'):
            self.assertEqual(row[field], marker[field])

    def test_completed_same_revision_resume_does_not_replay_after_policy_and_pack(self):
        self.seed(all_before_policy=True)
        worker = self.worker()
        worker.execute_build()
        retry = self.worker()
        retry.execute_build()
        self.assertEqual(retry.commands, [])
        self.assertEqual(retry.state['stages'][migration.STAGE]['attempt'], 2)

    def test_new_job_runs_dolby_once_and_validates_its_normal_report(self):
        first = self.worker(resume=False)
        self.assertEqual(first.state[migration.STATE_KEY]['origin'], 'normal-build')
        first.execute_build()
        self.assertEqual([row for row in first.commands if row[1] == 'dolby'], [('phase', 'dolby', 1)])
        self.assertEqual(first.state['stages'][migration.STAGE]['revision'], migration.CODE_COMMIT)
        retry = self.worker()
        retry.execute_build()
        self.assertEqual(retry.commands, [])

    def test_missing_runtime_file_preserves_original_guest07_baseline(self):
        self.runtime_id_path.unlink()
        first = self.worker(resume=False)
        first.execute_build()
        self.assertEqual(first.state['stages'][migration.STAGE]['runtime_build_id'], migration.TO_BUILD)
        self.assertEqual(first.state[migration.STATE_KEY]['runtime_build_id'], migration.TO_BUILD)

    def test_delivered_runtime_file_runs_new_job_and_resumes_without_replay(self):
        delivered = Path(GUEST_SOURCE) / 'runtime-build-id'
        current_build = EXPECTED_RUNTIME_BUILD
        self.assertEqual(delivered.read_bytes(), (current_build + '\n').encode('utf-8'))
        with mock.patch.object(migration, 'RUNTIME_BUILD_ID_PATH', delivered):
            first = self.worker(resume=False)
            self.assertEqual(first.state[migration.STATE_KEY]['runtime_build_id'], current_build)
            first.execute_build()
            saved_stage = copy.deepcopy(first.state['stages'][migration.STAGE])
            saved_marker = copy.deepcopy(first.state[migration.STATE_KEY])
            self.assertEqual([row for row in first.commands if row[1] == 'dolby'], [('phase', 'dolby', 1)])
            self.assertEqual(saved_stage['runtime_build_id'], current_build)
            self.assertEqual(saved_marker['runtime_build_id'], current_build)
            self.assertEqual(saved_marker['to'], migration.TO_BUILD)
            restored = self.worker()
            restored.execute_build()
        self.assertEqual(restored.commands, [])
        self.assertEqual(restored.state['stages'][migration.STAGE], saved_stage)
        self.assertEqual(restored.state[migration.STATE_KEY], saved_marker)

    def test_guest08_keeps_completed_guest07_attempt_two_and_retries_only_failed_usb(self):
        self.seed(all_before_policy=True)
        first = self.worker()
        self.assertEqual(self.finish_dolby(first), 2)
        first.state['stages']['patch:usb'].update(status='failed', error='synthetic USB layout rejection')
        first.save_state()
        saved_stages = copy.deepcopy(first.state['stages'])
        saved_marker = copy.deepcopy(first.state[migration.STATE_KEY])
        report = self.work / saved_stages[migration.STAGE]['report']
        saved_report = report.read_bytes()
        self.runtime_id_path.write_text('op13-rust-runtime-20261116-zstd-guest-08\n', encoding='utf-8')
        restored = self.worker()
        self.assertTrue(restored.completed(migration.STAGE))
        restored.execute_build()
        self.assertEqual(restored.commands, [('phase', 'usb', 2),
                                             ('phase', 'upstream-policy', 1), ('phase', 'policy', 1)])
        self.assertEqual((restored.imports, restored.assemblies), (0, 0))
        for name, old in saved_stages.items():
            if name != 'patch:usb':
                self.assertEqual(restored.state['stages'][name], old)
        self.assertEqual(restored.state[migration.STATE_KEY], saved_marker)
        self.assertEqual(report.read_bytes(), saved_report)
        subsequent = self.worker()
        subsequent.execute_build()
        self.assertEqual(subsequent.commands, [])
        self.assertEqual(subsequent.state['stages'][migration.STAGE], saved_stages[migration.STAGE])
        self.assertEqual(subsequent.state[migration.STATE_KEY], saved_marker)

    def test_guest08_retries_pending_guest07_dolby_with_current_execution_identity(self):
        self.seed()
        pending = self.worker()
        saved_descriptor = pending.state[migration.STATE_KEY]
        self.assertEqual(saved_descriptor['runtime_build_id'], migration.TO_BUILD)
        guest08 = 'op13-rust-runtime-20261116-zstd-guest-08'
        self.runtime_id_path.write_text(guest08 + '\n', encoding='utf-8')
        restored = self.worker()
        self.assertEqual(restored.state[migration.STATE_KEY]['runtime_build_id'], migration.TO_BUILD)
        self.assertEqual(self.finish_dolby(restored), 2)
        self.assertEqual(restored.state['stages'][migration.STAGE]['runtime_build_id'], guest08)
        self.assertEqual(restored.state[migration.STATE_KEY]['runtime_build_id'], guest08)
        self.assertEqual(restored.state[migration.STATE_KEY]['to'], migration.TO_BUILD)

    def test_guest08_adopts_completed_guest07_stage_without_relabeling(self):
        self.seed()
        first = self.worker()
        self.finish_dolby(first)
        saved_stage = copy.deepcopy(first.state['stages'][migration.STAGE])
        del first.state[migration.STATE_KEY]
        first.save_state()
        self.runtime_id_path.write_text('op13-rust-runtime-20261116-zstd-guest-08\n', encoding='utf-8')
        restored = self.worker()
        self.assertTrue(restored.completed(migration.STAGE))
        self.assertEqual(restored.state['stages'][migration.STAGE], saved_stage)
        self.assertEqual(restored.state[migration.STATE_KEY]['runtime_build_id'], migration.TO_BUILD)

    def test_completed_cleanup_retains_report_and_same_revision_resume(self):
        self.seed()
        worker = self.worker()
        self.finish_dolby(worker)
        worker.state['temporary_data_released'] = True
        worker.save_state()
        (self.work / 'project').rmdir()
        restored = self.worker()
        self.assertTrue(restored.completed(migration.STAGE))
        restored.execute_build()
        self.assertEqual(restored.commands, [])
        self.assertEqual(restored.state['stages'][migration.STAGE]['attempt'], 2)

    def test_all_started_policy_statuses_reject_before_replay(self):
        for name in ('patch:upstream-policy', 'patch:policy'):
            for status in ('running', 'cancelled', 'failed', 'succeeded'):
                with self.subTest(stage=name, status=status):
                    state = self.seed()
                    state['stages'][name] = {'status': status}
                    guest.atomic_json(self.work / 'guest-state.json', state)
                    with self.assertRaisesRegex(RuntimeError, 'never started'):
                        self.worker()

    def test_any_pack_or_image_progress_rejects(self):
        variants = ('pack-stage', 'packed', 'guest-transfer', 'host-transfer', 'cleanup', 'partial-image')
        for variant in variants:
            with self.subTest(variant=variant):
                state = self.seed()
                host = {}
                images = self.work / 'out/images'
                if images.exists():
                    for path in images.iterdir():
                        path.unlink()
                if variant == 'pack-stage':
                    state['stages']['pack:system'] = {'status': 'failed'}
                elif variant == 'packed':
                    state['packed'] = {'system': {'exit_code': 0}}
                elif variant == 'guest-transfer':
                    state['transfers']['out/images/system.img'] = {'host_status': 200}
                elif variant == 'host-transfer':
                    host['out/images/system.img'] = 1
                elif variant == 'cleanup':
                    state['temporary_data_released'] = True
                else:
                    images.mkdir(parents=True, exist_ok=True)
                    (images / 'system.img.building').write_bytes(b'fixture')
                guest.atomic_json(self.work / 'guest-state.json', state)
                with self.assertRaises(RuntimeError):
                    self.worker(host_transfers=host)

    def test_positive_output_change_keeps_unrelated_stages_and_policy_unstarted(self):
        old = self.seed(privacy_succeeded=True)
        worker = self.worker()
        self.finish_dolby(worker, changes=2)
        self.assertEqual(worker.state['stages'][migration.STAGE]['changed_count'], 2)
        self.assertNotIn('patch:upstream-policy', worker.state['stages'])
        self.assertNotIn('patch:policy', worker.state['stages'])
        for name, value in old['stages'].items():
            if name != migration.STAGE:
                self.assertEqual(worker.state['stages'][name], value)

    def test_wrong_or_missing_actual_report_never_completes(self):
        self.seed()
        worker = self.worker()
        attempt = worker.begin_stage(migration.STAGE)
        variants = ('missing', 'check-only', 'old-commit', 'other-project', 'old-source-commit',
                    'other-payload', 'other-manager', 'bool-count', 'count-mismatch',
                    'non-bool-change', 'duplicate-path', 'escape-path')
        for variant in variants:
            with self.subTest(variant=variant):
                path, body = self.write_report(attempt)
                if variant == 'missing':
                    path.unlink()
                elif variant == 'check-only':
                    body['mode'] = 'check-only'
                elif variant == 'old-commit':
                    body['upstream_commit'] = migration.PAYLOAD_COMMIT
                elif variant == 'other-project':
                    body['project'] = str(self.root)
                elif variant == 'old-source-commit':
                    body['sources']['commit'] = migration.PAYLOAD_COMMIT
                elif variant == 'other-payload':
                    body['sources']['payload_commit'] = 'other'
                elif variant == 'other-manager':
                    body['sources']['manager_apk'] = str(self.root / 'other.apk')
                elif variant == 'bool-count':
                    body['changed_count'] = False
                elif variant == 'count-mismatch':
                    body['changed_count'] = 1
                elif variant == 'non-bool-change':
                    body['files'][0]['changed'] = 0
                elif variant == 'duplicate-path':
                    body['files'].append(body['files'][0])
                else:
                    body['files'][0]['path'] = '../escape'
                if variant != 'missing':
                    guest.atomic_json(path, body)
                with self.assertRaises((RuntimeError, ValueError)):
                    worker.dolby_migration.finish(attempt)
                self.assertEqual(worker.state[migration.STATE_KEY]['status'], 'pending')

    def test_stale_report_from_previous_attempt_cannot_confirm_new_command(self):
        self.seed()
        worker = self.worker()
        self.write_report(1)
        attempt = worker.begin_stage(migration.STAGE)
        self.assertEqual(attempt, 2)
        with self.assertRaisesRegex(RuntimeError, 'no complete applied report'):
            worker.dolby_migration.finish(attempt)

    def test_metadata_only_completed_revision_is_rejected(self):
        self.seed()
        worker = self.worker()
        self.finish_dolby(worker)
        path = self.work / worker.state['stages'][migration.STAGE]['report']
        body = json.loads(path.read_text(encoding='utf-8'))
        body['upstream_commit'] = migration.PAYLOAD_COMMIT
        guest.atomic_json(path, body)
        with self.assertRaisesRegex(RuntimeError, 'new 1.0.7 application'):
            self.worker()

    def test_changed_completion_metadata_or_attempt_is_rejected(self):
        self.seed()
        worker = self.worker()
        self.finish_dolby(worker)
        original = copy.deepcopy(worker.state)
        for owner, field, value in ((migration.STATE_KEY, 'attempt', 1),
                                    (migration.STATE_KEY, 'changed_count', 8),
                                    (migration.STATE_KEY, 'runtime_build_id', migration.RUNTIME_BUILDS[1]),
                                    ('stage', 'runtime_build_id', migration.RUNTIME_BUILDS[1]),
                                    ('stage', 'code_version', '1.0.6')):
            with self.subTest(owner=owner, field=field):
                state = copy.deepcopy(original)
                row = state['stages'][migration.STAGE] if owner == 'stage' else state[owner]
                row[field] = value
                guest.atomic_json(self.work / 'guest-state.json', state)
                with self.assertRaises(RuntimeError):
                    self.worker()

    def test_valid_current_stage_can_reconstruct_marker_without_replay(self):
        self.seed()
        worker = self.worker()
        self.finish_dolby(worker)
        del worker.state[migration.STATE_KEY]
        worker.save_state()
        restored = self.worker()
        self.assertTrue(restored.completed(migration.STAGE))
        self.assertEqual(restored.state[migration.STATE_KEY]['origin'], 'validated-current-stage')

    def test_failed_stage_after_completed_save_retries_before_policy(self):
        self.seed()
        worker = self.worker()
        self.finish_dolby(worker)
        worker.state['stages'][migration.STAGE]['status'] = 'failed'
        worker.save_state()
        restored = self.worker()
        self.assertEqual(restored.state[migration.STATE_KEY]['status'], 'pending')
        self.assertEqual(self.finish_dolby(restored), 3)

    def test_pending_checks_actual_current_state_again_before_replay(self):
        self.seed()
        worker = self.worker()
        worker.state['stages']['pack:vendor'] = {'status': 'running'}
        with self.assertRaisesRegex(RuntimeError, 'started pack'):
            worker.completed(migration.STAGE)

    def test_sample_adapter_and_missing_production_config_do_not_activate(self):
        self.seed()
        sample = self.worker(adapter_name='test_sample_adapter.py')
        self.assertIsNone(sample.dolby_migration)
        self.assertTrue(sample.completed(migration.STAGE))
        self.config_path.unlink()
        sample = self.worker()
        self.assertIsNone(sample.dolby_migration)

    def test_code_and_payload_must_match_new_config_metadata(self):
        self.seed()
        core = self.port / 'features/dolby_native/upstream/core.py'
        core.write_text("VERSION = '1.0.6'\n", encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, 'does not match bundled'):
            self.worker()
        core.write_text("VERSION = '1.0.7'\n", encoding='utf-8')
        bad = dict(self.config, payload_commit='new-assets-not-authorized')
        self.config_path.write_text(json.dumps(bad), encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, 'unsupported source/payload'):
            self.worker()

    def test_unknown_preserved_migration_is_rejected(self):
        self.seed()
        worker = self.worker()
        worker.state[migration.STATE_KEY]['from'] = 'guest04'
        worker.save_state()
        with self.assertRaisesRegex(RuntimeError, 'does not match guest07'):
            self.worker()

    def test_unknown_runtime_file_is_rejected_instead_of_falling_back(self):
        self.seed()
        for value in ('op13-rust-runtime-20261116-zstd-guest-09\n', '',
                      migration.TO_BUILD + ' \n', migration.TO_BUILD + '\n\n'):
            with self.subTest(value=value):
                self.runtime_id_path.write_text(value, encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, 'Unsupported Dolby execution runtime'):
                    self.worker()

    def test_unknown_pending_marker_runtime_is_rejected(self):
        self.seed()
        first = self.worker()
        first.state[migration.STATE_KEY]['runtime_build_id'] = 'op13-rust-runtime-20261116-zstd-guest-09'
        first.save_state()
        with self.assertRaisesRegex(RuntimeError, 'Unsupported Dolby execution runtime'):
            self.worker()

    def test_unknown_completed_marker_or_stage_runtime_is_rejected(self):
        self.seed()
        first = self.worker()
        self.finish_dolby(first)
        original = copy.deepcopy(first.state)
        for owners in ((migration.STATE_KEY,), ('stage',), (migration.STATE_KEY, 'stage')):
            with self.subTest(owners=owners):
                state = copy.deepcopy(original)
                for owner in owners:
                    row = state['stages'][migration.STAGE] if owner == 'stage' else state[owner]
                    row['runtime_build_id'] = 'op13-rust-runtime-20261116-zstd-guest-09'
                guest.atomic_json(self.work / 'guest-state.json', state)
                with self.assertRaisesRegex(RuntimeError, 'Unsupported Dolby execution runtime'):
                    self.worker()


class RecordingResult(unittest.TextTestResult):
    def __init__(self, *args):
        super().__init__(*args)
        self.checks = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.checks.append({'name': test._testMethodName, 'passed': True})

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        self.checks.append({'name': str(subtest), 'passed': error is None})


def main():
    global guest, migration, GUEST_SOURCE, BACKEND, EXPECTED_RUNTIME_BUILD
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--guest-source', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--backend', choices=('appliance', 'linux-native', 'windows-native'), default='appliance')
    parser.add_argument('--expected-runtime-build')
    args = parser.parse_args()
    BACKEND = args.backend
    EXPECTED_RUNTIME_BUILD = args.expected_runtime_build or (
        'op13-linux-native-20261119-06' if BACKEND == 'linux-native'
        else 'op13-rust-runtime-20261220-win-native-02')
    GUEST_SOURCE = args.guest_source.resolve(strict=True)
    sys.path.insert(0, str(GUEST_SOURCE))
    spec = importlib.util.spec_from_file_location('op13_dolby_fixture_guest', GUEST_SOURCE / 'guest.py')
    guest = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = guest
    spec.loader.exec_module(guest)
    migration = guest.dolby_migration
    result = unittest.TextTestRunner(verbosity=2, resultclass=RecordingResult).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(MigrationTests))
    report = {'status': 'passed' if result.wasSuccessful() else 'failed', 'ok': result.wasSuccessful(),
              'tests': result.testsRun, 'checks': result.checks,
              'from': migration.FROM_BUILD, 'to': migration.TO_BUILD,
              'revision': migration.CODE_COMMIT, 'code_version': migration.CODE_VERSION,
              'payload_commit': migration.PAYLOAD_COMMIT, 'guest_source': str(GUEST_SOURCE),
              'production_rom_written': False, 'work_disk_touched': False,
              'images_written': False, 'hashes_calculated': False,
              'mounts_or_cargo_used': False}
    if args.report:
        guest.atomic_json(args.report, report)
    print(json.dumps({'status': report['status'], 'tests': report['tests'], 'checks': len(result.checks)}))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
