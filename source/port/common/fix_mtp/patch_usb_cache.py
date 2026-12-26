"""Apply the isolated USB cache guard to an existing decoded apk-patcher session."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from usb_cache_state_guard import Unsupported, find_target, require, transform


def apply_session(session: Path, report_dir: Path) -> dict:
    decoded = session / "decoded"
    require(decoded.is_dir(), "Session decoded directory is missing")
    target = find_target(decoded)
    relative = target.relative_to(decoded)
    dex_dir = relative.parts[0]
    if dex_dir == "smali":
        entry = "classes.dex"
    else:
        dex = re.fullmatch(r"smali_classes([2-9]|[1-9][0-9]+)", dex_dir)
        require(dex is not None, "Target DEX directory is unknown")
        entry = f"classes{dex[1]}.dex"
    text, result = transform(target.read_bytes().decode("utf-8"))
    changed_path = session / "changed.entries"
    # Preserve all existing entries and their original order. This patch adds
    # only its own actual DEX, and only if it changed that class.
    existing = changed_path.read_bytes() if changed_path.exists() else b""
    existing_lines = existing.decode("utf-8").splitlines()
    if result["changed"]:
        target.write_bytes(text.encode("utf-8"))
        if entry not in existing_lines:
            prefix = existing + (b"\n" if existing and not existing.endswith(b"\n") else b"")
            changed_path.write_bytes(prefix + entry.encode("ascii") + b"\n")
    elif not changed_path.exists():
        changed_path.write_bytes(b"")
    report = {"stage_only": True, "runtime_root_cause_confirmed": False,
              "target": str(relative), "dex_entry": entry, **result}
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "usb-cache-guard.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = apply_session(args.session, args.report)
    except Unsupported as error:
        parser.exit(1, f"USB cache guard refused unknown/incomplete structure: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
