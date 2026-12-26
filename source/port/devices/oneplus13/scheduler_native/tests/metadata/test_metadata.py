"""Integration tests against the unchanged automation metadata/context APIs."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HERE))
from policy_contexts import service_plan, seapp_plan, atomic_text

p = argparse.ArgumentParser()
p.add_argument('--port', type=Path, required=True)
p.add_argument('--output', type=Path, required=True)
a = p.parse_args()
a.output.mkdir(parents=True, exist_ok=True)


class MetadataTest(unittest.TestCase):
    def fixture(self, profiles=('config',)):
        root = Path(tempfile.mkdtemp(prefix='case-', dir=a.output))
        project, record = root / 'project', root / 'record'
        record.mkdir()
        for profile in profiles:
            directory = project / profile
            directory.mkdir(parents=True)
            for part in ('vendor', 'system_ext', 'product'):
                cp = directory / (f'{part}_contexts.txt' if profile == 'DNA_config' else f'{part}_file_contexts')
                fp = directory / (f'{part}_fsconfig.txt' if profile == 'DNA_config' else f'{part}_fs_config')
                cp.write_text(f'# {profile} contexts\n/{part}/keep u:object_r:system_file:s0\n')
                fp.write_text(f'# {profile} fsconfig\n{part}/keep 123 456 0711 capabilities=0x40\n')
                cp.chmod(0o640)
                fp.chmod(0o600)
        for part in ('vendor', 'system_ext', 'product'):
            directory = project / part / 'etc/selinux'
            directory.mkdir(parents=True)
            (directory / f'{part}_file_contexts').write_text('# retained runtime comment\n')
            (directory / f'{part}_service_contexts').write_text('# retained service comment\n')
            (directory / f'{part}_seapp_contexts').write_text('# retained seapp comment\n')
        (record / 'payload.tsv').write_text('resource\tvendor/bin/scheduler-uniperf-r1\t0755\tvendor_file\nresource\tproduct/keep\t0644\tsystem_file\nresource\tsystem_ext/new-dir/deeper/file\t0644\tsystem_file\n')
        return project, record

    def run_install(self, project, record, success=True):
        run = subprocess.run([sys.executable, HERE / 'install_metadata.py', '--project', project,
                              '--record', record, '--port', a.port], text=True, capture_output=True)
        if success:
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads((record / 'metadata.json').read_text())
        self.assertNotEqual(run.returncode, 0)
        return run.stderr

    def snapshot(self, root):
        return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mode & 0o7777)
                for p in root.rglob('*') if p.is_file()}

    def test_profiles_preserve_metadata_and_idempotence(self):
        for profiles in [('config',), ('DNA_config',), ('config', 'DNA_config')]:
            with self.subTest(profiles=profiles):
                project, record = self.fixture(profiles)
                before_unused = self.snapshot(project / 'config') if len(profiles) == 2 else None
                original_dir = project / 'system_ext/new-dir'
                original_dir.mkdir()
                original_dir.chmod(0o710)
                os.chown(original_dir, 321, 654)
                report = self.run_install(project, record)
                profile = 'DNA_config' if 'DNA_config' in profiles else 'config'
                for cp, fp in report['profiles'].values():
                    self.assertEqual(Path(cp).parent.name, profile)
                    self.assertEqual(Path(cp).stat().st_mode & 0o7777, 0o640)
                    self.assertEqual(Path(fp).stat().st_mode & 0o7777, 0o600)
                fs = Path(report['profiles']['product'][1]).read_text()
                self.assertIn('product/keep 123 456 0711 capabilities=0x40\n', fs)
                self.assertIn('product/keep', report['preserved_existing_file_fsconfig'])
                fs = Path(report['profiles']['system_ext'][1]).read_text()
                self.assertIn('system_ext/new-dir 321 654 0710\n', fs)
                self.assertIn('system_ext/new-dir/deeper 0 0 0755\n', fs)
                self.assertEqual(original_dir.stat().st_mode & 0o7777, 0o710)
                cp = Path(report['profiles']['system_ext'][0]).read_text()
                self.assertIn('/system_ext/new\\-dir/deeper u:object_r:system_file:s0', cp)
                self.assertIn('/system_ext/new\\-dir u:object_r:system_file:s0', cp)
                vendor = Path(report['profiles']['vendor'][0]).read_text()
                self.assertIn('hal_uniperf_default_exec:s0', vendor)
                if before_unused is not None:
                    self.assertEqual(self.snapshot(project / 'config'), before_unused)
                once = self.snapshot(project)
                self.run_install(project, record)
                self.assertEqual(self.snapshot(project), once)

    def test_existing_services_not_duplicated_cross_partition(self):
        project, record = self.fixture()
        rows = [r for r in (HERE / 'policy/service_contexts').read_text().splitlines()
                if r.strip() and not r.lstrip().startswith('#')]
        vendor = project / 'vendor/etc/selinux/vendor_service_contexts'
        vendor.write_text('\n'.join(rows) + '\n')
        report = self.run_install(project, record)
        self.assertEqual(report['service_contexts']['added'], [])
        system_ext = project / 'system_ext/etc/selinux/system_ext_service_contexts'
        self.assertEqual(system_ext.read_text(), '# retained service comment\n')
        self.assertEqual(vendor.read_text(), '\n'.join(rows) + '\n')

    def test_service_conflict_stops_before_any_metadata_write(self):
        project, record = self.fixture()
        row = next(r for r in (HERE / 'policy/service_contexts').read_text().splitlines()
                   if r.strip() and not r.lstrip().startswith('#'))
        key = row.split()[0]
        vendor = project / 'vendor/etc/selinux/vendor_service_contexts'
        vendor.write_text(key + ' u:object_r:wrong_service:s0\n')
        before = self.snapshot(project)
        error = self.run_install(project, record, success=False)
        self.assertIn('conflicting SELinux label', error)
        self.assertEqual(self.snapshot(project), before)

    def test_full_selector_seapp_merge(self):
        project, _ = self.fixture()
        target = project / 'system_ext/etc/selinux/system_ext_seapp_contexts'
        unrelated = 'user=system seinfo=platform name=some.other.app isPrivApp=true domain=system_app type=system_app_data_file\n'
        target.write_text(unrelated)
        target.chmod(0o640)
        path, value, report = seapp_plan(a.port, project, HERE / 'policy/seapp_contexts')
        self.assertIn(unrelated.strip(), value)
        self.assertIn('name=vendor.qti.frameworks.utils', value)
        atomic_text(path, value)
        self.assertEqual(path.stat().st_mode & 0o7777, 0o640)
        self.assertEqual(seapp_plan(a.port, project, HERE / 'policy/seapp_contexts')[1], value)

    def test_seapp_cross_partition_retention_and_conflict(self):
        project, record = self.fixture()
        vendor = project / 'vendor/etc/selinux/vendor_seapp_contexts'
        source = (HERE / 'policy/seapp_contexts').read_text()
        vendor.write_text(source)
        report = self.run_install(project, record)
        self.assertEqual(report['seapp_contexts']['added'], 0)
        self.assertNotIn('name=vendor.qti.frameworks.utils',
            (project / 'system_ext/etc/selinux/system_ext_seapp_contexts').read_text())
        vendor.write_text(source.replace('domain=vendor_qesdk_app', 'domain=system_app'))
        before = self.snapshot(project)
        self.assertIn('different domain', self.run_install(project, record, success=False))
        self.assertEqual(self.snapshot(project), before)

    def test_missing_runtime_file_contexts_are_created(self):
        project, record = self.fixture()
        target = project / 'vendor/etc/selinux/vendor_file_contexts'
        target.unlink()
        self.run_install(project, record)
        self.assertIn('hal_uniperf_default_exec:s0', target.read_text())

    def test_recorded_new_directory_uses_android_default_mode(self):
        project, record = self.fixture()
        directory = project / 'system_ext/new-dir'
        directory.mkdir()
        directory.chmod(0o777)
        (record / 'new-directories.txt').write_text('system_ext/new-dir\n')
        report = self.run_install(project, record)
        self.assertIn('system_ext/new-dir 0 0 0755\n',
            Path(report['profiles']['system_ext'][1]).read_text())


suite = unittest.defaultTestLoader.loadTestsFromTestCase(MetadataTest)
result = unittest.TextTestRunner(verbosity=2).run(suite)
(a.output / 'result.json').write_text(json.dumps({'tests': result.testsRun,
    'failures': len(result.failures), 'errors': len(result.errors),
    'framework': str(a.port), 'success': result.wasSuccessful()}, indent=2))
sys.exit(not result.wasSuccessful())
