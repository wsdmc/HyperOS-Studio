"""Preflight and stage APK/cache metadata before existing tools publish anything."""
from pathlib import Path, PurePosixPath
import argparse
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys

TARGETS = {
    "product/priv-app/MIShare/MIShare.apk",
    "product/app/MiLinkOS4Cn/MiLinkOS4Cn.apk",
}
SUFFIXES = (".fsv_meta", ".prof", ".bprof")
METADATA_PAIRS = {
    ("DNA_config/product_contexts.txt", "DNA_config/product_fsconfig.txt"),
    ("config/product_file_contexts", "config/product_fs_config"),
}


def absolute(value):
    path = Path(value)
    if ".." in path.parts:
        raise ValueError("Parent traversal is unsupported: " + str(path))
    return Path(os.path.abspath(path))


def no_symlink_parents(path):
    for parent in reversed(path.parents):
        if parent.is_symlink():
            raise ValueError("Symlink parent is unsafe: " + str(parent))
        if parent.exists() and not parent.is_dir():
            raise ValueError("Parent is not a directory: " + str(parent))


def regular(path):
    no_symlink_parents(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected independent regular file, no symlink/hardlink: " + str(path))
    return info


def properties(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_uid, info.st_gid]


def snapshot(root):
    no_symlink_parents(root)
    if not os.path.lexists(root):
        return {str(root): None}
    result = {}
    pending = [root]
    while pending:
        path = pending.pop()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise ValueError("Unsafe/unknown cache path type: " + str(path))
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise ValueError("Cache hardlink is unsafe: " + str(path))
        result[str(path)] = properties(path)
        if stat.S_ISDIR(info.st_mode):
            pending.extend(sorted(path.iterdir(), reverse=True))
    return result


def cache_paths(project, target):
    apk = project / target
    return [apk.parent / "oat", *(Path(str(apk) + suffix) for suffix in SUFFIXES)]


def validate_layout(project, target, contexts, fsconfig, port):
    project, contexts, fsconfig, port = map(absolute, (project, contexts, fsconfig, port))
    no_symlink_parents(project)
    if project.is_symlink() or not project.is_dir():
        raise ValueError("Project must be a real directory")
    if target not in TARGETS or PurePosixPath(target).as_posix() != target:
        raise ValueError("Unknown APK publication target: " + target)
    apk = project / target
    regular(apk)
    for path in (contexts, fsconfig):
        try:
            path.relative_to(project)
        except ValueError as exc:
            raise ValueError("Metadata is outside project") from exc
        regular(path)
    relative_metadata = (contexts.relative_to(project).as_posix(), fsconfig.relative_to(project).as_posix())
    if relative_metadata not in METADATA_PAIRS:
        raise ValueError("Unknown product metadata profile/path pair")
    if contexts == fsconfig or os.path.samefile(contexts, fsconfig):
        raise ValueError("Contexts/fsconfig must be independent")
    tool = port / "tools/partition_metadata.py"
    regular(tool)
    cached = {}
    for path in cache_paths(project, target):
        # All recursive removals are exact current-target descendants.
        path.relative_to(apk.parent)
        cached.update(snapshot(path))
    return project, apk, contexts, fsconfig, tool, cached


def validate_metadata(path, kind):
    """Validate retained syntax; deletion/normalization stays with repository CLI."""
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="surrogateescape").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split()
        if "\0" in line:
            raise ValueError(f"NUL in metadata: {path}:{number}")
        if kind == "contexts":
            if len(fields) not in (2, 3) or (len(fields) == 3 and fields[1] not in ("--", "-b", "-c", "-d", "-f", "-l", "-p", "-s")):
                raise ValueError(f"Malformed contexts entry: {path}:{number}")
            if not fields[0].startswith("/") or not re.fullmatch(r"[A-Za-z0-9_]+:[A-Za-z0-9_]+:[A-Za-z0-9_]+:s[0-9]+(?:[:A-Za-z0-9_,.\-]*)", fields[-1]):
                raise ValueError(f"Malformed contexts path/label: {path}:{number}")
            try:
                re.compile(fields[0])
            except re.error as exc:
                raise ValueError(f"Malformed contexts expression: {path}:{number}") from exc
        else:
            # Original unpackers may retain the filesystem-root sentinel alongside product/.
            if len(fields) < 4 or (fields[0].startswith("/") and fields[0] != "/") or ".." in PurePosixPath(fields[0]).parts:
                raise ValueError(f"Malformed fsconfig path/fields: {path}:{number}")
            if not fields[1].isdigit() or not fields[2].isdigit() or not re.fullmatch(r"[0-7]{3,4}", fields[3]):
                raise ValueError(f"Malformed fsconfig uid/gid/mode: {path}:{number}")
            if any(not re.fullmatch(r"capabilities=(?:0x[0-9A-Fa-f]+|[0-9]+)", field) for field in fields[4:]):
                raise ValueError(f"Unknown fsconfig extension: {path}:{number}")


def stage_metadata(tool, contexts, fsconfig, destination, prefixes):
    destination.mkdir()
    staged, commands = {}, []
    for kind, source in (("contexts", contexts), ("fsconfig", fsconfig)):
        validate_metadata(source, kind)
        target = destination / (kind + ".txt")
        shutil.copy2(source, target)
        info = source.stat()
        os.chown(target, info.st_uid, info.st_gid)
        for prefix in prefixes:
            command = [sys.executable, "-B", str(tool), "remove-prefix", "--kind", kind,
                       "--target", str(target), "--prefix", ("/" if kind == "contexts" else "") + prefix]
            run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
            commands.append({"argv": command, "exit_code": run.returncode, "output": run.stdout + run.stderr})
            if run.returncode:
                raise ValueError("Metadata staging failed: " + run.stdout + run.stderr)
        validate_metadata(target, kind)
        if os.name != "nt" and stat.S_IMODE(target.stat().st_mode) != stat.S_IMODE(info.st_mode):
            raise ValueError("Metadata staging changed mode")
        staged[kind] = target
    return staged, commands


def fresh_record(record, project):
    record = absolute(record)
    no_symlink_parents(record)
    if os.path.lexists(record) or record == project or project in record.parents:
        raise ValueError("Use a fresh publication record outside project")
    record.mkdir(parents=True)
    return record


def preflight(project, target, contexts, fsconfig, port, record):
    project, apk, contexts, fsconfig, tool, cached = validate_layout(project, target, contexts, fsconfig, port)
    inputs = {str(path): properties(path) for path in (apk, contexts, fsconfig)}
    record = fresh_record(record, project)
    # A non-partition prefix validates the entire surviving input without
    # changing a real entry, using the actual repository CLI.
    _, commands = stage_metadata(tool, contexts, fsconfig, record / "metadata",
                                 ["__interconnect_preflight_no_matching_path__"])
    if any(properties(Path(name)) != expected for name, expected in inputs.items()):
        raise ValueError("Input changed during preflight")
    result = {"status": "preflight_passed", "project": str(project), "target": target,
              "metadata_commands": commands, "project_modified": False,
              "paths": inputs, "cache_paths": cached}
    (record / "preflight.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def prepare(project, target, candidate, contexts, fsconfig, changed_entries, port, record):
    project, apk, contexts, fsconfig, tool, cached = validate_layout(project, target, contexts, fsconfig, port)
    candidate, changed_entries = map(absolute, (candidate, changed_entries))
    regular(candidate)
    regular(changed_entries)
    if os.path.samefile(candidate, apk) or candidate == project or project in candidate.parents:
        raise ValueError("Candidate must be independent and outside project")
    entries = changed_entries.read_text().splitlines()
    if len(entries) != len(set(entries)) or any(not re.fullmatch(r"classes(?:[2-9]|[1-9][0-9]+)?\.dex|AndroidManifest\.xml", item) for item in entries):
        raise ValueError("Unknown changed archive entry")
    inputs = {str(path): properties(path) for path in (apk, contexts, fsconfig, candidate, changed_entries)}
    record = fresh_record(record, project)
    # Validate all retained metadata even when no cache invalidation is needed.
    removed = cache_paths(project, target) if entries else []
    prefixes = [path.relative_to(project).as_posix() for path in removed]
    staged, commands = stage_metadata(tool, contexts, fsconfig, record / "metadata",
                                     prefixes or ["__interconnect_preflight_no_matching_path__"])
    staged_apk = record / apk.name
    shutil.copy2(candidate, staged_apk)
    apk_info = apk.stat()
    os.chmod(staged_apk, stat.S_IMODE(apk_info.st_mode))
    os.chown(staged_apk, apk_info.st_uid, apk_info.st_gid)
    if any(properties(Path(name)) != expected for name, expected in inputs.items()):
        raise ValueError("Publication input changed during staging")
    stages = {str(path): properties(path) for path in (staged_apk, *staged.values())}
    result = {"status": "prepared", "project": str(project), "target": target,
              "inputs": inputs, "cache_paths": cached, "stages": stages,
              "apk": {"source": str(staged_apk), "target": str(apk)},
              "metadata": [{"kind": kind, "source": str(staged[kind]), "target": str(path)}
                           for kind, path in (("contexts", contexts), ("fsconfig", fsconfig))],
              "remove": [str(path) for path in removed], "metadata_commands": commands,
              "project_modified": False}
    plan = record / "plan.json"
    plan.write_text(json.dumps(result, indent=2) + "\n")
    quote = shlex.quote
    _sh = (lambda x: Path(x).as_posix()) if os.name == "nt" else str
    script = ["#!/usr/bin/env bash", "set -euo pipefail",
              ': "${project_dir:?init_port_env must run before publication}"',
              '[ "$project_dir" = ' + quote(_sh(project)) + ' ] || { err_print "Publication project mismatch"; return 1; }',
              "python3 -B " + quote(_sh(Path(__file__).resolve())) + " --verify-plan " + quote(_sh(plan))]
    script.append("replace_file_if_different " + quote(_sh(staged_apk)) + " " + quote(_sh(apk)))
    for item in result["metadata"]:
        script.append("replace_file_if_different " + quote(_sh(item["source"])) + " " + quote(_sh(item["target"])))
    for path in removed:
        script.append("remove_path_if_exists " + quote(_sh(path)))
    (record / "commit.sh").write_text("\n".join(script) + "\n")
    return result


def verify_plan(path):
    path = absolute(path)
    regular(path)
    plan = json.loads(path.read_text())
    if plan["status"] != "prepared" or plan["target"] not in TARGETS:
        raise ValueError("Unknown publication plan")
    project = absolute(plan["project"])
    no_symlink_parents(project)
    if project.is_symlink() or not project.is_dir():
        raise ValueError("Publication project changed")
    apk = project / plan["target"]
    if plan["apk"]["target"] != str(apk) or plan["apk"]["source"] != str(path.parent / apk.name):
        raise ValueError("Plan APK target changed")
    expected_removed = list(map(str, cache_paths(project, plan["target"])))
    if plan["remove"] and plan["remove"] != expected_removed:
        raise ValueError("Unknown plan removal paths")
    for category in ("inputs", "stages"):
        for name, expected in plan[category].items():
            current = Path(name)
            regular(current)
            if properties(current) != expected:
                raise ValueError("Publication input/stage changed since validation: " + name)
    current_cached = {}
    for cached in cache_paths(project, plan["target"]):
        current_cached.update(snapshot(cached))
    if current_cached != plan["cache_paths"]:
        raise ValueError("Cache changed since preflight")
    metadata = plan["metadata"]
    if [item["kind"] for item in metadata] != ["contexts", "fsconfig"]:
        raise ValueError("Unknown plan metadata sequence")
    if tuple(absolute(item["target"]).relative_to(project).as_posix() for item in metadata) not in METADATA_PAIRS:
        raise ValueError("Unknown plan metadata targets")
    expected_stages = {str(path.parent / apk.name), str(path.parent / "metadata/contexts.txt"), str(path.parent / "metadata/fsconfig.txt")}
    if set(plan["stages"]) != expected_stages:
        raise ValueError("Unknown plan staging paths")
    for item in metadata:
        if item["kind"] not in ("contexts", "fsconfig") or item["source"] not in plan["stages"] or item["target"] not in plan["inputs"]:
            raise ValueError("Unknown plan metadata path")
        if item["source"] != str(path.parent / "metadata" / (item["kind"] + ".txt")):
            raise ValueError("Plan metadata staging target changed")
        absolute(item["target"]).relative_to(project)
        validate_metadata(Path(item["source"]), item["kind"])
    return {"status": "verified", "project_modified": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--verify-plan", type=Path)
    for key in ("project", "target", "candidate", "contexts", "fsconfig", "changed-entries", "port", "record"):
        parser.add_argument("--" + key)
    args = parser.parse_args()
    try:
        if args.verify_plan:
            result = verify_plan(args.verify_plan)
        else:
            required = ("project", "target", "contexts", "fsconfig", "port", "record")
            if args.prepare:
                required += ("candidate", "changed_entries")
            if any(getattr(args, key) is None for key in required):
                raise ValueError("Missing publication arguments")
            values = {key: getattr(args, key) for key in required}
            result = prepare(**values) if args.prepare else preflight(**values)
        print(json.dumps(result))
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
