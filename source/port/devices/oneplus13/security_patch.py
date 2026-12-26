"""Synchronize system, product and vendor security patch dates to their maximum or a specified YYYY-MM-DD target."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import date
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


GLOBAL = b"ro.build.version.security_patch"
SPECS = {
    "system": (("system/system/build.prop", "system/build.prop"), (GLOBAL, b"ro.system.build.version.security_patch")),
    "product": (("product/etc/build.prop", "product/build.prop"), (GLOBAL, b"ro.product.build.version.security_patch")),
    "vendor": (("vendor/build.prop", "vendor/etc/build.prop"), (b"ro.vendor.build.security_patch", b"ro.vendor.build.version.security_patch")),
}
ASSIGN = re.compile(rb"^([ \t]*)([A-Za-z0-9_.-]+)([ \t]*=[ \t]*)(.*?)([ \t]*)(?:\r\n|\n|\r|$)")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def require(ok, error):
    if not ok:
        raise ValueError(error)


def valid_date(value, label):
    require(isinstance(value, str) and DATE.fullmatch(value), f"{label}: expected YYYY-MM-DD, found {value!r}")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as problem:
        raise ValueError(f"{label}: invalid security patch date {value!r}") from problem


def absolute(path):
    path = Path(os.path.abspath(path))
    require(not any(p.is_symlink() for p in (path, *path.parents)), f"Symlink in path: {path}")
    return path


def identity(path):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode), f"Expected a regular file: {path}")
    return (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid,
            s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def parse(data, keys, path):
    values = {}
    offset = 0
    require(b"\0" not in data, f"NUL in properties: {path}")
    for line in data.splitlines(keepends=True):
        match = ASSIGN.fullmatch(line)
        if match and match[2] in keys:
            key = match[2].decode("ascii")
            start, end = match.span(4)
            values.setdefault(key, []).append((
                valid_date(match[4].decode("ascii", errors="replace"), f"{path}: {key}"),
                offset + start, offset + end))
        offset += len(line)
    return values


def read_project(project, retry=None):
    """Resolve the actual partition layout; keep every existing declaration in sync."""
    partitions = {}
    for part, (paths, keys) in SPECS.items():
        plans = []
        first_file = None
        for relative in paths:
            path = absolute(project / relative)
            if not path.exists():
                continue
            stamp = identity(path)
            data = path.read_bytes()
            require(stamp == identity(path), f"Property file changed while reading: {path}")
            assignments = parse(data, keys, path)
            if first_file is None:
                first_file = path
                required = keys[:1] if part in ("system", "vendor") else keys
                require(any(key.decode("ascii") in assignments for key in required),
                        f"{part}: required security patch property missing in {relative}")
            if assignments:
                plans.append((path, stamp, data, assignments))
        require(plans, f"{part}: no security patch assignment in {' or '.join(paths)}")
        dates = {entry[0] for _, _, _, values in plans for group in values.values() for entry in group}
        allowed = {retry[0][part], retry[1]} if retry else set()
        require(len(dates) == 1 or dates <= allowed,
                f"{part}: conflicting security patch dates in current partition: {', '.join(sorted(dates))}")
        partitions[part] = (max(dates), plans)
    return partitions


def render(data, values, target):
    result = bytearray(data)
    spans = [(start, end) for group in values.values() for _, start, end in group]
    for start, end in sorted(spans, reverse=True):
        result[start:end] = target.encode("ascii")
    return bytes(result)


def serialize(path, value):
    payload = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, name = tempfile.mkstemp(prefix=".security-patch-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        if os.name != "nt":
            fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        Path(name).unlink(missing_ok=True)


def load_report(path, project):
    identity(path)
    obj = json.loads(path.read_bytes())
    require(isinstance(obj, dict) and obj.get("schema") == 1 and obj.get("project") == str(project)
            and obj.get("status") in ("prepared", "applied"), f"Invalid or foreign security patch record: {path}")
    mode = obj.get("mode", "max")
    require(mode in ("max", "custom"), f"Invalid security patch mode: {mode!r}")
    rows = obj.get("partitions")
    require(isinstance(rows, dict) and set(rows) == set(SPECS), "Security patch record must have all three partitions")
    before = []
    target = valid_date(obj.get("target"), "Security patch record target")
    for part, row in rows.items():
        require(isinstance(row, dict) and set(row) == {"before", "after"}, f"Invalid record row: {part}")
        before.append(valid_date(row["before"], f"{part} before"))
        require(row["after"] == target, f"{part}: record target mismatch")
    if mode == "max":
        require(max(before) == target, "Security patch record target is not the maximum of its inputs")
    return obj


def apply_project(project, record, *, target_date=None):
    requested_target = valid_date(target_date, "Custom security patch date") if target_date is not None else None
    expected_mode = "custom" if requested_target is not None else "max"
    fresh = not record.exists()
    if fresh:
        current = read_project(project)
        before = {part: item[0] for part, item in current.items()}
        target = requested_target if requested_target is not None else max(before.values())
        obj = {"schema": 1, "status": "prepared", "mode": expected_mode, "project": str(project), "target": target,
               "partitions": {part: {"before": original, "after": target} for part, original in before.items()}}
    else:
        obj = load_report(record, project)
        require(obj.get("mode", "max") == expected_mode, "Security patch mode changed since this job began")
        if requested_target is not None:
            require(obj["target"] == requested_target, "Custom security patch target changed since this job began")
        if obj["status"] == "applied":
            return verify_project(project, record, target_date=requested_target)
        before = {part: row["before"] for part, row in obj["partitions"].items()}
        target = obj["target"]
        current = read_project(project, retry=(before, target))
    updates = []
    for part, (value, plans) in current.items():
        require(value in (before[part], target), f"{part}: security patch changed since this job began")
        for path, stamp, data, assignments in plans:
            candidate = render(data, assignments, target)
            if candidate != data:
                updates.append((path, stamp, data, candidate))
    # Stage every candidate first. A failure during the sequence of renames
    # leaves a prepared journal; a retry preserves the original before values.
    with ExitStack() as cleanup:
        staged = []
        for path, stamp, _, candidate in updates:
            fd, name = tempfile.mkstemp(prefix=".security-patch-", dir=path.parent)
            sibling = Path(name)
            cleanup.callback(sibling.unlink, missing_ok=True)
            with os.fdopen(fd, "wb") as out:
                out.write(candidate)
                out.flush()
                os.fchown(out.fileno(), stamp[3], stamp[4])
                shutil.copystat(path, sibling)
                os.fsync(out.fileno())
            require(sibling.read_bytes() == candidate, f"Staging verification failed: {path}")
            staged.append((path, sibling))
        for _, plans in current.values():
            for path, stamp, data, _ in plans:
                require(identity(absolute(path)) == stamp and path.read_bytes() == data,
                        f"Property file changed before update: {path}")
        if fresh:
            serialize(record, obj)
        for path, sibling in staged:
            os.replace(sibling, path)
            if os.name != "nt":
                parent = os.open(path.parent, os.O_DIRECTORY)
                try:
                    os.fsync(parent)
                finally:
                    os.close(parent)
    updated = read_project(project)
    for part, item in updated.items():
        require(item[0] == target, f"{part}: readback {item[0]} does not match {target}")
        obj["partitions"][part]["after"] = item[0]
    obj["status"] = "applied"
    serialize(record, obj)
    return obj


def verify_project(project, record, *, target_date=None):
    obj = load_report(record, project)
    require(obj["status"] == "applied", f"Security patch update was not completed: {record}")
    if target_date is not None:
        requested_target = valid_date(target_date, "Custom security patch date")
        require(obj.get("mode") == "custom" and obj["target"] == requested_target,
                f"Security patch record does not match requested custom target {requested_target}")
    current = read_project(project)
    for part, (value, _) in current.items():
        require(value == obj["target"], f"{part}: staged security patch is {value}; expected {obj['target']}")
    return obj


def run(project, record, *, apply, target_date=None):
    project, record = absolute(project), absolute(record)
    require(project.is_dir(), f"Missing staged project: {project}")
    require(not record.is_relative_to(project) and record.parent.is_dir(),
            f"Record must be in an existing directory outside the ROM: {record}")
    if os.name == "nt":
        lock_file = record.parent / ".security-patch.lock"
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR)
    else:
        fd = os.open(project, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if apply else fcntl.LOCK_SH)
        if apply:
            return apply_project(project, record, target_date=target_date)
        return verify_project(project, record, target_date=target_date)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--target-date", help="Optional custom YYYY-MM-DD security patch date for all three partitions")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--apply", action="store_true")
    action.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.project, args.record, apply=args.apply, target_date=args.target_date), ensure_ascii=False))
    except (ValueError, OSError) as problem:
        parser.exit(1, f"Security patch: {problem}\n")


if __name__ == "__main__":
    main()
