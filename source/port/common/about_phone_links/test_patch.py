"""Use extracted official card methods to check relocation and update failures."""
from pathlib import Path
import json
import os
import re
import tempfile
import unittest

import patch


class AboutPhoneLinksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        decoded = Path(os.environ["ABOUT_PHONE_TEST_DECODED"])
        cls.stock = {}
        for role, suffix in (("author", "MiuiGuaranteeCard.smali"), ("group", "MiuiDeviceBenefitsCard.smali")):
            paths = list(decoded.glob("smali*/**/" + suffix))
            if len(paths) != 1:
                raise ValueError("Expected one official test source for " + role)
            cls.stock[role] = paths[0].read_text()
        cls.values = {"author_title": "作者", "author_summary": "酷安@下北沢最速傳說",
                      "author_url": "https://www.coolapk.com/u/24655132",
                      "group_title": "点击加入交流群", "group_url": "https://qm.qq.com/q/h5tchWooFO"}

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="about-phone-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.session = self.root / "session"
        self.paths = []
        for index, role in enumerate(("author", "group"), 10):
            text = self.stock[role]
            owner = re.search(r"(?m)^\.class .* (L[^;]+;)$", text)[1]
            text = text.replace(owner, "Lobfuscated/" + role + ";")
            text = text.replace("initView()V", "a()V").replace("initMallCard()V", "b()V")
            path = self.session / ("decoded/smali_classes" + str(index)) / (role + ".smali")
            path.parent.mkdir(parents=True)
            path.write_text(text)
            self.paths.append(path)
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps(self.values, ensure_ascii=False))

    def test_moved_dex_renamed_class_and_methods(self):
        before = [path.read_text() for path in self.paths]
        patch.patch(self.session, self.root / "report", self.config)
        entries = set((self.session / "changed.entries").read_text().splitlines())
        self.assertEqual(entries, {"classes10.dex", "classes11.dex"})
        for old, path in zip(before, self.paths):
            self.assertEqual([patch.signature(m.group()) for m in patch.METHOD.finditer(old)],
                             [patch.signature(m.group()) for m in patch.METHOD.finditer(path.read_text())])
        self.assertIn(patch.literal(self.values["author_summary"]), self.paths[0].read_text())
        self.assertIn(self.values["group_url"], self.paths[1].read_text())

    def test_idempotent_and_configuration_update(self):
        patch.patch(self.session, self.root / "report", self.config)
        first = [path.read_bytes() for path in self.paths]
        patch.patch(self.session, self.root / "repeat", self.config)
        self.assertEqual(first, [path.read_bytes() for path in self.paths])
        self.values = dict(self.values, author_summary='新作者 "A"')
        self.config.write_text(json.dumps(self.values))
        patch.patch(self.session, self.root / "update", self.config)
        self.assertIn(patch.literal(self.values["author_summary"]), self.paths[0].read_text())

    def test_ambiguous_target_stops_before_either_file_changes(self):
        before = [path.read_bytes() for path in self.paths]
        self.paths[0].with_name("duplicate.smali").write_bytes(before[0])
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            patch.patch(self.session, self.root / "report", self.config)
        self.assertEqual(before, [path.read_bytes() for path in self.paths])

    def test_missing_second_card_stops_before_first_changes(self):
        before = self.paths[0].read_bytes()
        self.paths[1].unlink()
        with self.assertRaisesRegex(ValueError, "both"):
            patch.patch(self.session, self.root / "report", self.config)
        self.assertEqual(before, self.paths[0].read_bytes())

    def test_invalid_url_stops_before_changes(self):
        before = [path.read_bytes() for path in self.paths]
        self.values = dict(self.values, group_url="javascript:alert(1)")
        self.config.write_text(json.dumps(self.values))
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            patch.patch(self.session, self.root / "report", self.config)
        self.assertEqual(before, [path.read_bytes() for path in self.paths])


if __name__ == "__main__":
    unittest.main()
