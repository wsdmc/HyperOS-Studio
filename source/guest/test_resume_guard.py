"""Upgrade must be rechecked against the real disk, including stale exports."""
import ast
import copy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).parent
PORT = ROOT.parents[1] / 'automation/OnePlus13-Port-Script'
PHASES = ('base', 'display', 'services', 'runtime', 'tango', 'native', 'voice',
          'display-stack', 'scheduler', 'camera', 'xiaomi-camera', 'dolby', 'wallet',
          'privacy', 'native-runtime', 'health', 'log-repairs', 'usb', 'upstream-policy', 'policy')


def load_helpers(path):
    syntax = ast.parse(Path(path).read_text(encoding='utf-8'))
    functions = [node for node in syntax.body if isinstance(node, ast.FunctionDef)
                 and node.name in ('framework_phase_order', 'validate_resume_constraints')]
    if len(functions) != 2:
        raise ValueError('Missing worker upgrade helpers: ' + str(path))
    scope = {'ast': ast}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), 'exec'), scope)
    return scope


class RecoveryGuard(unittest.TestCase):
    def setUp(self):
        self.job = {'schema': 1, 'job_id': 'fixture', 'action': 'build', 'resume': True,
                    'runtime_build_id': 'new', 'transfers': {'records/files/failure.txt': 12},
                    'resume_constraints': {'schema': 1, 'from_build_id': 'old', 'to_build_id': 'new',
                                           'phase_order': list(PHASES), 'unstarted_stages': ['patch:log-repairs'],
                                           'unfinished_stages': ['patch:camera']}}
        self.state = {'schema': 2, 'job_id': 'fixture', 'action': 'build', 'status': 'failed',
                      'phase_order': list(PHASES), 'stages': {'patch:camera': {'status': 'failed', 'attempt': 1}},
                      'transfers': {}}

    def check(self, job=None, state=None):
        validate(job or self.job, state or self.state, PHASES)

    def test_stopped_camera_retries_without_mutating_ledger(self):
        self.job['transfers'] = {}
        for status in ('failed', 'cancelled', 'interrupted'):
            self.state['stages']['patch:camera']['status'] = status
            before = copy.deepcopy(self.state)
            self.check()
            self.assertEqual(self.state, before)
        del self.state['stages']['patch:camera']
        self.check()

    def test_diagnostic_exports_are_allowed(self):
        self.check()

    def test_real_disk_later_phase_rejected_even_with_no_host_image(self):
        self.state['stages']['patch:xiaomi-camera'] = {'status': 'failed'}
        with self.assertRaises(ValueError): self.check()

    def test_completed_camera_and_unstarted_requirement_rejected(self):
        for changed in ({'patch:camera': {'status': 'succeeded'}}, {'patch:log-repairs': {'status': 'failed'}}):
            self.state['stages'] = changed
            with self.assertRaises(ValueError): self.check()

    def test_unknown_running_or_packed_state_rejected(self):
        for field in ('unknown-patch', 'running', 'pack', 'packed', 'cleanup', 'released'):
            state = copy.deepcopy(self.state)
            if field == 'unknown-patch': state['stages']['patch:invented'] = {'status': 'failed'}
            if field == 'running': state['stages']['patch:scheduler'] = {'status': 'running'}
            if field == 'pack': state['stages']['pack:system'] = {'status': 'failed'}
            if field == 'packed': state['packed'] = {'system': {'exit_code': 0}}
            if field == 'cleanup': state['stages']['cleanup'] = {'status': 'failed'}
            if field == 'released': state['temporary_data_released'] = True
            with self.assertRaises(ValueError, msg=field): self.check(state=state)

    def test_stale_image_ack_rejected_in_either_ledger(self):
        for ledger in (self.job, self.state):
            ledger['transfers'] = {'out/images/system.img': {'bytes': 42}}
            with self.assertRaises(ValueError): self.check()
            ledger['transfers'] = {}

    def test_changed_phase_order_identity_and_malformed_constraints_rejected(self):
        for field in ('target', 'resume', 'order', 'constraint', 'unknown-checkpoint'):
            job = copy.deepcopy(self.job)
            if field == 'target': job['runtime_build_id'] = 'different'
            if field == 'resume': job['resume'] = False
            if field == 'order': job['resume_constraints']['phase_order'] = list(reversed(PHASES))
            if field == 'constraint': job['resume_constraints'] = {}
            if field == 'unknown-checkpoint': job['resume_constraints']['unfinished_stages'] = ['patch:invented']
            with self.assertRaises(ValueError, msg=field): self.check(job=job)

    def test_no_constraint_preserves_same_version_resume(self):
        self.job['resume_constraints'] = None
        self.state['stages']['patch:xiaomi-camera'] = {'status': 'running'}
        self.check()

    def test_stopped_diagnostic_upgrade_has_no_patch_order(self):
        self.job['action'] = self.state['action'] = 'diagnose'
        self.state.pop('phase_order')
        self.state['stages'] = {'diagnose': {'status': 'failed'}}
        self.check()

    def policy_checkpoint(self):
        self.job['resume_constraints'].update(unstarted_stages=[], unfinished_stages=['patch:policy'])
        self.state['stages'] = {'patch:' + name: {'status': 'succeeded', 'attempt': 1}
                                for name in PHASES[:-1]}
        self.state['stages']['patch:policy'] = {'status': 'failed', 'attempt': 1}

    def test_final_policy_upgrade_preserves_all_nineteen_completed_patches(self):
        self.policy_checkpoint()
        before = copy.deepcopy(self.state)
        self.check()
        self.assertEqual(self.state, before)

    def test_final_policy_upgrade_rejects_successful_or_active_policy(self):
        self.policy_checkpoint()
        for status in ('succeeded', 'running'):
            self.state['stages']['patch:policy']['status'] = status
            with self.assertRaises(ValueError): self.check()

    def test_final_policy_upgrade_rejects_every_pack_and_host_ack(self):
        self.policy_checkpoint()
        for part in ('system', 'system_ext', 'product', 'vendor', 'odm'):
            state = copy.deepcopy(self.state)
            state['stages']['pack:' + part] = {'status': 'failed'}
            with self.assertRaises(ValueError): self.check(state=state)
            job = copy.deepcopy(self.job)
            job['transfers']['out/images/' + part + '.img'] = 42
            with self.assertRaises(ValueError): self.check(job=job)

    def test_final_policy_upgrade_rejects_packed_released_or_cleanup_state(self):
        self.policy_checkpoint()
        for field in ('packed', 'released', 'cleanup', 'guest-image-ack'):
            state = copy.deepcopy(self.state)
            if field == 'packed': state['packed'] = {'system': {'exit_code': 0}}
            if field == 'released': state['temporary_data_released'] = True
            if field == 'cleanup': state['stages']['cleanup'] = {'status': 'failed'}
            if field == 'guest-image-ack': state['transfers'] = {'out/images/system.img': {'bytes': 42, 'host_status': 200}}
            with self.assertRaises(ValueError): self.check(state=state)


if __name__ == '__main__':
    paths = sys.argv[1:]
    for path in paths:
        helpers = load_helpers(path)
        validate = helpers['validate_resume_constraints']
        if PORT.is_dir():
            assert helpers['framework_phase_order'](PORT) == PHASES
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RecoveryGuard))
        if not result.wasSuccessful(): raise SystemExit(1)
        print(str(path) + ': guarded upgrades verified against the actual worker helpers')
