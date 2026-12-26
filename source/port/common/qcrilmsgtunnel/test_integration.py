"""Exercise the real module and framework metadata helpers in disposable trees."""
from pathlib import Path
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PORT = Path(os.environ.get('QCRIL_TEST_PORT_ROOT', str(HERE.parents[1]))).resolve()
TARGET = 'system_ext/priv-app/qcrilmsgtunnel'
FILES = ('qcrilmsgtunnel.apk', 'oat/arm64/qcrilmsgtunnel.odex', 'oat/arm64/qcrilmsgtunnel.vdex')


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def snapshot(root):
    result = {}
    for p in root.rglob('*'):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            result[rel] = ('link', os.readlink(p))
        elif p.is_file():
            result[rel] = ('file', p.read_bytes(), stat.S_IMODE(p.stat().st_mode), p.stat().st_mtime_ns)
    return result


class QcrilIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='qcril-test-')
        self.root = Path(self.tmp.name)
        self.project = self.root / 'project with spaces'
        self.project.mkdir()
        self.port = self.root / 'port'
        self.port.mkdir()
        (self.port / 'tools').symlink_to(PORT / 'tools', target_is_directory=True)
        shutil.copy2(PORT / 'port_main.sh', self.port / 'port_main.sh')
        self.module = self.port / 'common/qcrilmsgtunnel'
        shutil.copytree(HERE, self.module, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))

    def tearDown(self):
        self.tmp.cleanup()

    def fixture(self, profiles=('config',)):
        for name in FILES:
            write(self.project / TARGET / name, b'old file')
        write(self.project / TARGET / 'oat/arm/old.odex', b'old architecture')
        write(self.project / TARGET / 'qcrilmsgtunnel.apk.prof', b'old profile')
        write(self.project / TARGET / 'qcrilmsgtunnel.apk.fsv_meta', b'old integrity metadata')
        write(self.project / (TARGET + 'Backup') / 'keep', b'sibling stays')
        for profile in profiles:
            ctx, fs = self.paths(profile)
            contexts = '# keep comment\n\n'
            configs = '# keep comment\n\n'
            for p in sorted((self.project / 'system_ext').rglob('*')):
                rel = p.relative_to(self.project).as_posix()
                contexts += '/' + rel.replace('.', r'\.') + ' u:object_r:wrong_type:s0\n'
                configs += rel + ' 123 456 0600\n'
            contexts += '/' + TARGET + '(/.*)? u:object_r:stale_type:s0\n'
            contexts += ('/system_ext/unrelated u:object_r:system_file:s0\n') * 2
            configs += ('system_ext/unrelated 0 0 0644\n') * 2
            write(ctx, contexts)
            write(fs, configs)
            ctx.chmod(0o640)
            fs.chmod(0o600)

    def paths(self, profile):
        root = self.project / profile
        if profile == 'DNA_config':
            return root / 'system_ext_contexts.txt', root / 'system_ext_fsconfig.txt'
        return root / 'system_ext_file_contexts', root / 'system_ext_fs_config'

    def run_module(self, expected=0):
        result = subprocess.run(['bash', str(self.port / 'port_main.sh'), '--project-dir',
                                 str(self.project), 'common/qcrilmsgtunnel'],
                                capture_output=True, text=True,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if expected == 0:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def verify(self, profile):
        target = self.project / TARGET
        files = {p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()}
        self.assertEqual(files, set(FILES))
        for relative in FILES:
            dest = target / relative
            self.assertEqual(dest.read_bytes(), (HERE / 'assets/qcrilmsgtunnel' / relative).read_bytes())
            if os.name != 'nt':
                self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o644)
        for relative in ('', 'oat', 'oat/arm64'):
            if os.name != 'nt':
                self.assertEqual(stat.S_IMODE((target / relative).stat().st_mode), 0o755)
        self.assertEqual((self.project / (TARGET + 'Backup') / 'keep').read_bytes(), b'sibling stays')
        contexts, fsconfig = self.paths(profile)
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE(contexts.stat().st_mode), 0o640)
            self.assertEqual(stat.S_IMODE(fsconfig.stat().st_mode), 0o600)
        for path in (contexts, fsconfig):
            text = path.read_text()
            self.assertIn('# keep comment\n\n', text)
            self.assertEqual(text.count('/unrelated '), 1)
            self.assertNotIn('/oat/arm/', text)
            self.assertNotIn('apk.prof', text.replace('\\', ''))
            self.assertNotIn('stale_type', text)
            self.assertIn('qcrilmsgtunnelBackup/keep', text)
        entries = [line for line in contexts.read_text().splitlines() if line.startswith('/' + TARGET + ' ') or line.startswith('/' + TARGET + '/')]
        self.assertEqual(len(entries), 6)
        self.assertTrue(all(line.endswith('u:object_r:system_file:s0') for line in entries))

    def test_profiles_replace_oat_metadata_and_repeat_without_rewrites(self):
        for profile in ('config', 'DNA_config'):
            with self.subTest(profile=profile):
                if any(self.project.iterdir()):
                    shutil.rmtree(self.project)
                    self.project.mkdir()
                self.fixture((profile,))
                self.run_module()
                self.verify(profile)
                before = snapshot(self.project)
                self.run_module()
                self.assertEqual(before, snapshot(self.project))

    def test_dna_profile_takes_priority(self):
        self.fixture(('config', 'DNA_config'))
        before = snapshot(self.project / 'config')
        self.run_module()
        self.verify('DNA_config')
        self.assertEqual(before, snapshot(self.project / 'config'))

    def test_missing_target_warns_without_modification(self):
        self.fixture()
        (self.project / TARGET / 'qcrilmsgtunnel.apk').unlink()
        before = snapshot(self.project)
        result = self.run_module()
        self.assertIn('跳过', result.stdout + result.stderr)
        self.assertEqual(before, snapshot(self.project))

    def test_missing_payload_file_fails_before_any_project_write(self):
        self.fixture()
        (self.module / 'assets/qcrilmsgtunnel' / FILES[2]).unlink()
        before = snapshot(self.project)
        self.run_module(1)
        self.assertEqual(before, snapshot(self.project))

    def test_missing_metadata_patch_entry_fails_before_write(self):
        self.fixture()
        patch = self.module / 'metadata/contexts'
        patch.write_text('\n'.join(patch.read_text().splitlines()[:-1]) + '\n')
        before = snapshot(self.project)
        self.run_module(1)
        self.assertEqual(before, snapshot(self.project))

    def test_bad_existing_contexts_fail_during_staging(self):
        self.fixture()
        ctx, _ = self.paths('config')
        with ctx.open('a') as stream:
            stream.write('/system_ext/invalid_without_context\n')
        before = snapshot(self.project)
        self.run_module(1)
        self.assertEqual(before, snapshot(self.project))

    def test_payload_symlink_fails_without_write(self):
        self.fixture()
        source = self.module / 'assets/qcrilmsgtunnel' / FILES[0]
        source.unlink()
        source.symlink_to(HERE / 'assets/qcrilmsgtunnel' / FILES[0])
        before = snapshot(self.project)
        self.run_module(1)
        self.assertEqual(before, snapshot(self.project))

    def test_target_child_symlink_fails_without_write(self):
        self.fixture()
        link = self.project / TARGET / 'oat/arm64' / 'extra-link'
        link.symlink_to(self.module / 'assets/qcrilmsgtunnel/qcrilmsgtunnel.apk')
        before = snapshot(self.project)
        self.run_module(1)
        self.assertEqual(before, snapshot(self.project))

    def test_target_ancestor_file_fails_instead_of_skip(self):
        self.fixture()
        shutil.rmtree(self.project / TARGET)
        write(self.project / TARGET, b'not a directory')
        before = snapshot(self.project)
        self.run_module(1)
        self.assertEqual(before, snapshot(self.project))

    def test_missing_oat_is_restored(self):
        self.fixture()
        shutil.rmtree(self.project / TARGET / 'oat')
        self.run_module()
        self.verify('config')


if __name__ == '__main__':
    unittest.main(verbosity=2)
