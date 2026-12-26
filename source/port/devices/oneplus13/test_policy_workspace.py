"""Maga workspace lifecycle checks without ROM inputs or JVM execution."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from policy_merge import maga_workspace


class MagaWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='op13-workspace-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name).resolve(strict=True)
        self.record=self.root/'record'

    def test_success_cleans_only_own_workspace(self):
        unrelated=self.root/'existing-input';unrelated.mkdir()
        with maga_workspace(self.root,self.record) as work:
            self.assertEqual(work.parent,self.root)
            (work/'candidate').write_text('completed fixture')
        self.assertFalse(work.exists())
        self.assertTrue(unrelated.is_dir())
        self.assertFalse((self.record/'policy-failed-workspace.json').exists())

    def test_failure_retains_candidate_job_reports_and_original_exception(self):
        failure=RuntimeError('normal policy compile failed')
        output=io.StringIO()
        with redirect_stderr(output):
            with self.assertRaises(RuntimeError) as caught:
                with maga_workspace(self.root,self.record) as work:
                    candidate=work/'target/vendor/etc/selinux/vendor_sepolicy.cil'
                    candidate.parent.mkdir(parents=True)
                    candidate.write_text('(type fixture)')
                    job=work/'01-xiaomi-release';job.mkdir()
                    (job/'audit.jsonl').write_text('fixture audit')
                    self.record.mkdir()
                    (self.record/'01-xiaomi-release.log').write_text('failed compile log')
                    raise failure
        self.assertIs(caught.exception,failure)
        self.assertEqual(candidate.read_text(),'(type fixture)')
        self.assertEqual((job/'audit.jsonl').read_text(),'fixture audit')
        report=json.loads((self.record/'policy-failed-workspace.json').read_text())
        self.assertEqual(report['workspace'],str(work))
        self.assertEqual(report['candidate'],str(work/'target'))
        self.assertEqual(report['stage_logs'],str(self.record))
        self.assertEqual(report['failure_type'],'RuntimeError')
        self.assertIn(str(work),output.getvalue())
        self.assertIn(str(self.record),output.getvalue())

    def test_ctrl_c_retains_workspace(self):
        failure=KeyboardInterrupt()
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt) as caught:
                with maga_workspace(self.root,self.record) as work:raise failure
        self.assertIs(caught.exception,failure)
        self.assertTrue(work.is_dir())
        report=json.loads((self.record/'policy-failed-workspace.json').read_text())
        self.assertEqual(report['failure_type'],'KeyboardInterrupt')

    def test_report_write_failure_does_not_hide_original_failure(self):
        failure=RuntimeError('original failure')
        output=io.StringIO()
        with patch.object(Path,'write_text',side_effect=PermissionError('record read-only')):
            with redirect_stderr(output):
                with self.assertRaises(RuntimeError) as caught:
                    with maga_workspace(self.root,self.record) as work:raise failure
        self.assertIs(caught.exception,failure)
        self.assertTrue(work.is_dir())
        self.assertIn(str(work),output.getvalue())

    def test_stderr_failure_does_not_hide_original_failure(self):
        failure=RuntimeError('original failure')
        with patch('policy_merge.print',side_effect=OSError('stderr closed')):
            with self.assertRaises(RuntimeError) as caught:
                with maga_workspace(self.root,self.record) as work:raise failure
        self.assertIs(caught.exception,failure)
        self.assertTrue(work.is_dir())
        self.assertTrue((self.record/'policy-failed-workspace.json').is_file())

    def test_cleanup_failure_reports_partial_workspace_and_original_exception(self):
        failure=OSError('cleanup failed')
        output=io.StringIO()
        with patch('policy_merge.shutil.rmtree',side_effect=failure):
            with redirect_stderr(output):
                with self.assertRaises(OSError) as caught:
                    with maga_workspace(self.root,self.record) as work:pass
        self.assertIs(caught.exception,failure)
        self.assertTrue(work.is_dir())
        report=json.loads((self.record/'policy-failed-workspace.json').read_text())
        self.assertTrue(report['cleanup_started'])
        self.assertTrue(report['cleanup_may_be_partial'])
        self.assertIn('may be partial',output.getvalue())
        self.assertIn(str(work),output.getvalue())

    def test_ctrl_c_during_cleanup_is_reported(self):
        failure=KeyboardInterrupt()
        with patch('policy_merge.shutil.rmtree',side_effect=failure):
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt) as caught:
                    with maga_workspace(self.root,self.record) as work:pass
        self.assertIs(caught.exception,failure)
        report=json.loads((self.record/'policy-failed-workspace.json').read_text())
        self.assertEqual(report['failure_type'],'KeyboardInterrupt')
        self.assertTrue(report['cleanup_may_be_partial'])

    def test_symlink_parent_refused_without_workspace_creation(self):
        link=self.root/'link';link.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):
            with maga_workspace(link,self.record):self.fail('unsafe parent accepted')
        self.assertEqual(list(self.root.glob('op13-maga-*')),[])

    def test_changed_workspace_is_not_deleted_on_success(self):
        external=self.root/'external';external.mkdir()
        sentinel=external/'sentinel';sentinel.write_text('keep')
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(ValueError):
                with maga_workspace(self.root,self.record) as work:
                    work.rmdir();work.symlink_to(external,target_is_directory=True)
        report=json.loads((self.record/'policy-failed-workspace.json').read_text())
        self.assertFalse(report['cleanup_started'])
        self.assertEqual(sentinel.read_text(),'keep')
        self.assertTrue(work.is_symlink())


if __name__=='__main__':unittest.main()
