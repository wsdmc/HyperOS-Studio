#!/usr/bin/env python3
"""Current APK and adversarial layout tests; no ROM or device writes."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

import default_refresh as patch

CURRENT = Path(sys.argv.pop(1)).read_text(encoding="utf-8") if len(sys.argv) > 1 else ""


def execute_helper(stored, fail_namespace=None):
    """Interpret the emitted Settings calls/branches against a fake provider."""
    values = dict(stored)
    registers = {"p0": "context"}
    lines = [line.strip() for line in patch.helper_body().splitlines()
             if line.strip() and not line.strip().startswith(".")]
    labels = {line: index for index, line in enumerate(lines) if line.startswith(":")}
    result = None
    pc = 0
    for _ in range(100):
        line = lines[pc]
        pc += 1
        if line == "return-void":
            return values
        if line.startswith(":"):
            continue
        if line.startswith("invoke-"):
            regs, target = patch.invoke(line)
            args = [registers[reg] for reg in regs]
            if "->getContentResolver()" in target:
                result = "resolver"
            elif "->getString(" in target:
                namespace = target.split("$")[1].split(";")[0]
                result = values.get((namespace, args[1]))
            elif "->putInt(" in target:
                namespace = target.split("$")[1].split(";")[0]
                result = namespace != fail_namespace
                if result:
                    values[(namespace, args[1])] = args[2]
            else:
                raise AssertionError("Unexpected API " + target)
        elif line.startswith("move-result"):
            registers[line.split()[1]] = result
        elif line.startswith("const-string"):
            reg, value = line.split(" ", 1)[1].split(", ", 1)
            registers[reg] = value[1:-1]
        elif line.startswith("const/"):
            reg, value = line.split(" ", 1)[1].split(", ", 1)
            registers[reg] = int(value, 0)
        elif line.startswith(("if-nez", "if-eqz")):
            opcode, operands = line.split(" ", 1)
            reg, label = operands.split(", ")
            zero = registers[reg] is None or registers[reg] is False or registers[reg] == 0
            if (opcode == "if-eqz" and zero) or (opcode == "if-nez" and not zero):
                pc = labels[label]
        else:
            raise AssertionError("Unexpected instruction " + line)
    raise AssertionError("Helper did not terminate")


class DefaultRefreshTests(unittest.TestCase):
    def test_fresh_defaults(self):
        self.assertEqual(execute_helper({}), {
            ("System", "is_smart_fps"): 0,
            ("System", "user_refresh_rate"): 120,
            ("Secure", "user_refresh_rate"): 120,
        })

    def test_every_existing_choice_preserved(self):
        for namespace, key in (("System", "is_smart_fps"), ("System", "user_refresh_rate"),
                               ("Secure", "user_refresh_rate")):
            for value in (0, 1, 60, 90, 120, -1, "", "unknown"):
                with self.subTest(namespace=namespace, key=key, value=value):
                    initial = {(namespace, key): str(value)}
                    self.assertEqual(execute_helper(initial), initial)

    def test_second_boot_preserved(self):
        first = execute_helper({})
        # getString returns strings even for integer records.
        stored = {key: str(value) for key, value in first.items()}
        self.assertEqual(execute_helper(stored), stored)

    def test_failed_rate_write_does_not_select_manual(self):
        for namespace in ("System", "Secure"):
            self.assertNotIn(("System", "is_smart_fps"), execute_helper({}, namespace))

    def test_current_apk_idempotence(self):
        self.assertTrue(CURRENT)
        output = patch.patch_text(CURRENT)
        self.assertNotEqual(CURRENT, output)
        self.assertEqual(patch.patch_text(output), output)
        original_method = next(m for m in patch.METHOD.finditer(CURRENT)
                               if '"user_refresh_rate"' in m.group() and "PRE_BOOT_COMPLETED" in m.group())
        # The existing native migration is retained verbatim around one new call.
        updated_method = next(m for m in patch.METHOD.finditer(output)
                              if '"user_refresh_rate"' in m.group() and "PRE_BOOT_COMPLETED" in m.group())
        restored = re.sub(r"    invoke-static/range[^\n]+->" + re.escape(patch.HELPER) + r"\n\n", "", updated_method.group())
        self.assertEqual(restored, original_method.group())

    def test_class_method_fields_and_labels_can_change(self):
        renamed = CURRENT.replace("Lcom/android/settings/MiuiSettingsReceiver;", "Lfuture/a/b;")
        renamed = renamed.replace("lambda$onReceive$6", "b").replace("SCREEN_DEFAULT_FPS", "a")
        renamed = re.sub(r":cond_([0-9a-f]+)", r":future_\1", renamed)
        self.assertIn("Lfuture/a/b;->" + patch.HELPER, patch.patch_text(renamed))

    def test_register_renumbering(self):
        def shift(match):
            return "v" + str(int(match[1]) + 2)
        renamed = re.sub(r"\bv([0-4])\b", shift, CURRENT)
        # Only migration register flow is examined; no original registers change.
        self.assertIn(patch.HELPER, patch.patch_text(renamed))

    def test_moved_dex_and_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = root / "smali_classes17" / "future" / "receiver.smali"
            current.parent.mkdir(parents=True)
            current.write_text(CURRENT, encoding="utf-8")
            self.assertEqual(patch.patch_decoded(root), "classes17.dex")
            self.assertEqual(patch.patch_decoded(root), "")

    def test_ambiguous_receiver_rejected_without_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for dex in ("smali", "smali_classes2"):
                path = root / dex / "receiver.smali"
                path.parent.mkdir()
                path.write_text(CURRENT, encoding="utf-8")
            with self.assertRaises(ValueError):
                patch.patch_decoded(root)
            self.assertEqual((root / "smali/receiver.smali").read_text(encoding="utf-8"), CURRENT)

    def test_missing_receiver_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                patch.patch_decoded(Path(directory))

    def test_changed_migration_rejected(self):
        for old, new in ((" *** user_refresh_rate = -1 *** ", "changed diagnostic"),
                         ('"user_refresh_rate"', '"renamed_rate"'),
                         (patch.SECURE + patch.PUT, patch.SYSTEM + patch.PUT)):
            if old.startswith(" ***"):
                # Diagnostics may change without changing semantics.
                self.assertIn(patch.HELPER, patch.patch_text(CURRENT.replace(old, new)))
            else:
                with self.assertRaises(ValueError):
                    patch.patch_text(CURRENT.replace(old, new))

    def test_partial_or_modified_patch_rejected(self):
        output = patch.patch_text(CURRENT)
        with self.assertRaises(ValueError):
            patch.patch_text(output.replace("const/16 v2, 0x78", "const/16 v2, 0x3c"))
        with self.assertRaises(ValueError):
            patch.patch_text(output[:output.rindex(".method private static " + patch.HELPER)])

    def test_reassembled_helper_labels_and_jumbo(self):
        output = patch.patch_text(CURRENT)
        output = output.replace(":op13_refresh_done", ":cond_e7").replace("const-string ", "const-string/jumbo ")
        self.assertEqual(patch.patch_text(output), output)

    def test_helper_branch_destination_cannot_move(self):
        output = patch.patch_text(CURRENT)
        output = output.replace("    :op13_refresh_done\n", "")
        output = output.replace('    const-string v1, "is_smart_fps"',
                                '    :op13_refresh_done\n    const-string v1, "is_smart_fps"', 1)
        with self.assertRaises(ValueError):
            patch.patch_text(output)

    def test_xml_local_edit_and_idempotence(self):
        xml = ('<?xml version="1.0"?><features><!-- keep -->\n'
               '<bool name="support_smart_fps">true</bool>\n'
               '<integer-array name="fpsList"><item>60</item><item>120</item></integer-array>\n'
               '<integer name="defaultFps">60</integer>\n</features>')
        updated = patch.patch_xml(xml)
        self.assertIn('<!-- keep -->', updated)
        self.assertIn('<bool name="support_smart_fps">true</bool>', updated)
        self.assertIn('<integer name="defaultFps">120</integer>', updated)
        self.assertEqual(updated, patch.patch_xml(updated))

    def test_invalid_xml_or_rates_rejected(self):
        for rates in ('<item>60</item>', '<item>120</item><item>165</item>',
                      '<item>120</item><item>120</item>'):
            with self.assertRaises(ValueError):
                patch.patch_xml('<features><integer-array name="fpsList">' + rates + '</integer-array></features>')
        with self.assertRaises(ValueError):
            patch.patch_xml('<features><integer-array name="fpsList"><item>120</item></integer-array>'
                            '<integer name="defaultFps">60</integer><integer name="defaultFps">60</integer></features>')


if __name__ == "__main__":
    unittest.main()
