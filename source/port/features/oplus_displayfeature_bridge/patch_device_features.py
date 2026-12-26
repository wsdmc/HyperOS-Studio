#!/usr/bin/env python3
"""Restore three calibrated color choices in one explicitly selected feature XML."""
from __future__ import annotations
import difflib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import xml.etree.ElementTree as ET

SIMPLIFIED = "support_simplified_colormode"
SUPPORTED = "screen_effect_supported"


def _regular(path: Path) -> None:
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError("Feature XML path must not contain a symlink")
    if not path.is_file():
        raise ValueError("Feature XML must be an existing regular file")


def transform(before: str) -> tuple[str, str]:
    root = ET.fromstring(before)
    entries = {}
    for key, tag in ((SIMPLIFIED, "bool"), (SUPPORTED, "integer")):
        matches = [element for element in root.iter() if element.get("name") == key]
        if len(matches) != 1:
            raise ValueError(f"{key}: expected one entry, found {len(matches)}")
        element = matches[0]
        if element not in list(root) or element.tag != tag or len(element):
            raise ValueError(f"{key}: expected one direct {tag} value")
        entries[key] = (element.text or "").strip()
    if entries[SIMPLIFIED] not in ("true", "false"):
        raise ValueError(f"{SIMPLIFIED}: expected true or false")
    if entries[SUPPORTED] != "7":
        raise ValueError("screen_effect_supported must explicitly enable all three modes (7)")
    # Mask comments without changing offsets; preserve the actual file verbatim.
    masked = re.sub(r"<!--.*?-->", lambda match: " " * len(match.group()), before, flags=re.S)
    pattern = re.compile(
        r"""<bool\b(?=[^>]*\sname\s*=\s*(?P<quote>["'])"""
        + re.escape(SIMPLIFIED)
        + r"""(?P=quote))[^>]*>\s*(?P<value>true|false)\s*</bool>"""
    )
    matches = list(pattern.finditer(masked))
    if len(matches) != 1:
        raise ValueError("Cannot uniquely locate the validated simplified-color boolean")
    match = matches[0]
    after = before[:match.start("value")] + "false" + before[match.end("value"):]
    ET.fromstring(after)
    return after, entries[SIMPLIFIED]


def patch(path, report):
    """Mutate only path; report is a directory. No APK, properties or other XML changes."""
    path, report = Path(path), Path(report)
    _regular(path)
    if any(item.is_symlink() for item in (report, *report.parents)):
        raise ValueError("Report path must not contain a symlink")
    if report.exists() and not report.is_dir():
        raise ValueError("Report path must be a directory")
    before_bytes = path.read_bytes()
    before = before_bytes.decode("utf-8")
    after, previous = transform(before)
    changed = after != before
    report.mkdir(parents=True, exist_ok=True)
    if changed:
        mode = stat.S_IMODE(path.stat().st_mode)
        descriptor, temporary = tempfile.mkstemp(prefix=".display-color-", dir=path.parent)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(after.encode("utf-8"))
            os.chmod(temporary, mode)
            _regular(path)
            if path.read_bytes() != before_bytes:
                raise ValueError("Feature XML changed during patch preparation")
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        (report / "device-features.patch").write_text(
            "".join(difflib.unified_diff(
                before.splitlines(True), after.splitlines(True),
                fromfile=str(path), tofile=str(path),
            )), encoding="utf-8",
        )
    result = {
        "path": str(path), "feature": SIMPLIFIED, "previous": previous,
        "value": "false", "screen_effect_supported": 7, "changed": changed,
        "scope": "Only the selected source-device XML; three calibrated basic modes",
        "expert_mode_enabled": False,
    }
    (report / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result


if __name__ == "__main__":
    try:
        if len(sys.argv) != 3:
            raise ValueError("usage: patch_device_features.py XML REPORT_DIRECTORY")
        print(json.dumps(patch(*sys.argv[1:]), ensure_ascii=False))
    except (OSError, UnicodeError, ValueError, ET.ParseError) as error:
        print(f"! Display color features: {error}", file=sys.stderr)
        raise SystemExit(1)
