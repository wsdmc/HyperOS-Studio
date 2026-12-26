"""Current getHal service ordering, semantic drift rejection and idempotence."""
from pathlib import Path
import argparse
import importlib.util
import re
import sys
import unittest

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('haptic_service_instance_patch', Path(__file__).with_name('patch_runtime.py'))
patcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patcher)
parser = argparse.ArgumentParser()
parser.add_argument('current_class', type=Path)
args, test_args = parser.parse_known_args()
BODY = patcher.one(patcher.methods(args.current_class.read_text(encoding='utf-8'),
    'getHal()Landroid/hardware/vibrator/IVibrator;'), 'current getHal').group()
ACTUAL = '"android.hardware.vibrator.IVibrator/default"'
LEGACY = '"android.hardware.vibrator.IVibrator/vibratorfeature"'

class ServiceInstanceTests(unittest.TestCase):
    def swapped(self):
        return BODY.replace(ACTUAL, '"swap-service"').replace(LEGACY, ACTUAL).replace('"swap-service"', LEGACY)

    def test_actual_order_and_idempotence(self):
        changed = patcher.service_instance(BODY)
        self.assertEqual(changed.count(ACTUAL), 2)
        self.assertNotIn(LEGACY, changed)
        self.assertEqual(patcher.service_instance(changed), changed)
        self.assertEqual(changed, BODY.replace(LEGACY, ACTUAL).replace('waiting for vibratorfeature hal', 'waiting for default vibrator hal'))

    def test_reverse_known_order_and_idempotence(self):
        changed = patcher.service_instance(self.swapped())
        self.assertEqual(changed.count(ACTUAL), 2)
        self.assertEqual(patcher.service_instance(changed), changed)

    def test_unknown_service_name_rejected(self):
        for original in (ACTUAL, LEGACY):
            with self.subTest(original=original), self.assertRaises(RuntimeError):
                patcher.service_instance(BODY.replace(original, '"android.hardware.vibrator.IVibrator/unknown"'))

    def test_selection_branch_drift_rejected(self):
        changed = BODY.replace('if-lt ', 'if-ge ', 1)
        self.assertNotEqual(changed, BODY)
        with self.assertRaises(RuntimeError):
            patcher.service_instance(changed)

    def test_lookup_argument_drift_rejected(self):
        wait = 'Landroid/os/ServiceManager;->waitForService(Ljava/lang/String;)Landroid/os/IBinder;'
        pattern = r'(invoke-static(?:/range)? \{)([vp]\d+)([^\n]*\}, ' + re.escape(wait) + ')'
        changed, count = re.subn(pattern, lambda m: m[1] + ('v15' if m[2] != 'v15' else 'v14') + m[3], BODY, count=1)
        self.assertEqual(count, 1)
        with self.assertRaises(RuntimeError):
            patcher.service_instance(changed)

    def test_binder_conversion_drift_rejected(self):
        changed = BODY.replace('IVibrator$Stub;->asInterface', 'IVibrator$Stub;->unknownConversion', 1)
        self.assertNotEqual(changed, BODY)
        with self.assertRaises(RuntimeError):
            patcher.service_instance(changed)

    def test_label_line_and_jumbo_variants_remain_recognized(self):
        changed = re.sub(r'(?<![\w/;]):(\w+)', lambda m: ':review_' + m[1], BODY)
        changed = re.sub(r'(?m)^\s*\.line \d+\s*$', '    .line 99999', changed)
        changed = changed.replace('const-string ', 'const-string/jumbo ')
        after = patcher.service_instance(changed)
        self.assertEqual(after.count(ACTUAL), 2)
        self.assertEqual(patcher.service_instance(after), after)

if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *test_args], verbosity=2)
