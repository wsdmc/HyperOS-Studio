#!/usr/bin/env python3
"""Plan and validate both current-input runtime transformations before writing."""
from pathlib import Path
import difflib
import json
import sys

sys.dont_write_bytecode = True
from runtime_refresh_manual_patch import transform as refresh_transform, CLASS as REFRESH_CLASS
from runtime_thermal_patch import transform as thermal_transform, CLASS as THERMAL_CLASS
from check_runtime_refresh_manual import check_source

def patch(session, record, module=None):
    session, record = Path(session), Path(record)
    decoded = session / "decoded"
    record.mkdir(parents=True, exist_ok=True)
    planned = []
    states = {}
    for kind, classname, transform in [
        ("manual", REFRESH_CLASS, refresh_transform),
        ("thermal", THERMAL_CLASS, thermal_transform),
    ]:
        matches = list(decoded.glob("smali*/" + classname + ".smali"))
        if len(matches) != 1:
            raise ValueError("Expected exactly one " + classname)
        target = matches[0]
        before = target.read_text()
        after, state = transform(before)
        if kind == "manual":
            branches = check_source(after)
        prefix = target.relative_to(decoded).parts[0]
        entry = "classes.dex" if prefix == "smali" else prefix.removeprefix("smali_") + ".dex"
        planned.append((kind, target, before, after, entry))
        states[kind] = state
    # A failing second transformation or branch probe leaves both input classes intact.
    targets = sorted({entry for _, _, before, after, entry in planned if before != after})
    for kind, target, before, after, entry in planned:
        if before != after:
            target.write_text(after)
        (record / (kind + ".patch")).write_text("".join(difflib.unified_diff(
            before.splitlines(True), after.splitlines(True), fromfile=str(target), tofile=str(target))))
    (session / "runtime-target.entries").write_text("".join(entry + "\n" for entry in targets))
    (record / "branch-checks.json").write_text(json.dumps(branches, ensure_ascii=False, indent=2) + "\n")
    result = {
        "changed_dex": targets, "patches": states,
        "workflow": "Current-input semantic methods; upstream selected-entry rebuild; no re-signing.",
        "future_layout": "Discover instruction relations and existing registers/labels; reserve independent scratch registers.",
        "backup_created": False,
    }
    (record / "runtime-jar.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result

if __name__ == "__main__":
    try:
        patch(*sys.argv[1:])
    except (OSError, ValueError, RuntimeError, AssertionError, KeyError, IndexError) as error:
        print("runtime JAR patch: " + str(error), file=sys.stderr)
        raise SystemExit(1)
