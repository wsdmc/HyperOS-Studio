#!/usr/bin/env python3
"""Behavioral fixtures derived from the actual input; no fixed class names."""
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
MODULE = Path(sys.argv.pop(1))
ACTUAL = Path(sys.argv.pop(1))
spec = importlib.util.spec_from_file_location("bootguard_patch", MODULE)
patcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patcher)
_, source_report = patcher.analyze(ACTUAL)
needed = {row["path"] for row in source_report["targets"]}
period_id = next(row["method"] for row in source_report["targets"] if row["role"] == "kill_period")
for path in ACTUAL.glob("smali*/**/*.smali"):
    text = path.read_text()
    if (period_id in text and ".super Landroid/app/Service;" in text) or any(
            patcher.descriptor(text) == target.split("->")[0]
            for target in source_report["termination_targets_preserved"]):
        needed.add(path.relative_to(ACTUAL).as_posix())


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="downloadguard-test-", dir=MODULE.parents[3])
        self.session = Path(self.temp.name)
        self.decoded = self.session / "decoded"
        for relative in sorted(needed | {"AndroidManifest.xml", "apktool.yml"}):
            target = self.decoded / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ACTUAL / relative, target)
        self.addCleanup(self.temp.cleanup)
        _, self.input_report = patcher.analyze(self.decoded)
        for row in self.input_report["targets"]:
            path = self.decoded / row["path"]
            text = path.read_text()
            body = next(match.group() for match in patcher.METHOD.finditer(text)
                        if patcher.signature(match.group()) == row["method"].split("->")[1])
            if row["role"] == "timeout_setter":
                parameter = 0 if " static " in body.splitlines()[0] else 1
                original, _ = patcher.original_body(body, f"    const-wide/16 p{parameter}, -0x1\n")
            else:
                original, _ = patcher.original_body(body, patcher.PREFIXES[row["role"]])
            path.write_text(text.replace(body, original, 1))

    def target(self, role):
        row = next(r for r in self.input_report["targets"] if r["role"] == role)
        return self.decoded / row["path"]

    def test_repeat_and_only_owned_methods(self):
        before = {p: p.read_bytes() for p in self.decoded.glob("smali*/**/*.smali")}
        first = patcher.patch(self.session, self.session / "first")
        self.assertEqual(first["status"], "patched")
        second = patcher.patch(self.session, self.session / "second")
        self.assertEqual(second["changed_files"], [])
        changed = [p for p, data in before.items() if p.read_bytes() != data]
        self.assertEqual(len(changed), 2)
        roles = {r["method"] for r in first["targets"]}
        for p in changed:
            old = {patcher.signature(m.group()): m.group()
                   for m in patcher.METHOD.finditer(before[p].decode())}
            new = {patcher.signature(m.group()): m.group()
                   for m in patcher.METHOD.finditer(p.read_text())}
            self.assertEqual(set(old), set(new))
            for signature in old:
                if patcher.descriptor(p.read_text()) + "->" + signature not in roles:
                    self.assertEqual(old[signature], new[signature])

    def test_obfuscation_and_dex_relocation(self):
        mapping = {}
        for n, row in enumerate(self.input_report["targets"]):
            owner, method = row["method"].split("->")
            mapping.setdefault(owner, "Lnewrom/p" + str(n) + ";")
            mapping[method] = "renamed" + str(n) + method[method.index("("):]
        for path in self.decoded.glob("smali*/**/*.smali"):
            text = path.read_text()
            for old, new in mapping.items():
                text = text.replace(old, new)
            path.write_text(text)
        (self.decoded / "smali").rename(self.decoded / "smali_classes4")
        result = patcher.patch(self.session, self.session / "renamed")
        self.assertIn("classes4.dex", result["changed_entries"])
        self.assertEqual(len(result["targets"]), 4)

    def test_key_drift_rejected_without_any_write(self):
        p = self.target("timeout_getter")
        p.write_text(p.read_text().replace('"boot_kill_timeout"', '"boot_kill_v2"'))
        before = p.read_bytes()
        with self.assertRaises((ValueError, RuntimeError)):
            patcher.patch(self.session, self.session / "drift")
        self.assertEqual(before, p.read_bytes())
        self.assertFalse((self.session / "changed.entries").exists())

    def test_ambiguous_owner_rejected(self):
        p = self.target("timeout_getter")
        owner = patcher.descriptor(p.read_text())
        extra = p.with_name("Ambiguous.smali")
        extra.write_text(p.read_text().replace(owner, "Lambiguous/Preferences;"))
        with self.assertRaises((ValueError, RuntimeError)):
            patcher.patch(self.session, self.session / "ambiguous")
        self.assertFalse((self.session / "changed.entries").exists())

    def test_modified_injected_guard_rejected(self):
        patcher.patch(self.session, self.session / "first")
        p = self.target("kill_period")
        text = p.read_text()
        needle = "    const/4 v0, 0x0\n    return v0\n"
        self.assertEqual(text.count(needle), 1)
        p.write_text(text.replace(needle, "    const/4 v0, 0x1\n    return v0\n", 1))
        with self.assertRaises((ValueError, RuntimeError)):
            patcher.patch(self.session, self.session / "altered")

    def test_multi_key_accessor_rejected(self):
        p = self.target("timeout_getter")
        text = p.read_text()
        text = text.replace('    const-string v0, "boot_kill_timeout"',
                            '    const-string v0, "another_cloud_key"\n'
                            '    const-string v0, "boot_kill_timeout"')
        p.write_text(text)
        with self.assertRaises((ValueError, RuntimeError)):
            patcher.patch(self.session, self.session / "multi-key")

    def test_duplicate_class_rejected(self):
        p = self.target("kill_period")
        p.with_name("Duplicate.smali").write_bytes(p.read_bytes())
        with self.assertRaises((ValueError, RuntimeError)):
            patcher.patch(self.session, self.session / "duplicate")


unittest.main(verbosity=2)
