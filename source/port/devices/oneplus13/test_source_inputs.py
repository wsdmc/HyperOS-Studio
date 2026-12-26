"""Reject source mixing and exercise current policy compiler provenance."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest

from source_inputs import configure_environment, read_selection, prepare_xiaomi_runtime
from assemble_baseline import metadata_paths
from policy_merge import merge_stages


class SourceInputsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='op13-input-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root/'coloros'
        self.donor = self.root/'xiaomi'
        self.project = self.root/'project'
        for p in (self.base,self.donor,self.project): p.mkdir()
        (self.base/'odm/etc').mkdir(parents=True)
        (self.base/'odm/etc/build.prop').write_text('ro.product.device=current_base\n')

    def manifest(self):
        (self.project/'.port-sources.json').write_text(json.dumps({
            'schema':1,'base':str(self.base),'donor':str(self.donor)}))

    def test_current_sources_replace_stale_environment(self):
        self.manifest()
        env={'OP13_CAMERA_OS4_ROOT':'/old/rom','PORT_BASE_IDENTITY_FILE':'/old/identity'}
        configure_environment(env,self.project,self.root/'record')
        self.assertEqual(str(self.donor),env['OP13_CAMERA_OS4_ROOT'])
        self.assertEqual(str(self.base),env['SELINUX_CONTEXT_BASE_ROOT'])
        self.assertEqual('ro.product.device=current_base\n',Path(env['PORT_BASE_IDENTITY_FILE']).read_text())

    def test_mismatched_explicit_sources_rejected(self):
        self.manifest()
        other=self.root/'other';other.mkdir()
        with self.assertRaisesRegex(ValueError,'differ'):
            read_selection(self.project,self.base,other)

    def test_input_output_overlap_rejected(self):
        with self.assertRaisesRegex(ValueError,'overlaps'):
            read_selection(self.base/'output',self.base,self.donor)

    def test_half_input_rejected(self):
        with self.assertRaisesRegex(ValueError,'together'):
            read_selection(self.project,self.base)

    def test_unselected_project_rejects_record_overlap_before_writes(self):
        for record in (self.project/'record', self.root):
            with self.subTest(record=record), self.assertRaisesRegex(ValueError,'overlaps'):
                configure_environment({},self.project,record)
        self.assertFalse((self.project/'record').exists())

    def test_unselected_project_rejects_record_symlink_before_writes(self):
        outside=self.root/'outside';outside.mkdir()
        alias=self.root/'alias';alias.symlink_to(outside,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'symlink'):
            configure_environment({},self.project,alias/'record')
        self.assertFalse((outside/'record').exists())

    def test_unselected_safe_record_does_not_create_source_snapshot(self):
        record=self.root/'record'
        env={'existing':'keep'}
        self.assertIsNone(configure_environment(env,self.project,record))
        self.assertEqual({'existing':'keep'},env)
        self.assertFalse(record.exists())

    def test_record_input_overlap_rejected_before_writes(self):
        self.manifest()
        with self.assertRaisesRegex(ValueError,'overlaps'):
            configure_environment({},self.project,self.donor/'record')
        self.assertFalse((self.donor/'record').exists())

    def test_record_symlink_rejected_before_writes(self):
        self.manifest()
        alias=self.root/'alias';alias.symlink_to(self.donor,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'symlink'):
            configure_environment({},self.project,alias/'record')
        self.assertFalse((self.donor/'record').exists())

    def test_record_output_symlink_rejected(self):
        self.manifest()
        record=self.root/'record';record.mkdir()
        victim=self.root/'unrelated';victim.write_text('keep')
        (record/'selected-inputs.json').symlink_to(victim)
        with self.assertRaisesRegex(ValueError,'Unsafe'):
            configure_environment({},self.project,record)
        self.assertEqual('keep',victim.read_text())

    def test_identity_drift_rejected(self):
        self.manifest()
        configure_environment({},self.project,self.root/'record')
        (self.base/'odm/etc/build.prop').write_text('ro.product.device=changed\n')
        with self.assertRaisesRegex(ValueError,'changed'):
            configure_environment({},self.project,self.root/'record')

    def test_coloros_odm_identity_precedes_empty_etc_file(self):
        self.manifest()
        (self.base/'odm/etc/build.prop').write_text('# empty extracted property file\n')
        (self.base/'odm/build.prop').write_text('ro.vendor.product.device.oem=OP5D0D\n')
        env={}
        configure_environment(env,self.project,self.root/'record')
        self.assertIn('OP5D0D',Path(env['PORT_BASE_IDENTITY_FILE']).read_text())

    def test_both_metadata_profiles_follow_shared_precedence(self):
        for profile in ('config','DNA_config'): (self.base/profile).mkdir()
        paths=metadata_paths(self.base,'vendor')
        self.assertEqual(self.base/'DNA_config/vendor_fsconfig.txt',paths['fs_config'])
        self.assertEqual(self.base/'DNA_config/vendor_contexts.txt',paths['file_contexts'])

    def test_current_compiler_and_all_runtime_inputs(self):
        names=('bin/secilc','bin/bootstrap/linker64','lib64/bootstrap/libc.so',
               'lib64/bootstrap/libdl.so','lib64/bootstrap/libm.so')
        for name in names:
            p=self.donor/'system/system'/name;p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(('current-'+name).encode())
        target=self.root/'runtime'
        rows=prepare_xiaomi_runtime(self.donor,target)
        self.assertEqual(5,len(rows))
        self.assertEqual(b'current-bin/secilc',(target/'system/bin/secilc').read_bytes())
        stages=merge_stages(self.root/'old-policy',self.root/'delta',include_references=True,
                            camera_installed=False,native_policy=False,xiaomi_source=self.donor)
        self.assertEqual(('01-xiaomi-release',self.donor,None),stages[0])

    def test_compiler_missing_input_does_not_publish_partial_runtime(self):
        target=self.root/'runtime'
        with self.assertRaisesRegex(ValueError,'missing'):
            prepare_xiaomi_runtime(self.donor,target)
        self.assertFalse(target.exists())


class EntryRecordIsolationTests(unittest.TestCase):
    """Real CLI preflight must refuse unsafe records without touching any fixture."""
    def setUp(self):
        temporary=tempfile.TemporaryDirectory(prefix='op13-entry-record-test-')
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.project=self.root/'project';self.project.mkdir()
        self.base=self.root/'coloros';(self.base/'odm').mkdir(parents=True)
        (self.base/'odm/build.prop').write_text('ro.product.device=current_base\n')
        self.donor=self.root/'xiaomi';self.donor.mkdir()
        self.outside=self.root/'outside';self.outside.mkdir()
        self.alias=self.root/'alias';self.alias.symlink_to(self.outside,target_is_directory=True)
        self.here=Path(__file__).resolve().parent

    def selection(self,enabled):
        manifest=self.project/'.port-sources.json'
        if enabled:
            manifest.write_text(json.dumps({'schema':1,'base':str(self.base),'donor':str(self.donor)}))
        elif manifest.exists():
            manifest.unlink()

    def snapshot(self):
        result={}
        for path in self.root.rglob('*'):
            key=str(path.relative_to(self.root))
            if path.is_symlink():result[key]=('symlink',str(path.readlink()))
            elif path.is_dir():result[key]=('directory',)
            else:result[key]=('file',path.read_bytes())
        return result

    def assert_cli_refused(self,script,arguments,record,error):
        before=self.snapshot()
        command=[sys.executable,'-B',str(self.here/script),*arguments,'--project',str(self.project)]
        command += ['--record-dir' if script=='run_port_modules.py' else '--record',str(record)]
        result=subprocess.run(command,capture_output=True,text=True,timeout=20,
                              env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'))
        self.assertNotEqual(0,result.returncode,result.stdout)
        self.assertIn(error,result.stderr)
        self.assertEqual(before,self.snapshot(),result.stderr)

    def exercise_entry(self,script,arguments):
        for selected in (False,True):
            self.selection(selected)
            cases=[(self.project,'overlaps'),(self.project/'record'/'new','overlaps'),
                   (self.root,'overlaps'),(self.alias/'new','symlink')]
            if selected:
                cases.extend((root/'record'/'new','overlaps') for root in (self.base,self.donor))
            for record,error in cases:
                with self.subTest(selected=selected,record=record):
                    self.assert_cli_refused(script,arguments,record,error)

    def test_entry_cli_rejects_records_before_writes(self):
        self.exercise_entry('entry.py',['apply','--phase','base','--no-log-repairs-experiments'])

    def test_modules_cli_rejects_unresolved_records_before_writes(self):
        self.exercise_entry('run_port_modules.py',['base'])

    def test_native_cli_rejects_records_before_writes(self):
        self.exercise_entry('native_integration.py',['--build-only'])

    def test_entry_source_mismatch_does_not_create_record(self):
        self.selection(True)
        other=self.root/'other';other.mkdir()
        self.assert_cli_refused('entry.py',
            ['apply','--phase','base','--no-log-repairs-experiments',
             '--base',str(self.base),'--donor',str(other)],self.root/'record'/'new','differ')


if __name__=='__main__': unittest.main()
