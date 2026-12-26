#!/usr/bin/env python3
"""Prepare all selected ROM UI changes in private scratch. Never write --project."""
import argparse
import filecmp
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TARGETS = {
    "aod": "product/priv-app/MIUIAod/MIUIAod.apk",
    "systemui": "system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk"}
PIN = "c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025"
DEX = re.compile(r"classes(?:[2-9]|[1-9][0-9]+)?\.dex\Z")


def need(condition, message):
    if not condition:
        raise ValueError(message)


def absolute(p, exists=True):
    p = Path(p)
    need(".." not in p.parts and not any(c in str(p) for c in "\r\n\0"), f"Unsupported path: {p}")
    p = Path(os.path.abspath(p))
    need(p == p.resolve(strict=exists), f"Symlink or unavailable path: {p}")
    return p


def child(root, rel, required=True):
    rel = str(rel)
    pp = PurePosixPath(rel)
    need(bool(pp.parts) and not pp.is_absolute() and ".." not in pp.parts
         and pp.as_posix() == rel and not any(c in rel for c in "\\\r\n\0"),
         f"Not a project-relative path: {rel!r}")
    return absolute(root / rel, required)


def regular(p):
    p = absolute(p)
    need(p.is_file(), f"Expected regular file: {p}")
    return p


def write_json(p, value):
    with tempfile.NamedTemporaryFile("w", dir=p.parent, delete=False, encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=False, indent=2)
        out.write("\n")
    Path(out.name).replace(p)


def read_json(p):
    return json.loads(regular(p).read_text(encoding="utf-8"))


def run(args):
    proc = subprocess.run(list(map(str, args)), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace",
                          env={**os.environ, "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1"})
    need(proc.returncode == 0, f"{Path(str(args[0])).name} failed ({proc.returncode}): {proc.stdout[-2800:]}")
    return proc.stdout


def api(a, op, *args):
    return run(["bash", HERE/"port-api.sh", a.port, op, *args])


def signed(s):
    return s["valid"] is True and s["v3"] is True and s["cert_sha256"] == [PIN]


def fingerprint(p):
    s = regular(p).stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)


def archive_contract(a, target, item, current, candidate, final, apkio):
    """The unsigned signer handoff must contain exactly the same *content* member names.

    The projection contains the original payload with its signature material stripped.
    A verified v3-only return must preserve *every* candidate ZIP member; full
    OEM-input layout is recorded separately and is never inferred from that check.
    """
    session = Path(tempfile.mkdtemp(prefix=f"archive-{target}-", dir=a.work))
    try:
        changed = sorted(item["changed_entries"])
        need(len(changed) == len(set(changed)) and not item["added_entries"]
             and all(n == "AndroidManifest.xml" or DEX.fullmatch(n) for n in changed),
             f"ROM layout allows existing DEX and binary manifest only: {target}")
        with zipfile.ZipFile(current) as z:
            source_names = set(apkio.safe_entries(z))
            need(set(changed) <= source_names, "Changed member not present in the project's APK")
            source_signatures = apkio.signature_entries(z)
        if item["already_patched"]:
            need(not changed and filecmp.cmp(current, candidate, shallow=False),
                 "No-op build was not a byte-for-byte copy")
        else:
            need(set(item["removed_signing_entries"]) == source_signatures,
                 "Unexpected retained/removed signature metadata")
        api(a, "entries", session, *changed)
        entries = session/"changed.entries"
        if not changed:
            entries.touch(exist_ok=True)
        need(entries.read_text().splitlines() == changed, "Public transaction did not register exact entries")
        baseline = current
        if not item["already_patched"]:
            baseline = session/"original-content.zip"
            need(apkio.unsigned(current, baseline, {}) == source_signatures,
                 "Unsigned comparison baseline removed the wrong names")
        api(a, "compare", baseline, candidate, entries)
        with zipfile.ZipFile(current) as z, zipfile.ZipFile(candidate) as out:
            original_layout = z.namelist() == out.namelist()
        if final is not None:
            # No ZIP-member exemption on this leg, including all META-INF entries.
            api(a, "compare", candidate, final, "")
            if original_layout:
                api(a, "compare", current, final, entries)
            elif a.require_original_zip_layout:
                raise ValueError(f"Signed payload valid, but original ROM ZIP layout is required: {target}")
        return dict(content_entries_registered=changed, content_layout_verified=True,
                    candidate_to_signed_complete_zip_verified=final is not None,
                    preserves_original_zip_member_layout=original_layout,
                    original_complete_zip_contract_verified=original_layout and final is not None,
                    removed_for_separate_unsigned_handoff=sorted(source_signatures) if baseline != current else [])
    finally:
        shutil.rmtree(session)


def sidecars(a, row, apply):
    """Validate package-matched profile/OAT siblings reported by the current carrier."""
    rel = PurePosixPath(row["project_relative"])
    apkname, stem = rel.name, rel.stem
    result = []
    if not apply:
        return result
    for n in row["precompiled_and_companions"]:
        path = child(a.project, n)
        sub = PurePosixPath(n).relative_to(rel.parent)
        parts = sub.parts
        direct = len(parts) == 1 and (sub.name in {apkname+s for s in (".prof",".bprof",".idsig",".fsv_meta")}
                                      | {stem+s for s in (".dm",".dm.fsv_meta")})
        optimized = (len(parts) == 3 and parts[0] == "oat" and re.fullmatch(r"[A-Za-z0-9_-]+", parts[1])
                     and sub.name in {stem+s+t for s in (".odex",".vdex",".art") for t in ("",".fsv_meta")})
        need((direct or optimized) and path.is_file() and n not in result, f"Unrelated cache removal: {n}")
        result.append(n)
    return sorted(result)


def metadata(a, preview, part, remove):
    paths = api(a, "metadata-paths", a.project, part).splitlines()
    need(len(paths) == 2, f"Cannot resolve {part} metadata")
    sources = [regular(p) for p in paths]
    rels = [p.relative_to(a.project).as_posix() for p in sources]
    need(len(set(rels)) == 2, "Aliased metadata names")
    outs = [child(preview, n, False) for n in rels]
    for src, dest in zip(sources, outs):
        dest.parent.mkdir(parents=True, exist_ok=True)
        api(a, "copy", src, dest)
    with tempfile.TemporaryDirectory(dir=a.work) as tmp:
        ctxt, fs, delete = [Path(tmp)/n for n in ("contexts", "fsconfig", "delete")]
        ctxt.touch(); fs.touch()
        delete.write_text("".join(n+"\n" for n in remove))
        api(a, "metadata-preview", *outs, ctxt, fs, delete)
    tables = []
    for out in outs:
        table = {}
        for line in out.read_text().splitlines():
            values = line.split()
            if not values or values[0].startswith("#"):
                continue
            name = values[0].replace("\\","") if out == outs[0] else values[0]
            table.setdefault(name, []).append(values[1:])
        tables.append(table)
    for n in remove:
        need("/"+n not in tables[0] and n not in tables[1], f"Metadata still contains {n}")
    return [n for n,s,o in zip(rels, sources, outs) if not filecmp.cmp(s,o,shallow=False)]


def stage(a, state):
    sys.path.insert(0, str(a.features_root/"carrier"))
    import apkio
    import driver
    before = {t:fingerprint(child(a.project, TARGETS[t])) for t in a.target}
    after = lambda: {t:fingerprint(child(a.project,TARGETS[t])) for t in a.target}
    authority = {t:signed(driver.sig({"signer": regular(a.port/"host_tools/android-build-tools/lib/apksigner.jar")},
                                     child(a.reference_project,TARGETS[t]))) for t in a.target}
    need(all(authority.values()), "This release's reference must have the authentic, valid pinned v3 signer")
    args = [sys.executable, "-B", a.features_root/"carrier/driver.py", "verify" if a.signed_dir else "build",
            "--layout","rom","--project",a.project,"--port",a.port,"--reference-project",a.reference_project,
            "--features-root", a.features_root,"--work",a.work/"carrier"]
    for t in a.target:
        args += ["--target",t]
    if a.signed_dir:
        args += ["--signed-dir",a.signed_dir]
    try:
        run(args)
    except ValueError:
        if (a.work/"carrier/report.json").is_file():
            state["carrier_error"] = read_json(a.work/"carrier/report.json").get("error")
        raise
    report = read_json(a.work/"carrier/report.json")
    need(report["schema"] == 1 and report["layout"] == "rom"
         and set(report["targets"]) == set(a.target)
         and report["status"] == ("verified_signed" if a.signed_dir else "candidate_only"),
         "Incomplete carrier result")
    preview = a.work/"preview"
    preview.mkdir(mode=0o700)
    outfiles, deletes = [], []
    all_ready = True
    for t in a.target:
        row = report["targets"][t]
        rel = TARGETS[t]
        current = regular(child(a.project,rel))
        candidate = regular(child(a.work/"carrier/unsigned",rel))
        need(row["current_apk"] == str(current) and row["project_relative"] == rel
             and signed(row["authority"]) and row["payload_verified"] is True and row["layout"] == "rom",
             f"Carrier evidence is not bound to {t}")
        final = None
        if row["already_patched"] and signed(row["source_signature"]):
            # Even another valid signature container must not replace identical,
            # already-correct current contents.
            final = current
        elif a.signed_dir:
            final = regular(child(a.work/"carrier/verified", rel))
            need(str(final) == row["final_apk"] and signed(row["final_signature"])
                 and row["signed_return_verified"] is True and row["release_eligible"] is True,
                 f"Incomplete signed verification for {t}")
        if final:
            need(signed(driver.sig({"signer":a.port/"host_tools/android-build-tools/lib/apksigner.jar"},final)),
                 f"ROM stage final signature check failed: {t}")
        else:
            all_ready = False
        contract = archive_contract(a,t,row,current,candidate,final,apkio)
        needs_apk = None if final is None else not filecmp.cmp(current, final, shallow=False)
        will_change = (not row["already_patched"]) if needs_apk is None else needs_apk
        crumbs = sidecars(a,row,will_change)
        deletes.extend(crumbs)
        if needs_apk:
            dest = child(preview,rel,False)
            dest.parent.mkdir(parents=True,exist_ok=True)
            api(a,"copy",final,dest)
            os.chmod(dest,stat.S_IMODE(current.stat().st_mode))
            outfiles.append(rel)
        state["targets"][t] = {"package":row["package"],"current_signature":row["source_signature"],
              "reference_signature":row["authority"], "candidate_signature":row["candidate_signature"],
              "candidate":str(candidate.relative_to(a.work)), "original_version":row["version_before"],
              "stage_version":row["version_after"], "ready_for_preinstall":final is not None,
              "needs_apk_write":needs_apk, "class_owners":row["final_class_owners"],
              "companion_removal_if_eligible":crumbs, **contract}
    for part in ("product","system_ext"):
        removal = [n for n in deletes if n.startswith(part+"/")]
        if removal:
            outfiles += metadata(a,preview,part,removal)
    need(before == after(), "Current APK changed concurrently during staging")
    state["real_project_written"] = False
    state["sidecar_metadata_preflight"] = True
    if not all_ready:
        state["status"] = "review_only"
        state["reason"] = "The public APK transaction does not sign modified bytes. This run has no verified original-signer return."
        return
    delta = {"write_files":sorted(set(outfiles)), "create_directories":[],
             "remove_files_with_matching_metadata":sorted(set(deletes))}
    if any(delta.values()):
        ready = a.work/"ready.tmp"
        ready.mkdir(mode=0o700)
        for n in delta["write_files"]:
            api(a,"copy",regular(child(preview,n)),child(ready,n,False))
        write_json(ready/"operations.json",delta)
        ready.rename(a.work/"ready")
        state["status"] = "ready"
    else:
        state["status"] = "unchanged"
    state["operations"] = delta


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("port","project","work"):
        p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--features-root",type=Path,default=HERE.parent)
    p.add_argument("--reference-project",type=Path)
    p.add_argument("--target",choices=TARGETS,action="append")
    p.add_argument("--signed-dir",type=Path)
    p.add_argument("--require-original-zip-layout",action="store_true",
                   help="Require the legacy original whole-APK ZIP layout even for an authentic signed return")
    p.add_argument("--require-ready",action="store_true")
    a = p.parse_args()
    a.target = a.target or list(TARGETS)
    need(len(set(a.target))==len(a.target), "Duplicate requested target")
    for name in ("project","port","features_root"):
        setattr(a,name,absolute(getattr(a,name)))
    a.reference_project=absolute(a.reference_project or a.project)
    if a.signed_dir:
        a.signed_dir=absolute(a.signed_dir)
    a.work=absolute(a.work,False)
    need(a.work.parent.is_dir() and not a.work.exists(), "--work must be fresh and have an existing parent")
    for other in (a.project,a.port,a.features_root,a.reference_project,a.signed_dir):
        if other:
            need(a.work!=other and a.work not in other.parents and other not in a.work.parents,
                 "--work must not overlap a protected input directory")
    a.work.mkdir(mode=0o700)
    state={"schema":1,"status":"running","selected":a.target,"targets":{},"operations":None,
           "device_test":False,"real_project_written":False}
    try:
        stage(a,state)
    except Exception as err:
        state.update(status="failed",error=str(err))
        raise
    finally:
        write_json(a.work/"report.json",state)
    print(str(a.work/"report.json")+": "+state["status"])
    return 3 if a.require_ready and state["status"]=="review_only" else 0


if __name__=="__main__":
    try:
        sys.exit(main())
    except (ValueError,OSError,KeyError,RuntimeError,zipfile.BadZipFile) as exc:
        print("ROM UI stage: "+str(exc),file=sys.stderr)
        sys.exit(1)
