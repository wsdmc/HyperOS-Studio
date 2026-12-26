from pathlib import Path
import unittest
from policy_merge import merge_stages

class StageOrderTest(unittest.TestCase):
    def plan(self, refs=False, camera=False, native=False):
        return merge_stages(Path('/sources'), Path('/current-delta'), include_references=refs, camera_installed=camera, native_policy=native)
    def test_native_precedes_reference_context_validation(self):
        p=self.plan(True,True,True)
        self.assertEqual([x[0] for x in p],['00-current-native','01-xiaomi-release','02-c16-hyperos4','03-dna-origin','04-camera-rule','05-companion-rule','06-runtime-delta'])
        self.assertEqual(p[0][1:],p[-1][1:])
    def test_camera_pass_also_needs_native_types_first(self):
        self.assertEqual([x[0] for x in self.plan(False,True,True)],['00-current-native','04-camera-rule','06-runtime-delta'])
    def test_no_intermediate_validation_requires_no_bootstrap(self):
        self.assertEqual([x[0] for x in self.plan(False,False,True)],['06-runtime-delta'])
    def test_no_native_input_preserves_reference_order(self):
        self.assertEqual(self.plan(True,False,False)[0][0],'01-xiaomi-release')
    def test_runtime_delta_always_replayed_after_references(self):
        for refs in (False,True):
            for cam in (False,True):
                for native in (False,True):
                    self.assertEqual(self.plan(refs,cam,native)[-1][0],'06-runtime-delta')

if __name__=='__main__':unittest.main()
