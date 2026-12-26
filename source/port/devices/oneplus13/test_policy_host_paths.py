"""Exercise the compiled host root boundary and Python JVM argument contract."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

from policy_merge import host_worker_command, java_environment, policy_heap, resolve_json_jar

DEVICE=Path(__file__).resolve().parent
JSON_JAR=resolve_json_jar()


class HeapTest(unittest.TestCase):
    def test_sizes_and_boundaries(self):
        for value,expected in [('2g','2g'),('5g','5g'),('2048m','2048m'),
                               ('512m','512m'),('16G','16g'),('16384M','16384m')]:
            with self.subTest(value=value):
                self.assertEqual(policy_heap(value),expected)

    def test_invalid_sizes_and_jvm_injection(self):
        for value in ['', '0g', '511m', '17g', '16385m', '1', '2k', '02g',
                      '2.0g', ' 2g', '2g ', '2g\n', '2g -Dop13.policy.target=/',
                      '-Xmx2g', '2g\x00', '999999999999999999999g']:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):policy_heap(value)

    def test_java_uses_utf8_locale_without_mutating_parent(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ,{'LC_ALL':'C','OP13_POLICY_HEAP':'2g'}):
            self.assertEqual(java_environment()['LC_ALL'],'C.UTF-8')
            self.assertEqual(os.environ['LC_ALL'],'C')
            self.assertEqual(java_environment()['OP13_POLICY_HEAP'],'2g')

    def test_command_preserves_paths_as_single_arguments(self):
        with tempfile.TemporaryDirectory(prefix='op13-heap-paths-') as folder:
            root=Path(folder)
            target=root/'target with space,\u76ee\u6807'
            source=root/'source with space,\u6765\u6e90'
            target.mkdir();source.mkdir()
            alias=root/'donor-link';alias.symlink_to(source,target_is_directory=True)
            cmd=host_worker_command(root/'host',root/'job',target,alias,'2G')
            self.assertEqual(cmd[1],'-Dfile.encoding=UTF-8')
            self.assertEqual(cmd[2],'-Xmx2g')
            self.assertEqual(cmd[3],'-Dop13.policy.target='+str(target))
            self.assertEqual(cmd[4],'-Dop13.policy.source='+str(source))
            self.assertEqual(cmd[-1],'merge')
            with self.assertRaises(ValueError):
                host_worker_command(root/'host',root/'job',target,source,'2g -ea')


@unittest.skipUnless(shutil.which('javac') and shutil.which('java') and JSON_JAR.is_file(),
                     'JDK and com.android.json.jar are required')
class CompiledRootTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary=tempfile.TemporaryDirectory(prefix='op13-policy-roots-')
        cls.root=Path(cls.temporary.name)
        cls.classes=cls.root/'classes';cls.classes.mkdir()
        harness=cls.root/'RootProbe.java'
        harness.write_text(r"""package dev.rompolicy.merge;
import java.nio.file.*;
import org.json.*;
public final class RootProbe {
    public static void main(String[] args)throws Exception {
        try {
            if(args[0].equals("overlap")) {
                JSONObject req=new JSONObject().put("target",args[1]).put("source",args[2]);
                new Engine(Paths.get(args[3]),Paths.get(args[3]),req).execute();
                throw new AssertionError("Overlapping roots unexpectedly accepted");
            }
            System.out.println("ACCEPT "+Engine.root(args[1],args[0]));
        } catch(java.io.IOException expected) {
            System.out.println("REJECT "+expected.getMessage());
            System.exit(3);
        }
    }
}
""",encoding='utf-8')
        sources=sorted((DEVICE/'policy_tools/src').rglob('*.java'))
        result=subprocess.run(['javac','-encoding','UTF-8','-cp',str(JSON_JAR),
                               '-d',str(cls.classes),*[str(p) for p in sources],str(harness)],
                              capture_output=True,text=True,encoding='utf-8',errors='replace',env=java_environment())
        if result.returncode:
            cls.temporary.cleanup()
            raise AssertionError(result.stdout+result.stderr)

    @classmethod
    def tearDownClass(cls):cls.temporary.cleanup()

    def setUp(self):
        self.case=tempfile.TemporaryDirectory(prefix='case-',dir=self.root)
        self.addCleanup(self.case.cleanup)
        self.folder=Path(self.case.name)
        self.target=self.folder/'target with space,\u76ee\u6807'
        self.source=self.folder/'source with space,\u6765\u6e90'
        self.target.mkdir();self.source.mkdir()

    def run_root(self,path,role='target',allowed=None,properties=True,tail=(),source_allowed=None):
        cmd=['java']
        if properties:
            cmd+=['-Dop13.policy.target='+str(allowed if allowed is not None else self.target),
                  '-Dop13.policy.source='+str(source_allowed if source_allowed is not None else self.source)]
        cmd+=['-cp',str(self.classes)+os.pathsep+str(JSON_JAR),'dev.rompolicy.merge.RootProbe',role,str(path),*map(str,tail)]
        return subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',env=java_environment())

    def assert_accept(self,result):
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('ACCEPT ',result.stdout)

    def assert_reject(self,result,reason):
        self.assertEqual(result.returncode,3,result.stdout+result.stderr)
        self.assertIn(reason,result.stdout)

    def test_exact_spaces_non_ascii_and_commas(self):
        self.assert_accept(self.run_root(self.target))
        self.assert_accept(self.run_root(self.source,'source'))
        if os.name != 'nt':
            trailing=self.folder/'literal trailing space '
            trailing.mkdir()
            self.assert_accept(self.run_root(trailing,allowed=trailing))

    def test_exact_two_component_sandbox_roots(self):
        if os.name == 'nt':
            anchor_tmp = Path(self.root.anchor) / 'tmp'
            if not anchor_tmp.is_dir():
                self.skipTest('No two-component /tmp root on Windows volume')
            base_dir = anchor_tmp
        else:
            base_dir = Path('/tmp')
        with tempfile.TemporaryDirectory(prefix='op13-bound-root-',dir=base_dir) as folder:
            sandbox=Path(folder)
            self.assertEqual(len(sandbox.parts)-1,2)
            self.assert_accept(self.run_root(sandbox,allowed=sandbox))
            self.assert_accept(self.run_root(sandbox,'source',source_allowed=sandbox))

    def test_actual_inputs_base_and_donor_roots(self):
        # Create only missing empty fixtures; never modify or remove existing inputs.
        anchor=Path(self.root.anchor) if os.name == 'nt' else Path('/')
        base=anchor/'inputs/base';donor=anchor/'inputs/donor'
        for path in [base.parent,base,donor]:
            try:path.mkdir()
            except PermissionError:self.skipTest('Root-path fixtures require directory creation permission')
            except FileExistsError:
                self.assertTrue(path.is_dir() and not path.is_symlink(),str(path))
            else:self.addCleanup(path.rmdir)
        self.assert_accept(self.run_root(base,allowed=base,source_allowed=donor))
        self.assert_accept(self.run_root(donor,'source',allowed=base,source_allowed=donor))
        self.assert_reject(self.run_root(donor,allowed=base,source_allowed=donor),'unauthorized')
        self.assert_reject(self.run_root(base,'source',allowed=base,source_allowed=donor),'unauthorized')
        self.assert_reject(self.run_root(base.parent,allowed=base.parent),'broad')

    def test_missing_authorization_and_role_mismatch(self):
        self.assert_reject(self.run_root(self.target,properties=False),'authorize')
        self.assert_reject(self.run_root(self.source),'unauthorized')
        self.assert_reject(self.run_root(self.target,'unknown'),'Unknown root role')

    def test_unauthorized_child_sibling_and_old_host_directory(self):
        child=self.target/'child';child.mkdir()
        sibling=self.folder/'target with space,other';sibling.mkdir()
        for path in [child,sibling,DEVICE]:
            with self.subTest(path=path):
                self.assert_reject(self.run_root(path),'unauthorized')

    def test_relative_non_directory_and_broad_roots(self):
        self.assert_reject(self.run_root(Path('relative')),'Absolute')
        regular=self.folder/'file';regular.write_text('fixture')
        self.assert_reject(self.run_root(regular,allowed=regular),'Not a directory')
        anchor=Path(self.root.anchor) if os.name == 'nt' else Path('/')
        broad_candidates = [anchor]
        if os.name == 'nt':
            top_dir = anchor / self.root.parts[1]
            if top_dir.is_dir():
                broad_candidates.append(top_dir)
        else:
            broad_candidates.append(Path('/tmp'))
        for broad in broad_candidates:
            with self.subTest(broad=broad):
                self.assert_reject(self.run_root(broad,allowed=broad),'broad')
        self.assert_reject(self.run_root(self.target,allowed=Path('relative')),'absolute')

    def test_symlink_request_authorization_and_parent_rejected(self):
        link=self.folder/'link';link.symlink_to(self.target,target_is_directory=True)
        self.assert_reject(self.run_root(link),'symlink/alias')
        self.assert_reject(self.run_root(self.target,allowed=link),'symlink/alias')
        parent_link=self.folder/'parent-link'
        parent_link.symlink_to(self.folder,target_is_directory=True)
        self.assert_reject(self.run_root(parent_link/self.target.name),'symlink/alias')

    def test_execute_rejects_equal_and_nested_roots_before_discovery(self):
        for direction in ['same','source-child','target-child']:
            with self.subTest(direction=direction):
                target=self.target;source=self.target
                child=self.target/direction
                if direction!='same':child.mkdir()
                if direction=='source-child':source=child
                if direction=='target-child':target=child
                job=self.folder/('job-'+direction)
                cmd=['java','-Dop13.policy.target='+str(target),'-Dop13.policy.source='+str(source),
                     '-cp',str(self.classes)+os.pathsep+str(JSON_JAR),'dev.rompolicy.merge.RootProbe',
                     'overlap',str(target),str(source),str(job)]
                result=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',env=java_environment())
                self.assertEqual(result.returncode,3,result.stdout+result.stderr)
                self.assertNotIn('ACCEPT ',result.stdout)
                self.assertFalse((job/'original').exists())
                self.assertFalse((job/'candidate').exists())


if __name__=='__main__':unittest.main()
