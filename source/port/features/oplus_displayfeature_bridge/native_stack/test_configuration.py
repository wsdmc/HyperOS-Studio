"""Tests for real integration hazards: alternate XML, stale props, and metadata."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from configuration import features, property_rows, service_rc, stc
from stage import Stage

PORT = Path(__file__).resolve().parents[3]


class ConfigurationTests(unittest.TestCase):
    def test_feature_preserves_other_plugin_values(self):
        original = '<features>\r\n<!-- keep -->\r\n<bool name="another_fix">true</bool>\r\n<bool name="support_simplified_colormode"> true </bool>\r\n</features>'
        patched = features(original)
        self.assertIn('<bool name="another_fix">true</bool>', patched)
        self.assertIn('> false </bool>', patched)
        self.assertEqual(features(patched), patched)
        self.assertEqual(patched.count('name="expert_gamut_default"'), 1)
        with self.assertRaises(ValueError):
            features('<features><bool name="expert_RGB_min">0</bool></features>')
        with self.assertRaises(ValueError):
            features('<features><bool name="support_display_expert_mode">true</bool><bool name="support_display_expert_mode">false</bool></features>')

    def test_stc_refuses_competing_slot(self):
        names = ['libsnapdragoncolor-qdcm.so', 'libPanelChaplin.so', 'libdisplaycolorfeature.so', 'libclstc_color_feature.so']
        text = '<StcLibraries>' + ''.join(f'<Library><Name>{v}</Name><ProcessingOrder>{i}</ProcessingOrder></Library>' for i, v in enumerate(names, 1)) + '</StcLibraries>'
        changed = stc(text)
        self.assertTrue(changed.startswith(text[:-15]))
        self.assertEqual(stc(changed), changed)
        with self.assertRaises(ValueError):
            stc(text.replace('<ProcessingOrder>4', '<ProcessingOrder>5'))

    def test_rc_preserves_options_and_other_service(self):
        text = ('# comment\nservice vendor.displayfeatureaidl-hal /vendor/bin/hw/vendor.xiaomi.hardware.displayfeature_aidl-service\n'
                '    class hal\n    user system\n    priority -8\n    onrestart restart displayfeature\n'
                'on boot\n    chmod 0664 /sys/class/mi_display/disp-DSI-0/disp_count\n    start another\n'
                'service another /vendor/bin/another\n    user system\n')
        changed = service_rc(text)
        self.assertIn('priority -8', changed)
        self.assertIn('start another', changed)
        self.assertNotIn('/sys/class/mi_display', changed)
        self.assertEqual(service_rc(changed), changed)

    def test_properties_reject_ambiguous_input(self):
        with self.assertRaises(ValueError):
            property_rows('ro.sf.support_privacy_shield=true\nro.sf.support_privacy_shield=false\n', ['ro.sf.support_privacy_shield'])

    def test_metadata_profiles_and_atomic_install(self):
        for profile in ('DNA_config', 'config'):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory(prefix='display-stage-test-') as directory:
                root = Path(directory)
                project, output = root / 'project', root / 'output'
                (project / 'system/system/etc').mkdir(parents=True)
                output.mkdir()
                config = project / profile
                config.mkdir()
                if profile == 'DNA_config':
                    # DNA must win when both current configuration profiles exist.
                    (project / 'config').mkdir()
                for part in ('system', 'system_ext', 'product', 'vendor', 'odm', 'mi_vendor'):
                    c = config / (part + ('_contexts.txt' if profile == 'DNA_config' else '_file_contexts'))
                    f = config / (part + ('_fsconfig.txt' if profile == 'DNA_config' else '_fs_config'))
                    c.write_text('# retain\n/system/system/etc/existing\\.conf u:object_r:system_file:s0\n')
                    f.write_text('# retain\nsystem/system/etc/existing.conf 0 0 0644\n')
                    c.chmod(0o640)
                    f.chmod(0o640)
                target = project / 'system/system/etc/existing.conf'
                target.write_text('before')
                target.chmod(0o600)
                stage = Stage(project, PORT, output)
                with self.assertRaises(ValueError):
                    stage.target('system/system/etc/existing.conf/child')
                stage.file('system/system/etc/existing.conf', 'after', 'test')
                stage.file('system/system/etc/new.conf', 'new', 'test', 0o644, 0, 0)
                stage.runtime_metadata('system/system/etc/new.conf', 'u:object_r:system_file:s0')
                stage.finish_metadata()
                stage.install()
                self.assertEqual(target.read_text(), 'after')
                if os.name != 'nt':
                    self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                ctx = stage.metadata_path('system', 'contexts')
                self.assertEqual(ctx.parent.name, profile)
                if os.name != 'nt':
                    self.assertEqual(ctx.stat().st_mode & 0o777, 0o640)
                self.assertEqual(ctx.read_text().count('/system/system/etc/new\\.conf'), 1)
                self.assertIn('# retain', ctx.read_text())

    def test_compiled_carriers_remove_only_owned_artifacts_and_metadata(self):
        for profile in ('DNA_config', 'config'):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory(prefix='display-cache-test-') as directory:
                root = Path(directory)
                project, output = root / 'project', root / 'output'
                output.mkdir()
                config = project / profile
                config.mkdir(parents=True)
                carriers = ('system/system/framework/services.jar',
                            'system_ext/priv-app/Settings/Settings.apk')
                removed, preserved = set(), set()
                for carrier in carriers:
                    parent, stem = Path(carrier).parent, Path(carrier).stem
                    removed.update((parent / 'oat' / abi / (stem + suffix)).as_posix()
                                   for abi in ('arm64', 'nested/arm')
                                   for suffix in ('.odex', '.vdex', '.art'))
                    removed.update((parent / 'oat' / 'arm64' / name).as_posix() for name in (
                        stem + '.prof', stem + '.odex.fsv_meta', stem + '.classes7.vdex',
                        stem + '.classes7.vdex.fsv_meta', stem + '.jar@classes2.dex.vdex'))
                    if Path(carrier).suffix == '.apk':
                        # The package owns its entire oat directory; alternate
                        # output names and multidex caches remain stale too.
                        removed.update((parent / 'oat' / 'arm64' / name).as_posix() for name in (
                            stem + '.other', stem + '-other.odex', 'other-' + stem + '.vdex', 'Other.art',
                            'base.classes3.vdex'))
                    else:
                        # Shared framework oat preserves unknown extensions and
                        # other JAR names. Recognized same-carrier sidecars go.
                        preserved.update((parent / 'oat' / 'arm64' / name).as_posix() for name in (
                            stem + '.other', stem + '-other.odex', 'other-' + stem + '.vdex', 'Other.art'))
                    preserved.update((carrier, (parent / (stem + '.odex')).as_posix()))
                contents = {relative: ('keep-or-delete:' + relative).encode()
                            for relative in removed | preserved}
                for relative, data in contents.items():
                    path = project / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                metadata_before = {}
                for part in ('system', 'system_ext', 'product', 'vendor', 'odm', 'mi_vendor'):
                    part_paths = sorted(relative for relative in contents if relative.split('/', 1)[0] == part)
                    for kind, suffix in (
                            ('contexts', '_contexts.txt' if profile == 'DNA_config' else '_file_contexts'),
                            ('fsconfig', '_fsconfig.txt' if profile == 'DNA_config' else '_fs_config')):
                        lines = ['# preserve cache metadata comments', '']
                        for relative in part_paths:
                            lines.append('/' + relative.replace('.', '\\.') + ' u:object_r:system_file:s0'
                                         if kind == 'contexts' else relative + ' 0 0 0644')
                        if part == 'system':
                            lines.append('/system/system/framework/oat(/.*)? u:object_r:system_file:s0'
                                         if kind == 'contexts' else 'system/system/framework/oat 0 0 0755')
                        path = config / (part + suffix)
                        path.write_text('\n'.join(lines) + '\n')
                        path.chmod(0o640)
                        metadata_before[path] = path.read_bytes()
                stage = Stage(project, PORT, output)
                for carrier in carriers:
                    stage.invalidate_compiled_carrier(carrier)
                self.assertEqual(set(stage.deletions), removed)
                self.assertEqual(len(stage.deletions), len(removed))
                stage.finish_metadata()
                # Invalidating only stages the transaction; no project writes yet.
                for relative, data in contents.items():
                    self.assertEqual((project / relative).read_bytes(), data)
                for path, data in metadata_before.items():
                    self.assertEqual(path.read_bytes(), data)
                stage.install()
                for relative in removed:
                    self.assertFalse((project / relative).exists(), relative)
                for relative in preserved:
                    self.assertEqual((project / relative).read_bytes(), contents[relative], relative)
                for path, before in metadata_before.items():
                    expected = [line for line in before.decode().splitlines()
                                if not line or line.startswith('#') or
                                line.split()[0].replace('\\', '').lstrip('/') not in removed]
                    self.assertEqual(path.read_text().splitlines(), expected)
                    if os.name != 'nt':
                        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                # A second invocation after deletion must stage nothing further.
                again = Stage(project, PORT, output)
                for carrier in carriers:
                    again.invalidate_compiled_carrier(carrier)
                self.assertEqual(again.deletions, [])
                self.assertEqual(again.metadata_pending, {})

    def test_compiled_carrier_missing_or_unsafe_directory(self):
        with tempfile.TemporaryDirectory(prefix='display-cache-invalid-') as directory:
            root = Path(directory)
            project, output = root / 'project', root / 'output'
            carrier = 'system/system/framework/services.jar'
            parent = project / Path(carrier).parent
            parent.mkdir(parents=True)
            output.mkdir()
            (project / 'config').mkdir()
            stage = Stage(project, PORT, output)
            stage.invalidate_compiled_carrier(carrier)
            self.assertEqual(stage.deletions, [])
            self.assertEqual(stage.metadata_pending, {})
            oat = parent / 'oat'
            oat.write_text('invalid directory')
            with self.assertRaisesRegex(ValueError, 'Invalid carrier compilation directory'):
                stage.invalidate_compiled_carrier(carrier)
            oat.unlink()
            oat.symlink_to(root / 'missing-directory')
            with self.assertRaisesRegex(ValueError, 'Invalid carrier compilation directory'):
                stage.invalidate_compiled_carrier(carrier)
            oat.unlink()
            oat.mkdir()
            outside = root / 'outside.odex'
            outside.write_text('must survive')
            (oat / 'services.odex').symlink_to(outside)
            with self.assertRaisesRegex(ValueError, 'Symlink in carrier compiled artifacts'):
                stage.invalidate_compiled_carrier(carrier)
            self.assertEqual(stage.deletions, [])
            self.assertEqual(outside.read_text(), 'must survive')

    def test_external_input_change_refuses_commit(self):
        with tempfile.TemporaryDirectory(prefix='display-external-input-') as directory:
            root = Path(directory)
            project, output = root / 'project', root / 'output'
            (project / 'system/system').mkdir(parents=True)
            (project / 'config').mkdir()
            output.mkdir()
            source = root / 'source-profile.props'
            source.write_text('original')
            stage = Stage(project, PORT, output)
            stage.observe_external(source)
            stage.validate_inputs()
            source.write_text('changed external input')
            # Re-observing cannot silently reset the transaction's first stamp.
            stage.observe_external(source)
            with self.assertRaisesRegex(ValueError, 'External input changed while preparing display patch'):
                stage.validate_inputs()


if __name__ == '__main__':
    unittest.main()
