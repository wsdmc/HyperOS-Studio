"""Exercise SILENT props and generated RC with disposable current-input trees."""
from pathlib import Path
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[2]
MODULE = HERE / 'bundle/defaults/module'
spec = importlib.util.spec_from_file_location('log_defaults', MODULE / 'prepare.py')
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


class LogTagsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='op13-log-tags-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'project'
        self.target = self.project / 'system/system/build.prop'
        self.target.parent.mkdir(parents=True)
        self.target.write_text('# unchanged\nro.product.device=test\nlog.tag.Paint=W\n')
        self.source = self.root / 'selected.prop'
        self.source.write_text('log.tag.Paint=S\nlog.tag.bluetooth=S\npersist.log.tag.bluetooth=S\n')
        self.work = self.root / 'work'
        self.work.mkdir()

    def plan(self):
        return planner.plan_log_tags(self.project, self.work, self.source, PORT)

    def publish(self, report):
        for op in report['operations']:
            (self.project / op['path']).write_bytes(Path(op['source']).read_bytes())

    @unittest.skipIf(os.name == 'nt', 'real framework shell merge runs on Linux')
    def test_merge_preserves_unrelated_and_is_idempotent(self):
        self.target.chmod(0o640)
        first = self.plan()
        result = Path(first['staged']).read_bytes()
        self.assertIn(b'# unchanged\nro.product.device=test\n', result)
        self.assertEqual(first['prior_values']['log.tag.Paint'], 'W')
        self.assertIsNone(first['prior_values']['persist.log.tag.bluetooth'])
        self.assertEqual(Path(first['staged']).stat().st_mode & 0o777, 0o640)
        self.publish(first)
        self.assertFalse(self.plan()['changed'])

    def test_missing_target_warns_without_creating_build_prop(self):
        self.target.unlink()
        result = self.plan()
        self.assertEqual(result['status'], 'prepared')
        self.assertTrue(result['warnings'])
        self.assertFalse(self.target.exists())

    def test_empty_missing_source_warns(self):
        self.source.write_text('# empty\n')
        self.assertEqual(self.plan()['status'], 'skipped')
        self.source.unlink()
        self.assertEqual(self.plan()['status'], 'skipped')

    def test_bad_selected_source_rejected(self):
        for content in ('log.tag.Paint=W\n', 'persist.sys.qseelogd=true\n',
                        'log.tag.Paint=S\nlog.tag.Paint=S\n', 'log.tag.X[bad]=S\n',
                        'log.tag=S\n', 'persist.log.tag=S\n', 'log.tag.X..bad=S\n', 'log.tag.X.=S\n'):
            with self.subTest(content=content):
                self.source.write_text(content)
                with self.assertRaises(ValueError):
                    self.plan()

    def test_duplicate_target_rejected_without_mutation(self):
        original = 'log.tag.Paint=S\nlog.tag.Paint=E\n'
        self.target.write_text(original)
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(self.target.read_text(), original)

    @unittest.skipIf(os.name == 'nt', 'real framework shell merge runs on Linux')
    def test_cross_partition_existing_log_levels_normalized_only(self):
        conflict = self.project / 'product/etc/build.prop'
        conflict.parent.mkdir(parents=True)
        original = 'log.tag.Paint=W\npersist.log.tag.Paint=E\npersist.vendor.audio.rate=96000\n'
        conflict.write_text(original)
        first = self.plan()
        self.assertEqual(conflict.read_text(), original)
        self.publish(first)
        self.assertEqual(conflict.read_text(), 'log.tag.Paint=S\npersist.log.tag.Paint=S\npersist.vendor.audio.rate=96000\n')
        self.assertFalse(self.plan()['changed'])

    @unittest.skipIf(os.name == 'nt', 'real framework shell merge runs on Linux')
    def test_literal_rc_levels_changed_but_triggers_and_functions_untouched(self):
        rc = self.project / 'vendor/etc/init/vendor.test.rc'
        rc.parent.mkdir(parents=True)
        rc.write_text('on property:log.tag.Paint=W\n    setprop log.tag.Paint W # keep\n    setprop persist.vendor.audio.rate 96000\n')
        first = self.plan()
        self.publish(first)
        self.assertEqual(rc.read_text(), 'on property:log.tag.Paint=W\n    setprop log.tag.Paint S # keep\n    setprop persist.vendor.audio.rate 96000\n')
        self.assertFalse(self.plan()['changed'])
        script = rc.with_suffix('.sh')
        script.write_text('setprop log.tag.Paint "${LEVEL}"\n')
        with self.assertRaises(ValueError):
            self.plan()

    @unittest.skipIf(os.name == 'nt', 'Windows symlink permission varies')
    def test_target_symlink_rejected(self):
        outside = self.root / 'outside.prop'
        outside.write_text('log.tag.Paint=W\n')
        self.target.unlink()
        self.target.symlink_to(outside)
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(outside.read_text(), 'log.tag.Paint=W\n')

    def metadata(self):
        config = self.project / 'metadata'
        config.mkdir(exist_ok=True)
        contexts = config / 'contexts'
        fsconfig = config / 'fsconfig'
        contexts.write_text('# keep\n/system/system/etc/init/bt_trash_log_disable\\.rc u:object_r:old_file:s0\n/system/system/etc/init/bt_trash_log_disable.rc u:object_r:duplicate:s0\n')
        fsconfig.write_text('# keep\nsystem/system/etc/init/bt_trash_log_disable.rc 1000 1000 0600\nsystem/system/etc/init/bt_trash_log_disable.rc 1000 1000 0640\n')
        tool = planner.load_metadata_tool(PORT / 'tools/partition_metadata.py')
        return {'system': (str(contexts), str(fsconfig))}, tool

    def test_actual_rc_whitelist_metadata_override_and_deletion_safety(self):
        metadata, tool = self.metadata()
        result = planner.plan_log_rc(self.project, self.work, MODULE / 'bt_trash_log_disable.rc',
                                     MODULE / 'log-tags.prop', metadata, tool)
        self.assertEqual(result['property_count'], len(planner.read_log_tags(MODULE / 'log-tags.prop')))
        self.assertIn('property:sys.boot_completed=1', result['triggers'])
        self.assertFalse((self.project / planner.LOG_RC_TARGET).exists())
        for op in result['operations']:
            if not op['action'].startswith('merge-'):
                continue
            kind = op['action'].removeprefix('merge-')
            patch = tool.read_lines(Path(op['source']))
            existing = tool.read_lines(self.project / op['path'])
            merged = tool.merge_metadata(patch, existing, kind)
            keys = [tool.metadata_key(line, kind) for line in merged if tool.metadata_key(line, kind)]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertIn('# keep', merged)
            self.assertEqual(tool.merge_metadata(patch, merged, kind), merged)
            expected = '/' + planner.LOG_RC_TARGET if kind == 'contexts' else planner.LOG_RC_TARGET
            match = [line for line in merged if tool.metadata_key(line, kind) == expected]
            self.assertEqual(len(match), 1)
            self.assertIn('system_file:s0' if kind == 'contexts' else ' 0 0 0644', match[0])

    def test_rc_rejects_behavior_commands_and_outdated_list_before_mutation(self):
        metadata, tool = self.metadata()
        rc = self.root / 'bad.rc'
        original = (MODULE / 'bt_trash_log_disable.rc').read_text()
        for content in (original.replace('setprop log.tag S', 'setprop persist.vendor.audio.rate 48000'),
                        original.replace('setprop log.tag S', 'stop logd'),
                        original.replace('setprop log.tag S', 'setprop log.tag W')):
            rc.write_text(content)
            with self.assertRaises(ValueError):
                planner.plan_log_rc(self.project, self.work, rc, MODULE / 'log-tags.prop', metadata, tool)
            self.assertFalse((self.project / planner.LOG_RC_TARGET).exists())

    @unittest.skipIf(os.name == 'nt', 'full defaults entry runs on Linux')
    def test_actual_defaults_entry_both_profiles_and_collector_composition(self):
        for profile in ('config', 'DNA_config'):
            with self.subTest(profile=profile):
                project = self.root / profile / 'project'
                config = project / profile
                config.mkdir(parents=True)
                for part in ('system', 'system_ext', 'product', 'mi_ext', 'mi_product'):
                    (project / part).mkdir()
                    names = (f'{part}_contexts.txt', f'{part}_fsconfig.txt') if profile == 'DNA_config' else (f'{part}_file_contexts', f'{part}_fs_config')
                    (config / names[0]).write_text(f'/{part} u:object_r:system_file:s0\n')
                    (config / names[1]).write_text(f'{part} 0 0 0755\n')
                target = project / 'system/system/build.prop'
                target.parent.mkdir()
                target.write_text('# retained\npersist.sys.qseelogd=true\nro.product.device=test\n')
                target.chmod(0o640)
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
                env.pop('DEFAULTS_AAPT2', None)
                before = None
                for run in (1, 2):
                    record = self.root / f'{profile}-run{run}'
                    env['DEFAULTS_RECORD_DIR'] = str(record)
                    command = ['bash', '-c', 'source "$1/tools/tools.sh" && source "$2" "$3"',
                               'check', str(PORT), str(MODULE / 'apply.sh'), str(project)]
                    result = subprocess.run(command, env=env, text=True, capture_output=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    props = dict(line.split('=', 1) for line in target.read_text().splitlines()
                                 if line and not line.startswith('#'))
                    self.assertEqual(props['persist.sys.qseelogd'], 'false')
                    self.assertEqual(props['log.tag'], 'S')
                    self.assertEqual(props['persist.log.tag'], 'S')
                    self.assertNotIn('log.tag.Paint', props)
                    self.assertEqual(props['log.tag.bluetooth'], 'S')
                    self.assertEqual(props['persist.log.tag.bluetooth'], 'S')
                    self.assertNotIn('log.tag.qdgralloc', props)
                    self.assertEqual(target.stat().st_mode & 0o777, 0o640)
                    rc = project / planner.LOG_RC_TARGET
                    self.assertEqual(rc.read_bytes(), (MODULE / 'bt_trash_log_disable.rc').read_bytes())
                    self.assertEqual(rc.stat().st_mode & 0o777, 0o644)
                    report = json.loads((record / 'plan.json').read_text())
                    self.assertEqual(report['log_tags']['count'], len(planner.read_log_tags(MODULE / 'log-tags.prop')))
                    self.assertEqual(report['log_rc']['property_count'], report['log_tags']['count'])
                    after = {p.relative_to(project): (p.read_bytes(), p.stat().st_mtime_ns)
                             for p in project.rglob('*') if p.is_file()}
                    if before is not None:
                        self.assertEqual(before, after)
                    before = after

    @unittest.skipIf(os.name == 'nt', 'real framework shell merge runs on Linux')
    def test_global_compacts_old_props_normalizes_rc_and_preserves_behavior(self):
        self.source.write_text('log.tag=S\npersist.log.tag=S\nlog.tag.bluetooth=S\npersist.log.tag.bluetooth=S\n')
        old = self.project / 'product/build.prop'
        old.parent.mkdir()
        old.write_text('log.tag.NewFutureTag=I\npersist.log.tag.MCAM_TopBarView=D\nlog.tag.AF::Track=D\npersist.vendor.audio.rate=96000\n')
        rc = self.project / 'product/etc/init/future.rc'
        rc.parent.mkdir(parents=True)
        rc.write_text('on property:log.tag.NewFutureTag=I\n    setprop log.tag.NewFutureTag I # keep\n    setprop persist.vendor.audio.rate 96000\n')
        first = self.plan()
        self.assertTrue(first['global_silent'])
        self.assertGreaterEqual(len(first['removed_redundant_overrides']), 4)
        self.publish(first)
        self.assertEqual(old.read_text(), 'persist.vendor.audio.rate=96000\n')
        self.assertNotIn('log.tag.Paint', self.target.read_text())
        self.assertIn('log.tag=S\n', self.target.read_text())
        self.assertEqual(rc.read_text(), 'on property:log.tag.NewFutureTag=I\n    setprop log.tag.NewFutureTag S # keep\n    setprop persist.vendor.audio.rate 96000\n')
        self.assertFalse(self.plan()['changed'])

    def test_global_dynamic_override_rejected_before_any_mutation(self):
        self.source.write_text('log.tag=S\npersist.log.tag=S\n')
        rc = self.project / 'vendor/etc/init/future.sh'
        rc.parent.mkdir(parents=True)
        rc.write_text('setprop log.tag.Future "${LEVEL}"\n')
        original = self.target.read_bytes()
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(self.target.read_bytes(), original)

    @unittest.skipIf(os.name == 'nt', 'real framework shell merge runs on Linux')
    def test_global_preserves_nonlogging_continuations_and_multiline_quotes(self):
        self.source.write_text('log.tag=S\npersist.log.tag=S\n')
        texts = {
            'system/system/op13-compat/load_millet.sh':
                'insmod /system/op13-compat/millet.ko \\\n    enable=1\n'
                'setprop persist.vendor.audio.rate \\\n    96000\n'
                'echo "log.tag.Unrelated \\\n    quoted text"\n',
            'system/system/etc/init/logd.rc':
                'on boot\n    write /proc/sys/kernel/printk "4 4\n    1 4"\n',
            'vendor/etc/init/vold.rc':
                'service vold /system/bin/vold \\\n    --blkid_context=u:r:blkid:s0\n',
        }
        for relative, text in texts.items():
            path = self.project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        rc = self.project / 'product/etc/init/logging.rc'
        rc.parent.mkdir(parents=True)
        rc.write_text('on boot\n    /system/bin/setprop "log.tag.NewTag" I # keep\n')
        first = self.plan()
        self.publish(first)
        for relative, text in texts.items():
            self.assertEqual((self.project / relative).read_text(), text)
        self.assertEqual(rc.read_text(), 'on boot\n    /system/bin/setprop "log.tag.NewTag" S # keep\n')
        self.assertFalse(self.plan()['changed'])

    def test_global_unknown_logging_continuations_rejected_before_mutation(self):
        self.source.write_text('log.tag=S\npersist.log.tag=S\n')
        rc = self.project / 'vendor/etc/init/logging.sh'
        rc.parent.mkdir(parents=True)
        before = self.target.read_bytes()
        for command in ('setprop log.tag.Future \\\n    I\n',
                        '/system/bin/setprop log.tag.Future "I\n"\n',
                        'setprop log.tag.Future I extra\n'):
            with self.subTest(command=command):
                rc.write_text(command)
                with self.assertRaises(ValueError):
                    self.plan()
                self.assertEqual(self.target.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
