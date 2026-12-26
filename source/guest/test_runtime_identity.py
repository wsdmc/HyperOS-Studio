"""The ready acknowledgement must identify the actual worker, not echo the host."""
import ast
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


class ExecutionIdentity(unittest.TestCase):
    def test_current_delivered_marker_matches_host(self):
        actual = migration.runtime_build_id()
        self.assertEqual(validate({'runtime_build_id': actual}), actual)

    def test_stale_manifest_rejected_before_work_is_created(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'new-work'
            with self.assertRaises(ValueError):
                validate({'runtime_build_id': 'different-runtime', 'work': str(destination)})
            self.assertFalse(destination.exists())

    def test_upgrade_cannot_echo_new_manifest_with_old_worker(self):
        actual = migration.runtime_build_id()
        with self.assertRaises(ValueError):
            validate({'runtime_build_id': actual + '-new', 'resume': True,
                      'resume_constraints': {'from_build_id': actual, 'to_build_id': actual + '-new'}})

    def test_standalone_fixture_uses_actual_marker(self):
        self.assertEqual(validate({}), migration.runtime_build_id())


if __name__ == '__main__':
    path = Path(sys.argv[1])
    spec = importlib.util.spec_from_file_location('identity_fixture_migration', path.with_name('dolby_migration.py'))
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    syntax = ast.parse(path.read_text(encoding='utf-8'))
    helper = next(node for node in syntax.body if isinstance(node, ast.FunctionDef)
                  and node.name == 'validate_execution_runtime')
    scope = {'dolby_migration': migration}
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(path), 'exec'), scope)
    validate = scope['validate_execution_runtime']
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ExecutionIdentity))
    raise SystemExit(0 if result.wasSuccessful() else 1)
