#!/usr/bin/env python3
"""Exercise preemption, migration and semantic discovery without Android writes."""
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / 'tools'))
import native_smali as native
import policy_entry as entry

BODY = '''.method public interceptKeyBeforeQueueing(Landroid/view/KeyEvent;I)I
    .locals 1
    const/4 v0, 0x1
    if-eqz p2, :exit
    invoke-virtual {p0, p1, p2}, Lsample/Base;->filtered(Landroid/view/KeyEvent;I)I
    move-result v0
    :exit
    return v0
.end method'''


class EntryTests(unittest.TestCase):
    def test_hook_precedes_rom_logic_and_repeat_is_stable(self):
        patched = entry.add_outer_intercept(BODY, native)
        self.assertLess(patched.index(entry.INTERCEPT), patched.index('->filtered'))
        self.assertEqual(patched, entry.add_outer_intercept(patched, native))
        stripped = entry.remove_base_intercept(patched, native)
        self.assertNotIn(entry.INTERCEPT, stripped)
        self.assertIn('->filtered', stripped)
        self.assertEqual(stripped, entry.remove_base_intercept(stripped, native))

    def test_wrong_event_or_non_consuming_guard_rejected(self):
        patched = entry.add_outer_intercept(BODY, native)
        for broken in (patched.replace('{p1 .. p1}', '{p2 .. p2}'),
                       patched.replace(', 0x0\n    return', ', 0x1\n    return'),
                       patched.replace('    # romcompat-register-shadow-start',
                                       '    const/4 v0, 0x0\n    # romcompat-register-shadow-start')):
            with self.assertRaises(RuntimeError):
                entry.remove_base_intercept(broken, native)

    def test_semantic_discovery_renamed_classes_and_changed_dex(self):
        with tempfile.TemporaryDirectory(prefix='slider-policy-entry-') as tmp:
            root = Path(tmp)
            services, miui = root / 'services', root / 'miui'
            base = services / 'smali_classes7/sample/Base.smali'
            base.parent.mkdir(parents=True)
            base.write_text('''.class public Lsample/Base;
.super Ljava/lang/Object;
.implements Lcom/android/server/policy/WindowManagerPolicy;
.field mCtx:Landroid/content/Context;
.method public init(Landroid/content/Context;)V
    .locals 0
    iput-object p1, p0, Lsample/Base;->mCtx:Landroid/content/Context;
    return-void
.end method
.method public systemReady()V
    .locals 0
    return-void
.end method
''' + BODY)
            middle = miui / 'smali_classes5/vendor/AbstractPolicy.smali'
            middle.parent.mkdir(parents=True)
            middle.write_text('''.class public abstract Lvendor/AbstractPolicy;
.super Lsample/Base;
''')
            outer = miui / 'smali_classes9/vendor/RenamedPolicy.smali'
            outer.parent.mkdir(parents=True)
            outer_text = '''.class public Lvendor/RenamedPolicy;
.super Lvendor/AbstractPolicy;
.method public systemReady()V
    .locals 0
    invoke-super {p0}, Lvendor/AbstractPolicy;->systemReady()V
    return-void
.end method
''' + BODY
            outer.write_text(outer_text)
            contract = entry.discover(miui, services, native)
            self.assertEqual(contract['owner'], 'Lvendor/RenamedPolicy;')
            self.assertEqual(contract['context_field'], 'mCtx')
            self.assertEqual(len(contract['hierarchy']), 3)
            # A lifecycle gate before super would make initialization uncertain.
            outer.write_text(outer_text.replace('    invoke-super', '    return-void\n    invoke-super'))
            with self.assertRaises(RuntimeError):
                entry.discover(miui, services, native)


if __name__ == '__main__':
    unittest.main()
