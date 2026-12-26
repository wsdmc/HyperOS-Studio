"""Normalize identical property duplicates in explicitly selected current-ROM files.

This handles complete build.prop files, including imports, without weakening
validate_prop_file (which validates property override fragments). Every selected
file is parsed and every candidate is validated before any property replacement.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile

KEY = re.compile(r"[A-Za-z0-9_.-]+")
IMPORT = re.compile(r"import[ \t]+\S+(?:[ \t]+\S+)?")


def normalize_bytes(data: bytes, label: str = "build.prop") -> tuple[bytes, list[dict]]:
    """Keep the first identical assignment and every unrelated original byte.

    Imports can assign properties between local lines. A key repeated across an
    import therefore fails, even with identical local values; do not silently
    remove an assignment that may restore a value after that import.
    """
    if b"\x00" in data:
        raise ValueError(label + ": NUL in property file")
    text = data.decode("utf-8")
    output, seen, removed = [], {}, []
    segment = 0
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        row = line.strip()
        if not row or row.startswith("#"):
            output.append(line)
            continue
        if IMPORT.fullmatch(row):
            segment += 1
            output.append(line)
            continue
        if "=" not in row:
            raise ValueError(f"{label}:{number}: malformed property or import")
        key, value = (field.strip() for field in row.split("=", 1))
        if not KEY.fullmatch(key):
            raise ValueError(f"{label}:{number}: invalid property key")
        if key in seen:
            old_value, old_segment, first_line = seen[key]
            if value != old_value:
                raise ValueError(f"{label}:{number}: conflicting property {key} (first line {first_line})")
            if segment != old_segment:
                raise ValueError(f"{label}:{number}: duplicate property {key} crosses an import (first line {first_line})")
            removed.append({"key": key, "line": number, "kept_line": first_line})
            continue
        seen[key] = value, segment, number
        output.append(line)
    return "".join(output).encode("utf-8"), removed


def safe_root(path: Path) -> Path:
    path = path.absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Root must not contain symlinks: " + str(path))
    root = path.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Root must be a directory: " + str(root))
    return root


def safe_path(root: Path, relative: str) -> Path:
    rel = PurePosixPath(relative)
    if (not relative or rel.is_absolute() or str(rel) != relative or
            any(part in ("", ".", "..") for part in rel.parts) or
            any(c in relative for c in "\\\t\r\n")):
        raise ValueError("Unsafe relative property path: " + relative)
    path = root
    for part in rel.parts:
        path /= part
        if path.is_symlink():
            raise ValueError("Symlink in property path: " + str(path))
        if path != root / rel and path.exists() and not path.is_dir():
            raise ValueError("Non-directory property ancestor: " + str(path))
    if path.exists() and not path.is_file():
        raise ValueError("Property target is not a regular file: " + str(path))
    return path


def snapshot(path: Path) -> tuple | None:
    if not path.exists():
        return None
    value = path.stat()
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns,
            value.st_ctime_ns, value.st_mode, value.st_uid, value.st_gid)


def write_report(path: Path, result: dict, root: Path) -> None:
    path = path.absolute()
    if path.is_relative_to(root):
        raise ValueError("Property report must be outside the ROM input tree")
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Report path must not contain symlinks")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".normalize-props-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def normalize(root: Path, files: list[str], *, apply: bool = False,
              report: Path | None = None) -> dict:
    root = safe_root(root)
    if not files or len(files) != len(set(files)):
        raise ValueError("Specify distinct property files explicitly")
    if report is not None:
        check = report.absolute()
        if check.is_relative_to(root) or any(p.is_symlink() for p in (check, *check.parents)):
            raise ValueError("Report must be outside the ROM and contain no symlinks")
        if check.exists() and not check.is_file():
            raise ValueError("Report target must be a regular file")
        if any(p.exists() and not p.is_dir() for p in check.parents):
            raise ValueError("Report ancestor must be a directory")
    plans, results = [], []
    for relative in files:
        path = safe_path(root, relative)
        before_stamp = snapshot(path)
        if before_stamp is None:
            results.append({"path": relative, "status": "skipped_missing", "removed": []})
            continue
        before = path.read_bytes()
        after, removed = normalize_bytes(before, relative)
        checked, still_removed = normalize_bytes(after, relative)
        if checked != after or still_removed:
            raise ValueError("Normalized candidate is not idempotent: " + relative)
        plans.append((relative, path, before_stamp, before, after))
        results.append({"path": relative, "status": "prepared" if removed else "unchanged",
                        "removed": removed, "duplicate_keys": sorted({row["key"] for row in removed})})
    result = {"schema": 1, "root": str(root), "mode": "apply" if apply else "check-only",
              "files": results, "changed_files": [row["path"] for row in results if row["removed"]],
              "property_files_written": False, "all_candidates_validated": True,
              "imports_preserved": True, "automatic_backups_created": False, "hashes_computed": False}
    staged = []
    try:
        if apply:
            for relative, path, before_stamp, before, after in plans:
                if before == after:
                    continue
                fd, name = tempfile.mkstemp(prefix="." + path.name + ".normalize-", dir=path.parent)
                candidate = Path(name)
                staged.append((relative, path, candidate))
                with os.fdopen(fd, "wb") as stream:
                    stream.write(after)
                shutil.copystat(path, candidate)
                value = path.stat()
                os.chown(candidate, value.st_uid, value.st_gid)
                os.chmod(candidate, stat.S_IMODE(value.st_mode))
                if normalize_bytes(candidate.read_bytes(), relative) != (after, []):
                    raise ValueError("Prepared candidate changed: " + relative)
            # Validate the complete source set again immediately before replacement.
            for relative, path, before_stamp, before, after in plans:
                safe_path(root, relative)
                if snapshot(path) != before_stamp or path.read_bytes() != before:
                    raise ValueError("Property input changed while preparing: " + relative)
            for row in results:
                if row["status"] == "skipped_missing" and safe_path(root, row["path"]).exists():
                    raise ValueError("Missing property input appeared while preparing: " + row["path"])
            for relative, path, candidate in staged:
                os.replace(candidate, path)
            result["property_files_written"] = bool(staged)
            for row in results:
                if row["status"] == "prepared":
                    row["status"] = "normalized"
        if report is not None:
            write_report(report, result, root)
        return result
    finally:
        for relative, path, candidate in staged:
            candidate.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--file", required=True, action="append", dest="files")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        result = normalize(args.root, args.files, apply=args.apply, report=args.report)
    except (OSError, UnicodeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    for row in result["files"]:
        if row["status"] == "skipped_missing":
            print("Warning: missing property file; skipped " + row["path"], file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
