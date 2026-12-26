#!/usr/bin/env python3
"""Guard an independent candidate, then use the repository's real APK sessions."""
from pathlib import Path
import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import time

sys.dont_write_bytecode = True


def safe_path(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Expected absolute path without traversal: " + str(path))
    for component in reversed((path, *path.parents)):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("Symlink path component rejected: " + str(component))
        if component != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError("Parent is not a directory: " + str(component))
    return path


def within(path, root):
    return path == root or root in path.parents


def independent_regular(path):
    path = safe_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected regular file with one hard link: " + str(path))
    return info


def preflight(port, source, output, session, report):
    port, source, output, session, report = map(safe_path, (port, source, output, session, report))
    independent_regular(source)
    if not port.is_dir():
        raise ValueError("Port root is not a directory")
    protected = [port, port.parent / "project"]
    for relative in (Path("system/system/framework/framework.jar"), Path("system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk")):
        if source.parts[-len(relative.parts):] == relative.parts:
            protected.append(source.parents[len(relative.parts) - 1])
    if os.environ.get("UI_LOG_PROTECTED_PROJECT"):
        protected.append(safe_path(os.environ["UI_LOG_PROTECTED_PROJECT"]))
    destinations = (output, session, report)
    for destination in destinations:
        if destination.exists():
            raise ValueError("Destination must be new, including empty report/session directories: " + str(destination))
        if not destination.parent.is_dir():
            raise ValueError("Destination parent must already exist: " + str(destination.parent))
        if within(source, destination) or any(within(destination, root) for root in protected):
            raise ValueError("Destination overlaps input/protected project: " + str(destination))
    for i, a in enumerate(destinations):
        for b in destinations[i + 1:]:
            if within(a, b) or within(b, a):
                raise ValueError("Output/session/report paths overlap")
    return port, source, output, session, report


def create_candidate(source, output):
    source_info = independent_regular(source)
    with source.open("rb") as incoming, output.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing)
    shutil.copystat(source, output, follow_symlinks=False)
    if hasattr(os, "chown"):
        os.chown(output, source_info.st_uid, source_info.st_gid, follow_symlinks=False)
    output_info = independent_regular(output)
    if (source_info.st_dev, source_info.st_ino) == (output_info.st_dev, output_info.st_ino):
        raise ValueError("Candidate aliases source inode")


def write_new(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def build(port, kind, source, output, session, report):
    port, source, output, session, report = preflight(port, source, output, session, report)
    if kind not in ("framework", "systemui"):
        raise ValueError("Unsupported archive kind")
    original_bytes = source.read_bytes()
    original_info = independent_regular(source)
    session.mkdir(mode=0o700)
    report.mkdir(mode=0o700)
    create_candidate(source, output)
    module = Path(__file__).resolve().parent
    _sh = (lambda p: Path(p).as_posix()) if os.name == "nt" else str
    command = ["bash", _sh(module / "run_session.sh"), _sh(port), kind,
               _sh(source), _sh(output), _sh(session), _sh(report)]
    result = {"command": command, "started_unix": time.time(), "source": str(source),
              "candidate": str(output), "archive_kind": "jar" if kind == "framework" else "apk",
              "candidate_created_as_independent_regular_file": True}
    try:
        with (report / "build.log").open("x", encoding="utf-8") as logfile:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, encoding="utf-8", errors="replace")
            for line in process.stdout:
                logfile.write(line)
                logfile.flush()
                print(line, end="", flush=True)
            result["exit_code"] = process.wait()
    finally:
        current_info = independent_regular(source)
        result["input_bytes_unchanged"] = source.read_bytes() == original_bytes
        result["input_inode_unchanged"] = (original_info.st_dev, original_info.st_ino) == (current_info.st_dev, current_info.st_ino)
        result["input_attributes_unchanged"] = all(getattr(original_info, key) == getattr(current_info, key)
            for key in ("st_uid", "st_gid", "st_mode", "st_mtime_ns", "st_ctime_ns", "st_size", "st_nlink"))
        result["finished_unix"] = time.time()
        write_new(report / "build-result.json", result)
    if not all(result[key] for key in ("input_bytes_unchanged", "input_inode_unchanged", "input_attributes_unchanged")):
        raise ValueError("Read-only input invariant failed; do not integrate")
    if result["exit_code"]:
        raise ValueError("Repository build failed; see " + str(report / "build.log"))
    independent_regular(output)
    original_carrier = independent_regular(session / "original.archive")
    if (original_carrier.st_dev, original_carrier.st_ino) == (original_info.st_dev, original_info.st_ino):
        raise ValueError("Repository working carrier aliases source")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=Path)
    parser.add_argument("kind", choices=("framework", "systemui"))
    for name in ("source", "output", "session", "report"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        build(args.port, args.kind, args.source, args.output, args.session, args.report)
    except (OSError, ValueError) as error:
        print("UI isolated build: " + str(error), file=sys.stderr)
        raise SystemExit(1)
