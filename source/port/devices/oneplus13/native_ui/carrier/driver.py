#!/usr/bin/env python3
"""Build isolated ROM UI candidates; verify an external original-signer return."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
from apkio import (CALCULATE, CLOCK_HELPER, DEX, EVALUATE,
                   SETTINGS, TARGETS, compare, dexname, inventory, number,
                   payloads_equal, require, safe_entries, smalidir, unsigned)
from manifest import identity

HERE = Path(__file__).resolve().parent
PACKAGES = {"settings": "com.android.settings", "aod": "com.miui.aod", "systemui": "com.android.systemui"}
PIN = "c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025"
CHANGES = {"settings": {SETTINGS}, "aod": {CALCULATE}, "systemui": {EVALUATE}}


def save(path, v):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(v, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def regular(p):
    require(not p.is_symlink() and p.is_file(), f"Expected regular input: {p}")
    return p


def under(root, rel):
    p = root / rel
    require(p.resolve() == p, f"Symlink in path: {p}")
    return regular(p)


def identical(first, second):
    return (first.stat().st_size == second.stat().st_size
            and payloads_equal(first.open("rb"), second.open("rb")))


DEFAULT_FIELD = re.compile(rb"(?m)^(\.field\s+(?=[^\n]*\bstatic\b)[^\n]+?:)(\S+) = ([^\n]+)$")


def dex_default_fields(text):
    # The DEX writer omits explicit trailing default entries in static_values.
    # Only normalize the JVM default for the *declared* type, never instructions.
    def sub(m):
        desc, value = m[2], m[3]
        defaults = {b"Z": (b"false",), b"B": (b"0x0t",), b"S": (b"0x0s",),
                    b"C": (b"'\\u0000'",), b"I": (b"0x0",), b"J": (b"0x0L",),
                    b"F": (b"0.0f",), b"D": (b"0.0",)}
        if value in defaults.get(desc, ()) or (desc[:1] in (b"L", b"[") and value == b"null"):
            return m[1]+desc
        return m[0]
    # String-pool growth can widen the index operand without changing its literal or destination.
    text = re.sub(rb"(?m)^(    const-string)/jumbo(?= [vp][0-9]+, )", rb"\1", text)
    return DEFAULT_FIELD.sub(sub, text)


def command(args, check=True):
    result = subprocess.run(list(map(str, args)), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1"})
    if check and result.returncode:
        raise ValueError(f"{Path(str(args[0])).name} failed ({result.returncode}): {result.stdout[-3500:]}")
    return result


def sig(tools, path):
    p = command(["java", "-Dfile.encoding=UTF-8", "-jar", tools["signer"], "verify", "--verbose", "--print-certs", path], False)
    cert = re.findall(r"(?m)^(?:Signer #[1-9]\d*|V3\.0 Signer:) certificate SHA-256 digest: ([0-9a-f]{64})[ \t]*$", p.stdout)
    v3 = bool(re.search(r"(?m)^Verified using v3 scheme .*: true\s*$", p.stdout))
    count = re.findall(r"(?m)^Number of signers: ([0-9]+)[ \t]*$",p.stdout)
    # A verified archive with an ambiguous identity is not adequate for this single-authority profile.
    if count != ["1"] or len(cert) != 1:
        cert = []
    return {"valid": p.returncode == 0, "v3": v3, "cert_sha256": cert,
            "diagnostic": "" if p.returncode == 0 else p.stdout[:460]}


def badging(tools, path):
    text = command([tools["aapt"], "dump", "badging", path]).stdout
    first = next((line for line in text.splitlines() if line.startswith("package: ")), "")
    d = dict(re.findall(r"([A-Za-z]+)='([^']*)'", first))
    require(d.get("versionCode", "").isdigit() and "versionName" in d and d["name"], "Cannot read version with aapt2")
    return {"versionCode": int(d["versionCode"]), "versionName": d["versionName"], "package": d["name"]}


def dex_api(ver):
    return {"035": 23, "037": 25, "038": 27, "039": 29, "040": 35}[ver]


def apktool(tools, *args):
    return command(["java", "-Dfile.encoding=UTF-8", "-Xmx1200m", "-jar", tools["apktool"], *args])


def unpack(apk, target, root, scratch, tools):
    """Disassemble the DEX files that own the declared classes, keeping their actual numbers."""
    root.mkdir()
    versions = {}
    with zipfile.ZipFile(apk) as z:
        dexes, owners, mapped = inventory(z, target)
        names = set(owners.values())
        for name in dexes:
            location = root / smalidir(name)
            if name not in names:
                location.mkdir()
                continue
            with tempfile.TemporaryDirectory(prefix="dis-", dir=scratch) as d:
                d = Path(d)
                raw = z.read(name)
                versions[name] = raw[4:7].decode("ascii")
                with zipfile.ZipFile(d/"part.jar", "x") as tmp:
                    tmp.writestr("classes.dex", raw)
                apktool(tools, "d", "-j", "2", "-r", "-o", d/"out", d/"part.jar")
                require((d/"out/smali").is_dir(), f"Did not disassemble {name}")
                (d/"out/smali").rename(location)
    return dexes, owners, mapped, versions


def assemble(smali, version, output, tmp, tools):
    # A one-DEX APKTool project avoids ever decoding/serializing resources or the manifest.
    with tempfile.TemporaryDirectory(prefix="asm-", dir=tmp) as d:
        d = Path(d)
        (d/"apktool.yml").write_text(
            f"version: 3.0.3\napkFileName: part.jar\nsdkInfo:\n  minSdkVersion: {dex_api(version)}\ndoNotCompress:\n- dex\n")
        smali.rename(d/"smali")
        try:
            apktool(tools, "b", "-j", "2", "-o", d/"out.jar", d)
        finally:
            (d/"smali").rename(smali)
        with zipfile.ZipFile(d/"out.jar") as z:
            require(safe_entries(z) == ["classes.dex"], "Unexpected assembler members")
            raw = z.read("classes.dex")
            require(raw[:8] == f"dex\n{version}\0".encode(), "Assembler changed DEX version")
            output.write_bytes(raw)


def feature(tools, target, tree, verify):
    base = tools["features"]
    if target == "settings":
        calls = [[base/"settings/settings.py", "--decoded", tree] + (["--verify"] if verify else [])]
    else:
        calls = [[base/"clock/patch_clock.py", "--target", target, "--smali-root", tree]
                 + (["--check"] if verify else [])]
    for args in calls:
        regular(args[0])
        command([sys.executable, "-B", *args])


def snapshot(root):
    result = {}
    for p in root.rglob("*"):
        require(not p.is_symlink(), "Symlink in feature output")
        if p.is_file():
            s = p.stat()
            result[p.relative_to(root).as_posix()] = (s.st_size, s.st_mtime_ns, s.st_ino)
    return result


def sibling_paths(apk, project):
    tails = [".odex", ".vdex", ".art", ".odex.fsv_meta", ".vdex.fsv_meta", ".art.fsv_meta"]
    result = []
    oat = apk.parent/"oat"
    if oat.is_dir():
        require(oat.resolve() == oat, "Unexpected oat symlink")
        for abi in sorted(oat.iterdir()):
            if abi.is_dir():
                require(abi.resolve() == abi, "Unexpected ISA symlink")
                result += [abi/(apk.stem+s) for s in tails]
    result += [apk.with_name(apk.name+s) for s in (".prof", ".bprof", ".fsv_meta", ".idsig")]
    result += [apk.with_suffix(s) for s in (".dm", ".dm.fsv_meta")]
    return [p.relative_to(project).as_posix() for p in result if p.exists()]


def examine(src, ref, target, a, tools):
    if target == "aod":
        leftover = a.project/"product/etc/op13matting"
        require(not os.path.lexists(leftover), "Retired segmentation resources remain; start from a clean ROM stage")
        # An OEM might already ship ORT; only reject a library not present in this matching donor.
        for so in ("libonnxruntime.so", "libonnxruntime4j_jni.so"):
            require(not os.path.lexists(src.parent/"lib/arm64"/so) or (ref.parent/"lib/arm64"/so).is_file(),
                    "Non-donor AOD runtime library remains; start from a clean ROM stage")
    with zipfile.ZipFile(src) as s, zipfile.ZipFile(ref) as r:
        dexes, owners, _ = inventory(s, target)
        package, procs = identity(s.read("AndroidManifest.xml"))
        require(package == PACKAGES[target], f"Unexpected {target} package: {package}")
        if target == "aod":
            require(":keyguardeditor" in procs, "AOD editor process is absent")
        manifest, reference = s.read("AndroidManifest.xml"), r.read("AndroidManifest.xml")
        cv, cp = tools["version"].manifest_info(manifest)
        rv, rp = tools["version"].manifest_info(reference)
        at, code = cp["versionCode"]["offset"], cv["versionCode"]
        ar, original = rp["versionCode"]["offset"], rv["versionCode"]
        require(at == ar and manifest[:at] == reference[:ar] and manifest[at+4:] == reference[ar+4:]
                and code in (original, 2147483647), "Donor/current manifest differs outside existing versionCode convention")
        original_badge = badging(tools, src)
        require(original_badge["versionCode"] == code and original_badge["package"] == package, "aapt2 input mismatch")
    authority = sig(tools, ref)
    require(authority["valid"] and authority["v3"] and authority["cert_sha256"] == [PIN],
            f"Original authority is not the verified MIUI signer: {ref}")
    srcsig = authority if src == ref else sig(tools, src)
    if srcsig["valid"]:
        require(srcsig["v3"] and srcsig["cert_sha256"] == [PIN], f"Wrong current signer: {src}")
    release_note = "Package signing and image/AVB acceptance are separate; no on-device verification."
    return {"project_relative": TARGETS[target][0], "current_apk": str(src), "final_apk": None,
            "package": package, "source_signature": srcsig, "authority": authority, "version_before": original_badge,
            "current_dexes": dexes, "class_owners": owners, "already_patched": None, "needs_write": None,
            "standalone_signature_valid": None, "release_eligible": False, "release_note": release_note,
            "precompiled_and_companions": sibling_paths(src, a.project)}


def build(src, target, a, tools, item, scratch):
    tree = scratch/"decoded"
    dexes, owners, orig_map, versions = unpack(src, target, tree, scratch, tools)
    pre = snapshot(tree)
    feature(tools, target, tree, False)
    post = snapshot(tree)
    require(set(pre) <= set(post), "Feature deleted files from decode tree")
    diff = set(k for k, v in post.items() if pre.get(k) != v)
    owned = {smalidir(owners[d])+"/"+d[1:-1]+".smali" for d in CHANGES[target]}
    prepared = {}
    if target == "aod":
        owned.add(smalidir(owners[CALCULATE])+"/"+CLOCK_HELPER[1:-1]+".smali")
    changed_dex = set()
    for name in sorted(diff):
        if name in owned:
            root = name.split("/")[0]
            changed_dex.add(next(i for i in dexes if smalidir(i) == root))
        else:
            raise ValueError(f"Out-of-contract feature write: {name}")
    feature(tools, target, tree, True)
    # These paths reflect the exact source contents; do not regenerate an unmodified donor DEX.
    for name in sorted(changed_dex, key=number):
        raw = scratch/name
        assemble(tree/smalidir(name), versions[name], raw, scratch, tools)
        prepared[name] = raw
    if prepared:
        with zipfile.ZipFile(src) as z:
            raw = z.read("AndroidManifest.xml")
        before, positions = tools["version"].manifest_info(raw)
        at, code = positions["versionCode"]["offset"], before["versionCode"]
        if code != 2147483647:
            out, updated = tools["version"].patch_version(raw)
            require(updated["versionCode"] == 2147483647 and out[:at] == raw[:at]
                    and raw[at+4:] == out[at+4:], "Manifest mutation exceeds versionCode")
            m = scratch/"AndroidManifest.xml"
            m.write_bytes(out)
            prepared[m.name] = m
    candidate = a.work/"unsigned"/TARGETS[target][0]
    candidate.parent.mkdir(parents=True)
    if prepared:
        skipped = unsigned(src, scratch/"unaligned.apk", prepared)
        command([tools["align"], "-f", "-P", "16", "4", scratch/"unaligned.apk", candidate])
        with zipfile.ZipFile(src) as z:
            new = set(prepared)-set(z.namelist())
        compare(src, candidate, set(prepared)-new, new, skipped)
    else:
        skipped, new = set(), set()
        shutil.copyfile(src, candidate)
    command([tools["align"], "-c", "-P", "16", "4", candidate])
    if prepared:
        with zipfile.ZipFile(candidate) as z:
            for name, path in prepared.items():
                require(payloads_equal(z.open(name), path.open("rb")), f"Repack mismatch at {name}")
        after = scratch/"readback"
        _, final_owners, current_map, _ = unpack(candidate, target, after, scratch, tools)
        feature(tools, target, after, True)
        # Feature checks validate edited methods irrespective of encoded label names; compare
        # every untouched class in rebuilt prior DEXes against original disassembly.
        checked = 0
        for name in changed_dex:
            before_root, after_root = tree/smalidir(name), after/smalidir(name)
            for current in before_root.rglob("*.smali"):
                rel = current.relative_to(before_root)
                if (Path(smalidir(name))/rel).as_posix() in owned:
                    continue
                old, new_text = current.read_bytes(), (after_root/rel).read_bytes()
                require(old == new_text or dex_default_fields(old) == dex_default_fields(new_text),
                        f"Undeclared smali roundtrip change: {name}:{rel}")
                checked += 1
        item["unmodified_classes_compared_in_rebuilt_dex"] = checked
        # No original class is lost or moved, no undeclared implementation can enter a DEX.
        for d, dex in orig_map.items():
            require(current_map.get(d) == dex, f"Lost or moved class: {d!r}")
        expected_new = set()
        if target == "aod":
            expected_new.add(CLOCK_HELPER.encode())
        require(set(current_map)-set(orig_map) == expected_new-set(orig_map), "Unexpected added classes")
    else:
        # The exact byte copy was already decoded and verified.
        final_owners = owners
        require(identical(src, candidate), "No-op candidate differs")
    signer = sig(tools, candidate)
    ver = badging(tools, candidate)
    require(ver["versionCode"] == (2147483647 if prepared else item["version_before"]["versionCode"])
            and ver["versionName"] == item["version_before"]["versionName"], "Final aapt2 version disagrees")
    if prepared:
        require(not signer["valid"], "Modified unsigned candidate unexpectedly verifies")
    item.update(final_apk=str(candidate), already_patched=not bool(prepared), needs_write=bool(prepared),
                changed_entries=sorted(set(prepared)-new), added_entries=sorted(new),
                removed_signing_entries=sorted(skipped), final_class_owners=final_owners,
                standalone_signature_valid=signer["valid"], candidate_signature=signer, release_eligible=False,
                version_after=ver, payload_verified=True, device_test=False, layout=a.layout)
    return candidate


def accept(src, expected, signed, target, a, tools, item, scratch):
    # The canonical payload was rebuilt from the current project in this call, not from an old report.
    dest = scratch/"signed-return.apk"
    shutil.copyfile(signed, dest)
    got = sig(tools, dest)
    require(got["valid"] and got["v3"] and got["cert_sha256"] == [PIN],
            f"External approval requires intact v3 and original MIUI signer: {target}")
    # v3 requires no ZIP member changes. No META-INF filename is treated as a content exemption.
    compare(expected, dest)
    command([tools["align"], "-c", "-P", "16", "4", dest])
    require(badging(tools, dest) == item["version_after"], "Signed return version mismatch")
    needs_write = not identical(src, dest)
    final = a.work/"signed-staging"/TARGETS[target][0]
    final.parent.mkdir(parents=True)
    dest.replace(final)
    item.update(final_apk=str(a.work/"verified"/TARGETS[target][0]), signed_return_verified=True,
                standalone_signature_valid=True, final_signature=got, release_eligible=True, needs_write=needs_write)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["plan", "build", "verify"])
    for k in ("project", "port", "work"):
        p.add_argument("--"+k, type=Path, required=True)
    p.add_argument("--reference-project", type=Path, help="Unmodified signed authority for this release")
    p.add_argument("--features-root", type=Path, default=HERE.parent)
    p.add_argument("--target", choices=TARGETS, action="append")
    p.add_argument("--signed-dir", type=Path)
    p.add_argument("--output-format", choices=["unsigned"], default="unsigned")
    p.add_argument("--layout", choices=["rom"], default="rom",
                   help="Clock code in existing DEX files; no partition resources are required")
    a = p.parse_args()
    a.work = a.work.absolute()
    a.project, a.port = a.project.resolve(strict=True), a.port.resolve(strict=True)
    a.features_root = a.features_root.resolve(strict=True)
    a.reference_project = (a.reference_project or a.project).resolve(strict=True)
    if a.mode == "verify":
        require(a.signed_dir is not None, "verify requires --signed-dir with official same-signer returns")
    else:
        require(a.signed_dir is None, "--signed-dir is only used by verify")
    if a.signed_dir:
        a.signed_dir = a.signed_dir.resolve(strict=True)
    require(a.work == a.work.resolve() and not a.work.exists() and a.work.parent.is_dir(), "--work must be a fresh directory with an existing parent")
    for path in (a.port, a.project, a.reference_project, a.features_root, a.signed_dir):
        if path:
            require(a.work != path and path not in a.work.parents and a.work not in path.parents,
                    "--work must be separate from ROM, authority, signed returns and feature source")
    a.work.mkdir(mode=0o700)
    selected = a.target or list(TARGETS)
    state = {"schema": 1, "mode": a.mode, "layout": a.layout, "status": "running", "targets": {}, "selected": selected,
             "project": str(a.project), "reference_project": str(a.reference_project), "device_test": False}
    try:
        require(len(set(selected)) == len(selected), "Duplicate --target")
        if os.name == "nt":
            rt = Path(os.environ["OP13_RUNTIME_ROOT"]) if os.environ.get("OP13_RUNTIME_ROOT") else None
            align_str = shutil.which("zipalign") or (str(rt / "tools/bin/zipalign.exe") if rt and (rt / "tools/bin/zipalign.exe").is_file() else "")
            aapt_str = shutil.which("aapt2") or (str(rt / "tools/bin/aapt2.exe") if rt and (rt / "tools/bin/aapt2.exe").is_file() else "")
            require(bool(align_str) and bool(aapt_str), "Missing Windows zipalign or aapt2")
            align_bin, aapt_bin = regular(Path(align_str)), regular(Path(aapt_str))
        else:
            align_bin = regular(a.port/"host_tools/sdk-build-tools/zipalign")
            aapt_bin = regular(a.port/"devices/oneplus13/camera_c17/tools/aapt2")
        tools = {"features": a.features_root, "apktool": regular(a.port/"host_tools/apktool_3.0.3.jar"),
                 "align": align_bin,
                 "aapt": aapt_bin,
                 "signer": regular(a.port/"host_tools/android-build-tools/lib/apksigner.jar")}
        vpath = regular(a.port/"common/privacy_cloud_patch/apk_io.py")
        spec = importlib.util.spec_from_file_location("port_typed_version", vpath)
        tools["version"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tools["version"])
        for target in selected:
            src = under(a.project, TARGETS[target][0])
            ref = under(a.reference_project, TARGETS[target][0])
            item = state["targets"][target] = examine(src, ref, target, a, tools)
            if a.mode == "plan":
                continue
            with tempfile.TemporaryDirectory(prefix=target+"-", dir=a.work) as d:
                candidate = build(src, target, a, tools, item, Path(d))
                if a.mode == "verify":
                    signed = under(a.signed_dir, TARGETS[target][0])
                    accept(src, candidate, signed, target, a, tools, item, Path(d))
        if a.mode == "verify":
            (a.work/"signed-staging").rename(a.work/"verified")
        state["status"] = {"plan":"planned","build":"candidate_only","verify":"verified_signed"}[a.mode]
    except Exception as error:
        state["status"], state["error"] = "failed", str(error)
        for item in state["targets"].values():
            item["release_eligible"] = False
        if (a.work/"signed-staging").is_dir():
            shutil.rmtree(a.work/"signed-staging")
        raise
    finally:
        save(a.work/"report.json", state)
    print(a.work/"report.json")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, IndexError, struct.error, zipfile.BadZipFile) as error:
        print("Native UI carrier: " + str(error), file=sys.stderr)
        raise SystemExit(1)

