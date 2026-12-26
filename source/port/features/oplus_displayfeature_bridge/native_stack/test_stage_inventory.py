"""Reject changed carrier companions before publishing a display transaction."""
from pathlib import Path
import tempfile
import unittest

from stage import Stage

PORT = Path(__file__).resolve().parents[3]


class StageInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='display-inventory-')
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.project, self.output = root / 'project', root / 'output'
        (self.project / 'system/system').mkdir(parents=True)
        self.output.mkdir()
        config = self.project / 'config'
        config.mkdir()
        for part in ('system', 'system_ext', 'product', 'vendor', 'odm', 'mi_vendor'):
            for suffix in ('file_contexts', 'fs_config'):
                (config / (part + '_' + suffix)).write_text('# preserve\n')
        self.carrier = 'system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk'
        self.write(self.carrier, b'current carrier')
        self.stage = Stage(self.project, PORT, self.output)

    def write(self, relative, data=b'compiled artifact'):
        path = self.project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_new_nested_oat_file_rejected_before_install(self):
        self.write('system_ext/priv-app/MiuiSystemUI/oat/arm64/base.odex')
        self.stage.invalidate_compiled_carrier(self.carrier)
        self.write('system_ext/priv-app/MiuiSystemUI/oat/nested/arm/base.classes7.vdex')
        with self.assertRaisesRegex(ValueError, 'Compiled carrier inventory changed'):
            self.stage.install()
        self.assertFalse((self.output / 'install.tsv').exists())
        self.assertEqual((self.project / self.carrier).read_bytes(), b'current carrier')

    def test_missing_oat_directory_becomes_present_rejected(self):
        self.stage.invalidate_compiled_carrier(self.carrier)
        self.write('system_ext/priv-app/MiuiSystemUI/oat/arm64/base.vdex')
        with self.assertRaisesRegex(ValueError, 'Compiled carrier inventory changed'):
            self.stage.validate_inputs()

    def test_removed_or_symlinked_oat_file_rejected(self):
        artifact = self.write('system_ext/priv-app/MiuiSystemUI/oat/arm64/base.vdex')
        self.stage.invalidate_compiled_carrier(self.carrier)
        artifact.unlink()
        with self.assertRaisesRegex(ValueError, 'Compiled carrier inventory changed'):
            self.stage.validate_inputs()
        artifact.symlink_to(self.project / self.carrier)
        with self.assertRaisesRegex(ValueError, 'Symlink in carrier compiled artifacts'):
            self.stage.validate_inputs()

    def test_new_sidecar_rejected_without_oat_directory(self):
        self.stage.invalidate_compiled_carrier(self.carrier)
        self.write(self.carrier + '.prof')
        with self.assertRaisesRegex(ValueError, 'Compiled carrier inventory changed'):
            self.stage.validate_inputs()

    def test_repeated_invalidation_preserves_first_inventory(self):
        original = self.write(self.carrier + '.fsv_meta')
        self.stage.invalidate_compiled_carrier(self.carrier)
        initial_deletions = list(self.stage.deletions)
        self.stage.invalidate_compiled_carrier(self.carrier)
        self.assertEqual(self.stage.deletions, initial_deletions)
        original.write_bytes(b'changed artifact')
        with self.assertRaisesRegex(ValueError, 'Compiled carrier inventory changed'):
            self.stage.invalidate_compiled_carrier(self.carrier)
        with self.assertRaisesRegex(ValueError, 'Compiled carrier inventory changed'):
            self.stage.validate_inputs()
        self.assertEqual(self.stage.deletions, initial_deletions)

    def test_shared_jar_unrelated_files_do_not_change_inventory(self):
        carrier = 'system_ext/framework/services.jar'
        self.write(carrier, b'current JAR')
        owned = 'system_ext/framework/oat/arm64/services.jar@classes2.dex.vdex'
        self.write(owned)
        self.stage.invalidate_compiled_carrier(carrier)
        unrelated = ('system_ext/framework/oat/arm64/miui-services.vdex',
                     'system_ext/framework/oat/arm64/services-other.odex',
                     'system_ext/framework/oat/arm64/services.other')
        for relative in unrelated:
            self.write(relative)
        self.stage.validate_inputs()
        self.assertEqual(self.stage.deletions, [owned])
        self.assertTrue(all((self.project / relative).is_file() for relative in unrelated))

    def test_new_shared_jar_multidex_companion_rejected(self):
        carrier = 'system_ext/framework/services.jar'
        self.write(carrier, b'current JAR')
        self.write('system_ext/framework/oat/arm64/services.odex')
        self.stage.invalidate_compiled_carrier(carrier)
        self.write('system_ext/framework/oat/arm64/services.classes3.vdex.fsv_meta')
        with self.assertRaisesRegex(ValueError, 'Compiled carrier inventory changed'):
            self.stage.validate_inputs()


if __name__ == '__main__':
    unittest.main()
