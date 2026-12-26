#!/usr/bin/env python3
"""Missing split contexts retain current labels and safe metadata on both profiles."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from partition_metadata import MetadataError
from runtime_file_contexts import prepare


class RuntimeContextsTests(unittest.TestCase):
    def fixture(self, root, profile):
        selinux = root / 'odm/etc/selinux'
        selinux.mkdir(parents=True)
        config = root / profile
        config.mkdir()
        names = ('odm_contexts.txt', 'odm_fsconfig.txt') if profile == 'DNA_config' else ('odm_file_contexts', 'odm_fs_config')
        contexts, fsconfig = (config / name for name in names)
        contexts.write_text('# current labels\n/odm/etc/selinux u:object_r:vendor_configs_file:s0\n/odm/bin/native\\.service u:object_r:native-service_exec:s0\n/odm/bin/native\\.service u:object_r:native-service_exec:s0\n/vendor/odm u:object_r:vendor_file:s0\n')
        fsconfig.write_text('# owners\nodm/etc/selinux 0 0 0755\nodm/bin/native.service 0 2000 0755\nodm/bin/native.service 0 2000 0755\n')
        os.chmod(contexts, 0o640)
        os.chmod(fsconfig, 0o600)
        return contexts, fsconfig, selinux / 'odm_file_contexts'

    def test_profiles_generate_and_repeat_without_changes(self):
        for profile in ('config', 'DNA_config'):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                contexts, fsconfig, target = self.fixture(root, profile)
                original = contexts.read_bytes(), fsconfig.read_bytes()
                self.assertEqual(prepare(root, 'odm', contexts, fsconfig), target)
                self.assertFalse(target.exists())
                self.assertEqual((contexts.read_bytes(), fsconfig.read_bytes()), original)
                prepare(root, 'odm', contexts, fsconfig, apply=True)
                self.assertIn('/odm/bin/native\\.service u:object_r:native-service_exec:s0', target.read_text())
                self.assertNotIn('/vendor/odm', target.read_text())
                self.assertIn('/odm/etc/selinux/odm_file_contexts u:object_r:vendor_configs_file:s0', contexts.read_text())
                self.assertIn('odm/etc/selinux/odm_file_contexts 0 0 0644', fsconfig.read_text())
                self.assertEqual(contexts.read_text().count('/odm/bin/native'), 1)
                self.assertEqual(fsconfig.read_text().count('odm/bin/native'), 1)
                if os.name != 'nt':
                    self.assertEqual(contexts.stat().st_mode & 0o777, 0o640)
                    self.assertEqual(fsconfig.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(target.stat().st_mode & 0o777, 0o644)
                before = target.read_bytes(), contexts.read_bytes(), fsconfig.read_bytes()
                prepare(root, 'odm', contexts, fsconfig, apply=True)
                self.assertEqual((target.read_bytes(), contexts.read_bytes(), fsconfig.read_bytes()), before)

    def test_existing_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            contexts, fsconfig, target = self.fixture(root, 'config')
            target.write_text('/data/vendor/native u:object_r:vendor_data_file:s0\n')
            before = target.read_bytes()
            prepare(root, 'odm', contexts, fsconfig, apply=True)
            self.assertEqual(target.read_bytes(), before)

    def test_links_and_conflicting_metadata_fail_without_writes(self):
        for fault in ('target_link', 'parent_link', 'conflict', 'missing_parent'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                contexts, fsconfig, target = self.fixture(root, 'config')
                if fault == 'target_link':
                    target.symlink_to(contexts)
                elif fault == 'parent_link':
                    target.parent.rmdir()
                    target.parent.symlink_to(root / 'config', target_is_directory=True)
                elif fault == 'conflict':
                    with contexts.open('a') as stream:
                        stream.write('/odm/bin/native\\.service u:object_r:other_exec:s0\n')
                else:
                    fsconfig.write_text('odm/bin/native.service 0 0 0755\n')
                before = contexts.read_bytes(), fsconfig.read_bytes()
                with self.assertRaises(MetadataError):
                    prepare(root, 'odm', contexts, fsconfig, apply=True)
                self.assertEqual((contexts.read_bytes(), fsconfig.read_bytes()), before)


if __name__ == '__main__':
    unittest.main()
