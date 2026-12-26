"""Local native fixtures using the real port_main/tools/metadata/bundle APIs."""
from pathlib import Path
import contextlib
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

import preflight

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[2]
CONTRACT = json.loads((HERE / 'config/abi_contract.json').read_text())
RELEASE = '6.6.118-android15-8-o-4k'


def synthetic_stock(path, crc=None, release=RELEASE):
    """Minimal synthetic ELF fixture; never a deployable kernel module."""
    names = b'\0.shstrtab\0.modinfo\0__versions\0.strtab\0.symtab\0'
    magic = ('vermagic=' + release + ' SMP preempt mod_unload modversions aarch64').encode() + b'\0'
    version = struct.pack('<Q', int(crc or '0x4e276f37', 16)) + b'module_layout\0'.ljust(56, b'\0')
    sections = [(b'', b''), (b'.shstrtab', names), (b'.modinfo', magic),
                (b'__versions', version), (b'.strtab', b'\0'), (b'.symtab', b'')]
    data = bytearray(64)
    data[:6] = b'\x7fELF\x02\x01'
    struct.pack_into('<HH', data, 16, 1, 183)
    headers = []
    for name, payload in sections:
        headers.append(struct.pack('<IIQQQQIIQQ', names.index(name + b'\0') if name else 0,
                                   3 if name == b'.shstrtab' else 1, 0, 0, len(data), len(payload), 0, 0, 1, 0))
        data.extend(payload)
    offset = len(data)
    for header in headers:
        data.extend(header)
    struct.pack_into('<Q', data, 40, offset)
    struct.pack_into('<HHH', data, 58, 64, len(headers), 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class NativeFixtures(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='op13-native-fixture-')
        self.root = Path(self.temp.name)
        self.project = self.root / 'project'
        (self.project / 'system/system/etc/init').mkdir(parents=True)
        (self.project / 'product/etc').mkdir(parents=True)
        (self.project / 'product/etc/build.prop').write_text('ro.millet.netlink=31\n')
        self.profile('DNA_config')
        self.serial = 0

    def tearDown(self):
        self.temp.cleanup()

    def profile(self, name):
        directory = self.project / name
        directory.mkdir(exist_ok=True)
        context_name, fs_name = (('system_contexts.txt', 'system_fsconfig.txt') if name == 'DNA_config'
                                else ('system_file_contexts', 'system_fs_config'))
        self.contexts, self.fsconfig = directory / context_name, directory / fs_name
        self.contexts.write_text('# preserved comment\n/system/system/etc/init u:object_r:system_file:s0\n')
        self.fsconfig.write_text('# preserved comment\nsystem/system/etc/init 0 0 0755\n')
        self.contexts.chmod(0o640)
        self.fsconfig.chmod(0o600)

    def run_patch(self, record=None):
        self.serial += 1
        self.record = record or self.root / ('run-' + str(self.serial))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', OP13_NATIVE_RUNTIME_RECORD=str(self.record))
        return subprocess.run(['bash', str(PORT / 'port_main.sh'), '--project-dir', str(self.project),
                               'devices/oneplus13/native_runtime'], env=env, capture_output=True, text=True)

    def snapshot(self):
        return {str(p.relative_to(self.project)): (p.read_bytes(), p.stat().st_mode)
                for p in self.project.rglob('*') if p.is_file() and not p.is_symlink()}

    def assert_failed_unchanged(self, expected, **options):
        before = self.snapshot()
        result = self.run_patch(**options)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(expected, result.stdout + result.stderr)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.record / 'native-policy.cil').exists())

    def test_01_profiles_idempotence_metadata_and_full_policy(self):
        for profile in ('DNA_config', 'config'):
            with self.subTest(profile=profile):
                if profile == 'config':
                    shutil.rmtree(self.project / 'DNA_config')
                    self.profile('config')
                # Exercise duplicate and escaped keys through actual metadata merge.
                with self.contexts.open('a') as stream:
                    stream.write('/system/system/op13-compat/millet_core.ko u:object_r:op13_millet_file:s0\n' * 2)
                result = self.run_patch()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                report = json.loads((self.record / 'preflight.json').read_text())
                self.assertEqual(report['selected'], ['millet', 'board'])
                for kind, name, loader, installed_loader, rc in preflight.MODULES:
                    for src, dest in [(HERE / kind / name, self.project / 'system/system/op13-compat' / name),
                                      (HERE / kind / loader, self.project / 'system/system/op13-compat' / installed_loader),
                                      (HERE / kind / 'config' / rc, self.project / 'system/system/etc/init' / rc)]:
                        self.assertEqual(src.read_bytes(), dest.read_bytes())
                        if os.name != 'nt':
                            self.assertEqual(dest.stat().st_mode & 0o777, 0o644)
                if os.name != 'nt':
                    self.assertEqual(self.contexts.stat().st_mode & 0o777, 0o640)
                    self.assertEqual(self.fsconfig.stat().st_mode & 0o777, 0o600)
                text = self.contexts.read_text()
                keys = [line.split()[0].replace('\\', '') for line in text.splitlines() if line and not line.startswith('#')]
                self.assertEqual(len(keys), len(set(keys)))
                self.assertTrue(all(key.startswith('/system/system') for key in keys))
                self.assertIn('# preserved comment', text)
                policy = (self.record / 'native-policy.cil').read_text()
                for kind in ('millet', 'board'):
                    self.assertIn((HERE / kind / 'config/selinux_policy.cil.in').read_text(), policy)
                self.assertIn('(typepermissive millet)', policy)
                self.assertIn('(genfscon proc "/millet"', policy)
                self.assertIn('(genfscon sysfs "/devices/virtual/thermal/thermal_message"', policy)
                before = self.snapshot()
                again = self.run_patch()
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertEqual(before, self.snapshot())

    def test_02_dna_profile_preference(self):
        dna_contexts, dna_fs = self.contexts, self.fsconfig
        self.profile('config')
        config_before = self.contexts.read_bytes(), self.fsconfig.read_bytes()
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(config_before, (self.contexts.read_bytes(), self.fsconfig.read_bytes()))
        self.assertIn('millet_core', dna_contexts.read_text())
        self.assertIn('millet_core', dna_fs.read_text())

    def test_03_no_stock_kos_needed(self):
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads((self.record / 'preflight.json').read_text())
        self.assertEqual(report['selected'], ['millet', 'board'])

    def test_04_missing_inner_tree_skips(self):
        shutil.rmtree(self.project / 'system/system/etc/init')
        before = self.snapshot()
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((self.record / 'preflight.json').read_text())['status'], 'skipped')
        self.assertEqual(before, self.snapshot())

    def test_05_ota_stock_versions_do_not_gate_payloads(self):
        module_dir = self.project / 'vendor_dlkm/lib/modules'
        synthetic_stock(module_dir / 'new-build.ko')
        synthetic_stock(module_dir / 'different-crc.ko', crc='0x12345678', release='6.6.119-android15-8-o-4k')
        before = self.snapshot()
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads((self.record / 'preflight.json').read_text())
        self.assertEqual(report['selected'], ['millet', 'board'])
        for name in ('new-build.ko', 'different-crc.ko'):
            key = str((module_dir / name).relative_to(self.project))
            self.assertEqual(self.snapshot()[key], before[key])

    def test_06_missing_protocol_board_only(self):
        (self.project / 'product/etc/build.prop').unlink()
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((self.record / 'preflight.json').read_text())['selected'], ['board'])
        self.assertFalse((self.project / 'system/system/op13-compat/millet_core.ko').exists())
        self.assertNotIn('op13_millet', (self.record / 'native-policy.cil').read_text())

    def test_07_unknown_and_duplicate_protocol_refused(self):
        for text, message in [('ro.millet.netlink=32\n', 'Unknown or conflicting'),
                              ('ro.millet.netlink=31\nro.millet.netlink=31\n', 'Duplicate current')]:
            (self.project / 'product/etc/build.prop').write_text(text)
            self.assert_failed_unchanged(message)

    def test_08_conflicting_native_targets_and_parent_refused(self):
        directory = self.project / 'system/system/op13-compat'
        directory.mkdir()
        (directory / 'op13_board_temp.ko').write_bytes(b'unknown current target')
        self.assert_failed_unchanged('Existing different native target')
        shutil.rmtree(directory)
        directory.write_bytes(b'wrong parent type')
        self.assert_failed_unchanged('Parent path is not a directory')

    def test_09_links_and_hardlinks_refused(self):
        target = self.project / 'system/system/op13-compat'
        outside = self.root / 'outside'
        outside.mkdir()
        target.symlink_to(outside, target_is_directory=True)
        self.assert_failed_unchanged('Symlink path rejected')
        target.unlink()
        target.mkdir()
        original = self.root / 'hardlink-origin'
        original.write_bytes((HERE / 'millet/millet_core.ko').read_bytes())
        os.link(original, target / 'millet_core.ko')
        self.assert_failed_unchanged('Hardlinked carrier rejected')

    def test_10_conflicting_and_malformed_metadata_refused(self):
        with self.fsconfig.open('a') as stream:
            stream.write('system/system/op13-compat/op13_board_temp.ko 0 0 0777\n')
        self.assert_failed_unchanged('Conflicting reserved native fsconfig')
        self.fsconfig.write_text('system/system/etc/init 0 0 0755\n')
        self.contexts.write_text('/system/system/etc/init\n')
        self.assert_failed_unchanged('contexts 条目缺少')

    def test_11_record_overlap_and_stale_record_refused(self):
        self.assert_failed_unchanged('Native record overlaps', record=self.project / 'record')
        record = self.root / 'stale-record'
        record.mkdir()
        (record / 'old.cil').write_text('old')
        self.assert_failed_unchanged('fresh empty directory', record=record)
        self.assertEqual((record / 'old.cil').read_text(), 'old')

    def test_12_missing_packaged_source_and_kcfi_mutation_refused(self):
        copy = self.root / 'native-source'
        shutil.copytree(HERE, copy)
        original_here = preflight.HERE
        preflight.HERE = copy
        try:
            loader = copy / 'board/load_board_temp.sh'
            loader.unlink()
            with self.assertRaisesRegex(ValueError, 'Required packaged native source missing'):
                preflight.validate_sources(CONTRACT)
            shutil.copyfile(HERE / 'board/load_board_temp.sh', loader)
            ko = copy / 'board/op13_board_temp.ko'
            data = bytearray(ko.read_bytes())
            offset = struct.unpack_from('<Q', data, 40)[0]
            # Board .text is section 9; first callback begins at offset 4.
            section = struct.unpack_from('<IIQQQQIIQQ', data, offset + 9 * 64)
            data[section[4]] ^= 1
            ko.write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'KCFI type IDs differ'):
                preflight.validate_sources(CONTRACT)
        finally:
            preflight.HERE = original_here

    def test_13_registry_requirements_active_and_partial_fail(self):
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stderr)
        command = ('set -euo pipefail\nsource "$1/tools/tools.sh"\n'
                   'load_selinux_bundle_manifest "$1/devices/oneplus13/native_runtime/$3/config/selinux_bundle.tsv" '
                   '"$1/devices/oneplus13/native_runtime/$3"\n'
                   'check_selinux_bundle_requirements "$2"\n[[ "$SELINUX_BUNDLE_ACTIVE" == true ]]\n')
        for kind in ('millet', 'board'):
            checked = subprocess.run(['bash', '-c', command, 'bundle-fixture', str(PORT), str(self.project), kind], capture_output=True, text=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)
        (self.project / 'system/system/op13-compat/load_board_temp.sh').unlink()
        checked = subprocess.run(['bash', '-c', command, 'bundle-fixture', str(PORT), str(self.project), 'board'], capture_output=True, text=True)
        self.assertNotEqual(checked.returncode, 0)

    def test_14_early_native_policy_order(self):
        sys.path.insert(0, str(HERE.parent))
        spec = importlib.util.spec_from_file_location('native_fixture_policy_merge', HERE.parent / 'policy_merge.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        stages = module.merge_stages(Path('sources'), Path('delta'), include_references=True,
                                     camera_installed=False, native_policy=True)
        self.assertEqual(stages[0][0], '00-current-native')
        self.assertEqual(stages[-1][0], '06-runtime-delta')
        self.assertLess([row[0] for row in stages].index('00-current-native'), [row[0] for row in stages].index('01-xiaomi-release'))
        self.assertIn('op13_kernel_ready_prop', (HERE.parent / 'runtime_repairs/assets/kernel-ready-property.cil').read_text())


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeFixtures)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
