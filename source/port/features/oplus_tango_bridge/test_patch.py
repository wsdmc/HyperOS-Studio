#!/usr/bin/env python3
"""Offline regression of old-edit removal, reference timing and metadata."""
from pathlib import Path
import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('tango_patch', HERE / 'patch.py')
patch = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = patch
spec.loader.exec_module(patch)


class PropertyTests(unittest.TestCase):
    def test_remove_global_abi_keep_other_features(self):
        raw = 'other=keep\r\nro.product.cpu.abilist=arm64-v8a,armeabi-v7a,armeabi\r\nlast=keep\r\n'
        got, changes = patch.restore_props(raw, 'other=old\n', Path('test'))
        self.assertEqual(got, 'other=keep\r\nlast=keep\r\n')
        self.assertEqual(changes[0]['after'], None)

    def test_restore_odm_without_touching_privapp(self):
        raw = 'ro.zygote=zygote64_32\nro.vendor.product.cpu.abilist32=armeabi-v7a,armeabi\nro.control_privapp_permissions=disable\n'
        original = 'ro.zygote=zygote64\nro.vendor.product.cpu.abilist32=\nro.control_privapp_permissions=enforce\n'
        got, _ = patch.restore_props(raw, original, Path('test'))
        self.assertIn('ro.zygote=zygote64\n', got)
        self.assertIn('ro.vendor.product.cpu.abilist32=\n', got)
        self.assertIn('ro.control_privapp_permissions=disable', got)

    def test_clean_original_and_repeat_unchanged(self):
        raw = 'ro.zygote=zygote64\nro.vendor.product.cpu.abilist32=\nother=keep\n'
        self.assertEqual(patch.restore_props(raw, raw, Path('test')), (raw, []))

    def test_unknown_change_refused(self):
        with self.assertRaises(patch.PatchError):
            patch.restore_props('ro.zygote=zygote32\n', 'ro.zygote=zygote64\n', Path('test'))

    def test_duplicate_refused(self):
        with self.assertRaises(patch.PatchError):
            patch.restore_props('ro.zygote=zygote64\nro.zygote=zygote64\n', '', Path('test'))

    def test_original_partition_abi_kept(self):
        raw = 'ro.system.product.cpu.abilist32=armeabi-v7a,armeabi\n'
        self.assertEqual(patch.restore_props(raw, raw, Path('test')), (raw, []))

    def test_original_flag_restored(self):
        got, _ = patch.restore_props(patch.LAZY+'=false\n', patch.LAZY+'=true\n', Path('test'))
        self.assertEqual(got, patch.LAZY+'=true\n')


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all((BASE, DONOR, HELPER)):
            raise unittest.SkipTest('Provide current --base/--donor/--helper for integration')

    def fixture(self, root, profile):
        project = root / 'project'
        project.mkdir()
        for part in ('system/system', 'system_ext', 'product', 'vendor', 'odm'):
            src = BASE if part in ('vendor', 'odm') else DONOR
            for suffix in ('build.prop', 'etc/build.prop'):
                origin = src / part / suffix
                if origin.is_file():
                    dest = project / part / suffix
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(origin, dest)
        for relative in (patch.MI_RC, patch.TRANSLATOR,
                         'system/system/etc/init/hw/init.rc', 'system/system/bin/app_process32',
                         'system_ext/etc/selinux/system_ext_file_contexts'):
            dest = project / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(DONOR / relative, dest)
        context = project / profile / ('system_ext_contexts.txt' if profile == 'DNA_config' else 'system_ext_file_contexts')
        fsconfig = project / profile / ('system_ext_fsconfig.txt' if profile == 'DNA_config' else 'system_ext_fs_config')
        context.parent.mkdir()
        context.write_text('# preserve\n/system_ext/bin/tango_translator u:object_r:system_lib_file:s0\n')
        fsconfig.write_text('# preserve\nsystem_ext/bin/tango_translator 0 0 0755\n')
        (project / 'system/system/build.prop').write_text((project / 'system/system/build.prop').read_text() +
            '\nro.product.cpu.abilist=arm64-v8a,armeabi-v7a,armeabi\nro.product.cpu.abilist32=armeabi-v7a,armeabi\nro.product.cpu.abilist64=arm64-v8a\n')
        (project / 'vendor/build.prop').write_text((project / 'vendor/build.prop').read_text() +
            '\n'+patch.FAKE+'=true\n'+patch.LAZY+'=false\nro.control_privapp_permissions=disable\n')
        odm = project / 'odm/build.prop'
        odm.write_text(odm.read_text().replace('ro.zygote=zygote64\n', 'ro.zygote=zygote64_32\n')
            .replace('ro.vendor.product.cpu.abilist=arm64-v8a\n', 'ro.vendor.product.cpu.abilist=arm64-v8a,armeabi-v7a,armeabi\n')
            .replace('ro.vendor.product.cpu.abilist32=\n', 'ro.vendor.product.cpu.abilist32=armeabi-v7a,armeabi\n'))
        rc = project / patch.MI_RC
        rc.write_text(rc.read_text().replace('on early-init', 'on late-fs'))
        shutil.copyfile(BASE / patch.TRANSLATOR, project / patch.TRANSLATOR)
        return project, context, fsconfig

    def run_once(self, root, project, contexts, fsconfig, rollback=False):
        stage = root / ('stage-' + str(len(list(root.glob('stage-*')))))
        stage.mkdir()
        report = patch.prepare(project, BASE, DONOR, contexts, fsconfig,
            DONOR_CONTEXT, DONOR_FSCONFIG, stage, HELPER, rollback)
        command = '''set -euo pipefail
source "$1/tools/tools.sh"
project_dir="$2"
_load_config_profile "$project_dir"
while IFS=$'\t' read -r src dest mode; do
    replace_file_if_different "$src" "$dest"
    if [[ "$mode" != preserve ]]; then chmod -- "$mode" "$dest"; fi
done < "$3/copies.tsv"
merge_contexts_file "$3/contexts.patch" "$4"
merge_fsconfig_file "$3/fsconfig.patch" "$5"
'''
        subprocess.run(['bash', '-c', command, 'test', str(patch.PORT), str(project),
                        str(stage), str(contexts), str(fsconfig)], check=True, capture_output=True)
        return report

    def test_both_profiles_rollback_install_repeat(self):
        for profile in ('config', 'DNA_config'):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory(prefix='test-tango-') as temp:
                root = Path(temp)
                project, contexts, fsconfig = self.fixture(root, profile)
                self.run_once(root, project, contexts, fsconfig, rollback=True)
                self.assertEqual((project / patch.TRANSLATOR).read_bytes(), (DONOR / patch.TRANSLATOR).read_bytes())
                self.assertEqual((project / patch.MI_RC).read_bytes(), (DONOR / patch.MI_RC).read_bytes())
                self.assertNotIn('ro.product.cpu.abilist=', (project / 'system/system/build.prop').read_text())
                self.assertIn('ro.zygote=zygote64\n', (project / 'odm/build.prop').read_text())
                self.assertNotIn(patch.FAKE+'=', (project / 'vendor/build.prop').read_text())
                self.assertIn('ro.control_privapp_permissions=disable', (project / 'vendor/build.prop').read_text())
                self.run_once(root, project, contexts, fsconfig)
                init = (project / patch.NATIVE_RC).read_text()
                self.assertIn('on post-fs-data\n', init)
                self.assertLess(init.index('setprop '+patch.FAKE), init.index('exec_start op13-tango-postfs'))
                self.assertIn('class late_start', (project / patch.NATIVE_RC).read_text())
                self.assertIn('/system_ext/bin/op13-tango-postfs u:object_r:init_exec:s0', contexts.read_text())
                self.assertIn('system_ext/bin/tango_translator 0 2000 0755', fsconfig.read_text())
                before = {p.relative_to(project): (p.read_bytes(), p.stat().st_mtime_ns) for p in project.rglob('*') if p.is_file()}
                self.run_once(root, project, contexts, fsconfig)
                after = {p.relative_to(project): (p.read_bytes(), p.stat().st_mtime_ns) for p in project.rglob('*') if p.is_file()}
                self.assertEqual(before, after)

    def test_foreign_registrar_refused_before_writes(self):
        with tempfile.TemporaryDirectory(prefix='test-tango-') as temp:
            root = Path(temp)
            project, contexts, fsconfig = self.fixture(root, 'config')
            rogue = project / 'system_ext/etc/init/foreign.rc'
            rogue.write_text('on boot\n    write '+patch.REGISTER+' bad\n')
            original = (project / 'odm/build.prop').read_bytes()
            with self.assertRaises(patch.PatchError):
                self.run_once(root, project, contexts, fsconfig)
            self.assertEqual((project / 'odm/build.prop').read_bytes(), original)


BASE = DONOR = HELPER = DONOR_CONTEXT = DONOR_FSCONFIG = None
if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('base', 'donor', 'helper', 'donor-context', 'donor-fsconfig'):
        parser.add_argument('--'+name, type=Path)
    args, rest = parser.parse_known_args()
    BASE, DONOR, HELPER = args.base, args.donor, args.helper
    DONOR_CONTEXT, DONOR_FSCONFIG = args.donor_context, args.donor_fsconfig
    unittest.main(argv=[sys.argv[0], *rest])
