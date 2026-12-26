#!/usr/bin/env python3
"""Build current-ROM display candidates without writing to the project."""
from pathlib import Path
import argparse
import concurrent.futures
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CARRIERS = {"Settings": "system_ext/priv-app/Settings/Settings.apk",
            "SystemUI": "system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk",
            "services": "system/system/framework/services.jar",
            "miui-services": "system_ext/framework/miui-services.jar"}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class Commands:
    def __init__(self, port, output):
        self.port = Path(port).resolve(strict=True)
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.rows = []
        self._lock = threading.Lock()
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")

    def apktool_env(self):
        env = dict(self.env)
        opts = env.get("JAVA_TOOL_OPTIONS", "").strip()
        extra = []
        if "-Xmx" not in opts:
            extra.append("-Xmx1536m")
        if not any(gc in opts for gc in ("UseParallelGC", "UseG1GC", "UseSerialGC", "UseZGC")):
            extra.append("-XX:+UseParallelGC")
        if "TieredStopAtLevel" not in opts:
            extra.append("-XX:TieredStopAtLevel=1")
        if extra:
            env["JAVA_TOOL_OPTIONS"] = (opts + " " + " ".join(extra)).strip()
        return env

    def run(self, label, command, env=None):
        command = list(map(str, command)); start = time.monotonic()
        log = self.output / (label + ".log")
        with log.open("w", encoding="utf-8") as handle:
            result = subprocess.run(command, cwd=self.port, env=env or self.env, stdout=handle, stderr=subprocess.STDOUT)
        row = {"label":label,"command":command,"exit_code":result.returncode,
               "seconds":round(time.monotonic()-start,2),"log":str(log)}
        with self._lock:
            self.rows.append(row)
            (self.output/"commands.json").write_text(json.dumps(self.rows,indent=2)+"\n")
        if result.returncode:
            raise RuntimeError(label + ": " + log.read_text(encoding="utf-8",errors="replace")[-4000:])

    def shell(self,label,body,*args,env=None):
        port_arg = self.port.as_posix() if os.name == "nt" else str(self.port)
        norm_args = [Path(a).as_posix() if (os.name == "nt" and isinstance(a, Path)) else a for a in args]
        return self.run(label,["bash","-c",'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\n'+body,
                               "display-stack",port_arg,*norm_args],env=env)


def _carrier_workers(count):
    compat = sys.modules.get("win_native_compat")
    fn = getattr(compat, "total_physical_memory_mib", None) if compat is not None else None
    ram_mib = None
    if callable(fn):
        try:
            ram_mib = int(fn())
        except Exception:
            ram_mib = None
    if ram_mib is not None and ram_mib <= 20480:
        return max(1, min(3, count))
    return max(1, count)


def _fast_rmtree(path):
    target = Path(path)
    if not target.exists():
        return
    compat = sys.modules.get("win_native_compat")
    compat_rmtree = getattr(compat, "fast_rmtree", None) if compat is not None else None
    if callable(compat_rmtree):
        compat_rmtree(target)
        return
    if os.name == "nt":
        orig_scandir = getattr(compat, "_ORIG_SCANDIR", None) if compat is not None else None
        orig_unlink = getattr(compat, "_ORIG_UNLINK", None) if compat is not None else None
        scandir_fn = orig_scandir if callable(orig_scandir) else os.scandir
        unlink_fn = orig_unlink if callable(orig_unlink) else os.unlink
        files = []
        dirs = []
        stack = [str(target)]
        while stack:
            cur = stack.pop()
            dirs.append(cur)
            try:
                with scandir_fn(cur) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                            else:
                                files.append(entry.path)
                        except OSError:
                            pass
            except OSError:
                pass
        if files:
            workers = min(8, max(2, os.cpu_count() or 4))
            chunk = max(256, len(files) // (workers * 4) + 1)
            def _rm_chunk(batch):
                for item in batch:
                    try:
                        unlink_fn(item)
                    except OSError:
                        try:
                            os.chmod(item, 0o666)
                            unlink_fn(item)
                        except OSError:
                            pass
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as rm_pool:
                list(rm_pool.map(_rm_chunk, (files[i:i + chunk] for i in range(0, len(files), chunk))))
        for d in reversed(dirs):
            try:
                os.rmdir(d)
            except OSError:
                pass
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        return
    shutil.rmtree(target, ignore_errors=True)


def build_helpers(port, output, android_jar=None, d8=None, runner=None, cwb_backend="custom"):
    """Compile only supplied research.* sources, return decoded helper roots.

    android_jar/d8 can be CLI paths or PORT_ANDROID_JAR/PORT_D8. Defaults match
    native_integration's standard host_tools layout. APK tooling is resolved by
    tools/toolchain.sh (local.properties/PATH), never a workstation path.
    """
    port=Path(port).resolve(strict=True);output=Path(output).resolve()
    output.mkdir(parents=True,exist_ok=True)
    run=runner or Commands(port,output/"logs")
    sdk=Path(android_jar or os.environ.get("PORT_ANDROID_JAR",str(port/"host_tools/android-sdk37/android.jar"))).resolve(strict=True)
    default_dexer = port / ("host_tools/android-build-tools/lib/d8.jar" if os.name == "nt" else "host_tools/android-build-tools/d8")
    dexer=Path(d8 or os.environ.get("PORT_D8",str(default_dexer))).resolve(strict=True)
    if os.name == "nt" and dexer.name == "d8" and dexer.with_suffix(".cmd").is_file():
        dexer = dexer.with_suffix(".cmd")
    if not sdk.is_file() or not dexer.is_file():raise RuntimeError("Android API/D8 must be regular files")
    stub_classes=output/"compile-stubs";stub_classes.mkdir()
    run.run("compile-display-api-stub",["javac","--release","11","-encoding","UTF-8","-d",stub_classes,
                                        HERE/"compile-stubs/android/view/Display.java"])
    sources={"color":HERE/"src/research/color","pulse":HERE/"src/research/flicker/v3",
             "cwb":HERE/"src/research/cwb","settings":HERE/"src/research/flicker/settings"}
    if cwb_backend == "coloros-native":
        sources.pop("cwb")
        sources["fusion"] = HERE / "src/research/fusion"
    elif cwb_backend != "custom":raise ValueError("Unknown CWB backend")
    def _build_group(item):
        group,source=item
        root=output/group
        if root.exists():raise RuntimeError("Helper output must be fresh: "+str(root))
        classes=root/"classes";classes.mkdir(parents=True)
        dex=root/"dex";dex.mkdir()
        java_files=sorted(source.rglob("*.java"))
        if not java_files:raise RuntimeError("Helper source is missing: "+group)
        run.run("compile-"+group,["javac","--release","11","-encoding","UTF-8","-Xlint:all,-classfile,-deprecation","-Werror",
                                  "-cp",str(stub_classes)+os.pathsep+str(sdk),"-d",classes,*java_files])
        jar=root/"classes.jar"
        with zipfile.ZipFile(jar,"w") as archive:
            for cls in sorted(classes.rglob("*.class")):
                info=zipfile.ZipInfo(cls.relative_to(classes).as_posix(),(1980,1,1,0,0,0))
                archive.writestr(info,cls.read_bytes())
        command=["java","-Dfile.encoding=UTF-8","-Xmx768m","-cp",dexer,"com.android.tools.r8.D8"] if dexer.suffix==".jar" else [dexer]
        run.run("dex-"+group,command+["--min-api","33","--lib",sdk,"--output",dex,jar])
        archive_path=root/"helper.jar"
        with zipfile.ZipFile(archive_path,"w") as archive:archive.writestr("classes.dex",(dex/"classes.dex").read_bytes())
        decoded=root/"decoded"
        run.shell("decode-helper-"+group,'apk_patcher_resolve_apktool\n"${APK_PATCHER_APKTOOL_COMMAND[@]}" d -f -r -o "$2" "$3"\n',decoded,archive_path,env=run.apktool_env())
        return group,decoded
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,len(sources))) as pool:
        return dict(pool.map(_build_group,sources.items()))


def prepare_verifier(run,output):
    """Use the same apktool's dexlib/smali implementation as framework finalize."""
    root=Path(output);root.mkdir(parents=True,exist_ok=True)
    pathfile=root/"apktool.path"
    run.shell("resolve-dex-verifier",'tool="${PORT_APKTOOL_JAR:-}"\n'
              'if [[ -z "$tool" ]]; then\n'
              '  toolchain_resolve_apktool\n'
              '  tool="${_port_toolchain_paths[apktool]:-}"\n'
              'fi\n'
              '[[ "$tool" == *.jar && -f "$tool" ]] || { echo "DEX verification requires PORT_APKTOOL_JAR or apktool JAR in local.properties" >&2; exit 1; }\n'
              'printf "%s\\n" "$tool" > "$2"\n',pathfile)
    jar=Path(pathfile.read_text().strip())
    run.run("compile-dex-verifier",["javac","--release","11","-encoding","UTF-8","-cp",jar,"-d",root,
                                    HERE/"tests/VerifyColorStateDex.java",HERE/"tests/VerifyDisplayDex.java"])
    return root,jar


def safe_input(project,relative):
    target=project/relative
    for path in (target,*target.parents):
        if path==project.parent:break
        if path.is_symlink():raise RuntimeError("Symlink in project carrier path: "+str(path))
    if target.exists() and not target.is_file():raise RuntimeError("Carrier is not a regular file: "+str(target))
    return target if target.exists() else None


def helper_contract(left_classes,right_classes,manifest):
    allowed={"Lresearch/color/","Lresearch/cwb/","Lresearch/fusion/","Lresearch/flicker/v3/","Lresearch/flicker/settings/"}
    prefixes=manifest["prefixes"];expected=set(manifest["classes"])
    if len(prefixes)!=len(set(prefixes)) or not set(prefixes)<=allowed:
        raise RuntimeError("Invalid active helper namespaces")
    owned=lambda key:any(key.startswith(prefix) for prefix in prefixes)
    if len(expected)!=len(manifest["classes"]) or any(not owned(key) for key in expected):
        raise RuntimeError("Invalid expected helper manifest")
    if {key for key in right_classes if owned(key)}!=expected:
        raise RuntimeError("Current helper class set differs from source payload")
    removed=set(left_classes)-set(right_classes)
    if removed!=set(manifest["removed"]) or any(not owned(key) for key in removed):
        raise RuntimeError("Unplanned or non-owned class removal")
    if any(right_classes.get(key)!=entry for key,entry in left_classes.items() if key not in removed):
        raise RuntimeError("Original class moved between DEX entries")
    added=sorted(set(right_classes)-set(left_classes))
    if any(key not in expected and key!="Lcom/android/tools/r8/annotations/LambdaMethod;" for key in added):
        raise RuntimeError("Unexpected helper class")
    return added,sorted(removed)


def archive_contract(original,candidate,changed,native,manifest):
    left_classes=native.class_owners(original);right_classes=native.class_owners(candidate)
    added,removed=helper_contract(left_classes,right_classes,manifest)
    with zipfile.ZipFile(original) as before,zipfile.ZipFile(candidate) as after:
        if before.comment!=after.comment or before.namelist()!=after.namelist():raise RuntimeError("ZIP identity/order changed")
        if len(set(after.namelist()))!=len(after.namelist()):raise RuntimeError("Duplicate ZIP entries")
        changed_actual=[]
        for info in before.infolist():
            entry=info.filename;old=before.read(entry);new=after.read(entry)
            if old!=new:changed_actual.append(entry)
            if entry not in changed and (old!=new or info.compress_type!=after.getinfo(entry).compress_type):
                raise RuntimeError("Non-target archive member changed: "+entry)
            if entry in changed and entry.endswith(".dex"):
                if len(new)<112 or new[:4]!=b"dex\n" or struct.unpack_from("<I",new,0x20)[0]!=len(new):
                    raise RuntimeError("Generated DEX is incomplete: "+entry)
                if any(struct.unpack_from("<I",new,offset)[0]>65535 for offset in (0x40,0x50,0x58)):
                    raise RuntimeError("DEX index table capacity exceeded: "+entry)
        retained=[entry for entry in before.namelist() if entry.startswith("META-INF/")]
        if any(before.read(entry)!=after.read(entry) for entry in retained):raise RuntimeError("Signature metadata changed")
    return {"changed_entries":changed_actual,"original_classes":len(left_classes),"added_classes":added,"removed_source_helpers":removed,
            "untouched_zip_members_preserved":True,"retained_class_owners_preserved":True,"original_rom_class_owners_preserved":True,
            "meta_inf_preserved":True,"new_signature":False,"content_signature_validity_claim":False}


def build(project,port,output,android_jar=None,d8=None,cwb_backend="custom"):
    if cwb_backend not in ("custom", "coloros-native"):raise ValueError("Unknown CWB backend")
    project=Path(project).resolve(strict=True);port=Path(port).resolve(strict=True)
    output=Path(output).resolve()
    if output==project or output.is_relative_to(project) or project.is_relative_to(output):
        raise RuntimeError("Output and project must be separate directory trees")
    if output.exists() and any(output.iterdir()):raise RuntimeError("Use an empty output directory")
    output.mkdir(parents=True,exist_ok=True)
    run=Commands(port,output/"logs")
    native=module("display_native_build",port/"tools/native_smali.py")
    patches=module("display_session_patches",HERE/"patch_sessions.py")
    linear=module("display_linear_slider",HERE/"linear_patch.py")
    sessions={};candidates={};inputs={};result={"complete":False,"project_written":False,"carriers":[],"warnings":[]}
    try:
        for name,relative in CARRIERS.items():
            source=safe_input(project,relative)
            if source is None:
                result["warnings"].append("缺少 "+relative+"；跳过该载体及依赖组")
                result["carriers"].append({"name":name,"target":relative,"status":"skipped_missing"})
            else:
                native.class_owners(source)
                inputs[name]=source
        if "services" in inputs:
            framework=safe_input(project,"system/system/framework/framework.jar")
            if framework is None:raise RuntimeError("CWB requires current system/system/framework/framework.jar API validation")
            api=module("display_api_check",HERE/"dex_api.py")
            result["framework_api"]=api.require_display_api(framework)
            if cwb_backend == "coloros-native":
                result["fusion_framework_api"] = api.require_fusion_display_api(framework)
        if not inputs:
            result.update(status="incomplete",groups={name:"skipped_missing_dependency" for name in ("color","flicker","cwb")})
            (output/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            return result
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as prep_pool:
            helpers_fut=prep_pool.submit(build_helpers,port,output/"helpers",android_jar,d8,run,cwb_backend)
            verifier_fut=prep_pool.submit(prepare_verifier,run,output/"verifier")
            payloads=helpers_fut.result()
            verifier,apktool=verifier_fut.result()
        temporary = tempfile.mkdtemp(prefix="display-java-")
        try:
            apk_env = run.apktool_env()
            def _open_carrier(item):
                name,source=item
                candidate=output/"candidates"/CARRIERS[name];candidate.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(source,candidate)
                session=Path(temporary)/name;session.mkdir()
                run.shell("open-"+name,'apk_patcher_open "$2" "$3" "$4"\n',session,candidate,"apk" if source.suffix==".apk" else "jar",env=apk_env)
                (session/"changed.entries").write_text("")
                return name,candidate,session
            with concurrent.futures.ThreadPoolExecutor(max_workers=_carrier_workers(len(inputs))) as pool:
                for name,candidate,session in pool.map(_open_carrier,inputs.items()):
                    candidates[name]=candidate;sessions[name]=session
            patch_result=patches.patch_sessions(sessions,payloads,output/"patches",port,cwb_backend)
            linear_reports = {}
            for name in ("Settings", "SystemUI"):
                if name in sessions:
                    linear_reports[name] = linear.patch_session(sessions[name], name, port,
                                                               output/"patches"/name/"linear")
            result["linear_slider"] = linear_reports
            patch_result["groups"]["linear_slider"] = (
                "applied" if all(name in linear_reports for name in ("Settings", "SystemUI"))
                else "partial_missing_carrier")
            result.update(cwb_migration=patch_result["cwb_migration"],groups=patch_result["groups"],
                          complete=patch_result["complete"] and all(name in linear_reports for name in ("Settings", "SystemUI")),
                          seams=patch_result["seams"],helper_manifest=patch_result["helper_manifest"])
            signing=module("display_signing",port/"tools/apk_signing_block.py") if any(c.suffix==".apk" for c in candidates.values()) else None
            def _finalize_carrier(item):
                name,session=item
                changed=(session/"changed.entries").read_text().splitlines()
                if changed:
                    native.widen_strings(session,output/"patches"/name)
                    _bp=(lambda p:Path(p).as_posix()) if os.name=="nt" else (lambda p:p)
                    run.run("finalize-"+name,["bash",_bp(port/"tools/apk_patcher.sh"),"finalize",_bp(session)],env=apk_env)
                selected=[];manifest=patch_result["helper_manifest"][name]
                for seam in patch_result["seams"]:
                    if seam["carrier"]==name:selected.append(native.class_file(session/"decoded",seam["class"]))
                selected.extend(Path(row["path"]) for row in linear_reports.get(name, {}).get("classes", []))
                selected.extend(Path(path) for path in manifest["sources"])
                selected.extend((session/"decoded").glob("smali*/com/android/tools/r8/annotations/LambdaMethod.smali"))
                helper_list=verifier/(name+".helpers")
                helper_list.write_text("".join("prefix\t"+value+"\n" for value in manifest["prefixes"])+
                                       "".join("class\t"+value+"\n" for value in sorted(manifest["classes"])))
                if selected:
                    listing=verifier/(name+".classes");listing.write_text("\n".join(map(str,sorted(set(selected))))+"\n")
                    run.run("verify-dex-"+name,["java","-Dfile.encoding=UTF-8","-Xmx1800m","-cp",str(verifier)+os.pathsep+str(apktool),"VerifyDisplayDex",
                                             session/"original.archive",candidates[name],listing,verifier/(name+".review.dex"),helper_list])
                contract=archive_contract(session/"original.archive",candidates[name],changed,native,manifest)
                contract["all_class_bodies_checked"]=True
                if candidates[name].suffix==".apk":
                    if signing.read_signing_block((session/"original.archive").read_bytes())!=signing.read_signing_block(candidates[name].read_bytes()):
                        raise RuntimeError("Original APK signing block was not preserved")
                    contract["original_signing_block_preserved"]=True
                return {"name":name,"target":CARRIERS[name],"candidate":str(candidates[name]),
                        "status":"staged" if changed else "unchanged","registered_entries":changed,**contract}
            with concurrent.futures.ThreadPoolExecutor(max_workers=_carrier_workers(len(sessions))) as pool:
                result["carriers"].extend(pool.map(_finalize_carrier,sessions.items()))
        finally:
            _fast_rmtree(temporary)
        result.update(status="staged" if result["complete"] else "incomplete",archived_rom_code_used=False,
                      helper_source="plugin Java sources",art_verified=False,device_operations=False)
    except (OSError,ValueError,RuntimeError,IndexError,KeyError,struct.error,zipfile.BadZipFile) as error:
        result.update(status="failed",complete=False,error=str(error))
        (output/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        raise
    (output/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",type=Path,required=True)
    parser.add_argument("--port",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--android-jar",type=Path)
    parser.add_argument("--d8",type=Path)
    parser.add_argument("--cwb-backend",choices=("custom","coloros-native"),default="custom")
    args=parser.parse_args()
    try:
        result=build(args.project,args.port,args.output,args.android_jar,args.d8,args.cwb_backend)
    except (OSError,ValueError,RuntimeError,IndexError,KeyError,struct.error,zipfile.BadZipFile) as error:
        print("显示 Java 补丁失败："+str(error),file=sys.stderr);return 1
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result["complete"] else 2


if __name__=="__main__":raise SystemExit(main())
