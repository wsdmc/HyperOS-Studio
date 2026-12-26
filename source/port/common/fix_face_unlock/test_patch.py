"""Verify source-derived face transformations across compiler layout changes."""
from pathlib import Path
import importlib.util
import re
import tempfile
import sys
import unittest
ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("face_patch", Path(__file__).with_name("patch.py"))
PATCH = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(PATCH)
SOURCE = ROOT / "devices/oneplus13/session_evidence/feedback-delivery-pipeline-20261104/native/carriers/Settings/session/decoded"


def current_original():
    outer, callback = PATCH.locate(SOURCE)
    ot, cb = outer.read_text(), callback.read_text()
    cb, n = re.subn(r"\n    if-eqz p1, :face_enroll_finish_complete\n.*?\n    :face_enroll_finish_complete\n",
                   "\n", cb, count=1, flags=re.S)
    assert n == 1
    cb, n = re.subn(r"\n    invoke-static \{p1\}, [^\n]*fgetmCurrentEnrollAnimationStep[^\n]*\n.*?\n    :face_enroll_finish_initialized\n",
                   "\n", cb, count=1, flags=re.S)
    assert n == 1
    ot, n = re.subn(r"    const/16 v2, 0x13\s+invoke-direct \{p0, v2\}, [^\n]*->updateFaceHelpInfo\(I\)V\n",
                   "", ot, count=1)
    assert n == 1
    return ot.replace("0x40400000    # 3.0f", "0x40000000    # 2.0f"), cb


class FaceContracts(unittest.TestCase):
    def test_current_old_patch_is_idempotent(self):
        outer, callback = PATCH.locate(SOURCE)
        ot, cb = outer.read_text(), callback.read_text()
        self.assertEqual(PATCH.transform(ot, cb), (ot, cb, "already_patched"))

    def test_current_original_rebuild_and_idempotence(self):
        ot, cb, state = PATCH.transform(*current_original())
        self.assertEqual(state, "patched")
        self.assertEqual(PATCH.transform(ot, cb), (ot, cb, "already_patched"))
        self.assertIn("->op13Progress(I)Z", cb)

    def test_synthetic_register_label_and_debug_changes(self):
        ot, cb = current_original()
        old_callback = PATCH.OUTER[:-1] + "$9;"
        new_callback = PATCH.OUTER[:-1] + "$47;"
        ot = ot.replace("$$ExternalSyntheticLambda6;", "$$ExternalSyntheticLambda72;")
        cb = cb.replace(old_callback, new_callback).replace("$9$1;", "$47$1;")
        def shift(body):
            body = re.sub(r"\bv(\d+)\b", lambda m: "v" + str(int(m[1]) + 3), body)
            body = re.sub(r"\.locals (\d+)", lambda m: ".locals " + str(int(m[1]) + 3), body)
            return body
        cb = PATCH.edit_method(cb, "onEnrollmentProgress(I)V", shift)
        for sig in ("startEnrollFace()V", "initProgressView()V"):
            ot = PATCH.edit_method(ot, sig, shift)
        ot, cb = [re.sub(r"\.line \d+", ".line 9000", s).replace(":cond_", ":different_") for s in (ot, cb)]
        result = PATCH.transform(ot, cb)
        self.assertEqual(result[2], "patched")
        self.assertEqual(PATCH.transform(*result[:2])[2], "already_patched")

    def test_missing_or_changed_semantics_are_rejected(self):
        ot, cb = current_original()
        with self.assertRaises(RuntimeError):
            PATCH.transform(ot.replace("->runOnFaceUnlockWorkerThread(", "->otherWorker("), cb)
        with self.assertRaises(RuntimeError):
            PATCH.transform(ot.replace("0x40000000    # 2.0f", "0x40800000"), cb)

    def test_source_locator_follows_callback_number_and_dex(self):
        ot, cb = current_original()
        cb = cb.replace(PATCH.OUTER[:-1] + "$9;", PATCH.OUTER[:-1] + "$47;")
        with tempfile.TemporaryDirectory() as tmp:
            decoded = Path(tmp)
            base = decoded / "smali_classes29/com/android/settings/faceunlock"
            base.mkdir(parents=True)
            (base / (PATCH.OUTER[1:-1].rsplit("/", 1)[1] + ".smali")).write_text(ot)
            (base / "renamed_callback.smali").write_text(cb)
            self.assertEqual(PATCH.locate(decoded)[1].name, "renamed_callback.smali")


if __name__ == "__main__":
    unittest.main()
