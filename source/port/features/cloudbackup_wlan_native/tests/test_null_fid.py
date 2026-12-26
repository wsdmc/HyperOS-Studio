"""Control-flow and OTA matching checks; no account or device access."""
from pathlib import Path
import importlib.util
import re
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1] / "patch.py"
spec = importlib.util.spec_from_file_location("cloudbackup_patch", MODULE)
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)

INFO = "Lrenamed/info;"
ERROR = "Lrenamed/info$Unavailable;"
FID = INFO + "->fid7()Ljava/lang/String;"
MAC = INFO + "->mac9()Ljava/lang/String;"
CAP = INFO + "->cap2()Z"
SELECTOR = """.method private static token17()Ljava/lang/String;
    .locals 2
    .line 1
    sget v0, Landroid/os/Build$VERSION;->SDK_INT:I
    const/16 v1, 0x1d
    if-lt v0, v1, :legacy_4
    invoke-static {}, """ + CAP + """
    move-result v0
    if-eqz v0, :legacy_4
    .line 3
    invoke-static {}, """ + FID + """

    .line 4
    move-result-object v0
    return-object v0
    :legacy_4
    invoke-static {}, """ + MAC + """
    move-result-object v0
    return-object v0
.end method"""
INFO_TEXT = """.class public """ + INFO + """
.super Ljava/lang/Object;
.method public static fid7()Ljava/lang/String;
    .locals 2
    const-string v0, "Unknown Error: null fid returned"
    const-string v1, "getSecurityDeviceId exception: "
    new-instance v1, """ + ERROR + """
    invoke-direct {v1, v0}, """ + ERROR + """-><init>(Ljava/lang/String;)V
    throw v1
.end method
.method public static mac9()Ljava/lang/String;
    .locals 1
    const-string v0, "MAC is unknown."
    return-object v0
.end method
.method public static cap2()Z
    .locals 1
    const-string v0, "isThisDeviceSupported exception: "
    const/4 v0, 0x0
    return v0
.end method
"""
CACHED_TOKEN = """.method private static cached(Landroid/content/Context;)Ljava/lang/String;
    .locals 1
    invoke-interface {p0}, Landroid/content/SharedPreferences;->getString()Ljava/lang/String;
    move-result-object v0
    if-nez v0, :existing
    invoke-static {}, Lrenamed/tokens;->token17()Ljava/lang/String;
    move-result-object v0
    :existing
    return-object v0
.end method
"""


class NullFidTests(unittest.TestCase):
    def changed(self, source=SELECTOR):
        return patch.add_null_fid_fallback(source, FID, MAC, CAP, ERROR)

    def test_only_fid_lookup_is_caught(self):
        changed = self.changed()
        start = changed.index("    :rom_cloud_null_fid_start\n")
        end = changed.index("    :rom_cloud_null_fid_end\n")
        caught = changed[start:end]
        self.assertIn(FID, caught)
        self.assertNotIn(CAP, caught)
        self.assertNotIn(MAC, caught)
        self.assertIn(".catch " + ERROR, changed)
        self.assertNotIn(".catch Ljava/lang/Throwable;", changed)

    def test_exact_null_messages_other_errors_rethrow_same_object(self):
        changed = self.changed()
        handler = changed[changed.index("    :rom_cloud_null_fid_catch\n"):]
        exception = re.search(r"move-exception (v[0-9]+)", handler)[1]
        self.assertIn("{" + exception + " .. " + exception + "}, Ljava/lang/Throwable;->getMessage()", handler)
        self.assertEqual(handler.count("Ljava/lang/String;->equals(Ljava/lang/Object;)Z"), 2)
        self.assertEqual(
            re.findall(r'const-string/jumbo v[0-9]+, "([^"]+)"', handler)[:2],
            list(patch.NULL_FID_MESSAGES),
        )
        self.assertIn("    throw " + exception + "\n    :rom_cloud_null_fid_mac", handler)
        self.assertNotIn("contains(", handler)
        self.assertIn("goto/32 :rom_cloud_fid_resume", handler)
        self.assertIn(MAC, handler)

    def test_idempotent_and_register_directive_variant(self):
        for source in (SELECTOR, SELECTOR.replace(".locals 2", ".registers 2")):
            changed = self.changed(source)
            self.assertEqual(self.changed(changed), changed)
            self.assertIn(source.splitlines()[1].replace("2", "5"), changed)

    def test_decoded_labels_jumbo_and_goto_are_idempotent(self):
        changed = self.changed()
        labels = list(dict.fromkeys(re.findall(r":[A-Za-z_][A-Za-z0-9_]*", changed)))
        for index, label in enumerate(sorted(labels, key=len, reverse=True)):
            changed = changed.replace(label, ":decoded_" + str(index))
        changed = changed.replace("const-string/jumbo", "const-string").replace("goto/32", "goto")
        self.assertEqual(self.changed(changed), changed)

    def test_changed_handler_rejects_wrong_exception_and_resume(self):
        changed = self.changed()
        error = re.search(r"move-exception (v[0-9]+)", changed)[1]
        for broken in (
            changed.replace("throw " + error, "throw v0"),
            changed.replace("goto/32 :rom_cloud_fid_resume", "goto/32 :legacy_4"),
            changed.replace("Unknown Error: null fid returned", "another error"),
        ):
            with self.subTest(broken=broken):
                with self.assertRaises(RuntimeError):
                    self.changed(broken)

    def test_new_control_flow_is_preserved(self):
        for source in (
            SELECTOR.replace("if-eqz v0", "if-nez v0"),
            SELECTOR.replace("return-object v0", "const/4 v0, 0x0\n    return-object v0", 1),
            SELECTOR.replace("0x1d", "0x1e").replace(":legacy_4", ":renamed_19"),
            re.sub(r"\bv([01])\b", lambda m: "v" + str(17 + int(m[1])), SELECTOR.replace(".locals 2", ".registers 20")),
        ):
            with self.subTest(source=source):
                changed = self.changed(source)
                self.assertEqual(self.changed(changed), changed)
                # SDK/capability gating still occurs before the protected FID call.
                prefix = source[:source.index("    invoke-static {}, " + FID)]
                for line in prefix.splitlines()[2:]:
                    self.assertIn(line, changed)

    def test_rejects_missing_or_duplicate_calls_partial_markers_and_overlap(self):
        for source in (
            SELECTOR.replace(FID, "Lwrong;->missing()Ljava/lang/String;"),
            SELECTOR.replace("    return-object v0", "    invoke-static {}, " + CAP + "\n    return-object v0", 1),
            SELECTOR + "\n:rom_cloud_null_fid_catch",
            SELECTOR.replace("    invoke-static {}, " + FID, "    :try_start\n    invoke-static {}, " + FID)
            .replace("    return-object v0", "    :try_end\n    .catch Ljava/lang/Exception; {:try_start .. :try_end} :old_handler\n    return-object v0",1),
        ):
            with self.subTest(source=source):
                with self.assertRaises(RuntimeError):
                    self.changed(source)

    def test_semantic_method_renames_dex_relocation_and_token_untouched(self):
        with tempfile.TemporaryDirectory(prefix="cloud-null-fid-") as directory:
            decoded = Path(directory)
            info = decoded / "smali_classes7/renamed/info.smali"
            token = decoded / "smali_classes11/renamed/tokens.smali"
            info.parent.mkdir(parents=True)
            token.parent.mkdir(parents=True)
            info.write_text(INFO_TEXT)
            original = (
                '.class public Lrenamed/tokens;\n.super Ljava/lang/Object;\n'
                '.field private static key:Ljava/lang/String; = "device_token_v2"\n'
                + SELECTOR + "\n" + CACHED_TOKEN
            )
            token.write_text(original)
            path, before, after = patch.plan_null_fid_fallback(decoded, info, INFO_TEXT)
            self.assertEqual(path, token)
            self.assertEqual(before, original)
            self.assertIn(CACHED_TOKEN, after)
            self.assertEqual(token.read_text(), original)  # plan does not mutate
            self.assertEqual(info.read_text(), INFO_TEXT)
            token.write_text(after)
            self.assertEqual(patch.plan_null_fid_fallback(decoded, info, INFO_TEXT)[2], after)
            duplicate = token.with_name("duplicate.smali")
            duplicate.write_text(original)
            with self.assertRaisesRegex(RuntimeError, "expected one, got 2"):
                patch.plan_null_fid_fallback(decoded, info, INFO_TEXT)


if __name__ == "__main__":
    unittest.main()
