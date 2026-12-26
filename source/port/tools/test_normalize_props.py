"""Meaningful property normalization cases on temporary trees only."""
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import normalize_props as props


class NormalizePropsTests(unittest.TestCase):
    def test_preserves_first_position_comments_imports_and_line_endings(self):
        original = (b'# header\r\nimport /odm/build.prop filter.*\r\n'
                    b'  first = value=with=equals  \r\n# first=other\r\n'
                    b'first=value=with=equals\r\n\r\nlast=\r\nlast=')
        expected = (b'# header\r\nimport /odm/build.prop filter.*\r\n'
                    b'  first = value=with=equals  \r\n# first=other\r\n\r\nlast=\r\n')
        result, removed = props.normalize_bytes(original)
        self.assertEqual(result, expected)
        self.assertEqual([row['line'] for row in removed], [5, 8])
        self.assertEqual(props.normalize_bytes(result), (result, []))

    def test_conflicting_and_cross_import_duplicates_refused(self):
        for data in (b'key=one\nkey=two\n', b'key=one\nimport /vendor/other.prop\nkey=one\n',
                     b'key=one\nimport /vendor/other.prop\nkey=two\n',
                     b'key=one\nimport\n', b'bad key=value\n', b'key=value\0\n'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                props.normalize_bytes(data)

    def test_all_candidates_preflight_before_any_property_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            a, b = root/'a.prop', root/'b.prop'
            a.write_bytes(b'a=1\na=1\n')
            b.write_bytes(b'b=1\nb=2\n')
            with self.assertRaises(ValueError):
                props.normalize(root, ['a.prop', 'b.prop'], apply=True)
            self.assertEqual(a.read_bytes(), b'a=1\na=1\n')
            self.assertEqual(b.read_bytes(), b'b=1\nb=2\n')
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['a.prop', 'b.prop'])

    def test_check_apply_idempotence_modes_ownership_and_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)/'project'
            root.mkdir()
            target = root/'build.prop'
            data = b'# keep\nkey=value\n# explanation\nkey=value\n'
            target.write_bytes(data)
            target.chmod(0o640)
            before = target.stat()
            checked = props.normalize(root, ['build.prop', 'missing.prop'])
            self.assertFalse(checked['property_files_written'])
            self.assertEqual(target.read_bytes(), data)
            report = pathlib.Path(temporary)/'report.json'
            applied = props.normalize(root, ['build.prop', 'missing.prop'], apply=True, report=report)
            self.assertTrue(applied['property_files_written'])
            self.assertEqual(target.read_bytes(), b'# keep\nkey=value\n# explanation\n')
            if os.name != 'nt':
                self.assertEqual(target.stat().st_mode & 0o7777, 0o640)
            self.assertEqual((target.stat().st_uid, target.stat().st_gid), (before.st_uid, before.st_gid))
            self.assertTrue(report.is_file())
            self.assertFalse(props.normalize(root, ['build.prop'], apply=True)['property_files_written'])
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['build.prop'])

    def test_symlink_paths_and_unsafe_relatives_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            (root/'regular.prop').write_bytes(b'a=1\n')
            (root/'alias.prop').symlink_to(root/'regular.prop')
            for relative in ('alias.prop', '../outside.prop', '/absolute.prop', 'a//b.prop', 'a\\b.prop'):
                with self.subTest(relative=relative), self.assertRaises(ValueError):
                    props.normalize(root, [relative], apply=True)

    def test_source_changed_during_staging_refused_before_replacement(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            a, b = root/'a.prop', root/'b.prop'
            a.write_bytes(b'a=1\na=1\n')
            b.write_bytes(b'b=1\nb=1\n')
            original = props.shutil.copystat
            def changed(source, target):
                original(source, target)
                if source == b:
                    b.write_bytes(b'b=external\n')
            with mock.patch.object(props.shutil, 'copystat', side_effect=changed), self.assertRaises(ValueError):
                props.normalize(root, ['a.prop', 'b.prop'], apply=True)
            self.assertEqual(a.read_bytes(), b'a=1\na=1\n')
            self.assertEqual(b.read_bytes(), b'b=external\n')
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['a.prop', 'b.prop'])

    def test_cli_warning_and_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            command = [sys.executable, str(pathlib.Path(props.__file__)), '--root', str(root), '--file', 'missing.prop']
            success = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(success.returncode, 0)
            self.assertIn('Warning:', success.stderr)
            target = root/'conflict.prop'
            target.write_bytes(b'key=1\nkey=2\n')
            command[-1] = 'conflict.prop'
            failure = subprocess.run(command+['--apply'], capture_output=True, text=True)
            self.assertEqual(failure.returncode, 1)
            self.assertIn('conflicting property', failure.stderr)
            self.assertNotIn('Traceback', failure.stderr)
            self.assertEqual(target.read_bytes(), b'key=1\nkey=2\n')


if __name__ == '__main__':
    unittest.main()
