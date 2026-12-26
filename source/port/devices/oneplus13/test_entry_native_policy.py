"""Exercise entry native policy resume with disposable ROMs and mocked builders."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import entry
import run_port_modules


class NativePolicyResumeTests(unittest.TestCase):
    def test_usb_runs_once_after_all_carrier_writers(self):
        self.assertEqual(entry.GROUPS, run_port_modules.GROUPS)
        for phases in (entry.plan_phases([]), entry.plan_phases([], all_phases=True)):
            self.assertEqual(1, phases.count('usb'))
            for writer in ('tango', 'native', 'display-stack', 'wallet', 'privacy', 'log-repairs'):
                self.assertLess(phases.index(writer), phases.index('usb'))
            self.assertLess(phases.index('usb'), phases.index('upstream-policy'))
        self.assertEqual(['services', 'usb'], entry.plan_phases(['services']))
        self.assertEqual(['usb'], entry.plan_phases(['usb']))
        self.assertEqual(['common/fix_mtp', 'common/fix_mi_mtp_kill_self'], entry.GROUPS['usb'])
        self.assertNotIn('common/fix_mtp', entry.GROUPS['services'])

    def test_tango_is_in_default_and_full_pipeline_after_runtime(self):
        self.assertEqual(entry.GROUPS, run_port_modules.GROUPS)
        for phases in (entry.plan_phases([]), entry.plan_phases([], all_phases=True)):
            self.assertEqual(1, phases.count('tango'))
            self.assertLess(phases.index('runtime'), phases.index('tango'))
            self.assertLess(phases.index('tango'), phases.index('native'))
            self.assertLess(phases.index('tango'), phases.index('policy'))
        self.assertEqual(['tango','upstream-policy','policy'], entry.plan_phases(['tango']))

    def test_failed_tango_stops_before_native(self):
        def reject_tango(command, **kwargs):
            if len(command)>2 and command[2]=='tango':
                raise subprocess.CalledProcessError(1, command)
            return self.run_child(command, **kwargs)
        argv=['entry.py','apply','--project',str(self.project),'--record',str(self.record),
              '--phase','tango','--phase','native','--no-log-repairs-experiments']
        with patch.object(sys,'argv',argv), patch.object(entry.subprocess,'run',side_effect=reject_tango):
            with self.assertRaises(subprocess.CalledProcessError):
                entry.main()
        self.assertFalse((self.record/'native').exists())
        self.assertEqual([], self.policy_inputs)

    def setUp(self):
        temporary=tempfile.TemporaryDirectory(prefix='op13-native-resume-test-')
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.project=self.root/'project';self.project.mkdir()
        self.base=self.root/'coloros';(self.base/'odm').mkdir(parents=True)
        (self.base/'odm/build.prop').write_text('ro.product.device=current_base\n')
        self.donor=self.root/'xiaomi';self.donor.mkdir()
        (self.project/'.port-sources.json').write_text(json.dumps({
            'schema':1,'base':str(self.base),'donor':str(self.donor)}))
        self.record=self.root/'record'
        self.policy_inputs=[];self.runtime_outputs=[];self.calls=[]
        self.fail_policy=False
        self.native_text='(type op13_fixko_file)\n(type oplus_tristate_actions_exec)\n(type oplus_tristate_data_file)\n'
        self.runtime_text='(type op13_millet_file)\n'

    def put_native(self,output=None,project=None,status='native_installed_pending_final_policy'):
        output=output or self.record/'native';output.mkdir(parents=True,exist_ok=True)
        (output/'native-policy.cil').write_text(self.native_text)
        (output/'native-result.json').write_text(json.dumps({
            'status':status,'project':str(project or self.project)}))

    def run_child(self,command,**kwargs):
        self.calls.append(command)
        script=Path(command[1]).name
        if script=='native_integration.py':
            self.put_native(Path(command[command.index('--record')+1]))
        elif script=='run_port_modules.py' and command[2]=='native-runtime':
            output=Path(kwargs['env']['OP13_NATIVE_RUNTIME_RECORD'])
            output.mkdir(parents=True)
            (output/'preflight.json').write_text(json.dumps({'status':'prepared','selected':['millet']}))
            (output/'native-policy.cil').write_text(self.runtime_text)
            self.runtime_outputs.append(output)
        elif script=='policy_merge.py':
            policy=Path(command[command.index('--native-policy')+1]).read_text() if '--native-policy' in command else None
            self.policy_inputs.append(policy)
            if self.fail_policy:raise subprocess.CalledProcessError(1,command)
        return subprocess.CompletedProcess(command,0)

    def apply(self,*phases,project=None,extra_env=None):
        argv=['entry.py','apply','--project',str(project or self.project),
              '--record',str(self.record),'--no-log-repairs-experiments']
        for phase in phases:argv+=['--phase',phase]
        with patch.object(sys,'argv',argv), patch.object(entry.subprocess,'run',side_effect=self.run_child), \
             patch.dict(os.environ,extra_env or {},clear=False):
            entry.main()

    def test_default_record_native_runtime_uses_external_project_sibling(self):
        argv=['entry.py','apply','--project',str(self.project),
              '--phase','native-runtime','--no-log-repairs-experiments']
        with patch.object(sys,'argv',argv), patch.object(entry.subprocess,'run',side_effect=self.run_child):
            entry.main()
        output=self.runtime_outputs[0]
        self.assertEqual(self.project.parent/'op13-records',output.parents[2])
        self.assertFalse(output.is_relative_to(self.project))
        self.assertFalse(output.is_relative_to(entry.PORT))
        state=json.loads((output.parents[1]/'native-phase-records.json').read_text())
        self.assertEqual('succeeded',state['phases']['native-runtime']['status'])
        self.assertIn(self.runtime_text,self.policy_inputs[-1])

    def test_default_record_rejects_input_overlap_without_creation(self):
        parent=self.project.parent/'op13-records';parent.mkdir()
        manifest=self.project/'.port-sources.json';selection=json.loads(manifest.read_text())
        selection['donor']=str(parent);manifest.write_text(json.dumps(selection))
        with self.assertRaisesRegex(ValueError,'overlaps'):
            entry.default_record(self.project)
        self.assertEqual([],list(parent.iterdir()))

    def test_default_record_rejects_symlink_parent_without_creation(self):
        alias=self.project.parent/'op13-records';outside=self.root/'outside';outside.mkdir()
        alias.symlink_to(outside,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'symlink'):
            entry.default_record(self.project)
        self.assertEqual([],list(outside.iterdir()))

    def test_default_record_rejects_project_inside_port(self):
        with patch.object(entry,'PORT',self.root):
            with self.assertRaisesRegex(ValueError,'overlaps project or port'):
                entry.default_record(self.project)
        self.assertFalse((self.root/'op13-records').exists())

    def test_native_then_camera_resume_keeps_successful_native_policy(self):
        self.fail_policy=True
        with self.assertRaises(subprocess.CalledProcessError):self.apply('native')
        self.assertFalse((self.record/'entry-result.json').exists())
        self.fail_policy=False
        self.apply('camera')
        self.assertIn(self.native_text,self.policy_inputs[-1])
        native_calls=[cmd for cmd in self.calls if Path(cmd[1]).name=='native_integration.py']
        self.assertEqual(1,len(native_calls))

    def test_policy_only_keeps_native_and_runtime_without_entry_result_or_env(self):
        self.fail_policy=True
        with self.assertRaises(subprocess.CalledProcessError):self.apply('native','native-runtime')
        self.assertFalse((self.record/'entry-result.json').exists())
        state=json.loads((self.record/'native-phase-records.json').read_text())
        self.assertEqual('succeeded',state['phases']['native-runtime']['status'])
        self.assertTrue(self.runtime_outputs[0].is_relative_to(self.record))
        self.fail_policy=False
        self.apply('policy',extra_env={'OP13_NATIVE_RUNTIME_RECORD':'/old/unrelated'})
        self.assertIn(self.native_text,self.policy_inputs[-1])
        self.assertIn(self.runtime_text,self.policy_inputs[-1])
        self.assertEqual(1,len(self.runtime_outputs))

    def test_previous_successful_native_result_used_without_phase_manifest(self):
        self.put_native()
        from source_inputs import configure_environment
        configure_environment({},self.project,self.record)
        self.apply('policy')
        self.assertIn(self.native_text,self.policy_inputs[-1])

    def test_previous_native_success_and_new_runtime_reach_policy_together(self):
        self.put_native()
        from source_inputs import configure_environment
        configure_environment({},self.project,self.record)
        self.apply('native-runtime','policy')
        self.assertIn(self.native_text,self.policy_inputs[-1])
        self.assertIn(self.runtime_text,self.policy_inputs[-1])
        self.assertFalse(any(Path(cmd[1]).name=='native_integration.py' for cmd in self.calls))

    def test_unbound_previous_native_result_does_not_gain_new_source_evidence(self):
        self.put_native()
        with self.assertRaisesRegex(ValueError,'no selected ROM input evidence'):
            self.apply('policy')
        self.assertFalse((self.record/'selected-inputs.json').exists())
        self.assertEqual([],self.calls)

    def test_native_result_from_other_project_rejected(self):
        other=self.root/'other-project';other.mkdir()
        self.put_native(project=other)
        with self.assertRaisesRegex(ValueError,'different project'):self.apply('policy')
        self.assertEqual([],self.policy_inputs)

    def test_phase_record_from_other_project_rejected_before_child_writes(self):
        self.apply('native')
        other=self.root/'other-project';other.mkdir()
        (other/'.port-sources.json').write_text((self.project/'.port-sources.json').read_text())
        before=len(self.calls)
        with self.assertRaisesRegex(ValueError,'different project'):self.apply('policy',project=other)
        self.assertEqual(before,len(self.calls))

    def test_replaced_project_inode_rejects_previous_phase_record(self):
        self.apply('native')
        moved=self.root/'old-project';self.project.rename(moved)
        self.project.mkdir()
        (self.project/'.port-sources.json').write_text((moved/'.port-sources.json').read_text())
        with self.assertRaisesRegex(ValueError,'different project'):self.apply('policy')

    def test_different_rom_sources_rejected_before_child_writes(self):
        self.apply('native')
        other=self.root/'other-xiaomi';other.mkdir()
        manifest=self.project/'.port-sources.json';selection=json.loads(manifest.read_text())
        selection['donor']=str(other);manifest.write_text(json.dumps(selection))
        before=len(self.calls)
        with self.assertRaisesRegex(ValueError,'different ROM inputs'):self.apply('policy')
        self.assertEqual(before,len(self.calls))

    def test_no_successful_native_does_not_use_loose_or_environment_policy(self):
        native=self.record/'native';native.mkdir(parents=True)
        (native/'native-policy.cil').write_text(self.native_text)
        runtime=self.record/'untracked-runtime';runtime.mkdir()
        (runtime/'native-policy.cil').write_text(self.runtime_text)
        (self.record/'entry-result.json').write_text(json.dumps({
            'project':str(self.project),'native_runtime_record':str(runtime)}))
        self.apply('policy',extra_env={'OP13_NATIVE_RUNTIME_RECORD':str(runtime)})
        self.assertIsNone(self.policy_inputs[-1])

    def test_native_candidate_build_result_is_not_successful_install(self):
        self.put_native(status='candidates_built')
        self.apply('policy')
        self.assertIsNone(self.policy_inputs[-1])

    def test_failed_native_retry_blocks_previous_successful_fragment(self):
        self.apply('native')
        entry.record_native_phase(self.record,self.project,'native',self.record/'native','running')
        self.apply('policy')
        self.assertIsNone(self.policy_inputs[-1])

    def test_skipped_native_runtime_does_not_add_policy(self):
        self.record.mkdir()
        output=self.record/'runtime-output';output.mkdir()
        (output/'preflight.json').write_text(json.dumps({'status':'skipped','selected':[]}))
        (output/'native-policy.cil').write_text('')
        entry.record_native_phase(self.record,self.project,'native-runtime',output,'succeeded')
        self.apply('policy')
        self.assertIsNone(self.policy_inputs[-1])


if __name__=='__main__':unittest.main()
