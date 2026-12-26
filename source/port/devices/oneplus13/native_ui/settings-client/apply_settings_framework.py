"""Publish the Settings client filter to this staged ROM; call after all other JAR writers."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
RUNTIME = "/system/framework/framework.jar"
RELATIVE = "system/system/framework/framework.jar"


def absolute(value):
    path = Path(os.path.abspath(value))
    if path != path.resolve(strict=False):
        raise ValueError(f"Path has a symlink or noncanonical component: {path}")
    return path


def unique_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a regular single-link file: {path}")
    return info


def identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def same(a, b):
    if a.stat().st_size != b.stat().st_size:
        return False
    with a.open("rb") as x, b.open("rb") as y:
        while True:
            chunk = x.read(1 << 20)
            if chunk != y.read(1 << 20):
                return False
            if not chunk:
                return True


def protect(record, protected):
    if any(record == path or record.is_relative_to(path) or path.is_relative_to(record)
           for path in protected):
        raise ValueError(f"Record/temp overlaps code or stage: {record}")


def write_report(record, result):
    temporary = record / ".result.write"
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(temporary, record / "result.json")


def run(args):
    project, port, record = map(absolute, (args.project, args.port, args.record))
    if not project.is_dir() or not port.is_dir() or not record.parent.is_dir():
        raise ValueError("Existing project, port and parent record directories are required")
    protect(record, [project, port, HERE])
    src = absolute(project / RELATIVE)
    before = unique_file(src)
    tools = absolute(port / "tools/tools.sh")
    cache = absolute(port / "devices/oneplus13/log_repairs/boot_cache.sh")
    plan_tool = absolute(cache.with_suffix(".py"))
    build = absolute(HERE / "build/build_framework.py")
    guard = absolute(HERE / "hiddenapi_guard.py")
    for f in (tools, cache, plan_tool, build, guard):
        unique_file(f)
    # The phase dispatcher calls this *after* the log-repair subprocess has exited.
    # If this is embedded while FD9 is held, reuse and authenticate the exact shared lock.
    lock = absolute(os.environ.get("OP13_REPAIR_BUILD_LOCK",
                                  str(Path(tempfile.gettempdir()) / "op13-port-log-repairs.lock")))
    protect(lock, [project, port, HERE])
    fd = os.open(lock, os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
    try:
        info = unique_file(lock)
        if (info.st_dev, info.st_ino) != (os.fstat(fd).st_dev, os.fstat(fd).st_ino):
            raise ValueError("Lock identity changed")
        if os.name == "nt":
            if os.environ.get("OP13_REPAIR_LOCK_HELD") != "1":
                fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            try:
                i9 = os.fstat(9)
            except OSError:
                i9 = None
            held = 9 if (i9 and (i9.st_dev, i9.st_ino) == (info.st_dev, info.st_ino)) else fd
            fcntl.flock(held, fcntl.LOCK_EX)
        if identity(unique_file(src)) != identity(before):
            raise ValueError("Stage changed before the build lock was acquired")
        record.mkdir(mode=0o700)
        report = {"state": "building", "target": RUNTIME, "device_tested": False, "commands": []}
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "OP13_BOOT_CACHE_JARS": RUNTIME}
        def checked(label, cmd, *, json_output=False):
            suffix = ".json" if json_output else ".log"
            with (record / (label + suffix)).open("xb") as stdout:
                if json_output:
                    with (record / (label + ".stderr.log")).open("xb") as stderr:
                        proc = subprocess.run(cmd, env=env, stdout=stdout, stderr=stderr)
                else:
                    proc = subprocess.run(cmd, env=env, stdout=stdout, stderr=subprocess.STDOUT)
            report["commands"].append({"label": label, "exit_code": proc.returncode})
            if proc.returncode:
                raise ValueError(f"{label} failed ({proc.returncode}); see {record}")

        try:
            with tempfile.TemporaryDirectory(prefix="op13-settings-client-") as td:
                work = absolute(td)
                protect(work, [project, port, record, HERE])
                target = work / "framework.jar"
                checked("build", [sys.executable, "-B", str(build), "--input", str(src),
                                  "--output", str(target), "--port", str(port)])
                unique_file(target)
                unchanged = same(src, target)
                if identity(unique_file(src)) != identity(before):
                    raise ValueError("Current framework changed during candidate generation")
                if not unchanged:
                    checked("hiddenapi", [sys.executable, "-B", str(guard), str(src), str(target)],
                            json_output=True)
                # Always preflight: handles interrupted installs and prevents an unconditional
                # no-op from silently leaving artifacts built for an older bootclasspath.
                checked("boot-preflight", [sys.executable, "-B", str(plan_tool), "--port", str(port),
                        "--project", str(project), "--jar", RUNTIME, "--output", str(record / "boot-plan.json")],
                        json_output=True)
                plan = json.loads((record / "boot-plan.json").read_text())
                if plan["targets"] != [RUNTIME] or not plan["no_data_or_apex_payload_operations"]:
                    raise ValueError("Unexpected boot-cache plan scope")
                remaining = plan["cache_count"] or any(x.get("present") for x in plan["removals"])
                # When the previous writer already invalidated this family, its absent-file
                # metadata may still be stale. Remove those five exact rows if needed.
                if not remaining:
                    for row in plan["removals"]:
                        part = row["path"].split("/", 1)[0]
                        for name, prefix in (("contexts","/"), ("fsconfig","")):
                            path = Path(plan["metadata"][part][name])
                            needle = prefix + row["path"]
                            if any(line.split()[0].replace("\\.", ".") == needle
                                   for line in path.read_text().splitlines()
                                   if line.strip() and not line.lstrip().startswith("#")):
                                remaining = True
                if identity(unique_file(src)) != identity(before):
                    raise ValueError("Carrier changed before publication")
                if not unchanged:
                    os.chown(target, before.st_uid, before.st_gid)
                    shutil.copystat(src, target, follow_symlinks=False)
                    if os.name != "nt" and stat.S_IMODE(target.stat().st_mode) != stat.S_IMODE(before.st_mode):
                        raise ValueError("Failed to retain target mode")
                code = 'set -euo pipefail\nsource "$1"\ninit_port_env "$3"\n'
                if remaining:
                    code += 'source "$2"\nui_log_boot_artifact_cleanup cleanup "$3" "$4"\n'
                if not unchanged:
                    code += 'replace_file_if_different "$5" "$6"\n'
                if remaining or not unchanged:
                    _p = (lambda x: Path(x).as_posix()) if os.name == "nt" else str
                    checked("publish", ["bash", "-c", code, "op13-settings-client", _p(tools),
                            _p(cache), _p(project), _p(record), _p(target), _p(src)])
                if not unchanged and not same(target, src):
                    raise ValueError("Published carrier differs from verified candidate")
                out = unique_file(src)
                if os.name != "nt" and (out.st_uid, out.st_gid, stat.S_IMODE(out.st_mode)) != (
                        before.st_uid, before.st_gid, stat.S_IMODE(before.st_mode)):
                    raise ValueError("Published carrier mode or owner drifted")
                report.update(state="already_applied" if unchanged else "published",
                              cache_cleanup=bool(remaining), boot_cache_count=plan["cache_count"],
                              needs_fresh_android_boot_and_ui_acceptance=True)
        except BaseException as exc:
            report.update(state="failed", error=str(exc))
            raise
        finally:
            write_report(record, report)
        print(json.dumps(report, ensure_ascii=False))
    finally:
        os.close(fd)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("project", "port", "record"):
        cli.add_argument("--" + name, type=Path, required=True)
    try:
        run(cli.parse_args())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        cli.exit(1, "Settings framework: " + str(e) + "\n")
