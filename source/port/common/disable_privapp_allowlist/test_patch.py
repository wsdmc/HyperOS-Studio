"""Verify current-source discovery, duplicate rejection and real helper replay."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

import prepare

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[1]


class PermissionModeTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix='privapp-mode-test-')
        self.project = Path(self.work.name) / 'project'
        self.project.mkdir()
        (self.project / 'config').mkdir()

    def tearDown(self):
        self.work.cleanup()

    def write(self, relative, text):
        path = self.project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        path.chmod(0o640)
        return path

    def run_module(self, success=True):
        p = subprocess.run(['bash', str(PORT / 'port_main.sh'), '--project-dir', str(self.project),
                            'common/disable_privapp_allowlist'], capture_output=True, text=True,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(p.returncode == 0, success, p.stdout + p.stderr)
        return p

    def test_sources_system_addition_and_idempotence(self):
        paths = [self.write('vendor/build.prop', prepare.KEY + '=enforce\nkeep.vendor=value\n'),
                 self.write('system_ext/etc/build.prop', prepare.KEY + '=log\n'),
                 self.write('odm/etc/current/device.prop', prepare.KEY + '=disable\n'),
                 self.write(prepare.CANONICAL, 'ro.zygote=zygote64_32\n')]
        unrelated = self.write('product/etc/build.prop', '# ' + prepare.KEY + '=enforce\nkeep.product=value\n')
        before_unrelated = unrelated.read_bytes()
        self.run_module()
        for path in paths:
            self.assertEqual(path.read_text().count(prepare.KEY + '=disable'), 1)
            if os.name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(unrelated.read_bytes(), before_unrelated)
        after = [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths]
        self.run_module()
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in paths], after)

    def test_duplicate_rejected_before_mutation(self):
        system = self.write(prepare.CANONICAL, 'keep=value\n')
        self.write('vendor/build.prop', (prepare.KEY + '=enforce\n') * 2)
        self.run_module(False)
        self.assertEqual(system.read_text(), 'keep=value\n')

    def test_unknown_value_rejected(self):
        self.write(prepare.CANONICAL, prepare.KEY + '=enforcing\n')
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            prepare.plan(self.project)

    def test_missing_system_does_not_block_existing(self):
        vendor = self.write('vendor/build.prop', prepare.KEY + '=enforce\n')
        result = self.run_module()
        self.assertIn('缺少 system/system/build.prop', result.stdout)
        self.assertEqual(vendor.read_text(), prepare.KEY + '=disable\n')
        self.assertFalse((self.project / prepare.CANONICAL).exists())

    def test_canonical_symlink_rejected(self):
        source = self.write('vendor/build.prop', prepare.KEY + '=enforce\n')
        target = self.project / prepare.CANONICAL
        target.parent.mkdir(parents=True)
        target.symlink_to(source)
        self.run_module(False)
        self.assertEqual(source.read_text(), prepare.KEY + '=enforce\n')


if __name__ == '__main__':
    unittest.main(verbosity=2)
