"""Focused regression fixture: changed obfuscation, DEX moves and fail-closed."""
from pathlib import Path
import tempfile
import unittest

from patch import patch

ENUM = """.class public final enum Lzz/q$Mode;
.super Ljava/lang/Enum;
.field public static final enum NONE:Lzz/q$Mode;
.field public static final enum TZ:Lzz/q$Mode;
.method static constructor <clinit>()V
    .locals 2
    const-string v0, "NONE"
    const-string v1, "TZ"
    return-void
.end method
"""

SELECTOR = """.class public Lzz/q;
.super Ljava/lang/Object;
.field private static alternate:Lzz/q$Mode;
.method public static remapped()Lzz/q$Mode;
    .registers 4
    .line 117
    sget v2, Landroid/os/Build$VERSION;->SDK_INT:I
    const/16 v3, 0x1d
    if-lt v2, v3, :renamed_branch
    sget-object v3, Lzz/q$Mode;->TZ:Lzz/q$Mode;
    return-object v3
    :renamed_branch
    sget-object v2, Lzz/q;->alternate:Lzz/q$Mode;
    return-object v2
.end method

.method public static untouched()Z
    .locals 1
    const/4 v0, 0x1
    return v0
.end method
"""

UNION = """.class public Lrenamed/a;
.super Ljava/lang/Object;
.method public logOnly()V
    .locals 1
    const-string v0, "mDeviceCredentialManagerNoTZ.updateDeviceCredential did nothing. "
    const-string v0, "Device credential never update to null. "
    return-void
.end method
.method public alsoRenamed()V
    .locals 4
    invoke-static {}, Lzz/q;->remapped()Lzz/q$Mode;
    move-result-object v0
    sget-object v1, Lzz/q$Mode;->TZ:Lzz/q$Mode;
    const/4 v2, 0x0
    const/4 v3, 0x1
    if-ne v0, v1, :done
    :done
    return-void
.end method
"""

SERVICE = """.class public Lrenamed/b;
.super Ljava/lang/Object;
.method public supportedRenamed()Z
    .locals 2
    const-string v0, "SecurityDeviceCredentialService"
    const-string v0, "isThisDeviceSupported START&END "
    invoke-static {}, Lzz/q;->remapped()Lzz/q$Mode;
    move-result-object v0
    sget-object v1, Lzz/q$Mode;->TZ:Lzz/q$Mode;
    if-ne v0, v1, :no
    const/4 v0, 0x1
    return v0
    :no
    const/4 v0, 0x0
    return v0
.end method
"""


class SemanticPatchTests(unittest.TestCase):
    def fixture(self, root):
        session = root / "session"
        files = {
            "smali_classes9/zz/q.smali": SELECTOR,
            "smali_classes2/zz/q$Mode.smali": ENUM,
            "smali/renamed/a.smali": UNION,
            "smali_classes7/renamed/b.smali": SERVICE,
        }
        for rel, text in files.items():
            target = session / "decoded" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        return session

    def test_renamed_moved_and_idempotent(self):
        with tempfile.TemporaryDirectory(prefix="finddevice-notz-fixture-") as temporary:
            root = Path(temporary)
            session = self.fixture(root)
            target = session / "decoded/smali_classes9/zz/q.smali"
            report = patch(session, root / "report")
            after = target.read_text()
            self.assertEqual(report["selector"], "Lzz/q;->remapped()Lzz/q$Mode;")
            self.assertEqual(report["entry"], "classes9.dex")
            self.assertEqual((session / "changed.entries").read_text(), "classes9.dex\n")
            self.assertIn("sget-object v0, Lzz/q$Mode;->NONE:Lzz/q$Mode;", after)
            self.assertNotIn("SDK_INT", after)
            self.assertEqual(after[after.index(".method public static untouched"):],
                             SELECTOR[SELECTOR.index(".method public static untouched"):])
            repeated = patch(session, root / "repeat")
            self.assertFalse(repeated["changed"])
            self.assertEqual(after, target.read_text())

    def test_ambiguous_selector_refuses_before_write(self):
        with tempfile.TemporaryDirectory(prefix="finddevice-notz-fixture-") as temporary:
            root = Path(temporary)
            session = self.fixture(root)
            decoded = session / "decoded"
            second = decoded / "smali_classes3/other"
            second.mkdir(parents=True)
            (second / "q.smali").write_text(SELECTOR.replace("Lzz/q;", "Lother/q;").replace("Lzz/q$Mode;", "Lother/q$Mode;"))
            (second / "q$Mode.smali").write_text(ENUM.replace("Lzz/q$Mode;", "Lother/q$Mode;"))
            (second / "a.smali").write_text(UNION.replace("Lrenamed/a;", "Lother/a;").replace("Lzz/q;", "Lother/q;").replace("Lzz/q$Mode;", "Lother/q$Mode;"))
            (second / "b.smali").write_text(SERVICE.replace("Lrenamed/b;", "Lother/b;").replace("Lzz/q;", "Lother/q;").replace("Lzz/q$Mode;", "Lother/q$Mode;"))
            with self.assertRaisesRegex(RuntimeError, "expected one, got 2"):
                patch(session, root / "report")
            self.assertEqual((decoded / "smali_classes9/zz/q.smali").read_text(), SELECTOR)
            self.assertFalse((session / "changed.entries").exists())
            self.assertFalse((root / "report").exists())

    def test_changed_gate_or_missing_union_refuses(self):
        variants = [
            ("smali_classes9/zz/q.smali", SELECTOR.replace("0x1d", "0x1e")),
            ("smali_classes9/zz/q.smali", SELECTOR.replace("if-lt", "if-gt")),
            ("smali/renamed/a.smali", UNION.replace("mDeviceCredentialManagerNoTZ.updateDeviceCredential did nothing. ", "unrelated")),
            ("smali_classes7/renamed/b.smali", SERVICE.replace("if-ne v0, v1", "if-ne v0, v0")),
        ]
        for rel, replacement in variants:
            with self.subTest(rel=rel, replacement=replacement), tempfile.TemporaryDirectory(prefix="finddevice-notz-fixture-") as temporary:
                root = Path(temporary)
                session = self.fixture(root)
                target = session / "decoded" / rel
                target.write_text(replacement)
                with self.assertRaises(RuntimeError):
                    patch(session, root / "report")
                self.assertEqual(target.read_text(), replacement)
                self.assertFalse((session / "changed.entries").exists())


if __name__ == "__main__":
    unittest.main()
