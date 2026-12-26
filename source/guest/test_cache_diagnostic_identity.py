"""Exercise cache diagnostic identity changes and real marker file boundaries."""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


class CacheIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='op13-cache-identity-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.marker = self.root / 'runtime-build-id'
        self.current = (SOURCE / 'runtime-build-id').read_text(encoding='utf-8').rstrip('\n')
        self.marker.write_bytes((self.current + '\n').encode('utf-8'))
        patch = mock.patch.object(diagnostic, 'RUNTIME_BUILD_ID_PATH', self.marker)
        patch.start()
        self.addCleanup(patch.stop)

    def test_current_and_previous_runtime_markers_report_actual_identity(self):
        for identity in diagnostic.dolby_migration.RUNTIME_BUILDS:
            with self.subTest(identity=identity):
                self.marker.write_bytes((identity + '\n').encode('utf-8'))
                self.assertEqual(diagnostic.runtime_build_id(), identity)

    def test_next_registered_runtime_does_not_need_diagnostic_version_edit(self):
        identity = 'op13-rust-runtime-20990101-zstd-guest-100'
        with mock.patch.object(diagnostic.dolby_migration, 'RUNTIME_BUILDS',
                               diagnostic.dolby_migration.RUNTIME_BUILDS + (identity,)):
            self.marker.write_bytes((identity + '\n').encode('utf-8'))
            self.assertEqual(diagnostic.runtime_build_id(), identity)

    def test_missing_marker_never_uses_legacy_fallback(self):
        self.marker.unlink()
        with self.assertRaises(FileNotFoundError):
            diagnostic.runtime_build_id()

    def test_unregistered_runtime_is_rejected(self):
        self.marker.write_bytes(b'unknown-runtime\n')
        with self.assertRaisesRegex(RuntimeError, 'Unsupported Dolby execution runtime'):
            diagnostic.runtime_build_id()

    def test_malformed_marker_is_rejected(self):
        identity = self.current.encode('utf-8')
        for marker in (b'', identity, b'\n', identity + b'\r\n', b'\xef\xbb\xbf' + identity + b'\n',
                       b' ' + identity + b'\n', identity + b' \n', identity + b'\n\n',
                       identity + b'\nunknown-runtime\n', b'\xff\n', identity + b'\x00\n'):
            with self.subTest(marker=repr(marker)):
                self.marker.write_bytes(marker)
                with self.assertRaises(RuntimeError):
                    diagnostic.runtime_build_id()

    def test_hardlinked_marker_is_rejected(self):
        os.link(self.marker, self.root / 'second-link')
        with self.assertRaisesRegex(ValueError, 'independent regular file'):
            diagnostic.runtime_build_id()

    def test_symlink_marker_and_parent_are_rejected(self):
        target = self.root / 'actual-marker'
        self.marker.replace(target)
        self.marker.symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'independent regular file'):
            diagnostic.runtime_build_id()
        self.marker.unlink()
        actual_directory = self.root / 'actual-directory'
        actual_directory.mkdir()
        target.replace(actual_directory / 'runtime-build-id')
        link = self.root / 'linked-directory'
        link.symlink_to(actual_directory, target_is_directory=True)
        with mock.patch.object(diagnostic, 'RUNTIME_BUILD_ID_PATH', link / 'runtime-build-id'):
            with self.assertRaisesRegex(ValueError, 'contains a link'):
                diagnostic.runtime_build_id()

    def environment_context(self):
        stack = contextlib.ExitStack()
        clean_env = {k: v for k, v in os.environ.items() if k != 'OP13_BACKEND'}
        stack.enter_context(mock.patch.dict(os.environ, clean_env, clear=True))
        stack.enter_context(mock.patch.object(diagnostic.sys, 'platform', 'linux'))
        stack.enter_context(mock.patch.object(diagnostic.platform, 'release', return_value='6.6-appliance'))
        stack.enter_context(mock.patch.object(diagnostic, 'directory', side_effect=lambda path: Path(path)))
        stack.enter_context(mock.patch.object(diagnostic, 'filesystem',
            return_value={'mount': '/work', 'filesystem': 'ext4'}))
        stack.enter_context(mock.patch.object(diagnostic.os, 'statvfs',
            return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))
        return stack

    def test_windows_native_environment_reports_marker_identity(self):
        work = self.root / 'win-work'
        (work / 'tmp').mkdir(parents=True)
        (work / 'records').mkdir(parents=True)
        with mock.patch.dict(os.environ, {'OP13_BACKEND': 'windows-native'}), \
             mock.patch.object(diagnostic, 'filesystem', return_value={'mount': 'E:\\', 'filesystem': 'NTFS'}):
            result = diagnostic.environment(work)
        self.assertEqual(result['runtime_build_id'], self.current)
        self.assertEqual(result['execution_environment'], 'Windows native host runtime')
        self.assertEqual(result['filesystem'], 'NTFS')
        self.assertFalse(result['wsl'])

    def test_environment_reports_marker_identity_and_keeps_mount_guards(self):
        with self.environment_context():
            result = diagnostic.environment(Path('/work'))
            self.assertEqual(result['runtime_build_id'], self.current)
            self.assertTrue(result['runtime_root_read_only'])
            with self.assertRaisesRegex(ValueError, 'dedicated /work'):
                diagnostic.environment(Path('/different-work'))
            with mock.patch.object(diagnostic.platform, 'release', return_value='microsoft-standard-WSL2'):
                with self.assertRaisesRegex(RuntimeError, 'bundled Linux appliance'):
                    diagnostic.environment(Path('/work'))
            with mock.patch.object(diagnostic.os, 'statvfs', return_value=SimpleNamespace(f_flag=0)):
                with self.assertRaisesRegex(RuntimeError, 'read-only'):
                    diagnostic.environment(Path('/work'))
            with mock.patch.object(diagnostic, 'filesystem', return_value={'mount': '/', 'filesystem': 'ext4'}):
                with self.assertRaisesRegex(RuntimeError, 'dedicated ext4'):
                    diagnostic.environment(Path('/work'))

    def synthetic_diagnose_context(self, fail=False):
        work = self.root / 'work'
        (work / 'records').mkdir(parents=True)
        (work / 'tmp').mkdir()
        port = self.root / 'port'
        helpers = port / 'devices/oneplus13/log_repairs'
        helpers.mkdir(parents=True)
        (port / 'tools').mkdir()
        for path in (port / 'tools/partition_metadata.py', port / 'tools/tools.sh',
                     helpers / 'cache_batch_metadata.py', helpers / 'boot_cache.py'):
            path.write_text('# synthetic identity fixture\n', encoding='utf-8')
        suite = self.root / 'suite'
        suite.mkdir()
        for name in diagnostic.SUITE_FILES:
            (suite / name).write_text('# synthetic identity fixture\n', encoding='utf-8')

        def run_suite(label, arguments, scratch):
            if fail:
                raise RuntimeError('synthetic suite failed')
            count = 15 if label == 'tests' else 5
            result = {'status': 'passed', 'fixtures_cleaned': True,
                      'checks': [label + '-' + str(index) for index in range(count)],
                      'candidate_source': str(helpers / 'cache_batch_metadata.py')}
            if label == 'tests':
                result.update(check_groups=15, metadata_reference=str(port / 'tools/partition_metadata.py'),
                              ROM_IMG_or_APK_read=False)
            else:
                result.update(installed_port_tested=str(port), source_port_read_only=str(scratch / 'baseline-port'),
                              real_ROM_or_IMG_read=False)
            (scratch / (label + '-result.json')).write_text(json.dumps(result), encoding='utf-8')
            return {'exit_code': 0, 'elapsed_seconds': 0.01}

        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(diagnostic, 'PORT', port))
        stack.enter_context(mock.patch.object(diagnostic, 'HELPERS', helpers))
        stack.enter_context(mock.patch.object(diagnostic, 'SUITE', suite))
        stack.enter_context(mock.patch.object(diagnostic, 'environment', side_effect=lambda path: {
            'runtime_build_id': diagnostic.runtime_build_id(), 'fixture_environment': True}))
        stack.enter_context(mock.patch.object(diagnostic, 'suite_command', side_effect=run_suite))
        return stack, work

    def test_saved_report_and_success_event_follow_the_measured_marker(self):
        stack, work = self.synthetic_diagnose_context()
        stdout = io.StringIO()
        with stack, contextlib.redirect_stdout(stdout):
            self.assertEqual(diagnostic.diagnose(work), 0)
        result = json.loads((work / 'records' / diagnostic.REPORT_NAME).read_text(encoding='utf-8'))
        event = json.loads(stdout.getvalue().strip())
        self.assertEqual(result['runtime_build_id'], self.current)
        self.assertEqual(result['platform']['runtime_build_id'], self.current)
        self.assertEqual(event['runtime_build_id'], self.current)
        self.assertEqual(event['event'], 'cache_batch_diagnostic_passed')
        self.assertTrue(result['fixtures_cleaned'])
        self.assertFalse(result['ROM_IMG_or_APK_read'])
        self.assertEqual(list((work / 'tmp').iterdir()), [])

    def test_failed_suite_removes_previous_success_and_emits_no_pass(self):
        stack, work = self.synthetic_diagnose_context(fail=True)
        target = work / 'records' / diagnostic.REPORT_NAME
        target.write_text('{"status":"passed"}', encoding='utf-8')
        stdout = io.StringIO()
        with stack, contextlib.redirect_stdout(stdout):
            with self.assertRaisesRegex(RuntimeError, 'synthetic suite failed'):
                diagnostic.diagnose(work)
        self.assertFalse(target.exists())
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(list((work / 'tmp').iterdir()), [])


def main():
    global diagnostic, SOURCE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--guest-source', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    SOURCE = args.guest_source.resolve(strict=True)
    sys.path.insert(0, str(SOURCE))
    spec = importlib.util.spec_from_file_location('op13_cache_identity_diagnostic', SOURCE / 'cache_batch_diagnose.py')
    diagnostic = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diagnostic)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CacheIdentityTests))
    summary = {'status': 'passed' if result.wasSuccessful() else 'failed', 'tests': result.testsRun,
               'runtime_build_id': (SOURCE / 'runtime-build-id').read_text(encoding='utf-8').strip(),
               'real_appliance_execution': False, 'marker_filesystem_guards_tested': True,
               'ROM_IMG_or_APK_read': False, 'work_disk_touched': False, 'hashes_calculated': False}
    if args.report:
        args.report.write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
