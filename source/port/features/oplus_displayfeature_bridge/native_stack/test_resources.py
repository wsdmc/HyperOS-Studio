"""Resource contract regressions; fixtures use renamed packages and resource IDs."""
import importlib.util
from pathlib import Path
import tempfile
import struct
import unittest

spec = importlib.util.spec_from_file_location('color_resources', Path(__file__).with_name('resources.py'))
resources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resources)


class ResourceTests(unittest.TestCase):
    def root(self, directory, body, qualifier='values', manifest=None):
        root = Path(directory)
        (root / 'res' / qualifier).mkdir(parents=True, exist_ok=True)
        (root / 'res' / qualifier / 'colors.xml').write_text('<resources>\n' + body + '\n</resources>\n')
        (root / 'AndroidManifest.xml').write_text(manifest or '''<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="renamed.framework.overlay"><overlay android:targetPackage="android" android:isStatic="true" android:priority="27" /></manifest>''')
        return root

    def apply(self, root):
        edits, report = resources.plan(root)
        for path, (_, after) in edits.items():
            path.write_text(after)
        return report

    def test_append_only_and_mapping_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, '''<integer-array name="config_availableColorModes"><item>0</item><item>293</item></integer-array>
<integer-array name="config_mappedColorModes"><item>0</item><item>1</item><item>2</item><item>3</item></integer-array>
<string name="unrelated">preserve this</string>''')
            report = self.apply(root)
            self.assertEqual(report['changes'][0]['after'], [0, 293, 301, 303, 307])
            self.assertFalse(report['mapped_color_modes_changed'])
            self.assertIn('<item>2</item><item>3</item></integer-array>', (root / 'res/values/colors.xml').read_text())
            edits, second = resources.plan(root)
            self.assertEqual(edits, {})
            self.assertEqual(second['changes'][0]['added'], [])

    def test_all_qualifiers_and_partial_existing_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, '<integer-array name="config_availableColorModes"><item>0x12d</item><item>2</item></integer-array>')
            self.root(directory, '<integer-array name="config_availableColorModes"><item>307</item></integer-array>', 'values-night')
            report = self.apply(root)
            self.assertEqual(len(report['changes']), 2)
            for row in report['changes']:
                self.assertTrue(set(resources.REQUIRED).issubset(row['after']))
                self.assertEqual(len(row['after']), len(set(row['after'])))

    def test_empty_base_framework_array(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, '<array name="config_availableColorModes" />', manifest='<manifest package="android" />')
            report = self.apply(root)
            self.assertEqual(report['changes'][0]['after'], [301, 303, 307])
            self.assertEqual(resources.plan(root)[0], {})

    def test_non_android_overlay_not_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, '<array name="config_availableColorModes" />', manifest='''<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="unrelated"><overlay android:targetPackage="another.app" /></manifest>''')
            edits, report = resources.plan(root)
            self.assertEqual(edits, {})
            self.assertFalse(report['selected'])

    def test_explicit_resources_map_resolves_renamed_array(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, '<integer-array name="renamed_modes"><item>293</item></integer-array>', manifest='''<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="named.map"><overlay android:targetPackage="android" android:resourcesMap="@xml/overlays" /></manifest>''')
            (root / 'res/xml').mkdir()
            (root / 'res/xml/overlays.xml').write_text('<overlay><item target="array/config_availableColorModes" value="@array/renamed_modes" /></overlay>')
            report = self.apply(root)
            self.assertEqual(report['changes'][0]['name'], 'renamed_modes')
            self.assertEqual(report['changes'][0]['after'], [293, 301, 303, 307])

    def test_explicit_resources_map_without_target_is_not_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, '<array name="config_availableColorModes" />', manifest='''<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="named.map"><overlay android:targetPackage="android" android:resourcesMap="@xml/overlays" /></manifest>''')
            (root / 'res/xml').mkdir()
            (root / 'res/xml/overlays.xml').write_text('<overlay><item target="string/unrelated" value="@string/other" /></overlay>')
            self.assertFalse(resources.plan(root)[1]['selected'])

    def test_alias_and_non_integer_are_rejected(self):
        for body in ('<item type="array" name="config_availableColorModes">@array/other</item>',
                     '<integer-array name="config_availableColorModes"><item>@integer/vendor_mode</item></integer-array>'):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as directory:
                with self.assertRaises(ValueError):
                    resources.plan(self.root(directory, body))

    def test_manifest_and_resource_selection_have_no_fixed_ids(self):
        dump = '    resource 0x8a990005 array/config_availableColorModes\n      () (array) size=0\n'
        self.assertTrue(resources.has_available(dump))
        self.assertFalse(resources.has_available(dump.replace('array/config_', 'array/unrelated_config_')))
        self.assertEqual(resources.manifest_target('        A: http://schemas.android.com/apk/res/android:targetPackage(0x01234567)="android" (Raw: "android")'), 'android')

    def test_unrelated_explicit_map_does_not_hide_framework_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            overlay = self.root(base / 'overlay', '<array name="other" />', manifest='''<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="named.map"><overlay android:targetPackage="android" android:resourcesMap="@xml/overlays" /></manifest>''')
            (overlay / 'res/xml').mkdir()
            (overlay / 'res/xml/overlays.xml').write_text('<overlay><item target="string/unrelated" value="@string/other" /></overlay>')
            framework = self.root(base / 'framework', '<array name="config_availableColorModes" />', manifest='<manifest package="android" />')
            overlay_apk, framework_apk = base / 'renamed.apk', base / 'framework-res.apk'
            overlay_apk.touch()
            framework_apk.touch()
            decoded = {overlay_apk: overlay, framework_apk: framework}
            prepared = resources.prepare_carriers([overlay_apk], framework_apk, lambda path, _: decoded[path], [])
            self.assertEqual([row['selected'] for _, _, _, row in prepared], [False, True])
            self.assertEqual(prepared[-1][3]['changes'][0]['added'], [301, 303, 307])

    def test_defining_overlay_does_not_decode_framework(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = self.root(base / 'overlay', '<array name="config_availableColorModes" />')
            carrier = base / 'renamed.apk'
            carrier.touch()
            calls = []

            def decode(path, index):
                calls.append((path, index))
                return root

            warnings = []
            prepared = resources.prepare_carriers([carrier], base / 'absent.apk', decode, warnings)
            self.assertTrue(prepared[0][3]['selected'])
            self.assertEqual(calls, [(carrier, 0)])
            self.assertEqual(warnings, [])

    def test_inventory_tracks_nested_overlays_and_missing_framework(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'system/system').mkdir(parents=True)
            (root / 'product/overlay/renamed').mkdir(parents=True)
            (root / 'product/overlay/renamed/colors.apk').touch()
            before = resources.input_paths(root)
            self.assertEqual(before, ['product/overlay/renamed/colors.apk', 'system/system/framework/framework-res.apk'])
            (root / 'product/overlay/new.apk').touch()
            self.assertNotEqual(resources.input_paths(root), before)

    def table(self, public, sparse=False, extra_flags=0):
        spec = struct.pack('<HHIBBHI', 0x202, 16, 20, 1, 0, 0, 1)
        spec += struct.pack('<I', 3 | (0x40000000 if public else 0))
        index = struct.pack('<HH', 0, 0) if sparse else struct.pack('<I', 0)
        entry = struct.pack('<HHI', 8, (2 if public else 0) | extra_flags, 0)
        entry += struct.pack('<HBBI', 8, 0, 16, 293)
        chunk = struct.pack('<HHIBBHIII', 0x201, 24, 44, 1, int(sparse), 0, 1, 28, 4) + index + entry
        package = bytearray(288)
        struct.pack_into('<HHII', package, 0, 0x200, 288, 288 + len(spec) + len(chunk), 0x7f)
        package += spec + chunk
        return struct.pack('<HHII', 2, 12, 12 + len(package), 1) + package

    def test_visibility_restores_current_flags_and_sparse_entries(self):
        original = self.table(False)
        rebuilt = self.table(True, sparse=True)
        restored, count = resources.preserve_visibility(original, rebuilt)
        self.assertEqual(count, 2)
        self.assertEqual(restored, self.table(False, sparse=True))
        self.assertEqual(resources.preserve_visibility(original, restored)[1], 0)
        with self.assertRaisesRegex(ValueError, 'Unexpected resource flags'):
            resources.preserve_visibility(original, self.table(True, extra_flags=4))

    def test_compiled_resource_contract_rejects_non_target_and_public_changes(self):
        before = '''Binary APK
Package name=changed.package id=81
  type array id=01 entryCount=2
    resource 0x81010000 array/renamed_modes
      () (array) size=1
        [293]
    resource 0x81010001 array/config_mappedColorModes
      () (array) size=4
        [0, 1, 2, 3]
'''
        after = before.replace('size=1\n        [293]', 'size=4\n        [293, 301, 303, 307]')
        resources.validate_resource_dump(before, after, {'array/renamed_modes'})
        for changed in (after.replace('[0, 1, 2, 3]', '[0, 1, 2, 4]'),
                        after.replace('array/renamed_modes\n', 'array/renamed_modes PUBLIC\n'),
                        after.replace('[293, 301, 303, 307]', '[301, 303, 307, 293]')):
            with self.assertRaises(ValueError):
                resources.validate_resource_dump(before, changed, {'array/renamed_modes'})


if __name__ == '__main__':
    unittest.main()
