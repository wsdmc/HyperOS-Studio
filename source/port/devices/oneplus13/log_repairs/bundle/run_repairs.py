#!/usr/bin/env python3
"""Run this repair bundle through the existing port tools on an isolated tree."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]*\Z")
ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]*\Z")
READY_STATES = {"reviewed", "offline_validated"}


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, value: object) -> None:
    """Keep an interrupted run from leaving a truncated status document."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix="." + path.name, delete=False) as handle:
        temporary = Path(handle.name)
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def shell_path(path: Path) -> str:
    value = str(path.resolve())
    if os.name == "nt":
        value = value.replace("\\", "/")
        if re.match(r"^[A-Za-z]:/", value):
            return "/cygdrive/" + value[0].lower() + value[2:]
        raise ValueError("Windows execution requires local drive paths, not UNC paths")
    return value


def is_within(path: Path, directory: Path) -> bool:
    """Include existing directory aliases, such as case variants on DrvFS."""
    if path.is_relative_to(directory):
        return True
    if not directory.exists():
        return False
    for ancestor in (path, *path.parents):
        try:
            if ancestor.samefile(directory):
                return True
        except (FileNotFoundError, NotADirectoryError):
            # A new record directory can have several missing parents.
            continue
    return False


def load_modules(root: Path = ROOT) -> list[dict]:
    doc = json.loads((root / "repair_modules.json").read_text(encoding="utf-8"))
    if doc.get("schema") != 1 or not isinstance(doc.get("modules"), list):
        raise ValueError("Unsupported repair module manifest")
    seen = set()
    for module in doc["modules"]:
        name = module.get("id", "")
        if not IDENTIFIER.fullmatch(name) or name in seen:
            raise ValueError("Invalid or duplicate module identifier: " + name)
        seen.add(name)
        relative = PurePosixPath(module.get("entry", ""))
        if relative.is_absolute() or ".." in relative.parts or relative.suffix != ".sh":
            raise ValueError("Unsafe module entry: " + str(relative))
        if not ENV_NAME.fullmatch(module.get("record_env", "")):
            raise ValueError("Invalid record environment variable for " + name)
        entry = (root / str(relative)).resolve()
        if not entry.is_relative_to(root.resolve()):
            raise ValueError("Module entry escapes the repair bundle: " + name)
    if "defaults" not in seen:
        raise ValueError("The mandatory default debloat module is missing")
    return doc["modules"]


def select_modules(modules: list[dict], requested: list[str]) -> list[dict]:
    known = {m["id"] for m in modules}
    unknown = set(requested) - known - {"all-ready"}
    if unknown:
        raise ValueError("Unknown module(s): " + ", ".join(sorted(unknown)))
    selected = {"defaults"} | (set(requested) - {"all-ready"})
    if "all-ready" in requested:
        selected |= {m["id"] for m in modules if m["state"] in READY_STATES}
    result = [m for m in modules if m["id"] in selected]
    if not result or result[0]["id"] != "defaults":
        raise ValueError("Default debloat must be the first manifest entry")
    for module in result:
        if module["state"] not in READY_STATES:
            raise ValueError(module["id"] + " is not reviewed and ready: " + module["state"])
    return result


def preflight(root: Path, port: Path, project: Path, record: Path,
              modules: list[dict], base_identity: Path | None) -> None:
    if not port.is_dir() or not (port / "tools/tools.sh").is_file():
        raise ValueError("--port must be an existing port framework with tools/tools.sh")
    if not project.is_dir():
        raise ValueError("--project must be an existing isolated candidate tree")
    if is_within(project, port) or is_within(port, project):
        raise ValueError("The candidate tree and framework must be separate directories")
    if record.exists():
        raise ValueError("Use a new --record-dir; previous run records are retained")
    if is_within(record, project) or is_within(record, port):
        raise ValueError("Run records must be outside the ROM tree and framework")
    constraints = json.loads((root / "coordinator/constraints.json").read_text(encoding="utf-8"))
    for path in constraints.get("protected_roots", []):
        protected = Path(path).resolve()
        if is_within(project, protected) or is_within(protected, project):
            raise ValueError("The shared production/input tree is protected: " + str(project))
        if is_within(record, protected):
            raise ValueError("Run records cannot be written into a protected input tree: " + str(record))
    for module in modules:
        entry = (root / module["entry"]).resolve()
        if not entry.is_file() or not entry.is_relative_to(root.resolve()):
            raise ValueError("Missing or unsafe module entry: " + module["id"])
    if base_identity is not None and not base_identity.is_file():
        raise ValueError("The supplied original base identity file is missing")
    paths = [root, port, project, record] + [root / m["entry"] for m in modules]
    if base_identity is not None:
        paths.append(base_identity)
    if any(any(c in str(path) for c in "\r\n\t") for path in paths):
        raise ValueError("Paths containing line breaks or tabs are unsupported")


def run_bundle(root: Path, port: Path, project: Path, record: Path,
               modules: list[dict], bash: str, base_identity: Path | None = None) -> int:
    root, port, project, record = (p.resolve() for p in (root, port, project, record))
    base_identity = base_identity.resolve() if base_identity else None
    preflight(root, port, project, record, modules, base_identity)
    executable = shutil.which(bash)
    if executable is None:
        raise ValueError("bash is required; run from the existing Debian build environment")
    for entry in [root / "coordinator/invoke_modules.sh", *(root / m["entry"] for m in modules)]:
        syntax = subprocess.run([executable, "-n", shell_path(entry)], capture_output=True,
                                text=True, encoding="utf-8", errors="replace")
        if syntax.returncode:
            raise ValueError("Shell syntax check failed before candidate changes: " + str(entry)
                             + "\n" + syntax.stderr.strip())
    record.mkdir(parents=True)
    plan_path = record / "plan.tsv"
    rows = []
    for module in modules:
        module_record = record / module["id"]
        module_record.mkdir()
        output_record = module_record / "output"
        rows.append("\t".join((module["id"], shell_path(root / module["entry"]),
                                module["record_env"], shell_path(output_record))))
    plan_path.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    command = [executable, shell_path(root / "coordinator/invoke_modules.sh"),
               shell_path(port), shell_path(project), shell_path(plan_path),
               shell_path(record / "events.tsv")]
    report = {
        "schema": 1, "started_utc": timestamp(), "status": "running",
        "project": str(project), "port": str(port), "command": command,
        "selected_modules": modules, "modules": [], "exit_code": None,
        "device_modified": False, "image_built": False,
        "automatic_backup_created": False, "runtime_validation": "not_performed",
    }
    report_path = record / "run.json"
    write_json(report_path, report)
    env = os.environ.copy()
    env.pop("APK_PATCHER_SESSION_DIR", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["OP13_REPAIR_BUNDLE_ROOT"] = shell_path(root)
    env["OP13_REPAIR_PYTHON"] = shell_path(Path(sys.executable))
    if base_identity:
        env["PORT_BASE_IDENTITY_FILE"] = shell_path(base_identity)
    error = None
    try:
        with (record / "runner.log").open("w", encoding="utf-8") as log:
            process_group = ({"start_new_session": True,
                              "pass_fds": inherited_heavy_lock_fds()} if os.name != "nt" else
                             {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP})
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, encoding="utf-8", errors="replace", env=env,
                                       **process_group)
            assert process.stdout is not None
            with process.stdout:
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    print(line, end="", flush=True)
            exit_code = process.wait()
    except KeyboardInterrupt:
        if "process" in locals():
            stop_process_tree(process)
        exit_code, error = 130, "Interrupted; the candidate may contain completed or partial changes"
    except OSError as exc:
        if "process" in locals():
            stop_process_tree(process)
        exit_code, error = 1, str(exc)
    results = {}
    events = record / "events.tsv"
    try:
        if events.exists():
            selected_names = {m["id"] for m in modules}
            for line in events.read_text(encoding="utf-8").splitlines():
                event, name, value = line.split("\t", 2)
                if event not in {"begin", "end"} or name not in selected_names:
                    raise ValueError("Unknown runner event")
                result = results.setdefault(name, {"id": name, "status": "not_started"})
                if event == "begin":
                    if result["status"] != "not_started":
                        raise ValueError("Duplicate runner begin event")
                    result.update(status="running", started_epoch=int(value),
                                  log=str(record / name / "module.log"))
                elif event == "end":
                    if result["status"] != "running":
                        raise ValueError("Runner end event has no matching begin")
                    result.update(exit_code=int(value), status="succeeded" if value == "0" else "failed")
    except (OSError, ValueError) as exc:
        exit_code, error = 1, "Incomplete or invalid runner events: " + str(exc)
    for module in modules:
        result = results.get(module["id"], {"id": module["id"], "status": "not_started"})
        if result["status"] == "running":
            result["status"] = "interrupted"
        report["modules"].append(result)
    if exit_code == 0 and any(m["status"] != "succeeded" for m in report["modules"]):
        exit_code = 1
        error = "Runner exited without completing every selected module; inspect per-module records"
    report.update(status="succeeded" if exit_code == 0 else "failed", exit_code=exit_code,
                  completed_utc=timestamp(), error=error)
    write_json(report_path, report)
    return exit_code



def inherited_heavy_lock_fds() -> tuple[int, ...]:
    """Preserve only the real shared build lock across POSIX module processes."""
    if os.name != "posix":
        return ()
    import fcntl
    try:
        lock = Path("/root/op13-log-repairs-20261108/.heavy-build.lock").stat()
        descriptor = os.fstat(9)
        if (descriptor.st_dev, descriptor.st_ino) != (lock.st_dev, lock.st_ino):
            return ()
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return ()
    return (9,)

def stop_process_tree(process: subprocess.Popen) -> None:
    """Stop only this run's process group, including active decoder children."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        process.wait()
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    # A shell can exit before one of its descendants; killpg still addresses
    # the isolated group, so a decoder cannot keep writing after cancellation.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "apply"])
    parser.add_argument("--module", action="append", default=[], help="Always includes defaults; all-ready selects reviewed modules")
    parser.add_argument("--port", type=Path)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--record-dir", type=Path)
    parser.add_argument("--base-identity-file", type=Path)
    parser.add_argument("--bash", default="bash")
    args = parser.parse_args(argv)
    try:
        modules = load_modules()
        if args.action == "list":
            for module in modules:
                print(f"{module['id']:20} {module['state']:20} {module['entry']}")
            return 0
        if any(value is None for value in (args.port, args.project, args.record_dir)):
            parser.error("apply requires --port, --project and a new --record-dir")
        selected = select_modules(modules, args.module)
        return run_bundle(ROOT, args.port, args.project, args.record_dir,
                          selected, args.bash, args.base_identity_file)
    except (OSError, ValueError, KeyError) as exc:
        print("Repair run failed: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
