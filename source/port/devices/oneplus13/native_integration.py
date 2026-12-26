"""Build and install the OnePlus13 ROM-owned hardware integration."""
from pathlib import Path
import argparse
import concurrent.futures
import difflib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import struct
import zipfile
import xml.etree.ElementTree as ET
from source_inputs import configure_environment

HERE=Path(__file__).resolve().parent
PORT=HERE.parents[1]
sys.path.insert(0,str(PORT/"tools"))
from native_smali import class_owners,build_helpers,class_file,entry_for,one,record,widen_strings
CARRIERS={
 "Settings":"system_ext/priv-app/Settings/Settings.apk",
 "SystemUI":"system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk",
 "MIUIAod":"product/priv-app/MIUIAod/MIUIAod.apk",
 "services":"system/system/framework/services.jar",
 "FindDevice":"product/priv-app/MIUIFindDeviceCN/MIUIFindDeviceCN.apk",
 "SecurityCore":"product/app/SecurityCoreAdd/SecurityCoreAdd.apk",
 "miui-services":"system_ext/framework/miui-services.jar",
 "miui-framework":"system_ext/framework/miui-framework.jar",
 "CloudBackup":"product/priv-app/MIUICloudBackup/MIUICloudBackup.apk",
 "IFAA":"product/app/IFAAService/IFAAService.apk",
}
LHDC_APEX="system/system/apex/com.android.bt.apex"
_MODULE_LOCK=threading.Lock()
_APKTOOL_JVM_FLAGS=("-Xmx1536m","-XX:+UseParallelGC","-XX:TieredStopAtLevel=1")


def _total_ram_mib():
    compat=sys.modules.get("win_native_compat")
    fn=getattr(compat,"total_physical_memory_mib",None) if compat is not None else None
    if callable(fn):
        try:return int(fn())
        except Exception:pass
    if os.name=="nt":
        try:
            import win_native_compat
            return int(win_native_compat.total_physical_memory_mib())
        except Exception:pass
    return None


def _carrier_workers():
    cpu_cap=min(6,max(2,os.cpu_count() or 4))
    ram_mib=_total_ram_mib()
    if ram_mib is not None and ram_mib<=20480:
        return min(3,cpu_cap)
    return cpu_cap


def _files_identical(left,right):
    if left.stat().st_size!=right.stat().st_size:return False
    with left.open("rb") as a,right.open("rb") as b:
        while True:
            ca=a.read(1024*1024);cb=b.read(1024*1024)
            if ca!=cb:return False
            if not ca:return True


def _replace_file_if_different(source,target):
    source=Path(source);target=Path(target)
    if source.is_symlink() or not source.is_file():
        raise RuntimeError("Missing source file: "+str(source))
    if target.is_dir() and not target.is_symlink():
        raise RuntimeError("Invalid file destination: "+str(target))
    if not target.is_symlink() and target.is_file() and _files_identical(source,target):
        return False
    target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp_name=tempfile.mkstemp(prefix="."+target.name+".tmp.",dir=str(target.parent))
    os.close(fd)
    tmp_path=Path(tmp_name)
    try:
        shutil.copy2(source,tmp_path)
        st=source.stat()
        os.chown(tmp_path,st.st_uid,st.st_gid)
        os.chmod(tmp_path,st.st_mode & 0o7777)
        os.replace(tmp_path,target)
    finally:
        if tmp_path.exists():tmp_path.unlink(missing_ok=True)
    return True


def module(name,path):
    with _MODULE_LOCK:
        spec=importlib.util.spec_from_file_location(name,path)
        m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m

class Integration:
    def __init__(self,args):
        raw_project=Path(os.path.abspath(args.project))
        if any(path.is_symlink() for path in (raw_project,*raw_project.parents)):
            raise RuntimeError("Symlink native project path rejected")
        self.args=args;self.project=raw_project.resolve(strict=True)
        self.records=Path(os.path.abspath(args.record))
        self.env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1")
        configure_environment(self.env,self.project,self.records)
        self.records.mkdir(parents=True,exist_ok=True)
        self.sessions=args.sessions.resolve() if args.sessions else self.records/"carriers"
        _ep = (lambda p: Path(p).as_posix()) if os.name == "nt" else (lambda p: str(p))
        self.env.setdefault("PORT_BASE_IDENTITY_FILE",_ep(HERE/"sources/hardware/base-identity-original.prop"))
        self.env["OPLUS_MI_HAPTICS_RTP_DIR"]=_ep(HERE/"sources/op13-hyperos-fix/app/src/main/assets/rtp")
        self._lock=threading.Lock()
        self.commands=[];self.installed=[];self.deleted=[]
        self._resources_finalized=False
        self._lhdc_prepared=False
        self._notif_sysui_payload=None
        self._stale_metadata_paths={}
        command_file=self.records/"commands.json"
        if command_file.is_file():self.commands=json.loads(command_file.read_text())
        self.wake=self.records/"wake-build"

    def _apktool_env(self,base=None):
        env=dict(base or self.env)
        opts=env.get("JAVA_TOOL_OPTIONS","").strip()
        extra=[]
        if "-Xmx" not in opts:extra.append(_APKTOOL_JVM_FLAGS[0])
        if not any(gc in opts for gc in ("UseParallelGC","UseG1GC","UseSerialGC","UseZGC")):
            extra.append(_APKTOOL_JVM_FLAGS[1])
        if "TieredStopAtLevel" not in opts:extra.append(_APKTOOL_JVM_FLAGS[2])
        if extra:env["JAVA_TOOL_OPTIONS"]=(opts+" "+" ".join(extra)).strip()
        return env

    def run(self,label,command,env=None):
        is_bash = bool(command) and str(command[0]) == "bash"
        norm_cmd = []
        for idx, item in enumerate(command):
            if os.name == "nt" and is_bash and idx > 0 and isinstance(item, Path):
                norm_cmd.append(item.as_posix())
            else:
                norm_cmd.append(str(item))
        command=norm_cmd;log=self.records/(label+".log")
        print(label,flush=True);start=time.monotonic()
        with log.open("w") as out:
            result=subprocess.run(command,cwd=PORT,env=env or self.env,stdout=out,stderr=subprocess.STDOUT)
        with self._lock:
            self.commands.append({"label":label,"command":command,"exit_code":result.returncode,
                                  "seconds":round(time.monotonic()-start,2),"log":str(log)})
            (self.records/"commands.json").write_text(json.dumps(self.commands,indent=2))
        if result.returncode:raise RuntimeError(label+": "+log.read_text(errors="replace")[-3000:])
        return result

    def shell(self,label,body,*arguments,env=None):
        return self.run(label,["bash","-c",
          'set -euo pipefail\nsource "$1/tools/tools.sh"\ninit_port_env "$2"\n'+body,
          "native",PORT,self.project,*arguments],env)

    def register(self,session,entries):
        f=session/"changed.entries";old=set(f.read_text().splitlines()) if f.exists() else set()
        old.update(entries);f.write_text("\n".join(sorted(old-{""}))+"\n")

    def payload(self,feature,sources=None):
        base=PORT/"features"/feature
        return build_helpers(PORT,sources or sorted((base/"src").glob("*.java")),self.records/(feature+"-build"))

    def open(self,name,rel):
        root=self.sessions/name;root.mkdir(parents=True,exist_ok=True)
        session=root/"session";session.mkdir(exist_ok=True)
        candidate=root/Path(rel).name
        source=self.project/rel
        if source.is_symlink() or not source.is_file():
            raise RuntimeError("Current code input must be a regular APK/JAR: "+str(source))
        if (session/"ready").exists():raise RuntimeError("Use a fresh record directory for current inputs")
        shutil.copyfile(source,candidate)
        apk_env=self._apktool_env()
        self.run("decode-"+name,["bash","-c",
          'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" "$4"\n',
          "open",PORT,session,candidate,"jar" if candidate.suffix==".jar" else "apk"],env=apk_env)
        # Decode and rebuild the current carrier. No archived DEX is ever inserted.
        (root/"input.json").write_text(json.dumps({
            "input":str(source),"code_source":"current_project","bytes":source.stat().st_size,
            "archived_code_used":False},indent=2))
        if name in ("CloudBackup","IFAA"):
            resources=root/"resources"
            self.run("decode-resources-"+name,["java","-Dfile.encoding=UTF-8",*_APKTOOL_JVM_FLAGS,"-jar",PORT/"host_tools/apktool_3.0.3.jar",
                      "d","-f","-s","-o",resources,self.project/rel],env=apk_env)
            for filename in ["AndroidManifest.xml","apktool.yml"]:
                shutil.copyfile(resources/filename,session/"decoded"/filename)
            shutil.copytree(resources/"res",session/"decoded/res",dirs_exist_ok=True)
            for extra in ["resources.arsc","unknown/res"]:
                path=session/"decoded"/extra
                if path.is_dir():shutil.rmtree(path)
                elif path.exists():path.unlink()
        self.register(session, [])
        return session

    def replay_settings(self,session):
        # Execute the upstream semantic Python payload directly in the shared
        # session; no extra whole-decode snapshots or second APK transaction.
        feature="fix_boot_refresh_rate"
        script=(PORT/"common"/feature/"patch_settings_apk.sh").read_text()
        code=one(re.findall(r"<<'PY'\n(.*?)\nPY",script,re.S),"upstream Python patch")
        target=class_file(session/"decoded","com/android/settings/display/ScreenResolutionManager.smali")
        before={f:f.read_text() for f in target.parent.glob("*.smali")}
        self.run("replay-"+feature,[sys.executable,"-c",code,target,"patch"])
        for path,text in before.items():
            record(session,path,text,path.read_text(),self.records/"settings-replay")
        module("face_semantic_patch",PORT/"common/fix_face_unlock/patch.py").patch(
            session,self.records/"settings-face")
        # Default and --all routes share this current Settings session; preserve
        # a prior display-phase patch and avoid an extra APK decode/rebuild.
        refresh=module("default_refresh_patch",HERE/"fix_refresh_rate_switch/default_refresh.py")
        changed_dex=refresh.patch_decoded(session/"decoded")
        self.register(session,[changed_dex] if changed_dex else [])
        (self.records/"settings-default-refresh.json").write_text(json.dumps({
            "default_mode":"manual","default_hz":120,"only_when_all_choices_absent":True,
            "changed_entries":[changed_dex] if changed_dex else [],"current_project_code":True},indent=2))

    def patch_clock_overlap(self,session,target,report):
        dyn_clock=module("op13_clock_dynamic",HERE/"taiyi_8750/patch_clock_dynamic.py")
        changes,locator_mode=dyn_clock.plan_clock_changes(session/"decoded",target)
        clock_report=report/"clock-overlap";clock_report.mkdir(parents=True,exist_ok=True)
        touched=[]
        for path,after in changes:
            before=path.read_text(encoding="utf-8") if path.exists() else ""
            record(session,path,before,after,clock_report)
            touched.append(path.relative_to(session/"decoded").as_posix())
        remaining,_=dyn_clock.plan_clock_changes(session/"decoded",target)
        if remaining:
            raise RuntimeError("Clock overlap post-patch verification failed for "+target)
        ver_meta=dyn_clock.ensure_session_max_version(session) if target=="aod" else {"manifest_updated":False,"version_policy":"preserve_stock_systemui"}
        (clock_report/"result.json").write_text(json.dumps({
            "target":target,"status":"patched" if touched else "already_patched",
            "locator_mode":locator_mode,"touched":touched,**ver_meta},indent=2)+"\n")

    def build(self):
        payloads={}
        feature="oplus_ifaa_native";base=PORT/"features"/feature
        props=dict(line.split("=",1) for line in (base/"oplus_ifaa.props").read_text().splitlines()
                   if line and not line.startswith("#"))
        source=self.records/"IfaaBridge.java"
        source.write_text((base/"src/IfaaBridge.java").read_text().replace("@IFAA_MODEL@",props["oplus.ifaa.model"]))
        helper_jobs={
            "notification_settings_native":[PORT/"features/notification_settings_native/src/NotificationSettings.java"],
            "oplus_fod_native":sorted((PORT/"features/oplus_fod_native/src").glob("*.java")),
            "cloudbackup_wlan_native":sorted((PORT/"features/cloudbackup_wlan_native/src").glob("*.java")),
            "oplus_mi_haptics":sorted((PORT/"features/oplus_mi_haptics/src").glob("*.java")),
            "oplus_ifaa_native":[source],
        }
        notif_sysui_src=[PORT/"features/notification_settings_native/src/SystemUiNotificationSettings.java"]
        wake=module("native_wake_build",PORT/"features/fix_oplus_double_tap_wake/native_policy/build.py")
        carrier_workers=_carrier_workers()
        ram_mib=_total_ram_mib()
        helper_workers=min(4,max(2,os.cpu_count() or 4)) if (ram_mib is not None and ram_mib<=20480) else min(6,max(2,os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=helper_workers) as pool:
            helper_futs={feat:pool.submit(self.payload,feat,srcs) for feat,srcs in helper_jobs.items()}
            notif_sysui_fut=pool.submit(build_helpers,PORT,notif_sysui_src,self.records/"notification-systemui-build")
            wake_fut=pool.submit(wake.build,HERE/"config/native_wake_sensors.json",self.wake)
            for feat,fut in helper_futs.items():
                payloads[feat]=fut.result()
            self._notif_sysui_payload=notif_sysui_fut.result()
            wake_payload=wake_fut.result()
        wp=module("native_wake_patch",PORT/"features/fix_oplus_double_tap_wake/native_policy/patch_sessions.py")
        hp=module("native_haptics_patch",PORT/"features/oplus_mi_haptics/patch_runtime.py")
        carrier_items=list(CARRIERS.items())
        with concurrent.futures.ThreadPoolExecutor(max_workers=carrier_workers) as pool:
            opened=dict(zip((name for name,_ in carrier_items),pool.map(lambda item:self.open(*item),carrier_items)))
        for name,rel in CARRIERS.items():
            session=opened[name];report=self.records/("patch-"+name);report.mkdir(exist_ok=True)
            if name=="Settings":
                self.replay_settings(session)
                module("about_phone_links_patch",PORT/"common/about_phone_links/patch.py").patch(
                    session,report/"about-phone-links",HERE/"config/about_phone_links.json")
                wp.apply_settings(session,wake_payload,report)
                hp.patch_settings(session,payloads["oplus_mi_haptics"],report)
                module("haptics_slider_patch",PORT/"features/oplus_mi_haptics/patch_slider_preview.py").patch(session,report)
                module("notifications_patch",PORT/"features/notification_settings_native/patch.py").patch(session,payloads["notification_settings_native"],report)
            if name=="SystemUI":
                module("fod_patch",PORT/"features/oplus_fod_native/patch.py").patch(session,payloads["oplus_fod_native"],report)
                wp.apply_systemui(session,wake_payload,report)
                hp.patch_systemui(session,payloads["oplus_mi_haptics"],report)
                self.patch_clock_overlap(session,"systemui",report)
            if name=="MIUIAod":
                self.patch_clock_overlap(session,"aod",report)
            if name=="miui-framework":
                hp.patch_miui_framework(session,report)
            if name=="services":
                wp.apply_services(session,wake_payload,report)
                hp.patch_services(session,payloads["oplus_mi_haptics"],report)
            if name=="miui-services":
                wp.apply_miui_services(session,wake_payload,report)
                hp.patch_miui_services(session,payloads["oplus_mi_haptics"],report)
                self.run("replay-runtime-jar",[sys.executable,HERE/"runtime_repairs/patch_runtime_jar.py",
                         session,report,HERE/"runtime_repairs"])
                self.register(session,(session/"runtime-target.entries").read_text().splitlines())
                module("aon_miui_services_patch",HERE/"aon_attention/power/patch_miui_services.py").patch_session(
                    session,report/"aon-attention")
            for carrier,script in [("miui-services","patch_framework.py"),("SystemUI","patch_systemui.py")]:
                if name==carrier:
                    result=module("charge_"+name,PORT/"features/oplus_micharge_bridge"/script).patch(session/"decoded")
                    self.register(session,result["entries"])
                    (report/"charge.json").write_text(json.dumps(result,indent=2))
            for carrier,feature in [("IFAA","oplus_ifaa_native"),("CloudBackup","cloudbackup_wlan_native")]:
                if name==carrier:module(feature,PORT/"features"/feature/"patch.py").patch(session,payloads[feature],report)
            if name=="FindDevice":
                module("finddevice_notz_patch",PORT/"features/finddevice_notz_native/patch.py").patch(session,report)
        # Reuse these current sessions; framework finalizes APK and JAR exactly once.
        module("tristate_patch",PORT/"features/fix_oplus_double_tap_wake/native_policy/tristate/patch.py").patch_all(
            PORT,self.sessions/"Settings/session",self.sessions/"services/session",
            self.sessions/"miui-services/session",self.sessions/"SecurityCore/session",
            HERE/"config/native_wake_sensors.json",self.records/"tristate")
        # The SystemUI notification entry is patched after both hardware owners.
        self.notification_menu(payload=self._notif_sysui_payload)

    def notification_menu(self,payload=None):
        feature=PORT/"features/notification_settings_native"
        script=feature/"patch_systemui.py"
        if not script.is_file():raise RuntimeError("SystemUI notification menu patch not yet supplied")
        patch=module("notification_menu_patch",script)
        if payload is None:
            payload=build_helpers(PORT,[feature/"src/SystemUiNotificationSettings.java"],self.records/"notification-systemui-build")
        patch.patch(self.sessions/"SystemUI/session",payload,self.records/"notification-menu")

    def _finalize_one(self,name):
        session=self.sessions/name/"session"
        if not (session/"ready").is_file():raise RuntimeError("Missing prepared session "+name)
        if not (session/"finalized").exists():
            entries=(session/"changed.entries").read_text().splitlines()
            if not entries:
                (session/"finalized").touch()
            else:
                for output in (session/"decoded/build/apk").glob("*.dex"):
                    data=output.read_bytes()
                    if len(data)<112 or data[:4]!=b"dex\n" or struct.unpack_from("<I",data,0x20)[0]!=len(data):
                        output.unlink() # Incomplete assembler output from a failed attempt.
                widen_strings(session,self.records/("jumbo-"+name))
                self.run("finalize-"+name,["bash",PORT/"tools/apk_patcher.sh","finalize",session],env=self._apktool_env())
        candidate=Path((session/"archive.path").read_text().strip())
        class_owners(candidate) # Detect helper definitions left in an old DEX.
        with zipfile.ZipFile(candidate) as archive:
            for entry in (session/"changed.entries").read_text().splitlines():
                if not entry.endswith(".dex"):continue
                data=archive.read(entry)
                if len(data)<112 or data[:4]!=b"dex\n" or struct.unpack_from("<I",data,0x20)[0]!=len(data):
                    raise RuntimeError(name+" has an incomplete generated DEX: "+entry)

    def finalize(self,*,overlap_resources=False,overlap_lhdc=False):
        workers=_carrier_workers()
        carrier_names=list(CARRIERS.keys())
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures=[]
            sysui_fut=None
            lhdc_submitted=False
            for idx,name in enumerate(carrier_names):
                fut=pool.submit(self._finalize_one,name)
                futures.append(fut)
                if name=="SystemUI":sysui_fut=fut
                # Queue LHDC after the largest carriers so it overlaps with the finalize tail
                # without competing for RAM with Settings/SystemUI/MIUIAod.
                if overlap_lhdc and not lhdc_submitted and idx>=3:
                    futures.append(pool.submit(self.prepare_lhdc))
                    lhdc_submitted=True
            if overlap_lhdc and not lhdc_submitted:
                futures.append(pool.submit(self.prepare_lhdc))
            if overlap_resources and sysui_fut is not None:
                sysui_fut.result()
                futures.append(pool.submit(self.finalize_resources))
            for fut in futures:
                fut.result()

    def finalize_resources(self):
        if self._resources_finalized:return
        session=self.sessions/"SystemUI/session"
        candidate=Path((session/"archive.path").read_text().strip())
        module("fod_ring_resources",PORT/"features/oplus_fod_native/patch_ring.py").patch_archive(
            candidate,self.records/"fod-ring",HERE/"config/fod_ring.json")
        self._resources_finalized=True

    def checked_path(self,path,*,directory=False,missing=False,outside=False):
        path=Path(path)
        if not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)):
            raise RuntimeError("Unsafe path (absolute, symlink-free required): "+str(path))
        if outside:
            if path.resolve().is_relative_to(self.project):
                raise RuntimeError("Candidate must be outside project: "+str(path))
        else:
            try:rel=path.relative_to(self.project).as_posix()
            except ValueError:raise RuntimeError("Path outside project: "+str(path)) from None
            metadata=module("native_metadata",PORT/"tools/partition_metadata.py")
            metadata.validate_relative_path(rel)
        if missing and not path.exists():return path
        if not (path.is_dir() if directory else path.is_file()):
            raise RuntimeError("Expected existing regular "+("directory: " if directory else "file: ")+str(path))
        return path

    def stale(self,rel):
        target=self.checked_path(self.project/rel);stem=target.stem
        paths=[target.with_name(target.name+ext) for ext in
               [".fsv_meta",".prof",".prof.fsv_meta",".bprof",".bprof.fsv_meta",".idsig"]]+[
               target.with_suffix(ext) for ext in [".dm",".dm.fsv_meta"]]
        for path in paths:self.checked_path(path,missing=True)
        oat=self.checked_path(target.parent/"oat",directory=True,missing=True)
        if oat.exists():
            # Walk explicitly so a nested symlink is rejected before any write.
            for parent,dirs,files in os.walk(oat,followlinks=False):
                for name in dirs:self.checked_path(Path(parent)/name,directory=True)
                for name in files:
                    path=self.checked_path(Path(parent)/name)
                    if target.suffix==".apk" or path.name.startswith(stem+"."):paths.append(path)
        return [p.relative_to(self.project).as_posix() for p in paths if p.exists()]

    def prepare_carriers(self):
        planned=[]
        for name,rel in CARRIERS.items():
            session=self.sessions/name/"session"
            self.checked_path(session/"finalized",outside=True)
            self.checked_path(session/"archive.path",outside=True)
            candidate=self.checked_path(Path((session/"archive.path").read_text().strip()),outside=True)
            target=self.checked_path(self.project/rel);attributes=target.stat()
            os.chown(candidate,attributes.st_uid,attributes.st_gid)
            os.chmod(candidate,attributes.st_mode & 0o7777)
            planned.append((name,rel,candidate,self.stale(rel)))
        parts=sorted({path.split("/",1)[0] for _,_,_,paths in planned for path in paths})
        if parts:
            listing=self.records/"stale-metadata.paths"
            self.shell("preflight-stale-metadata",
                'printf "%s\\n" "$project_dir/$config_profile" > "$3"\n'
                'for part in "${@:4}"; do\n'
                ' get_part_contexts_path "$part"\n get_part_fsconfig_path "$part"\n'
                'done >> "$3"\n',listing,*parts)
            resolved=listing.read_text().splitlines()
            if len(resolved)!=1+2*len(parts):raise RuntimeError("Invalid metadata path resolution")
            self.checked_path(Path(resolved[0]),directory=True)
            metadata=module("native_metadata",PORT/"tools/partition_metadata.py")
            stale_meta={}
            for i,part in enumerate(parts):
                ctx_path=self.checked_path(Path(resolved[1+2*i]))
                fsc_path=self.checked_path(Path(resolved[1+2*i+1]))
                stale_meta[part]=(ctx_path,fsc_path)
                for path,kind in ((ctx_path,"contexts"),(fsc_path,"fsconfig")):
                    lines=metadata.read_lines(path)
                    for _,_,_,paths in planned:
                        for rel in paths:
                            if rel.split("/",1)[0]!=part:continue
                            prefix=("/" if kind=="contexts" else "")+rel
                            metadata.validate_prefix(kind,prefix)
                            lines=metadata.remove_prefix(lines,kind,prefix)
                            metadata.normalize_lines_for_write(path,lines,kind)
            self._stale_metadata_paths=stale_meta
        else:
            self._stale_metadata_paths={}
        self.carrier_plan=planned

    def install_carriers(self):
        start=time.monotonic()
        stale_by_part={}
        for name,rel,candidate,paths in self.carrier_plan:
            _replace_file_if_different(candidate,self.project/rel)
            self.installed.append(rel)
            if paths:
                listing=self.records/(name+"-stale.txt");listing.write_text("\n".join(paths)+"\n")
                for item in paths:
                    target=self.checked_path(self.project/item,missing=True)
                    if target.exists() or target.is_symlink():
                        target.unlink()
                    part=item.split("/",1)[0]
                    stale_by_part.setdefault(part,[]).append(item)
                self.deleted.extend(paths)
        if stale_by_part:
            metadata=module("native_metadata",PORT/"tools/partition_metadata.py")
            for part,items in sorted(stale_by_part.items()):
                ctx_path,fsc_path=self._stale_metadata_paths[part]
                for path,kind in ((ctx_path,"contexts"),(fsc_path,"fsconfig")):
                    lines=metadata.read_lines(path)
                    for rel in items:
                        prefix=("/" if kind=="contexts" else "")+rel
                        lines=metadata.remove_prefix(lines,kind,prefix)
                    metadata.write_lines(path,lines,kind,preserve_from=path)
        with self._lock:
            self.commands.append({"label":"install-carriers-batch","command":["python-batch",str(len(self.carrier_plan)),str(len(self.deleted))],
                                  "exit_code":0,"seconds":round(time.monotonic()-start,2),"log":""})
            (self.records/"commands.json").write_text(json.dumps(self.commands,indent=2))

    def prepare_permissions(self,directory):
        target=self.checked_path(self.project/"product/etc/permissions/privapp-permissions-product.xml")
        before=target.read_bytes().decode("utf-8");root=ET.fromstring(before)
        entry=one([x for x in root.findall("privapp-permissions") if x.get("package")=="com.miui.cloudbackup"],"cloud privapp entry")
        m=one(re.finditer(r'<privapp-permissions\b[^>]*package="com\.miui\.cloudbackup"[^>]*>.*?</privapp-permissions>',before,re.S),"cloud permission block")
        block=m.group()
        for permission in ["android.permission.LOCAL_MAC_ADDRESS","android.permission.NETWORK_SETTINGS"]:
            matches=[node for node in entry if node.get("name")==permission]
            if len(matches)>1 or any(node.tag!="permission" for node in matches):
                raise RuntimeError("Conflicting cloud permission "+permission)
            if not matches:
                block=block.replace("</privapp-permissions>",'    <permission name="'+permission+'" />\n    </privapp-permissions>')
        after=before[:m.start()]+block+before[m.end():]
        ET.fromstring(after)
        candidate=directory/"cloud-permissions.xml";candidate.write_bytes(after.encode("utf-8"))
        return self.plan_xml(target,candidate,"cloud-permissions",before.encode("utf-8"))

    def plan_xml(self,target,candidate,label,before):
        after=candidate.read_bytes();attributes=target.stat()
        # replace_file_if_different uses cp -a; give its source the target's attributes.
        os.chown(candidate,attributes.st_uid,attributes.st_gid)
        os.chmod(candidate,attributes.st_mode & 0o7777)
        (self.records/(label+".patch")).write_text("".join(difflib.unified_diff(
            before.decode("utf-8").splitlines(True),after.decode("utf-8").splitlines(True),
            fromfile=str(target),tofile=str(target))),encoding="utf-8")
        return {"target":target,"candidate":candidate,"before":before,"attributes":
                (attributes.st_mode,attributes.st_uid,attributes.st_gid),"label":label}

    def prepare_features(self,directory):
        self.shell("resolve-device-features",
          'printf "%s\\n" "$PORT_SOURCE_DEVICE_FEATURE_FILE" > "$3"\n',self.records/"device-feature.path")
        target=self.checked_path(Path((self.records/"device-feature.path").read_text().strip()))
        feature_directory=self.checked_path(self.project/"product/etc/device_features",directory=True)
        if target.parent!=feature_directory or target.suffix!=".xml":
            raise RuntimeError("Selected feature XML must be in product/etc/device_features")
        candidates=directory/"device_features";candidates.mkdir()
        inputs=sorted(feature_directory.glob("*.xml"))
        if not inputs:raise RuntimeError("Device feature XML inputs are missing")
        original={}
        for path in inputs:
            self.checked_path(path)
            original[path]=path.read_bytes()
            (candidates/path.name).write_bytes(original[path])
        candidate=candidates/target.name
        before=candidate.read_bytes().decode("utf-8");root=ET.fromstring(before);after=before
        if root.tag!="features":raise RuntimeError("Unexpected selected device feature root")
        for key in ["support_gesture_wakeup","support_steps_provider"]:
            matches=[node for node in root.iter() if node.get("name")==key]
            if len(matches)>1 or any(node not in list(root) or node.tag!="bool" or len(node)
                                    or (node.text or "").strip() not in ("true","false") for node in matches):
                raise RuntimeError("Invalid or duplicate feature "+key)
            if matches:
                masked=re.sub(r"<!--.*?-->",lambda m:" "*len(m.group()),after,flags=re.S)
                pattern=(r"<bool\b(?=[^>]*\sname\s*=\s*([\"'])"+re.escape(key)+
                         r"\1)[^>]*>\s*(?P<value>true|false)\s*</bool>")
                match=one(re.finditer(pattern,masked),"feature value "+key)
                after=after[:match.start("value")]+"true"+after[match.end("value"):]
            else:
                match=one(re.finditer(r"</features\s*>",after),"device feature closing element")
                after=after[:match.start()]+'    <bool name="'+key+'">true</bool>\n'+after[match.start():]
        after=module("default_refresh_xml",HERE/"fix_refresh_rate_switch/default_refresh.py").patch_xml(after)
        candidate.write_bytes(after.encode("utf-8"))
        module("native_display_color_features",PORT/"features/oplus_displayfeature_bridge/patch_device_features.py").patch(
            candidate,self.records/"display-color-features")
        module("native_aod_features",PORT/"features/fix_oplus_double_tap_wake/native_policy/patch_sessions.py").apply_device_features(
            candidates,self.records/"aod-device-features.json")
        return [self.plan_xml(path,candidates/path.name,"device-features-"+path.stem,original[path]) for path in inputs]

    def prepare_installation(self,directory):
        self.checked_path(self.records,directory=True,outside=True)
        self.checked_path(directory,directory=True,outside=True)
        permissions=self.prepare_permissions(directory)
        features=self.prepare_features(directory)
        self.prepare_carriers()
        self.xml_plan=[permissions,*features]
        for plan in self.xml_plan:
            target=self.checked_path(plan["target"]);attributes=target.stat()
            if target.read_bytes()!=plan["before"] or (attributes.st_mode,attributes.st_uid,attributes.st_gid)!=plan["attributes"]:
                raise RuntimeError("XML changed during preflight: "+str(target))

    def install_xml(self,plans):
        for plan in plans:
            _replace_file_if_different(plan["candidate"],plan["target"])

    def install_permissions(self):
        self.install_xml(self.xml_plan[:1])

    def install_features(self):
        self.install_xml(self.xml_plan[1:])

    def prepare_lhdc(self):
        """Build the current lifecycle bridge; the retired cold entry stays unused."""
        if self._lhdc_prepared:return
        self.lhdc_plan=None
        source=self.checked_path(self.project/LHDC_APEX,missing=True)
        if not source.exists():
            print("LHDC：目标 APEX 不存在，仅跳过此项",flush=True)
            (self.records/"lhdc-result.json").write_text(json.dumps({
                "status":"skipped_missing_target","input":str(source)},indent=2)+"\n")
            self._lhdc_prepared=True
            return
        if source.stat().st_nlink!=1:raise RuntimeError("Hardlinked Bluetooth APEX rejected")
        before=source.read_bytes();attributes=source.stat()
        xattrs={key:os.getxattr(source,key) for key in os.listxattr(source)}
        record_dir=self.records/"lhdc"
        if record_dir.exists():raise RuntimeError("Use a fresh LHDC record directory")
        record_dir.mkdir()
        tool_paths=record_dir/"toolchain.paths"
        self.shell("resolve-lhdc-toolchain",
            'toolchain_resolve_ndk\ntoolchain_resolve_zipalign\n'
            'printf "%s\\n" "$PORT_TOOL_NDK" "$PORT_TOOL_ZIPALIGN" > "$3"\n',tool_paths)
        paths=tool_paths.read_text().splitlines()
        if len(paths)!=2:raise RuntimeError("Invalid LHDC toolchain resolution")
        candidate=record_dir/"com.android.bt.apex"
        self.run("build-lhdc-lifecycle",[sys.executable,"-B",PORT/"features/fix_oplus_lhdc/build_native_apex.py",
            "--stock-apex",source,"--output",candidate,"--record",record_dir/"build",
            "--ndk",paths[0],"--zipalign",paths[1]],env=self._apktool_env())
        result=json.loads((record_dir/"build/build-native-apex.json").read_text())
        if result.get("status")!="built" or not result.get("bluetooth_patch",{}).get("fresh_reopen_passed"):
            raise RuntimeError("LHDC lifecycle build/fresh validation incomplete")
        now=source.stat()
        if source.read_bytes()!=before or (now.st_dev,now.st_ino,now.st_mode,now.st_uid,now.st_gid,now.st_mtime_ns)!=(
                attributes.st_dev,attributes.st_ino,attributes.st_mode,attributes.st_uid,attributes.st_gid,attributes.st_mtime_ns):
            raise RuntimeError("Current Bluetooth APEX changed during isolated build")
        if {key:os.getxattr(source,key) for key in os.listxattr(source)}!=xattrs:
            raise RuntimeError("Current Bluetooth APEX xattrs changed during isolated build")
        self.checked_path(candidate,outside=True)
        os.chown(candidate,attributes.st_uid,attributes.st_gid)
        shutil.copystat(source,candidate,follow_symlinks=False)
        self.lhdc_plan=(candidate,before,attributes,xattrs)
        self._lhdc_prepared=True
        (self.records/"lhdc-result.json").write_text(json.dumps({
            "status":"current_input_candidate_verified","input":str(source),"candidate":str(candidate),
            "source_unchanged":True,"legacy_cold_entry_used":False,"device_updated":False},indent=2)+"\n")

    def install_lhdc(self):
        if self.lhdc_plan is None:return
        candidate,before,attributes,xattrs=self.lhdc_plan
        target=self.checked_path(self.project/LHDC_APEX);now=target.stat()
        if target.read_bytes()!=before or (now.st_dev,now.st_ino,now.st_mode,now.st_uid,now.st_gid,now.st_mtime_ns)!=(
                attributes.st_dev,attributes.st_ino,attributes.st_mode,attributes.st_uid,attributes.st_gid,attributes.st_mtime_ns):
            raise RuntimeError("Bluetooth APEX changed before publication")
        if {key:os.getxattr(target,key) for key in os.listxattr(target)}!=xattrs:
            raise RuntimeError("Bluetooth APEX xattrs changed before publication")
        self.shell("install-lhdc-lifecycle",'replace_file_if_different "$3" "$4"\n',candidate,target)
        self.installed.append(LHDC_APEX)

    def install_native(self):
        # Overlap read-only/disjoint tasks (display-corners overlay rebuild and
        # AON C++ compile + libandroidfw staging) with sequential metadata installs.
        _ep = (lambda p: Path(p).as_posix()) if os.name == "nt" else (lambda p: str(p))
        corners=HERE/"sources/hardware/display-corners"
        corner_env=self._apktool_env(dict(self.env,
            OPLUS_DISPLAY_CORNERS_SOURCE_OVERLAY=_ep(corners/"oplus-display-overlay.apk"),
            OPLUS_DISPLAY_CORNERS_SOURCE_FRAMEWORK=_ep(corners/"oplus-framework-res.apk"),
            OPLUS_DISPLAY_CORNERS_TARGET_REL="product/overlay/DevicesAndroidOverlay.apk",
            OPLUS_DISPLAY_CORNERS_RECORD_DIR=_ep(self.records/"display-corners")))
        aon_record=self.records/"aon-attention"
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as bg_pool:
            corners_fut=bg_pool.submit(self.run,"install-display-corners",["bash",PORT/"port_main.sh","--project-dir",
                self.project,"features/oplus_display_corners_native"],corner_env)
            aon_stage_fut=bg_pool.submit(self.run,"stage-aon-attention",[sys.executable,"-B",HERE/"aon_attention/install_rom.py",
                "--port",PORT,"--project",self.project,"--record",aon_record,"--stage-only"],self._apktool_env())
            # Sources are explicitly selected by this device composition.
            wake=module("native_wake_assets",PORT/"features/fix_oplus_double_tap_wake/native_policy/build.py")
            # Existing build records may predate a required input-name alias. Regenerate
            # these tiny assets from current configuration on every installation.
            wake.build_assets(HERE/"config/native_wake_sensors.json",self.wake)
            self.run("install-keylayouts",["bash",PORT/"features/fix_oplus_double_tap_wake/native_policy/install_keylayouts.sh",
                                          self.project,self.wake])
            action_assets=module("tristate_rom_assets",PORT/"features/fix_oplus_double_tap_wake/native_policy/tristate/rom_assets.py").build(
                PORT,self.project,self.records/"tristate-rom")
            self.run("install-tristate-actions",["bash",PORT/"features/fix_oplus_double_tap_wake/native_policy/tristate/install_rom.sh",
                                               self.project,action_assets])
            env=dict(self.env,OP13_FIXKO_RECORD_DIR=_ep(self.records/"fixko"))
            self.run("install-fixko",["bash",PORT/"features/fix_oplus_ltpo/native/apply_native.sh",self.project],env)
            for feature in ["oplus_micharge_bridge","oplus_mi_haptics"]:
                self.run("install-"+feature,["bash",PORT/"port_main.sh","--project-dir",self.project,"features/"+feature])
            corners_fut.result()
            aon_stage_fut.result()
        self.run("install-aon-attention",[sys.executable,"-B",HERE/"aon_attention/install_rom.py",
                 "--port",PORT,"--project",self.project,"--record",aon_record,"--install-staged"])
        aon_summary=json.loads((aon_record/"aon-install.json").read_text())
        self.installed.extend(aon_summary["installed"])
        self.deleted.extend(aon_summary["deleted"])
        taiyi_record=self.records/"taiyi-8750"
        self.run("install-taiyi-8750",[sys.executable,"-B",HERE/"taiyi_8750/install_rom.py",
                 "--port",PORT,"--project",self.project,"--record",taiyi_record])
        taiyi_summary=json.loads((taiyi_record/"taiyi-8750.json").read_text())
        self.installed.extend(taiyi_summary["installed"])
        self.deleted.extend(taiyi_summary["deleted"])
        nfc_props=HERE/"config/nfc.props"
        odm_prop=self.checked_path(self.project/"odm/etc/build.prop",missing=True)
        if odm_prop.exists():
            self.shell("install-nfc-mitouch-props",'validate_prop_file "$3"\nmerge_prop_file "$3" "$4"\n',nfc_props,odm_prop)
        fragments=[
            PORT/"features/fix_oplus_ltpo/native/config/loader.cil",
            PORT/"features/oplus_micharge_bridge/config/micharge-oplus.cil",
            PORT/"features/oplus_mi_haptics/config/haptics-policy.cil",
            PORT/"features/oplus_ifaa_native/config/runtime.cil",
            PORT/"features/fix_oplus_double_tap_wake/native_policy/config/runtime.cil",
            HERE/"aon_attention/config/mio_aon_bridge.cil",
        ]
        for f in fragments:
            if not f.is_file():raise RuntimeError("Native policy fragment missing: "+str(f))
        (self.records/"native-policy.cil").write_text("\n".join("; "+f.relative_to(PORT).as_posix()+"\n"+f.read_text() for f in fragments)
            +"\n; tristate-rom/actions-policy.cil (current service labels)\n"+(action_assets/"actions-policy.cil").read_text())
        (self.records/"policy-sources.json").write_text(json.dumps([f.relative_to(PORT).as_posix() for f in fragments]
            +[str(action_assets/"actions-policy.cil")],indent=2))

    def execute(self):
        if self.args.lhdc_only:
            self.prepare_lhdc()
            if not self.args.build_only:self.install_lhdc()
            (self.records/"native-result.json").write_text(json.dumps({
                "status":("lhdc_skipped_missing_target" if self.lhdc_plan is None else
                          "lhdc_candidate_built" if self.args.build_only else "lhdc_installed"),
                "installed_carriers":self.installed,"device_updated":False,
                "automatic_backups_created":False,"new_signature":False},indent=2)+"\n")
            return
        self.build()
        self.finalize(overlap_resources=True,overlap_lhdc=not self.args.build_only)
        self.finalize_resources()
        if not self.args.build_only:
            self.prepare_lhdc()
            with tempfile.TemporaryDirectory(prefix="native-xml-") as temporary:
                self.prepare_installation(Path(temporary))
                self.install_carriers();self.install_permissions();self.install_features();self.install_native();self.install_lhdc()
        (self.records/"native-result.json").write_text(json.dumps({
            "status":"candidates_built" if self.args.build_only else "native_installed_pending_final_policy",
            "project":str(self.project),"sessions":str(self.sessions),"installed_carriers":self.installed,
            "deleted_stale_files":self.deleted,"new_signature":False,"automatic_backups_created":False,
            "hardware_verified":False,"requires_final_policy_compile":True},indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",type=Path,required=True);p.add_argument("--record",type=Path,required=True)
    p.add_argument("--sessions",type=Path)
    p.add_argument("--build-only",action="store_true")
    p.add_argument("--lhdc-only",action="store_true",help="Build or publish only the current Bluetooth lifecycle bridge")
    a=p.parse_args()
    Integration(a).execute()
if __name__=="__main__":
    try:main()
    except (OSError,RuntimeError,ValueError) as error:
        print("Native integration failed: "+str(error),file=sys.stderr)
        raise SystemExit(1)
