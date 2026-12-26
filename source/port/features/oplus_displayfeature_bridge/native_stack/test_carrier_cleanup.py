"""Exercise display carrier cleanup plans and installs on temporary ROM metadata."""
import os
import pathlib
import tempfile
import unittest

from stage import Stage

PORT = pathlib.Path(__file__).resolve().parents[3]
PROFILES = {
    'DNA_config': ('{part}_contexts.txt', '{part}_fsconfig.txt'),
    'config': ('{part}_file_contexts', '{part}_fs_config'),
}


class CarrierCleanup(unittest.TestCase):
    def fixture(self, project, profiles, files):
        (project / 'system/system').mkdir(parents=True)
        for relative in files:
            path = project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')
        metadata = {}
        for profile in profiles:
            directory = project / profile
            directory.mkdir()
            for part in ('system', 'system_ext', 'product', 'vendor', 'odm', 'mi_vendor'):
                pair = [directory / template.format(part=part) for template in PROFILES[profile]]
                rows = [relative for relative in files if relative.split('/')[0] == part]
                pair[0].write_text('# keep context comment\n' + ''.join(
                    '/' + relative.replace('.', r'\.') + ' u:object_r:system_file:s0\n' for relative in rows))
                pair[1].write_text('# keep fsconfig comment\n' + ''.join(relative + ' 0 0 0644\n' for relative in rows))
                for path in pair:
                    path.chmod(0o640)
                metadata[(profile, part)] = pair
        return metadata

    def test_jar_sidecars_multidex_and_metadata_profiles(self):
        carrier = 'system_ext/framework/miui-services.jar'
        removed = [carrier + suffix for suffix in ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta')]
        removed += ['system_ext/framework/oat/arm64/' + name for name in (
            'miui-services.odex', 'miui-services.vdex', 'miui-services.art',
            'miui-services.classes2.odex', 'miui-services.classes2.odex.fsv_meta',
            'miui-services.classes3.vdex', 'miui-services.classes3.vdex.fsv_meta')]
        retained = ['system_ext/framework/oat/arm64/' + name for name in (
            'services.odex', 'miui-services-extra.odex', 'miui-services2.vdex')]
        for profiles in (('DNA_config',), ('config',), ('DNA_config', 'config')):
            with self.subTest(profiles=profiles), tempfile.TemporaryDirectory(prefix='display-cleanup-') as temporary:
                root = pathlib.Path(temporary)
                project = root / 'project'
                metadata = self.fixture(project, profiles, [carrier, *removed, *retained])
                stage = Stage(project, PORT, root / 'output')
                inactive = metadata.get(('config', 'system_ext')) if len(profiles) > 1 else None
                inactive_before = [p.read_bytes() for p in inactive] if inactive else None
                stage.invalidate_compiled_carrier(carrier)
                stage.invalidate_compiled_carrier(carrier)
                self.assertEqual(stage.deletions, sorted(removed))
                self.assertTrue(all((project / rel).is_file() for rel in removed))
                stage.finish_metadata()
                stage.install()
                self.assertTrue(all(not (project / rel).exists() for rel in removed))
                self.assertTrue(all((project / rel).read_bytes() == b'fixture' for rel in [carrier, *retained]))
                selected = 'DNA_config' if 'DNA_config' in profiles else 'config'
                for kind, path in zip(('contexts', 'fsconfig'), metadata[(selected, 'system_ext')]):
                    keys = {stage.meta.metadata_key(row, kind) for row in path.read_text().splitlines()}
                    prefix = '/' if kind == 'contexts' else ''
                    self.assertFalse(any(prefix + rel in keys for rel in removed))
                    self.assertTrue(all(prefix + rel in keys for rel in [carrier, *retained]))
                    self.assertTrue(path.read_text().startswith('# keep '))
                    if os.name != 'nt':
                        self.assertEqual(path.stat().st_mode & 0o7777, 0o640)
                if inactive:
                    self.assertEqual([p.read_bytes() for p in inactive], inactive_before)

    def test_no_oat_folder_still_invalidates_sidecar(self):
        carrier = 'system_ext/priv-app/Settings/Settings.apk'
        sidecar = carrier + '.fsv_meta'
        with tempfile.TemporaryDirectory(prefix='display-cleanup-') as temporary:
            root = pathlib.Path(temporary)
            project = root / 'project'
            self.fixture(project, ('config',), [carrier, sidecar])
            stage = Stage(project, PORT, root / 'output')
            stage.invalidate_compiled_carrier(carrier)
            self.assertEqual(stage.deletions, [sidecar])

    def test_apk_oat_directory_is_package_owned(self):
        carrier = 'system_ext/priv-app/Settings/Settings.apk'
        artifacts = ['system_ext/priv-app/Settings/oat/arm64/' + name for name in
                     ('Settings.odex', 'Settings.odex.fsv_meta', 'base.classes2.vdex')]
        with tempfile.TemporaryDirectory(prefix='display-cleanup-') as temporary:
            root = pathlib.Path(temporary)
            project = root / 'project'
            self.fixture(project, ('config',), [carrier, *artifacts])
            stage = Stage(project, PORT, root / 'output')
            stage.invalidate_compiled_carrier(carrier)
            self.assertEqual(stage.deletions, sorted(artifacts))

    def test_unsafe_sidecar_fails_before_deletion_plan(self):
        carrier = 'system_ext/framework/miui-services.jar'
        with tempfile.TemporaryDirectory(prefix='display-cleanup-') as temporary:
            root = pathlib.Path(temporary)
            project = root / 'project'
            self.fixture(project, ('config',), [carrier, carrier + '.prof'])
            (project / (carrier + '.fsv_meta')).symlink_to(project / (carrier + '.prof'))
            stage = Stage(project, PORT, root / 'output')
            with self.assertRaises(ValueError):
                stage.invalidate_compiled_carrier(carrier)
            self.assertEqual(stage.deletions, [])


if __name__ == '__main__':
    unittest.main()
