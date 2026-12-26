"""Guard locator/replay regression over caller-supplied original smali evidence.

Run with python -B test_guard_replay.py --source /path/to/original-selected/disassembled.
The source remains read-only. Small fixtures live only in a temporary directory;
no APK decoding, compilation, signing, device access or digests are performed.
"""
import argparse
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import patch_guard as guard


SOURCE = None


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob('*') if p.is_file()}


class GuardReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if SOURCE is None:
            raise unittest.SkipTest('--source original smali evidence is required')
        cls.original = {}
        for p in SOURCE.rglob('*.smali'):
            parts = p.relative_to(SOURCE).parts
            first = parts[0]
            if first == 'classes.dex':
                first = 'smali'
            elif first.startswith('classes') and first.endswith('.dex'):
                first = 'smali_' + first[:-4]
            if not first.startswith('smali'):
                raise ValueError('Expected smali or classes*.dex directory: ' + str(p))
            cls.original[Path(first, *parts[1:])] = p.read_bytes()
        if not cls.original:
            raise ValueError('No original smali evidence')

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='guard-replay-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'apktool.yml').write_text('version: 3.0.3\n', encoding='utf-8')
        for rel, data in self.original.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)

    def apply_once(self):
        result = guard.apply(self.root)
        self.assertEqual(len(result['changes']), 11)
        self.assertTrue(result['changed'])
        return json.loads((self.root / guard.STATE).read_text(encoding='utf-8'))

    def write_state(self, state):
        (self.root / guard.STATE).write_text(json.dumps(state), encoding='utf-8')

    def refuses_without_writes(self, message=None):
        before = snapshot(self.root)
        with self.assertRaisesRegex(RuntimeError, message or 'Guard patch precondition'):
            guard.apply(self.root)
        self.assertEqual(snapshot(self.root), before)

    def inventory_duplicate(self, state):
        rec = next(r for r in state['records'] if r['id'] == 'inventory_enumerate')
        source = next(data.decode('utf-8') for data in self.original.values()
                      if '.class' in data.decode('utf-8') and rec['class'] in data.decode('utf-8').split('.super')[0])
        source = source.replace(rec['class'], 'LReplayDuplicateInventory;')
        duplicate = self.root / 'smali_classes9/ReplayDuplicateInventory.smali'
        duplicate.parent.mkdir(exist_ok=True)
        duplicate.write_text(source, encoding='utf-8')

    def test_01_repeat_executes_all_six_locators_and_writes_nothing(self):
        state = self.apply_once()
        before = snapshot(self.root)
        functions = ('patch_ai', 'patch_feedback', 'patch_inventory', 'patch_scan', 'patch_device', 'patch_remote')
        from contextlib import ExitStack
        with ExitStack() as stack:
            spies = [stack.enter_context(patch.object(guard, name, wraps=getattr(guard, name))) for name in functions]
            result = guard.apply(self.root)
        self.assertTrue(result['already_patched'])
        self.assertEqual([spy.call_count for spy in spies], [1] * 6)
        self.assertEqual(snapshot(self.root), before)
        self.assertTrue(all('before' in r and 'after' in r for r in state['records']))

    def test_02_new_multidex_ambiguity_on_replay_is_refused(self):
        state = self.apply_once()
        self.inventory_duplicate(state)
        self.refuses_without_writes('app inventory enumerate: expected one, got 2')

    def test_03_zero_candidate_on_replay_is_refused(self):
        self.apply_once()
        p = guard.Patch(self.root)
        pending = p.find('pending', proto='()Ljava/util/List;', strings=('parseOrDrop(Ljava/io/File;)Lcom/miui/guardprovider/sdk/android/report/ReportStore$PendingReport;',))
        pending.file.path.write_text(pending.file.original.replace('parseOrDrop', 'unreviewedRead'), encoding='utf-8')
        self.refuses_without_writes('safety witness changed|scan pending store: expected one, got 0')

    def test_04_tampered_output_is_refused(self):
        state = self.apply_once()
        rec = next(r for r in state['records'] if r['id'] == 'inventory_enumerate')
        path = self.root / rec['file']
        path.write_text(path.read_text(encoding='utf-8').replace(rec['after'], rec['after'].replace('return-object v0', 'return-object p0')), encoding='utf-8')
        self.refuses_without_writes('patched body differs')

    def test_05_original_evidence_tamper_is_refused(self):
        state = self.apply_once()
        rec = next(r for r in state['records'] if r['id'] == 'inventory_enumerate')
        rec['before'] = rec['before'].replace('getUnSystemAppList error,', 'new collector')
        self.write_state(state)
        self.refuses_without_writes('app inventory enumerate: expected one, got 0')

    def test_06_legacy_state_is_refused(self):
        state = self.apply_once()
        state['version'] = 3
        self.write_state(state)
        self.refuses_without_writes('rebuild from the original APK')

    def test_07_duplicate_state_method_is_refused(self):
        state = self.apply_once()
        state['records'][-1] = state['records'][0]
        self.write_state(state)
        self.refuses_without_writes('duplicate saved target')

    def test_08_state_change_tamper_is_refused(self):
        state = self.apply_once()
        state['changes'][0]['notes'] = 'unreviewed claim'
        self.write_state(state)
        self.refuses_without_writes('saved state differs from full Guard semantic plan')

    def test_09_internal_obfuscation_and_dex_move_first_application_and_replay(self):
        seed = guard.Patch(self.root)
        method = seed.find('inventory', strings=('AntiDefraudAppManager', 'getUnSystemAppList error,'),
                           calls=('Landroid/content/pm/PackageManager;->getInstalledPackages(I)Ljava/util/List;',))
        old = method.file.cls
        renamed = 'Lreview/RelocatedInventory;'
        for p in self.root.rglob('*.smali'):
            content = p.read_text(encoding='utf-8')
            p.write_text(content.replace(old, renamed), encoding='utf-8')
        dest = self.root / 'smali_classes8/review/RelocatedInventory.smali'
        dest.parent.mkdir(parents=True)
        shutil.move(str(method.file.path), dest)
        result = guard.apply(self.root)
        self.assertIn('classes8.dex', result['changed_entries'])
        before = snapshot(self.root)
        self.assertTrue(guard.apply(self.root)['already_patched'])
        self.assertEqual(snapshot(self.root), before)

    def test_10_unknown_state_and_missing_evidence_are_refused(self):
        self.apply_once()
        self.write_state([])
        self.refuses_without_writes('unsupported saved state')
        # Restore only this fixture from its original input to create valid state.
        (self.root / guard.STATE).unlink()
        for rel, data in self.original.items():
            (self.root / rel).write_bytes(data)
        state = self.apply_once()
        del state['records'][0]['before']
        self.write_state(state)
        self.refuses_without_writes('malformed saved target')

    def test_11_existing_release_method_output_is_unchanged(self):
        state = self.apply_once()
        evidence = Path(__file__).parent / 'evidence/guard/states/.guard-cloud-patch-state.json'
        previous = json.loads(evidence.read_text(encoding='utf-8'))
        # Debug/source metadata differs between original APK disassembly and the
        # old decode, so compare the full executable/directive assertions.
        self.assertEqual([(r['id'], r['exact']) for r in state['records']],
                         [(r['id'], r['exact']) for r in previous['records']])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    args, unittest_args = parser.parse_known_args()
    SOURCE = args.source.resolve(strict=True)
    unittest.main(argv=[__file__, *unittest_args], verbosity=2)
