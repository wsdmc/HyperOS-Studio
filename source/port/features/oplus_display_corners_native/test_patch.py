from pathlib import Path
import tempfile
import unittest
import patch as corners


class RadiusTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.make("source", "hardware.changed.package",
                                '<dimen name="rounded_corner_radius">133.0px</dimen>')
        self.framework = self.make(
            "framework", "android",
            '<dimen name="rounded_corner_radius">0dp</dimen>'
            '<dimen name="rounded_corner_radius_top">0dp</dimen>'
            '<dimen name="rounded_corner_radius_bottom">0dp</dimen>'
            '<array name="config_displayUniqueIdArray"/>', framework=True)
        self.target = self.make(
            "target", "target.changed.package",
            "".join('<dimen name="' + x + '">172px</dimen>' for x in corners.RADII) +
            '<dimen name="unrelated">41dp</dimen>')

    def make(self, name, package, xml, framework=False):
        root = self.root / name
        (root / "res/values").mkdir(parents=True)
        (root / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="' +
            package + '">' + ("" if framework else
            '<overlay android:targetPackage="android" android:isStatic="true"/>') + '</manifest>')
        (root / "res/values/dimensions_renamed.xml").write_text("<resources>" + xml + "</resources>")
        return root

    def run_patch(self):
        return corners.patch(self.source, self.framework, self.target, self.root / "report")

    def test_fallback_three_names_and_idempotence(self):
        report = self.run_patch()
        self.assertTrue(report["changed"])
        self.assertEqual([x["after"] for x in report["changes"]], ["133.0px"] * 3)
        target = self.target / "res/values/dimensions_renamed.xml"
        before = target.read_bytes()
        self.assertIn(b'<dimen name="unrelated">41dp</dimen>', before)
        self.assertFalse(self.run_patch()["changed"])
        self.assertEqual(before, target.read_bytes())

    def test_distinct_source_top_bottom_are_preserved(self):
        path = self.source / "res/values/dimensions_renamed.xml"
        path.write_text(path.read_text().replace("</resources>",
            '<dimen name="rounded_corner_radius_top">140px</dimen>'
            '<dimen name="rounded_corner_radius_bottom">145px</dimen></resources>'))
        self.assertEqual([x["after"] for x in self.run_patch()["changes"]],
                         ["133.0px", "140px", "145px"])

    def test_ambiguous_or_qualified_target_fails_before_write(self):
        before = (self.target / "res/values/dimensions_renamed.xml").read_bytes()
        extra = self.target / "res/values-xxhdpi"
        extra.mkdir()
        (extra / "dimens.xml").write_text(
            '<resources><dimen name="rounded_corner_radius_top">123px</dimen></resources>')
        with self.assertRaisesRegex(ValueError, "Expected one"):
            self.run_patch()
        self.assertEqual(before, (self.target / "res/values/dimensions_renamed.xml").read_bytes())

    def test_nonzero_dp_is_not_guessed(self):
        path = self.source / "res/values/dimensions_renamed.xml"
        path.write_text(path.read_text().replace("133.0px", "33.25dp"))
        with self.assertRaisesRegex(ValueError, "must be px"):
            self.run_patch()

    def test_per_panel_source_requires_explicit_adaptation(self):
        path = self.framework / "res/values/dimensions_renamed.xml"
        path.write_text(path.read_text().replace(
            '<array name="config_displayUniqueIdArray"/>',
            '<string-array name="config_displayUniqueIdArray"><item>local:123</item></string-array>'))
        with self.assertRaisesRegex(ValueError, "per-display"):
            self.run_patch()

    def test_wrong_target_identity_rejected(self):
        path = self.target / "AndroidManifest.xml"
        path.write_text(path.read_text().replace('targetPackage="android"', 'targetPackage="oplus"'))
        with self.assertRaisesRegex(ValueError, "target android"):
            self.run_patch()

    def test_nonzero_adjustment_rejected(self):
        path = self.source / "res/values/dimensions_renamed.xml"
        path.write_text(path.read_text().replace("</resources>",
            '<dimen name="rounded_corner_radius_adjustment">5px</dimen></resources>'))
        with self.assertRaisesRegex(ValueError, "adjustment"):
            self.run_patch()


if __name__ == "__main__":
    unittest.main()
