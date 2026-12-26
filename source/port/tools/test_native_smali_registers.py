"""Register-frame and renamed-label regressions for native Smali patchers."""
from pathlib import Path
import importlib.util
import re
import sys
import unittest

PORT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PORT / "tools"))
import native_smali as n


def module(name, relative):
    spec = importlib.util.spec_from_file_location(name, PORT / relative)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


SLIDER = module("slider_register_test", "features/oplus_mi_haptics/patch_slider_preview.py")
FOD = module("fod_register_test", "features/oplus_fod_native/patch.py")
HAPTIC = module("haptic_register_test", "features/oplus_mi_haptics/patch_runtime.py")


def slider(count=4, directive="locals", label="different_guard"):
    owner = "Lcom/android/settings/sound/HapticSeekBarPreference;"
    declaration = count if directive == "locals" else count + 1
    receiver = "p0" if count < 15 else "v1"
    copy = "" if count < 15 else "    move-object/from16 v1, p0\n"
    return f""".class public {owner}
.super Ljava/lang/Object;
.method private performHaptic()V
    .{directive} {declaration}
    .line 899
{copy}    iget-boolean v0, {receiver}, {owner}->mIsHapticVideoPlaying:Z
    if-eqz v0, :{label}
    return-void
    :{label}
    const-string v0, "mesh_normal"
    const-string v1, "mesh_light"
    return-void
.end method
"""


class RegisterTests(unittest.TestCase):
    def test_wide_types_and_absolute_aliases(self):
        body = """.method public f(JLjava/lang/String;[DZ)V
    .registers 8
    .param p1, "p0 v8"
    .annotation runtime Ltest;
        value = "p0 v99"
    .end annotation
    move v0, p5
    move-object v1, v6
    invoke-static/range {v0 .. v7}, Ltest;->go()V
    return-void
.end method
"""
        after, scratch = n.reserve_locals(body, 3)
        self.assertEqual(scratch, ["v8", "v9", "v10"])
        self.assertEqual(n.register_layout(after)["total"], 17)
        self.assertIn("move-wide v3, p1", after)
        self.assertIn("move v0, v7", after)
        self.assertIn("invoke-static/range {v0 .. v7}", after)
        self.assertIn('.param p1, "p0 v8"', after)
        self.assertIn('value = "p0 v99"', after)

    def test_repeated_allocation_prologue_order(self):
        body = """.method public f(I)V
    .locals 1
    move v0, p1
    return-void
.end method
"""
        first, _ = n.reserve_locals(body, 1)
        second, _ = n.reserve_locals(first, 2)
        self.assertEqual(second.count(n._SHADOW_START), 2)
        injected = n.prepend(second, "    # injected-here\n    nop")
        self.assertGreater(injected.index("# injected-here"),
                           injected.rindex(n._SHADOW_END))
        self.assertIn("move v0, v2", injected)

    def test_high_parameters_keep_low_original_indices(self):
        body = """.method public f(I)V
    .locals 14
    invoke-static {v0, p0, p1}, Ltest;->call(ILjava/lang/Object;I)V
    return-void
.end method
"""
        after, scratch = n.reserve_locals(body, 3)
        self.assertEqual(scratch, ["v16", "v17", "v18"])
        self.assertIn("invoke-static {v0, v14, v15}", after)
        self.assertIn("move-object/from16 v14, p0", after)

    def test_out_of_bounds_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "outside"):
            n.reserve_locals(".method public f()V\n    .locals 1\n    move v0, v9\n    return-void\n.end method", 1)

    def test_unique_label(self):
        self.assertEqual(n.unique_label(":mine\n:mine_1\n", "mine"), ":mine_2")


class PatchTests(unittest.TestCase):
    def test_slider_register_directives_labels_and_idempotence(self):
        for count in (2, 3, 4, 15, 24):
            for directive in ("locals", "registers"):
                source = slider(count, directive, "guard_relocated_91")
                result = SLIDER.patch_class(source)
                self.assertNotIn('"mesh_normal"', result)
                self.assertIn("invoke-direct/range", result)
                self.assertIn(":guard_relocated_91", result)
                self.assertEqual(SLIDER.patch_class(result), result)
                method = n.one(n.methods(result, "performHaptic()V"), "method").group()
                scratch = "v" + str(count + 1)
                self.assertIn("move-result " + scratch, method)
                self.assertEqual(n.register_layout(method)["locals"], count + 2)

    def test_slider_guard_mismatch_stops(self):
        with self.assertRaisesRegex(RuntimeError, "video guard"):
            SLIDER.patch_class(slider().replace("mIsHapticVideoPlaying:Z", "other:Z"))

    def test_fod_preserves_live_v3(self):
        body = """.method public run()V
    .locals 5
    const/4 v3, 0x7
    const-string v0, "mShowRunnable"
    iget-object v1, p0, Lowner;->x:Lcom/miui/keyguard/biometrics/fod/MiuiGxzwQuickOpenView;
    invoke-virtual {v1}, LView;->addViewToWindow()V
    invoke-static {v3}, Ltest;->value(I)V
    return-void
.end method
"""
        result = FOD.patch_quick_body(body)
        self.assertIn("move-result v6", result)
        self.assertNotIn("move-result v3", result)
        self.assertIn("invoke-static {v3}", result)
        self.assertEqual(FOD.patch_quick_body(result), result)

    def test_authentication_register_renaming(self):
        body = """.method public dealCallback(I)V
    .registers 8
    monitor-enter p0
    :try_start_x
    iput v4, p0, Lcom/miui/keyguard/biometrics/fod/MiuiGxzwManager;->mGxzwUnlockMode:I
    :try_end_x
    .catchall {:try_start_x .. :try_end_x} :handler
    monitor-exit p0
    return-void
    :handler
    move-exception v2
    monitor-exit p0
    throw v2
.end method
"""
        result = HAPTIC.authenticated(body)
        self.assertIn("const/16 v9, 0x67", result)
        self.assertLess(result.index("monitor-exit v6"), result.index(HAPTIC.AUTH_MARKER))
        self.assertEqual(HAPTIC.authenticated(result), result)

    def test_scene_high_registers_use_range(self):
        body = """.method public extExtHapticFeedback(IILjava/lang/String;ILandroid/os/Handler;)V
    .locals 20
    return-void
.end method
"""
        result = HAPTIC.patch_scene_body(body)
        self.assertIn("invoke-static/range {v26 .. v30}", result)
        self.assertEqual(HAPTIC.patch_scene_body(result), result)

    def test_legacy_low_register_snippet_fails_before_emission(self):
        body = ".method public f(I)V\n    .locals 0\n    return-void\n.end method"
        with self.assertRaisesRegex(RuntimeError, "low scratch"):
            HAPTIC.inject(body, ":marker", "    const/4 v0, 0x1\n    :marker")


if __name__ == "__main__":
    unittest.main()
