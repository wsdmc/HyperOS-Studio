#!/usr/bin/env python3
"""Semantic feature XML guards and real property-tool integration in temporary files."""
from pathlib import Path
import importlib.util
import os
import stat
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[1]
spec = importlib.util.spec_from_file_location("color_features", HERE / "patch_device_features.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
XML = (
    "<?xml version='1.0'?>\r\n<features>\r\n"
    "<!-- <bool name='support_simplified_colormode'>true</bool> -->\r\n"
    "<bool name='support_simplified_colormode'> true </bool>\r\n"
    "<integer name='screen_effect_supported'>7</integer>\r\n"
    "<bool name='support_hdr_enhance'>true</bool>\r\n</features>\r\n"
)
PROPS = "ro.vendor.colorpick_adjust=true\nro.vendor.all_modes.colorpick_adjust=true\n"


class ColorEntrypointTests(unittest.TestCase):
    def test_xml_exact_value_only_preserves_comments_crlf_mode_and_other_files(self):
        with tempfile.TemporaryDirectory(prefix="color-xml-") as temp:
            root = Path(temp)
            path = root / "source.xml"
            other = root / "other.xml"
            path.write_bytes(XML.encode())
            other.write_text("<untouched/>")
            path.chmod(0o640)
            result = module.patch(path, root / "report")
            expected = XML.replace("> true </bool>", "> false </bool>")
            self.assertEqual(path.read_bytes(), expected.encode())
            self.assertEqual(other.read_text(), "<untouched/>")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            self.assertTrue(result["changed"])
            self.assertFalse(module.patch(path, root / "report")["changed"])

    def test_xml_rejects_missing_duplicate_wrong_type_value_or_capabilities(self):
        bad = [
            XML.replace("screen_effect_supported", "missing"),
            XML.replace(">7</integer>", ">3</integer>"),
            XML.replace("> true </bool>", "> 1 </bool>"),
            XML.replace("<bool name='support_simplified_colormode'> true </bool>",
                        "<string name='support_simplified_colormode'>true</string>"),
            XML.replace("</features>", "<bool name='support_simplified_colormode'>false</bool></features>"),
        ]
        for source in bad:
            with self.subTest(source=source), self.assertRaises(ValueError):
                module.transform(source)

    def test_xml_rejects_symlink(self):
        with tempfile.TemporaryDirectory(prefix="color-link-") as temp:
            root = Path(temp)
            real = root / "real.xml"
            real.write_text(XML)
            link = root / "link.xml"
            link.symlink_to(real)
            with self.assertRaises(ValueError):
                module.patch(link, root / "report")

    def run_props(self, source, target="ro.keep=value\n"):
        with tempfile.TemporaryDirectory(prefix="color-props-") as temp:
            root = Path(temp)
            profile = root / "device.props"
            destination = root / "build.prop"
            if source is not None:
                profile.write_text(source)
            destination.write_text(target)
            destination.chmod(0o640)
            script = (
                'set -euo pipefail\n'
                'source "$1/tools/tools.sh"\n'
                'source "$2/color_properties.sh"\n'
                'install_displayfeature_color_props "$3" "$4"\n'
                'install_displayfeature_color_props "$3" "$4"\n'
            )
            result = subprocess.run(
                ["bash", "-c", script, "color-test", str(PORT), str(HERE),
                 str(profile), str(destination)], text=True, capture_output=True,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            )
            return result, destination.read_text(), stat.S_IMODE(destination.stat().st_mode)

    def test_properties_use_shared_tools_and_repeat_without_duplicates(self):
        result, after, mode = self.run_props(PROPS)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(after, "ro.keep=value\n" + PROPS)
        if os.name != "nt":
            self.assertEqual(mode, 0o640)

    def test_missing_profile_or_member_skips_only_properties(self):
        for source in (None, "# no entries\n", "ro.vendor.colorpick_adjust=true\n"):
            result, after, _ = self.run_props(source)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(after, "ro.keep=value\n")

    def test_properties_reject_duplicates_unknown_values_and_target_conflict(self):
        bad = [
            (PROPS + "ro.vendor.colorpick_adjust=true\n", "ro.keep=value\n"),
            (PROPS + "ro.other=true\n", "ro.keep=value\n"),
            (PROPS.replace("=true", "=false", 1), "ro.keep=value\n"),
            (PROPS.replace("=true", "=t r u e", 1), "ro.keep=value\n"),
            (PROPS, "ro.vendor.colorpick_adjust=false\n"),
            (PROPS, "ro.vendor.colorpick_adjust=true\nro.vendor.colorpick_adjust=true\n"),
        ]
        for source, target in bad:
            with self.subTest(source=source, target=target):
                result, after, _ = self.run_props(source, target)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(after, target)


if __name__ == "__main__":
    unittest.main()
