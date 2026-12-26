"""Contract tests using the caller's current decoded services, without editing it."""
from pathlib import Path
import argparse
import json
import re
import tempfile
import unittest

import patch_native_abis as patcher


STOCK = ""


def edit_target(stock, transform):
    method = patcher.one((m for m in patcher.METHOD.finditer(stock)
                          if m.group().splitlines()[0].endswith(patcher.SIGNATURE)), "method")
    return stock[:method.start()] + transform(method.group()) + stock[method.end():]


def simulate_baksmali(text):
    text = re.sub(r"(?m)^[ \t]*#[^\n]*(?:\n|$)", "", text)
    text = re.sub(r"(?m)[ \t]+#[^\n]*$", "", text)
    labels = list(dict.fromkeys(re.findall(r"(?m)^[ \t]*(:[A-Za-z0-9_$.-]+)[ \t]*$", text)))
    renames = {label: f":roundtrip_{index}" for index, label in enumerate(labels)}
    return re.sub(r":[A-Za-z0-9_$.-]+", lambda m: renames.get(m[0], m[0]), text)


class NativeAbiTests(unittest.TestCase):
    def test_current_method_apply_repeat_rollback(self):
        candidate, state = patcher.transform_text(STOCK)
        self.assertEqual(state, "applied")
        repeat, state = patcher.transform_text(candidate)
        self.assertEqual((repeat, state), (candidate, "already-patched"))
        original, state = patcher.transform_text(candidate, True)
        self.assertEqual((original, state), (STOCK, "removed"))
        repeat, state = patcher.transform_text(original, True)
        self.assertEqual((repeat, state), (STOCK, "already-original"))

    def test_only_injection_changes_method(self):
        candidate, _ = patcher.transform_text(STOCK)
        self.assertEqual(patcher.transform_text(candidate, True)[0], STOCK)
        declarations = re.findall(r"(?m)^\s*\.(?:registers|locals)\s+\d+", STOCK)
        self.assertEqual(re.findall(r"(?m)^\s*\.(?:registers|locals)\s+\d+", candidate), declarations)

    def test_crlf_exact_reversal(self):
        stock = STOCK.replace("\r\n", "\n").replace("\n", "\r\n")
        candidate, _ = patcher.transform_text(stock)
        self.assertEqual(patcher.transform_text(candidate, True)[0], stock)
        self.assertNotIn("\n", candidate.replace("\r\n", ""))

    def test_register_renumbering(self):
        method = patcher.one((m for m in patcher.METHOD.finditer(STOCK)
                              if m.group().splitlines()[0].endswith(patcher.SIGNATURE)), "method").group()
        remapped = re.sub(r"\bv([0-5])\b", lambda m: "v" + str((int(m[1]) + 2) % 6), method)
        candidate, state = patcher.transform_method(remapped)
        self.assertEqual(state, "applied")
        self.assertEqual(patcher.transform_method(candidate, True)[0], remapped)

    def test_registers_declaration_supported(self):
        method = patcher.one((m for m in patcher.METHOD.finditer(STOCK)
                              if m.group().splitlines()[0].endswith(patcher.SIGNATURE)), "method").group()
        method = re.sub(r"\.locals 6\b", ".registers 7", method)
        candidate, _ = patcher.transform_method(method)
        self.assertEqual(patcher.transform_method(candidate, True)[0], method)

    def test_dynamic_labels(self):
        stock = STOCK.replace(":cond_0", ":ota_native_skip")
        candidate, _ = patcher.transform_text(stock)
        self.assertIn("if-nez v4, :ota_native_skip", candidate)
        self.assertEqual(patcher.transform_text(candidate, True)[0], stock)

    def test_injection_label_collision(self):
        stock = STOCK.replace(":cond_0", ":op13_tango_native_abi")
        candidate, _ = patcher.transform_text(stock)
        self.assertIn("    :op13_tango_native_abi_1\n", candidate)
        self.assertEqual(patcher.transform_text(candidate, True)[0], stock)

    def test_const_string_jumbo(self):
        candidate, _ = patcher.transform_text(STOCK)
        self.assertIn('const-string/jumbo v4, "ro.vendor.mi_fake_32bit_support"', candidate)

    def test_baksmali_roundtrip_repeat_and_rollback(self):
        candidate, _ = patcher.transform_text(STOCK)
        roundtrip = simulate_baksmali(candidate)
        repeat, state = patcher.transform_text(roundtrip)
        self.assertEqual((repeat, state), (roundtrip, "already-patched"))
        original, state = patcher.transform_text(roundtrip, True)
        self.assertEqual(state, "removed")
        self.assertNotIn(patcher.PROPERTY, original)
        patcher.inspect_stock(patcher.one((m.group() for m in patcher.METHOD.finditer(original)
                                          if m.group().splitlines()[0].endswith(patcher.SIGNATURE)), "method"))
        self.assertEqual(patcher.transform_text(original, True), (original, "already-original"))

    def test_roundtrip_tamper_rejects_rollback(self):
        candidate, _ = patcher.transform_text(STOCK)
        roundtrip = simulate_baksmali(candidate)
        roundtrip = roundtrip.replace('"ro.vendor.mi_fake_32bit_support"', '"ro.vendor.wrong"', 1)
        with self.assertRaises(patcher.PatchError):
            patcher.transform_text(roundtrip, True)

    def test_partial_markers_reject(self):
        candidate, _ = patcher.transform_text(STOCK)
        for marker in [patcher.BEGIN, patcher.END]:
            with self.subTest(marker=marker), self.assertRaises(patcher.PatchError):
                patcher.transform_text(candidate.replace(marker, "broken-marker"))

    def test_tampered_payload_rejects_both_modes(self):
        candidate, _ = patcher.transform_text(STOCK)
        modifications = [
            candidate.replace('"arm"', '"arm64"', 1),
            candidate.replace('"ro.vendor.mi_fake_32bit_support"', '"debug.fake32"', 1),
            candidate.replace("const/4 v5, 0x0", "const/4 v5, 0x1", 1),
            candidate.replace("if-nez v4, :cond_0", "if-eqz v4, :cond_0", 1),
            candidate.replace(patcher.END, patcher.END + "\n    return-object p0", 1),
        ]
        for index, bad in enumerate(modifications):
            for rollback in [False, True]:
                with self.subTest(index=index, rollback=rollback), self.assertRaises(patcher.PatchError):
                    patcher.transform_text(bad, rollback)

    def test_duplicate_method_reject(self):
        method = patcher.one((m for m in patcher.METHOD.finditer(STOCK)
                              if m.group().splitlines()[0].endswith(patcher.SIGNATURE)), "method").group()
        with self.assertRaises(patcher.PatchError):
            patcher.transform_text(STOCK + "\n" + method)

    def test_unknown_semantics_reject(self):
        changes = [
            STOCK.replace('"ro.dalvik.vm.isa."', '"ro.changed.vm.isa."', 1),
            STOCK.replace("if-eqz v4, :cond_0", "if-nez v4, :cond_0", 1),
            STOCK.replace("Ljava/util/List;->add(Ljava/lang/Object;)Z", "Ljava/util/List;->remove(Ljava/lang/Object;)Z", 1),
            edit_target(STOCK, lambda text: text.replace("new-instance v4, Ljava/lang/StringBuilder;", "new-instance v2, Ljava/lang/StringBuilder;", 1)),
        ]
        for index, bad in enumerate(changes):
            with self.subTest(index=index), self.assertRaises(patcher.PatchError):
                patcher.transform_text(bad)

    def test_extra_control_flow_entry_reject(self):
        stock = STOCK.replace('const-string/jumbo v5, "ro.dalvik.vm.isa."',
                              ':new_ota_entry\n    const-string/jumbo v5, "ro.dalvik.vm.isa."', 1)
        with self.assertRaises(patcher.PatchError):
            patcher.transform_text(stock)

    def test_high_registers_fail_closed(self):
        method = patcher.one((m for m in patcher.METHOD.finditer(STOCK)
                              if m.group().splitlines()[0].endswith(patcher.SIGNATURE)), "method").group()
        method = re.sub(r"\bv([0-5])\b", lambda m: "v" + str(int(m[1]) + 20), method)
        method = method.replace(".locals 6", ".locals 26")
        with self.assertRaises(patcher.PatchError):
            patcher.transform_method(method)

    def test_dex_location_and_no_repeat_write(self):
        root = Path(__file__).resolve().parent
        for dex in ["smali", "smali_classes3", "smali_classes10"]:
            with self.subTest(dex=dex), tempfile.TemporaryDirectory(dir=root, prefix="test-work-") as tmp:
                decoded = Path(tmp) / "decoded"
                target = decoded / dex / patcher.CLASS
                target.parent.mkdir(parents=True)
                target.write_bytes(STOCK.encode("utf-8"))
                record = Path(tmp) / "record.json"
                result = patcher.patch(decoded, record)
                entry = "classes.dex" if dex == "smali" else "classes" + dex.removeprefix("smali_classes") + ".dex"
                self.assertEqual(result["changed_entries"], [entry])
                before = target.stat().st_mtime_ns
                result = patcher.patch(decoded, record)
                self.assertEqual(result["changed_entries"], [])
                self.assertEqual(target.stat().st_mtime_ns, before)
                self.assertEqual(json.loads(record.read_text())["state"], "already-patched")
                patcher.patch(decoded, record, True)
                self.assertEqual(target.read_bytes(), STOCK.encode("utf-8"))

    def test_unknown_decode_no_mutation(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent, prefix="test-work-") as tmp:
            decoded = Path(tmp) / "decoded"
            target = decoded / "smali_classes3" / patcher.CLASS
            target.parent.mkdir(parents=True)
            bad = STOCK.replace('"ro.dalvik.vm.isa."', '"unknown.native.isa."', 1).encode()
            target.write_bytes(bad)
            record = Path(tmp) / "rejected.json"
            with self.assertRaises(patcher.PatchError):
                patcher.patch(decoded, record)
            self.assertEqual(target.read_bytes(), bad)
            self.assertFalse(record.exists())


def main():
    global STOCK
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock_smali", type=Path)
    args = parser.parse_args()
    STOCK = args.stock_smali.read_bytes().decode("utf-8")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeAbiTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())


if __name__ == "__main__":
    main()
