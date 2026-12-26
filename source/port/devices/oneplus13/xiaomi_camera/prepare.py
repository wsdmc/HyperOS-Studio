#!/usr/bin/env python3
"""Prepare the authorized fixed r59 APK and remove only its obsolete sidecars."""
from __future__ import annotations

import argparse
import filecmp
import importlib.util
import json
import mmap
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
PACKAGE = "com.android.camera"
APK_NAME = "MiuiCamera.apk"
ISAS = ("arm", "arm64", "x86", "x86_64", "riscv64")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_path(root, relative, *, missing=False, directory=False):
    rel = PurePosixPath(relative)
    require(bool(rel.parts) and not rel.is_absolute() and str(rel) == relative
            and ".." not in rel.parts and "\\" not in relative
            and not any(char.isspace() for char in relative), "Unsafe relative path: " + relative)
    path = root
    for component in rel.parts:
        path /= component
        require(not path.is_symlink(), "Symbolic link is unsupported: " + str(path))
        if path != root / relative and path.exists():
            require(path.is_dir(), "Parent is not a directory: " + str(path))
    require(path.resolve().is_relative_to(root.resolve()), "Path escaped project: " + relative)
    if path.exists():
        require(path.is_dir() if directory else path.is_file(), "Unexpected path type: " + relative)
    else:
        require(missing, "Required input missing: " + relative)
    return path


def file_stamp(path):
    if not path.exists():
        return None
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_mode, info.st_uid, info.st_gid]


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def load_tool(port, name):
    path = safe_path(port, "tools/" + name + ".py")
    spec = importlib.util.spec_from_file_location("xiaomi_camera_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def locate_target(project):
    found = []
    for relative in ("product/app", "product/priv-app"):
        parent = safe_path(project, relative, missing=True, directory=True)
        if not parent.exists():
            continue
        for candidate in sorted(parent.glob("*/" + APK_NAME)):
            found.append(safe_path(project, candidate.relative_to(project).as_posix()))
    require(len(found) <= 1, "Multiple MiuiCamera.apk targets: " + ", ".join(map(str, found)))
    if not found:
        return None
    target = found[0]
    other_apks = [path.name for path in target.parent.glob("*.apk") if path != target]
    require(not other_apks, "Unsupported split/shared camera APK directory: " + ", ".join(other_apks))
    return target


def apk_info(path, aapt2):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), "Duplicate APK archive members: " + str(path))
        require({"AndroidManifest.xml", "resources.arsc", "classes.dex"} <= set(names),
                "APK lacks manifest, resources or primary DEX: " + str(path))
        # Reading the small manifest checks its ZIP CRC without decoding the APK.
        archive.read("AndroidManifest.xml")
    result = subprocess.run([aapt2, "dump", "badging", str(path)],
                            capture_output=True, text=True, encoding="utf8", errors="replace")
    require(result.returncode == 0, "aapt2 could not read APK: " + result.stderr.strip())
    identities = re.findall(
        r"^package: name='([^']+)' versionCode='([0-9]+)' versionName='([^']*)'(?: .*)?$",
        result.stdout, re.MULTILINE)
    require(len(identities) == 1, "Missing or ambiguous APK package identity: " + str(path))
    package, version, version_name = identities[0]
    require(package == PACKAGE, "Unexpected camera package: " + package)
    return {"package": package, "version_code": int(version), "version_name": version_name,
            "members": len(names),
            "dex_members": sorted(name for name in names if re.fullmatch(r"classes(?:[2-9]|[1-9][0-9]+)?\.dex", name))}


def stale_paths(target, project):
    relative = target.relative_to(project).as_posix()
    folder = target.parent.relative_to(project)
    paths = [relative + suffix for suffix in
             (".fsv_meta", ".prof", ".bprof", ".prof.fsv_meta", ".bprof.fsv_meta")]
    # ART may split compiled images by secondary DEX. Derive only real DEX
    # names from the current and replacement APKs, never delete a wildcard.
    dex_stems = set()
    for apk in (target, HERE / "assets/MiuiCamera.apk"):
        with zipfile.ZipFile(apk) as archive:
            dex_stems.update(Path(name).stem for name in archive.namelist()
                             if re.fullmatch(r"classes(?:[2-9]|[1-9][0-9]+)\.dex", name))
    stems = [target.stem] + [target.stem + "-" + dex for dex in sorted(dex_stems)]
    for isa in ISAS:
        for stem in stems:
            for extension in (".odex", ".vdex", ".art"):
                base = (folder / "oat" / isa / (stem + extension)).as_posix()
                paths.extend((base, base + ".fsv_meta"))
    return paths


def validate_context_rows(meta, rows, relative, kind):
    key = "/" + relative if kind == "contexts" else relative
    matching = [row.split() for row in rows if meta.metadata_key(row, kind) == key]
    require(matching, "Existing camera target lacks exact " + kind + ": " + relative)
    require(all(row[1:] == matching[0][1:] for row in matching),
            "Conflicting camera target " + kind + ": " + relative)
    row = matching[0]
    if kind == "fsconfig":
        require(len(row) >= 4 and row[1].isdecimal() and row[2].isdecimal()
                and re.fullmatch(r"[0-7]{3,4}", row[3]), "Invalid camera fsconfig inode fields")
    else:
        require(len(row) in (2, 3) and row[-1].startswith("u:object_r:"),
                "Invalid camera contexts entry")
    return row


def prepare(project, port, staging, contexts, fsconfig, result_path):
    require(staging.is_relative_to(project) and staging != project, "Staging is outside project")
    safe_path(project, staging.relative_to(project).as_posix(), directory=True)
    require(result_path.parent == staging.parent, "Result must use the framework configuration directory")
    safe_path(project, result_path.relative_to(project).as_posix(), missing=True)
    target = locate_target(project)
    report = {
        "schema": 1, "module": "xiaomi_camera", "revision": "r59",
        "mode": "user_authorized_fixed_apk", "project": str(project),
        "new_signature": False, "apk_rebuilt": False, "device_test_performed": False,
        "result": str(result_path), "metadata": [], "stale_cleanup": [],
    }
    plan = {"project": str(project), "result": str(result_path), "checks": [],
            "target": None, "replace": False, "cleanup": [], "metadata": []}
    (staging / "metadata.tsv").write_text("", encoding="utf8")
    (staging / "cleanup.txt").write_text("", encoding="utf8")
    if target is None:
        report.update(state="skipped_missing_target", warning="当前 product/app 或 priv-app 中没有 MiuiCamera.apk")
        (staging / "operation.txt").write_text("skip\n", encoding="utf8")
        write_json(staging / "manifest.json", report)
        write_json(staging / "plan.json", plan)
        return
    aapt2 = shutil.which("aapt2")
    require(aapt2, "Missing aapt2 on PATH; required only for APK identity inspection")
    source = safe_path(HERE, "assets/MiuiCamera.apk")
    contract_path = safe_path(HERE, "assets/manifest.json")
    contract = json.loads(contract_path.read_text(encoding="utf8"))
    require(contract.get("revision") == "r59" and contract.get("fixed_asset_user_authorized") is True,
            "Fixed camera authorization contract is invalid")
    require(source.stat().st_size == contract["bytes"], "Fixed r59 APK size differs from contract")
    fixed = apk_info(source, aapt2)
    require(all(fixed[key] == contract[key] for key in ("package", "version_code", "version_name", "members")),
            "Fixed r59 APK identity differs from contract")
    require(len(fixed["dex_members"]) == contract["dex_count"], "Fixed r59 DEX set differs from contract")
    signing = load_tool(port, "apk_signing_block")
    try:
        with source.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            block, pair_ids = signing.read_signing_block(data)
    except signing.SigningBlockError as error:
        raise ValueError("Invalid fixed r59 signing material: " + str(error)) from error
    require(len(block) == contract["signing_block_bytes"], "Fixed r59 signing material differs from contract")
    before = apk_info(target, aapt2)
    relative = target.relative_to(project).as_posix()
    allowed_stale = stale_paths(target, project)
    cleanup = []
    for path in allowed_stale:
        existing = safe_path(project, path, missing=True)
        plan["checks"].append({"path": str(existing), "stamp": file_stamp(existing)})
        if existing.exists():
            cleanup.append(path)
    meta = load_tool(port, "partition_metadata")
    require(contexts != fsconfig and contexts.parent == staging.parent and fsconfig.parent == staging.parent,
            "Metadata destinations differ from the selected framework configuration")
    for kind, destination in (("contexts", contexts), ("fsconfig", fsconfig)):
        safe_path(project, destination.relative_to(project).as_posix())
        original = meta.read_lines(destination)
        target_row = validate_context_rows(meta, original, relative, kind)
        revised = original
        for path in allowed_stale:
            revised = meta.remove_prefix(revised, kind, "/" + path if kind == "contexts" else path)
        # Public metadata operations deduplicate all keyed paths while preserving comments.
        candidate = staging / ("product-" + kind + ".prepared")
        meta.write_lines(candidate, revised, kind)
        report["metadata"].append({"kind": kind, "target": str(destination),
                                   "target_entry_preserved": target_row,
                                   "public_api": "partition_metadata.remove_prefix/write_lines"})
        plan["metadata"].append({"source": str(candidate), "target": str(destination)})
        plan["checks"].append({"path": str(destination), "stamp": file_stamp(destination)})
    plan["checks"].extend({"path": str(path), "stamp": file_stamp(path)}
                          for path in (target, source, contract_path, result_path))
    replace = not filecmp.cmp(source, target, shallow=False)
    plan.update(target=relative, replace=replace, cleanup=cleanup)
    report.update(
        state="prepared", target=relative, source="assets/MiuiCamera.apk",
        source_bytes=contract["bytes"], input_apk=before, fixed_apk=fixed,
        apk_replacement_needed=replace, stale_cleanup=cleanup,
        stale_metadata_candidates=allowed_stale,
        signing={"retained_block_bytes": len(block),
                 "scheme_ids": [hex(value) for value in pair_ids],
                 "cryptographic_signature_validation_claimed": False},
        source_validation="r59 fixed artifact contract; direct bytes copied without rebuilding",
        runtime_scope="67 photo watermark IDs previously downloaded; cloud ZIPs remain normal private app data",
    )
    (staging / "operation.txt").write_text("replace\n" if replace else "keep\n", encoding="utf8")
    (staging / "target.txt").write_text(relative + "\n", encoding="utf8")
    (staging / "cleanup.txt").write_text("".join(path + "\n" for path in cleanup), encoding="utf8")
    (staging / "metadata.tsv").write_text(
        "".join(Path(row["source"]).as_posix() + "\t" + Path(row["target"]).as_posix() + "\n" for row in plan["metadata"]), encoding="utf8")
    write_json(staging / "manifest.json", report)
    write_json(staging / "plan.json", plan)


def validate_plan(project, staging):
    plan = json.loads((staging / "plan.json").read_text(encoding="utf8"))
    require(plan["project"] == str(project), "Prepared plan belongs to another project")
    if plan["target"] is not None:
        target = safe_path(project, plan["target"])
        require(target == locate_target(project), "Camera target changed after preparation")
        allowed = set(stale_paths(target, project))
        require(set(plan["cleanup"]) <= allowed, "Unexpected cleanup path")
        for relative in plan["cleanup"]:
            safe_path(project, relative)
    for item in plan["checks"]:
        path = Path(item["path"])
        root = HERE if path.is_relative_to(HERE) else project
        safe_path(root, path.relative_to(root).as_posix(), missing=item["stamp"] is None)
        require(file_stamp(path) == item["stamp"], "Input changed after preparation: " + str(path))
    for item in plan["metadata"]:
        safe_path(staging, Path(item["source"]).relative_to(staging).as_posix())
        safe_path(project, Path(item["target"]).relative_to(project).as_posix())


def mark_installed(staging):
    report = json.loads((staging / "manifest.json").read_text(encoding="utf8"))
    if report["state"] != "skipped_missing_target":
        report["state"] = "installed" if report["apk_replacement_needed"] else "already_installed"
    write_json(staging / "manifest.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--port", type=Path)
    parser.add_argument("--contexts", type=Path)
    parser.add_argument("--fsconfig", type=Path)
    parser.add_argument("--result", type=Path)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--mark-installed", action="store_true")
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    staging = args.staging.resolve(strict=True)
    require(staging.is_relative_to(project) and staging != project, "Staging is outside project")
    safe_path(project, staging.relative_to(project).as_posix(), directory=True)
    if args.validate:
        validate_plan(project, staging)
    elif args.mark_installed:
        mark_installed(staging)
    else:
        require(all(value is not None for value in (args.port, args.contexts, args.fsconfig, args.result)),
                "Preparation requires port and framework-provided metadata/result paths")
        prepare(project, args.port.resolve(strict=True), staging,
                args.contexts, args.fsconfig, args.result)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, KeyError, zipfile.BadZipFile) as error:
        print("! 小米相机准备失败：" + str(error), file=sys.stderr)
        raise SystemExit(1)
