"""Camera codec generation against real XML trees, including stock OTA gaps."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import importlib.util

from build import Builder, Rom, Unsupported, codec_declarations
from install import mapped, payload_fsconfig_entry, plan_camera_properties, plan_data_contexts, props, safe_path
from configuration import target_properties
from engine.property_lists import CAMERA_PACKAGE_LISTS


ROOTS = ('media_codecs.xml', 'media_codecs_sun.xml', 'media_codecs_sun_vendor.xml')
PARENT = b'''<MediaCodecs>
    <!-- Keep the factory audio declarations and optional Include. -->
    <Include href="media_codecs_vendor_audio.xml" />
    <Include href="media_codecs_c2_audio.xml" />
</MediaCodecs>'''
AUDIO = b'<Included><Decoders><MediaCodec name="c2.vendor.audio" type="audio/aac" /></Decoders></Included>'
DOLBY = b'''<Included><Decoders>
<MediaCodec name="c2.qti.dv.decoder" type="video/dolby-vision" />
<MediaCodec name="c2.qti.dv.decoder.secure" type="video/dolby-vision" />
</Decoders><Encoders><MediaCodec name="c2.qti.dv.encoder" type="video/dolby-vision" /></Encoders></Included>'''


class CodecIncludes(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stock = self.root / 'stock'
        self.project = self.root / 'project'
        for root in (self.stock, self.project):
            (root / 'vendor/etc').mkdir(parents=True)
            for name in ROOTS:
                (root / 'vendor/etc' / name).write_bytes(PARENT)
            (root / 'vendor/etc/media_codecs_vendor_audio.xml').write_bytes(AUDIO)
        self.current = {'vendor/etc/' + name: PARENT for name in ROOTS}
        self.current['vendor/etc/media_codecs_vendor_audio.xml'] = AUDIO
        self.rom = Rom(self.stock)

    def declarations(self):
        return codec_declarations('vendor/etc/media_codecs.xml', self.current.get, self.rom)

    def test_factory_missing_optional_include_keeps_other_codecs(self):
        rows, missing = self.declarations()
        self.assertEqual(rows, [('Decoders', 'c2.vendor.audio', 'audio/aac')])
        self.assertEqual([(r['parent'], r['include']) for r in missing],
                         [('vendor/etc/media_codecs.xml', 'vendor/etc/media_codecs_c2_audio.xml')])
        self.assertEqual(self.current['vendor/etc/media_codecs.xml'], PARENT)

    def test_file_present_in_stock_but_removed_from_project_fails(self):
        (self.stock / 'vendor/etc/media_codecs_c2_audio.xml').write_bytes(AUDIO)
        with self.assertRaisesRegex(Unsupported, 'Missing current codec Include'):
            self.declarations()

    def test_new_missing_include_cannot_use_factory_allowance(self):
        self.current['vendor/etc/media_codecs.xml'] = PARENT.replace(
            b'media_codecs_c2_audio.xml', b'media_codecs_mio_dolby_missing.xml')
        with self.assertRaisesRegex(Unsupported, 'Missing current codec Include'):
            self.declarations()

    def test_missing_root_is_required(self):
        del self.current['vendor/etc/media_codecs.xml']
        with self.assertRaisesRegex(Unsupported, 'Missing current codec Include'):
            self.declarations()

    def test_unsafe_and_cyclic_includes_still_fail(self):
        for href in ('../media_codecs_escape.xml', '/media_codecs_escape.xml', 'unrelated.xml',
                     'media_codecs.xml'):
            with self.subTest(href=href):
                self.current['vendor/etc/media_codecs.xml'] = (
                    '<MediaCodecs><Include href="' + href + '" /></MediaCodecs>').encode()
                with self.assertRaises(Unsupported):
                    self.declarations()
        self.current['vendor/etc/media_codecs_vendor_audio.xml'] = (
            b'<Included><Include href="media_codecs_vendor_audio.xml" /></Included>')
        self.current['vendor/etc/media_codecs.xml'] = PARENT
        with self.assertRaisesRegex(Unsupported, 'cycle'):
            self.declarations()

    def builder(self, out):
        builder = Builder.__new__(Builder)
        builder.stock, builder.project = self.rom, Rom(self.project)
        builder.out, builder.manifest, builder.audit = out, {}, {}
        out.mkdir()
        return builder

    def test_dolby_generator_keeps_audio_and_is_repeatable(self):
        (self.stock / 'odm/etc').mkdir(parents=True)
        (self.stock / 'odm/etc/media_codecs_dolby_vision.xml').write_bytes(DOLBY)
        (self.stock / 'my_product/etc').mkdir(parents=True)
        (self.stock / 'my_product/etc/dolby_vision.cfg').write_bytes(b'factory display profile')
        first = self.builder(self.root / 'first')
        first.dolby()
        self.assertEqual(len(first.audit['dolby']), 3)
        for row in first.audit['dolby']:
            self.assertEqual(len(row['inherited_missing_includes']), 1)
            self.assertEqual(len(row['declarations_verified']), 3)
        for file in first.out.rglob('*'):
            if file.is_file():
                rel = mapped(file.relative_to(first.out).as_posix())
                target = self.project / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
        second = self.builder(self.root / 'second')
        second.dolby()
        for name in ROOTS:
            rel = 'system/vendor/etc/' + name
            self.assertEqual((first.out / rel).read_bytes(), (second.out / rel).read_bytes())
            xml = ET.fromstring((second.out / rel).read_bytes())
            refs = [n.get('href') for n in xml.iter('Include')]
            self.assertIn('media_codecs_c2_audio.xml', refs)
            self.assertEqual(sum(n.startswith('media_codecs_mio_dolby_') for n in refs), 1)


class CameraMetadata(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        path = Path(__file__).resolve().parents[3] / 'tools/partition_metadata.py'
        spec = importlib.util.spec_from_file_location('camera_test_metadata', path)
        self.metadata = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.metadata)
        for part in ('system/system', 'system_ext', 'vendor'):
            folder = self.root / part / 'etc/selinux'
            folder.mkdir(parents=True)
            (folder / ('plat_file_contexts' if part == 'system/system' else
                       part + '_file_contexts')).write_text('# keep unrelated labels\n')

    def test_partition_mapping_and_unsafe_payloads(self):
        self.assertEqual(mapped('system/bin/cameraserver'), 'system/system/bin/cameraserver')
        self.assertEqual(mapped('system/odm/lib64/libAlgoInterface.so'), 'odm/lib64/libAlgoInterface.so')
        self.assertEqual(mapped('system/system_ext/priv-app/OplusCamera/OplusCamera.apk'),
                         'system_ext/priv-app/OplusCamera/OplusCamera.apk')
        with self.assertRaises(ValueError):
            safe_path(self.root, '../outside')
        try:
            (self.root / 'linked').symlink_to(self.root / 'system', target_is_directory=True)
        except OSError:
            return
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            safe_path(self.root, 'linked/arbitrary')

    def test_owned_data_labels_converge_without_replacing_factory_label(self):
        expression = '/data/system/camera_rus(/.*)?'
        line = expression + ' u:object_r:data_system_camera_rus:s0\n'
        first = self.root / 'system_ext/etc/selinux/system_ext_file_contexts'
        second = self.root / 'vendor/etc/selinux/vendor_file_contexts'
        first.write_text('# keep unrelated labels\n' + line)
        second.write_text('# keep unrelated labels\n' + line)
        _, outputs, labels, rows = plan_data_contexts(self.root, self.metadata)
        self.assertEqual(labels[expression], 'data_system_camera_rus')
        self.assertEqual(sum(line.rstrip() in lines for lines in outputs.values()), 1)
        self.assertEqual(rows[0]['existing_entries'], 2)
        for path, lines in outputs.items():
            path.write_text('\n'.join(lines) + '\n')
        original, repeated, repeated_labels, _ = plan_data_contexts(self.root, self.metadata)
        self.assertEqual(original, repeated)
        self.assertEqual(labels, repeated_labels)

    def test_different_factory_labels_and_missing_platform_are_rejected(self):
        for part, label in (('system_ext', 'data_system_camera_rus'),
                            ('vendor', 'vendor_camera_data_file')):
            path = self.root / part / 'etc/selinux' / (part + '_file_contexts')
            path.write_text('/data/system/camera_rus(/.*)? u:object_r:' + label + ':s0\n')
        with self.assertRaisesRegex(ValueError, 'Conflicting current camera data labels'):
            plan_data_contexts(self.root, self.metadata)
        (self.root / 'system/system/etc/selinux/plat_file_contexts').unlink()
        with self.assertRaisesRegex(ValueError, 'Missing platform file contexts'):
            plan_data_contexts(self.root, self.metadata)

    def test_existing_cameraserver_owner_mode_and_capabilities_survive_merge(self):
        rel = 'system/system/bin/cameraserver'
        target = self.root / rel
        target.parent.mkdir(parents=True)
        target.write_bytes(b'current executable')
        factory = rel + ' 0 2000 0755 capabilities=0x0'
        rows = ['# preserve metadata comments', factory, factory, 'system/system/bin/other 0 0 0755']
        entry = payload_fsconfig_entry(self.root, rel, '0755', rows, self.metadata)
        merged = self.metadata.merge_metadata([entry], rows, 'fsconfig')
        self.assertEqual([line for line in merged if line.startswith(rel + ' ')], [factory])
        self.assertIn('# preserve metadata comments', merged)
        alternate = rel + ' 1000 2000 0750 capabilities=0x400'
        self.assertEqual(payload_fsconfig_entry(self.root, rel, '0755', [alternate], self.metadata), alternate)
        for name in ['config/system_fs_config', 'DNA_config/system_fsconfig.txt']:
            path = self.root / name
            path.parent.mkdir(parents=True)
            path.write_text('\n'.join(rows)+'\n')
            path.chmod(0o640)
            self.metadata.write_lines(path, merged, 'fsconfig', preserve_from=path)
            self.assertEqual(path.read_text().count(factory), 1)
            if os.name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_only_existing_cameraserver_metadata_is_retained(self):
        rel = 'system/system/bin/cameraserver'
        target = self.root / rel
        target.parent.mkdir(parents=True)
        target.write_bytes(b'current executable')
        factory = rel + ' 0 2000 0755 capabilities=0x0'
        with self.assertRaisesRegex(ValueError, 'Conflicting current cameraserver fsconfig'):
            payload_fsconfig_entry(self.root, rel, '0755', [factory, rel+' 0 0 0755'], self.metadata)
        with self.assertRaisesRegex(ValueError, 'Missing/invalid current cameraserver fsconfig'):
            payload_fsconfig_entry(self.root, rel, '0755', [], self.metadata)
        unrelated = 'vendor/lib64/libcamera.so'
        (self.root / 'vendor/lib64').mkdir()
        (self.root / unrelated).write_bytes(b'current library')
        self.assertEqual(payload_fsconfig_entry(self.root, unrelated, '0644',
                         [unrelated+' 1000 2000 0600 capabilities=0x400'], self.metadata), unrelated+' 0 0 0644')
        target.unlink()
        self.assertEqual(payload_fsconfig_entry(self.root, rel, '0755', [], self.metadata), rel+' 0 0 0755')

    def test_policy_single_file_loader_uses_current_helper_and_reconciles_strictly(self):
        expression = '/data/system/camera_rus(/.*)?'
        label = 'u:object_r:data_system_camera_rus:s0'
        for part in ['system_ext', 'vendor']:
            path = self.root / part / 'etc/selinux' / (part + '_file_contexts')
            path.write_text('# preserve context comments\n' + expression + ' ' + label + '\n')
        prop = self.root / 'system/system/build.prop'
        prop.write_text('vendor.camera.aux.packagelist=com.xiaomi.runin,com.xiaomi.cameratest,com.xiaomi.factory.mmi,org.codeaurora.snapcam\n')
        camera = Path(__file__).resolve().parent
        script = '''import importlib.util, json, sys
from pathlib import Path
installer, project, port, report = map(Path, sys.argv[1:])
assert str(installer.parent) not in sys.path
original_search_path = list(sys.path)
camera_spec = importlib.util.spec_from_file_location('final_camera_contexts', installer)
camera = importlib.util.module_from_spec(camera_spec)
camera_spec.loader.exec_module(camera)
assert sys.path == original_search_path
values, audit = camera.plan_camera_properties(project, ['system/system/build.prop'],
    {'vendor.camera.aux.packagelist': 'com.oplus.camera,com.oplus.camera'})
assert values['vendor.camera.aux.packagelist'] == 'com.xiaomi.runin,com.xiaomi.cameratest,com.xiaomi.factory.mmi,org.codeaurora.snapcam,com.oplus.camera'
assert audit['vendor.camera.aux.packagelist']['recipe'] == 'com.oplus.camera,com.oplus.camera'
try:
    camera.props('vendor.camera.aux.packagelist=first\\nvendor.camera.aux.packagelist=second\\n', strict=True)
except ValueError:
    pass
else:
    raise AssertionError('Duplicate source property accepted')
result = camera.reconcile_data_contexts(project, port, report)
assert result['labels']['/data/system/camera_rus(/.*)?'] == 'data_system_camera_rus'
assert json.loads(report.read_text()) == result
assert camera.reconcile_data_contexts(project, port)['changed_paths'] == []
conflict = project / 'vendor/etc/selinux/vendor_file_contexts'
conflict.write_text(conflict.read_text() + '/data/system/camera_rus(/.*)? u:object_r:vendor_camera_data_file:s0\\n')
try:
    camera.reconcile_data_contexts(project, port)
except ValueError as exc:
    assert 'Conflicting current camera data labels' in str(exc)
else:
    raise AssertionError('Conflicting current camera data labels accepted')
'''
        result = subprocess.run([sys.executable, '-I', '-X', 'utf8', '-B', '-c', script, str(camera/'install.py'),
                                 str(self.root), str(camera.parents[2]), str(self.root/'reconcile.json')],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_camera_build_and_install_cli_import_from_unrelated_directory(self):
        camera = Path(__file__).resolve().parent
        for name, expected in [('build.py', '--os4'), ('install.py', '--metadata')]:
            with self.subTest(entrypoint=name):
                result = subprocess.run([sys.executable, '-B', str(camera/name), '--help'],
                                        cwd=self.root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(expected, result.stdout)


class CameraPackageLists(unittest.TestCase):
    FACTORY_AUX = 'com.xiaomi.runin,com.xiaomi.cameratest,com.xiaomi.factory.mmi,org.codeaurora.snapcam'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.targets = ['vendor/build.prop', 'system/system/build.prop', 'system/system/etc/build.prop', 'odm/build.prop']
        self.wanted = {
            'persist.vendor.camera.privapp.list': 'org.codeaurora.snapcam,com.oplus.camera',
            'vendor.camera.aux.packagelist': 'com.oplus.camera',
            'ro.camera.notify_nfc': '1',
        }
        sources = {
            'system/system/build.prop': {
                'persist.vendor.camera.privapp.list': 'org.codeaurora.snapcam',
                'vendor.camera.aux.packagelist': self.FACTORY_AUX,
            },
            'system/system/etc/build.prop': {'vendor.camera.aux.packagelist': 'com.xiaomi.factory.mmi'},
            'vendor/build.prop': {'vendor.camera.aux.packagelist': 'com.oplus.camera,com.oplus.camera'},
            'odm/build.prop': {'persist.vendor.camera.privapp.list': 'com.oplus.camera,com.oplus.camera'},
        }
        for rel, values in sources.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('# current property comments\nro.keep=value\nro.camera.notify_nfc=0\n'+
                            ''.join(key+'='+value+'\n' for key,value in values.items()))
            path.chmod(0o640)

    def test_factory_xiaomi_packages_survive_all_target_merges_and_repeated_install(self):
        wanted, audit = plan_camera_properties(self.root, self.targets, self.wanted)
        self.assertEqual(wanted['vendor.camera.aux.packagelist'], self.FACTORY_AUX+',com.oplus.camera')
        self.assertEqual(wanted['persist.vendor.camera.privapp.list'], 'org.codeaurora.snapcam,com.oplus.camera')
        self.assertEqual(wanted['ro.camera.notify_nfc'], '1')
        self.assertEqual(audit['vendor.camera.aux.packagelist']['current']['system/system/build.prop'], self.FACTORY_AUX)
        source = self.root / 'effective.props'
        source.write_text(''.join(key+'='+value+'\n' for key,value in wanted.items()))
        port = Path(__file__).resolve().parents[3]
        first = {}
        for _ in range(2):
            for rel in self.targets:
                subprocess.run(['bash', '-c', 'set -euo pipefail\nsource "$1/tools/tools.sh"\nmerge_prop_file "$2" "$3"\n',
                                'camera-list-test', str(port), str(source), str(self.root/rel)], check=True)
                text = (self.root/rel).read_text()
                values = props(text)
                self.assertEqual(values['vendor.camera.aux.packagelist'], self.FACTORY_AUX+',com.oplus.camera')
                self.assertEqual(values['persist.vendor.camera.privapp.list'], 'org.codeaurora.snapcam,com.oplus.camera')
                self.assertEqual(values['ro.camera.notify_nfc'], '1')
                self.assertEqual(values['ro.keep'], 'value')
                self.assertIn('# current property comments', text)
                if os.name != 'nt':
                    self.assertEqual((self.root/rel).stat().st_mode & 0o777, 0o640)
                if rel in first:
                    self.assertEqual(text, first[rel])
                first[rel] = text
            repeated, _ = plan_camera_properties(self.root, self.targets, self.wanted)
            self.assertEqual(repeated, wanted)

    def test_installer_and_generator_share_package_order_and_deduplication(self):
        wanted, _ = plan_camera_properties(self.root, self.targets, self.wanted)

        class InputProperties:
            def __init__(self, values):
                self.values = values

            def properties(self):
                return self.values

        os4 = InputProperties(props((self.root/'system/system/build.prop').read_text()))
        donor = InputProperties({'vendor.camera.aux.packagelist': 'com.oplus.camera,com.oplus.camera',
                                 'persist.vendor.camera.privapp.list': 'com.oplus.camera,com.oplus.camera',
                                 'ro.vendor.oplus.market.name': 'OnePlus 13'})
        original = '\n'.join(key+'='+value for key,value in self.wanted.items())+'\nro.vendor.oplus.market.name=OnePlus 13\n'
        generated, _ = target_properties(original.encode(), os4, donor, {})
        generated_values = props(generated.decode())
        for key in CAMERA_PACKAGE_LISTS:
            self.assertEqual(generated_values[key], wanted[key])
            self.assertEqual(generated_values[key].split(',').count('com.oplus.camera'), 1)
        again, _ = target_properties(generated, os4, donor, {})
        self.assertEqual(generated, again)

    def test_missing_recipe_fields_stay_unmanaged(self):
        effective, audit = plan_camera_properties(self.root, self.targets, {'ro.camera.notify_nfc': '1'})
        self.assertEqual(effective, {'ro.camera.notify_nfc': '1'})
        self.assertEqual(audit, {})
        effective, audit = plan_camera_properties(self.root, [], self.wanted)
        self.assertEqual(effective, self.wanted)
        self.assertTrue(all(not row['current'] for row in audit.values()))


if __name__ == '__main__':
    unittest.main()
