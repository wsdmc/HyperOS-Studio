#!/usr/bin/env python3
"""Unit tests for DexKit-style dynamic CneApp patcher (stock + R8-obfuscated + high-register + idempotency)."""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("patch_cne_tracker", Path(__file__).with_name("patch_cne_tracker.py"))
MOD = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MOD)

OBFUSCATED_SMALI = """.class final La/b/x$z;
.super Ljava/lang/Object;

.field private a:Landroid/net/ConnectivityManager;
.field private b:Landroid/net/ConnectivityManager$NetworkCallback;
.field private c:I

.method public constructor <init>()V
    .locals 0
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    return-void
.end method

.method final a(Landroid/net/NetworkRequest;)V
    .locals 3

    iget-object v0, p0, La/b/x$z;->a:Landroid/net/ConnectivityManager;
    iget-object v1, p0, La/b/x$z;->b:Landroid/net/ConnectivityManager$NetworkCallback;
    :try_start_0
    invoke-virtual {v0, p1, v1}, Landroid/net/ConnectivityManager;->requestNetwork(Landroid/net/NetworkRequest;Landroid/net/ConnectivityManager$NetworkCallback;)V
    :try_end_0
    .catch Ljava/lang/SecurityException; {:try_start_0 .. :try_end_0} :catch_0
    return-void
    :catch_0
    move-exception v2
    return-void
.end method

.method final b()V
    .locals 3

    const/4 v2, 0x0
    iput v2, p0, La/b/x$z;->c:I
    iget-object v0, p0, La/b/x$z;->a:Landroid/net/ConnectivityManager;
    iget-object v1, p0, La/b/x$z;->b:Landroid/net/ConnectivityManager$NetworkCallback;
    invoke-virtual {v0, v1}, Landroid/net/ConnectivityManager;->unregisterNetworkCallback(Landroid/net/ConnectivityManager$NetworkCallback;)V
    return-void
.end method
"""

HIGH_REG_SMALI = """.class public Lq/w/e;
.super Ljava/lang/Object;

.field private m:Landroid/net/ConnectivityManager;
.field private n:Landroid/net/ConnectivityManager$NetworkCallback;

.method public r(Landroid/net/NetworkRequest;Landroid/os/Handler;)V
    .locals 18

    iget-object v0, p0, Lq/w/e;->m:Landroid/net/ConnectivityManager;
    iget-object v1, p0, Lq/w/e;->n:Landroid/net/ConnectivityManager$NetworkCallback;
    invoke-virtual {v0, p1, v1, p2}, Landroid/net/ConnectivityManager;->requestNetwork(Landroid/net/NetworkRequest;Landroid/net/ConnectivityManager$NetworkCallback;Landroid/os/Handler;)V
    return-void
.end method

.method public u()V
    .locals 18

    iget-object v0, p0, Lq/w/e;->m:Landroid/net/ConnectivityManager;
    iget-object v1, p0, Lq/w/e;->n:Landroid/net/ConnectivityManager$NetworkCallback;
    invoke-virtual {v0, v1}, Landroid/net/ConnectivityManager;->unregisterNetworkCallback(Landroid/net/ConnectivityManager$NetworkCallback;)V
    return-void
.end method
"""


class CneDynamicPatchTests(unittest.TestCase):
    def test_r8_obfuscated_dex2_discovery_and_idempotency(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f = root / "smali_classes2/a/b/x$z.smali"
            f.parent.mkdir(parents=True)
            f.write_text(OBFUSCATED_SMALI, encoding="utf-8")

            res1 = MOD.run_on_target("patch", root)
            self.assertEqual(res1["status"], "patched")
            self.assertEqual(res1["matched_classes"], 1)
            patched_txt = f.read_text(encoding="utf-8")
            # Surrounding logic (iput v2, p0, La/b/x$z;->c:I) preserved!
            self.assertIn("iput v2, p0, La/b/x$z;->c:I", patched_txt)
            self.assertIn("La/b/x$z;->op13MarkCallbackRegistered()V", patched_txt)
            self.assertIn("La/b/x$z;->op13SafeUnregisterCallback(", patched_txt)

            # Second pass is byte-identical already_patched
            res2 = MOD.run_on_target("patch", root)
            self.assertEqual(res2["status"], "already_patched")
            self.assertEqual(patched_txt, f.read_text(encoding="utf-8"))

    def test_high_register_method_staging(self):
        updated, state, info = MOD.patch_tracker_smali(HIGH_REG_SMALI)
        self.assertEqual(state, "patched")
        self.assertEqual(info["request_sites"], 1)
        self.assertEqual(info["unregister_sites"], 1)
        self.assertIn(".locals 21", updated)
        self.assertIn("invoke-direct/range {v18 .. v20}, Lq/w/e;->op13SafeUnregisterCallback(", updated)
        updated2, state2, _ = MOD.patch_tracker_smali(updated)
        self.assertEqual(state2, "already_patched")
        self.assertEqual(updated, updated2)


if __name__ == "__main__":
    unittest.main()
