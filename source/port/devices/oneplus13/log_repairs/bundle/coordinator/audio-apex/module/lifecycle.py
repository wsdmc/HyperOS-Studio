#!/usr/bin/env python3
"""Current-input APEX build and install guards for the existing shell runner."""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent.parent))
from apex_common import attributes, identity, new_output, no_links, regular, work_directory
from build_current import run_build

TARGET = Path("system/system/apex/com.android.bt.apex")


def timestamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def target_path(project: Path, *, required=True):
    project = no_links(project)
    if not project.is_dir():
        raise ValueError("project is not a directory: " + str(project))
    target = no_links(project / TARGET)
    if required or target.exists():
        regular(target)
    return target


def save(path: Path, record: dict):
    no_links(path)
    if path.exists():
        regular(path)
    with path.open("w", encoding="utf-8") as output:
        json.dump(record, output, ensure_ascii=False, indent=2)
        output.write("\n")


def separate_output(path: Path, project: Path, port: Path):
    path = no_links(path)
    for protected in (project, port):
        if path.is_relative_to(protected) or protected.is_relative_to(path):
            raise ValueError("records/work must be separate from the current project and port: " + str(path))
    if path.exists() and not path.is_dir():
        raise ValueError("records/work is not a directory: " + str(path))
    return path


def build(args):
    project, port = no_links(args.project), no_links(args.port)
    target = target_path(project)
    record_root = separate_output(args.record, project, port)
    work = work_directory(separate_output(args.work, project, port))
    # No stale candidate or pre-extracted JNI is accepted by this entry point.
    regular(args.jni_patch)
    regular(args.zipalign)
    record_root.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="apex.", dir=record_root))
    report = new_output(run / "apply-result.json", root=run)
    record = {"schema": 1, "state": "building", "started": timestamp(),
              "project": str(project), "target": str(target), "port": str(port),
              "work": str(work), "project_written": False, "runtime_verified": False}
    save(report, record)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = run_build(SimpleNamespace(port=port, input=target, work=work,
                                              zipalign=args.zipalign, jni_patch=args.jni_patch))
        if result["state"] not in {"built", "already_patched"}:
            raise ValueError("unrecognized APEX build result")
        record.update(state="ready" if result["state"] == "built" else "already_patched",
                      build_record=str(Path(result["run"]) / "build-result.json"),
                      input_identity=result["input_identity"], finished=timestamp())
        save(report, record)
    except Exception as error:
        record.update(state="failed", error=str(error), finished=timestamp())
        save(report, record)
        raise
    return report


def read_result(report: Path):
    report = regular(report)
    record = json.loads(report.read_text(encoding="utf-8"))
    if record.get("schema") != 1 or record.get("state") not in {"ready", "already_patched"}:
        raise ValueError("this run is not awaiting installation or an unchanged-state confirmation")
    target = target_path(Path(record["project"]))
    if str(target) != record["target"]:
        raise ValueError("APEX record target does not match its current project")
    build_report = regular(Path(record["build_record"]))
    result = json.loads(build_report.read_text(encoding="utf-8"))
    run = no_links(Path(result["run"]))
    if build_report != run / "build-result.json" or not run.is_relative_to(no_links(Path(record["work"]))):
        raise ValueError("build record leaves this invocation's work directory")
    if result["input"] != str(target) or result["input_identity"] != record["input_identity"]:
        raise ValueError("build record does not describe this invocation's current input")
    return record, result, target, run


def authorize(report: Path):
    record, result, target, run = read_result(report)
    if identity(target) != result["input_identity"] or attributes(target) != result["input_attributes"]:
        raise ValueError("current APEX changed after reading it; refuse the older candidate")
    expected_key = no_links(Path(record["port"]) / "features/fix_oplus_lhdc/keys/com.android.bt.avb.pem")
    if result["key"] != str(expected_key) or identity(expected_key) != result["key_identity"]:
        raise ValueError("existing AVB key changed after the build")
    if record["state"] == "already_patched":
        if result["state"] != "already_patched" or result["output"] is not None:
            raise ValueError("unchanged state unexpectedly contains a rebuilt candidate")
        record.update(confirmed_current_input=True, confirmed_at=timestamp())
        save(report, record)
        return "already_patched"
    candidate = regular(Path(result["output"]))
    if result["state"] != "built" or candidate != run / "candidate" / TARGET:
        raise ValueError("candidate is not the fresh output of this build")
    if identity(candidate) != result["output_identity"] or attributes(candidate) != result["input_attributes"]:
        raise ValueError("candidate changed or failed to retain the current input attributes")
    if os.path.samefile(candidate, target):
        raise ValueError("candidate aliases the current input")
    record.update(installation_authorized_at=timestamp())
    save(report, record)
    return str(candidate)


def installed(report: Path):
    record, result, target, _ = read_result(report)
    if record["state"] != "ready" or "installation_authorized_at" not in record:
        raise ValueError("this run was not authorized for installation")
    candidate = regular(Path(result["output"]))
    if identity(candidate) != result["output_identity"]:
        raise ValueError("candidate changed during installation")
    if attributes(target) != result["input_attributes"] or target.stat().st_size != candidate.stat().st_size:
        raise ValueError("installed APEX attributes/length do not match the fresh candidate")
    if os.path.samefile(candidate, target):
        raise ValueError("installation left a hardlink alias")
    record.update(state="applied", project_written=True, installed_identity=identity(target),
                  install_helper="tools.sh:replace_file_if_different", finished=timestamp())
    save(report, record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    target = sub.add_parser("target")
    target.add_argument("--project", required=True, type=Path)
    target.add_argument("--requested-project", default="")
    build_parser = sub.add_parser("build")
    for name in ("project", "port", "record", "work", "zipalign", "jni-patch"):
        build_parser.add_argument("--" + name, required=True, type=Path)
    for command in ("authorize", "installed"):
        sub.add_parser(command).add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "target":
            if args.requested_project:
                original_project = no_links(Path(args.requested_project))
                if original_project != no_links(args.project):
                    raise ValueError("requested project differs from initialized project")
            print("present" if target_path(args.project, required=False).exists() else "missing")
        elif args.command == "build":
            print(build(args))
        elif args.command == "authorize":
            print(authorize(args.report))
        else:
            installed(args.report)
    except Exception as error:
        print("audio-apex: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
