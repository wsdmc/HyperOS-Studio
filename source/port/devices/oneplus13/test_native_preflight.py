#!/usr/bin/env python3
"""Exercise native XML/carrier preflight in disposable projects, without ROM builds."""
from pathlib import Path
import argparse
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

from native_integration import CARRIERS, Integration

PERMISSIONS="product/etc/permissions/privapp-permissions-product.xml"
FEATURES="product/etc/device_features"
SELECTED="fixture_source"
VALID_FEATURES='''<features>
    <integer-array name="fpsList"><item>60</item><item>120</item></integer-array>
    <integer name="defaultFps">60</integer>
    <bool name="support_gesture_wakeup">false</bool>
    <bool name="support_steps_provider">false</bool>
    <bool name="support_simplified_colormode">true</bool>
    <integer name="screen_effect_supported">7</integer>
</features>
'''
VALID_PERMISSIONS='''<permissions>
    <privapp-permissions package="com.miui.cloudbackup">
        <permission name="android.permission.INTERNET" />
    </privapp-permissions>
</permissions>
'''
AOD_VALUES={"aod_support_keycode_goto_dismiss":"true","is_only_support_keycode_goto":"true",
            "is_default_temporary_style":"true","support_aod_aon":"false",
            "support_aod_outer_screen_aon":"false"}


class PreparedIntegration(Integration):
    """Use tiny already-finalized inputs; retain the real preflight and install tools."""
    def build(self):pass
    def finalize(self):pass
    def finalize_resources(self):pass
    def install_native(self):self.native_called=True


class Fixture:
    def __init__(self,root,profile="DNA_config",both=False):
        self.root=root;self.project=root/"project";self.project.mkdir()
        self.records=root/"records";self.sessions=root/"sessions"
        self.selected=self.project/FEATURES/(SELECTED+".xml")
        self.extra=self.project/FEATURES/"zz_second.xml"
        self.put(PERMISSIONS,VALID_PERMISSIONS)
        self.put(FEATURES+"/"+self.selected.name,VALID_FEATURES)
        self.put(FEATURES+"/"+self.extra.name,'<features>\n</features>\n')
        self.put("product/etc/build.prop","ro.product.device="+SELECTED+"\n")
        self.parts=sorted({rel.split("/",1)[0] for rel in CARRIERS.values()})
        self.profile=profile;self.metadata=[];self.stale=[]
        for name,rel in CARRIERS.items():
            target=self.put(rel,"old-"+name)
            os.chmod(target,0o640);os.chown(target,1234,2345)
            session=self.sessions/name/"session";session.mkdir(parents=True)
            candidate=session.parent/Path(rel).name;candidate.write_text("new-"+name)
            (session/"archive.path").write_text(str(candidate)+"\n")
            (session/"finalized").touch()
        target=self.project/CARRIERS["Settings"]
        for extension in [".bprof",".bprof.fsv_meta"]:
            path=target.with_name(target.name+extension);path.write_text("stale")
            self.stale.append(path.relative_to(self.project).as_posix())
        self.unrelated=target.with_name("Another.apk.bprof");self.unrelated.write_text("unrelated")
        for current in (["DNA_config","config"] if both else [profile]):
            directory=self.project/current;directory.mkdir()
            for part in self.parts:
                for kind in ["contexts","fsconfig"]:
                    if current=="DNA_config":name=part+("_contexts.txt" if kind=="contexts" else "_fsconfig.txt")
                    else:name=part+("_file_contexts" if kind=="contexts" else "_fs_config")
                    path=directory/name
                    entries=[rel for rel in self.stale if rel.startswith(part+"/")]
                    entries.append(self.unrelated.relative_to(self.project).as_posix())
                    if kind=="contexts":
                        path.write_text("# fixture\n"+"".join("/"+rel.replace(".","\\.")+" u:object_r:system_file:s0\n" for rel in entries))
                    else:path.write_text("# fixture\n"+"".join(rel+" 0 0 0644\n" for rel in entries))
                    os.chmod(path,0o640)
                    if current==profile:self.metadata.append(path)
        for path in [self.selected,self.extra,self.project/PERMISSIONS]:
            os.chmod(path,0o640);os.chown(path,1234,2345)
        self.integration=PreparedIntegration(argparse.Namespace(
            project=self.project,record=self.records,sessions=self.sessions,build_only=False,lhdc_only=False))

    def put(self,rel,text):
        path=self.project/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text)
        return path

    def snapshot(self):
        return {str(path.relative_to(self.project)):(path.read_bytes(),
                path.stat().st_mode,path.stat().st_uid,path.stat().st_gid)
                for path in self.project.rglob("*") if path.is_file() and not path.is_symlink()}


class NativePreflightTests(unittest.TestCase):
    def fixture(self,profile="DNA_config",both=False):
        temporary=tempfile.TemporaryDirectory(prefix="native-preflight-test-")
        self.addCleanup(temporary.cleanup)
        return Fixture(Path(temporary.name),profile,both)

    def assert_refused_without_writes(self,fixture):
        before=fixture.snapshot()
        with self.assertRaises((RuntimeError,ValueError,OSError,ET.ParseError)):
            fixture.integration.execute()
        self.assertEqual(before,fixture.snapshot())
        self.assertEqual([],fixture.integration.installed)
        self.assertFalse(any(command["label"].startswith("install-") for command in fixture.integration.commands))
        self.assertFalse(getattr(fixture.integration,"native_called",False))

    def assert_result(self,fixture):
        for name,rel in CARRIERS.items():
            path=fixture.project/rel
            self.assertEqual("new-"+name,path.read_text())
            if os.name!="nt":
                self.assertEqual((0o640,1234,2345),(path.stat().st_mode & 0o7777,path.stat().st_uid,path.stat().st_gid))
        for path in [fixture.selected,fixture.extra]:
            root=ET.fromstring(path.read_bytes())
            values={node.get("name"):(node.text or "").strip() for node in root}
            self.assertEqual(AOD_VALUES,{key:values[key] for key in AOD_VALUES})
            if os.name!="nt":
                self.assertEqual((0o640,1234,2345),(path.stat().st_mode & 0o7777,path.stat().st_uid,path.stat().st_gid))
        selected={node.get("name"):(node.text or "").strip() for node in ET.fromstring(fixture.selected.read_bytes())}
        self.assertEqual("true",selected["support_gesture_wakeup"])
        self.assertEqual("true",selected["support_steps_provider"])
        self.assertEqual("false",selected["support_simplified_colormode"])
        permissions=ET.fromstring((fixture.project/PERMISSIONS).read_bytes())
        permission_path=fixture.project/PERMISSIONS
        if os.name!="nt":
            self.assertEqual((0o640,1234,2345),(permission_path.stat().st_mode & 0o7777,permission_path.stat().st_uid,permission_path.stat().st_gid))
        names=[node.get("name") for node in next(node for node in permissions.findall("privapp-permissions") if node.get("package")=="com.miui.cloudbackup")]
        for permission in ["android.permission.LOCAL_MAC_ADDRESS","android.permission.NETWORK_SETTINGS"]:
            self.assertEqual(1,names.count(permission))
        self.assertEqual(set(fixture.stale),set(fixture.integration.deleted))
        self.assertEqual("unrelated",fixture.unrelated.read_text())
        for path in fixture.metadata:
            if os.name!="nt":
                self.assertEqual(0o640,path.stat().st_mode & 0o7777)
            for rel in fixture.stale:self.assertNotIn(rel.replace(".","\\."),path.read_text())
            self.assertIn("Another",path.read_text())

    def test_profiles_and_repeat(self):
        for profile,both in [("DNA_config",False),("config",False),("DNA_config",True)]:
            with self.subTest(profile=profile,both=both):
                fixture=self.fixture(profile,both)
                before=fixture.snapshot()
                with tempfile.TemporaryDirectory(prefix="native-xml-test-") as directory:
                    fixture.integration.prepare_installation(Path(directory))
                    self.assertEqual(before,fixture.snapshot())
                    self.assertEqual(fixture.selected.resolve(),Path((fixture.records/"device-feature.path").read_text().strip()).resolve())
                    resolved=(fixture.records/"stale-metadata.paths").read_text().splitlines()
                    self.assertEqual((fixture.project/profile).resolve(),Path(resolved[0]).resolve())
                fixture.integration.execute();self.assert_result(fixture)
                first=fixture.snapshot()
                fixture.integration.installed=[];fixture.integration.deleted=[]
                fixture.integration.execute()
                self.assertEqual(first,fixture.snapshot())

    def test_current_xml_repeat(self):
        if not CURRENT_PROJECT:self.skipTest("No read-only current project supplied")
        fixture=self.fixture()
        selected=CURRENT_PROJECT/FEATURES/(CURRENT_SOURCE+".xml")
        fixture.selected.write_bytes(selected.read_bytes())
        (fixture.project/PERMISSIONS).write_bytes((CURRENT_PROJECT/PERMISSIONS).read_bytes())
        fixture.integration.execute();self.assert_result(fixture)
        first=fixture.snapshot();fixture.integration.execute()
        self.assertEqual(first,fixture.snapshot())

    def test_xml_changes_during_preflight(self):
        fixture=self.fixture()
        original=fixture.integration.prepare_carriers
        def change_input():
            original()
            fixture.extra.write_text('<features><bool name="external_edit">true</bool></features>')
        fixture.integration.prepare_carriers=change_input
        before_permissions=(fixture.project/PERMISSIONS).read_bytes()
        before_selected=fixture.selected.read_bytes()
        with self.assertRaisesRegex(RuntimeError,"changed during preflight"):
            fixture.integration.execute()
        self.assertEqual([],fixture.integration.installed)
        self.assertEqual(before_permissions,(fixture.project/PERMISSIONS).read_bytes())
        self.assertEqual(before_selected,fixture.selected.read_bytes())
        for name,rel in CARRIERS.items():self.assertEqual("old-"+name,(fixture.project/rel).read_text())

    def test_bad_second_xml(self):
        fixture=self.fixture()
        fixture.extra.write_text('<features><bool name="support_aod_aon">invalid</bool></features>')
        self.assert_refused_without_writes(fixture)

    def test_bad_display_color(self):
        fixture=self.fixture()
        fixture.selected.write_text(VALID_FEATURES.replace('>7<','>3<'))
        self.assert_refused_without_writes(fixture)

    def test_duplicate_permissions(self):
        fixture=self.fixture()
        (fixture.project/PERMISSIONS).write_text(VALID_PERMISSIONS.replace('</privapp-permissions>',
            '<permission name="android.permission.NETWORK_SETTINGS" />'*2+'</privapp-permissions>'))
        self.assert_refused_without_writes(fixture)

    def test_xml_symlinks(self):
        for parent in [False,True]:
            with self.subTest(parent=parent):
                fixture=self.fixture()
                if parent:
                    directory=fixture.selected.parent
                    moved=fixture.root/"outside-features";directory.rename(moved);directory.symlink_to(moved,target_is_directory=True)
                else:
                    fixture.extra.unlink();fixture.extra.symlink_to(fixture.selected)
                self.assert_refused_without_writes(fixture)

    def test_unsafe_resolved_feature(self):
        fixture=self.fixture()
        original=fixture.integration.shell
        def shell(label,body,*arguments,**kwargs):
            if label=="resolve-device-features":
                outside=fixture.root/"outside.xml";outside.write_text(VALID_FEATURES)
                Path(arguments[0]).write_text(str(outside)+"\n")
            else:return original(label,body,*arguments,**kwargs)
        fixture.integration.shell=shell
        self.assert_refused_without_writes(fixture)

    def test_stale_symlink_and_directory(self):
        for kind in ["symlink","directory","oat-parent"]:
            with self.subTest(kind=kind):
                fixture=self.fixture()
                stale=fixture.project/fixture.stale[0]
                if kind=="symlink":
                    stale.unlink();stale.symlink_to(fixture.unrelated)
                elif kind=="directory":
                    stale.unlink();stale.mkdir()
                else:
                    oat=stale.parent/"oat";oat.mkdir()
                    (oat/"arm64").symlink_to(fixture.root,target_is_directory=True)
                self.assert_refused_without_writes(fixture)

    def test_metadata_symlink_parent_and_malformed(self):
        for kind in ["symlink","parent","malformed","missing"]:
            with self.subTest(kind=kind):
                fixture=self.fixture();path=next(path for path in fixture.metadata if path.name.startswith("system_ext") and "contexts" in path.name)
                if kind=="symlink":
                    path.unlink();path.symlink_to(fixture.unrelated)
                elif kind=="parent":
                    directory=path.parent;moved=fixture.root/"outside-metadata"
                    directory.rename(moved);directory.symlink_to(moved,target_is_directory=True)
                elif kind=="malformed":path.write_text('/unrelated/malformed\n')
                else:path.unlink()
                self.assert_refused_without_writes(fixture)

    def test_late_carrier_unsafe_candidate(self):
        fixture=self.fixture()
        session=fixture.sessions/"SecurityCore/session"
        (session/"archive.path").write_text(str(fixture.project/CARRIERS["SecurityCore"])+"\n")
        self.assert_refused_without_writes(fixture)


CURRENT_PROJECT=None
CURRENT_SOURCE=None
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current-project",type=Path)
    parser.add_argument("--current-source")
    parser.add_argument("--report",type=Path)
    args=parser.parse_args()
    CURRENT_PROJECT=args.current_project;CURRENT_SOURCE=args.current_source
    if bool(CURRENT_PROJECT)!=bool(CURRENT_SOURCE):parser.error("Supply both current arguments")
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(NativePreflightTests))
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps({"tests":result.testsRun,"failures":len(result.failures),
            "errors":len(result.errors),"skipped":len(result.skipped),"success":result.wasSuccessful(),
            "current_project_read_only":str(CURRENT_PROJECT) if CURRENT_PROJECT else None,
            "production_tree_modified":False,"phone_used":False},indent=2)+"\n")
    raise SystemExit(0 if result.wasSuccessful() else 1)
