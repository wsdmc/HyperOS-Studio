"""Create the complete Windows source delivery from the final material tree."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import time
import zipfile


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--record", required=True, type=Path)
    parser.add_argument("--replace-generated-source-zip", action="store_true",
                        help="Replace only this session's accepted generated source ZIP after documentation updates")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    output = args.output.resolve(strict=False)
    if source == output or output.is_relative_to(source):
        parser.error("ZIP output must be separate from source materials")
    if args.replace_generated_source_zip:
        if (output.name != "HyperOS Studio Windows complete source repaired 20261119.zip"
                or output.parent.name != "自动做包" or not output.is_file() or output.is_symlink()
                or not args.record.is_file()):
            parser.error("Replacement requires the exact current-session generated source ZIP and its success record")
        previous = json.loads(args.record.read_text(encoding="utf-8-sig"))
        if (previous.get("status") != "completed" or Path(previous.get("output", "")).resolve() != output
                or previous.get("zip_bytes") != output.stat().st_size):
            parser.error("Current-session generated ZIP does not match its recorded successful output")
    elif output.exists() or args.record.exists():
        parser.error("Choose new ZIP and result paths")
    inventory = json.loads((source / "BACKUP-INVENTORY.json").read_text(encoding="utf-8-sig"))
    modes = {row["path"]: row.get("mode", 0o644) for row in inventory["files"]}
    rows = []
    for directory, dirs, files in os.walk(source, followlinks=False):
        dirs[:] = sorted(dirs)
        for name in sorted(files):
            path = Path(directory) / name
            if not path.is_file() or path.is_symlink():
                parser.error("Source materials must contain ordinary files: " + str(path))
            relative = path.relative_to(source).as_posix()
            if relative.endswith((".pyc", ".pyo")) or "__pycache__" in path.parts:
                parser.error("Unexpected Python cache in delivery: " + relative)
            rows.append((relative, path))
    expected = {row["path"] for row in inventory["files"]} | {"BACKUP-INVENTORY.json"}
    if {name for name, _ in rows} != expected:
        parser.error("Source inventory must be refreshed before packing")
    output.parent.mkdir(parents=True, exist_ok=True)
    timer = time.monotonic()
    started = datetime.now(timezone.utc).isoformat()
    total = 0
    with zipfile.ZipFile(output, mode="w" if args.replace_generated_source_zip else "x",
                         compression=zipfile.ZIP_DEFLATED, compresslevel=6,
                         allowZip64=True) as archive:
        for number, (relative, path) in enumerate(rows, 1):
            # Source/toolchain timestamps may predate the DOS ZIP date range.
            # Clamp only the archive header; the source metadata stays intact.
            info = zipfile.ZipInfo.from_file(path, arcname=relative, strict_timestamps=False)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | modes.get(relative, 0o644)) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            info._compresslevel = 6
            with path.open("rb") as inp, archive.open(info, mode="w", force_zip64=True) as out:
                while chunk := inp.read(1024 * 1024):
                    out.write(chunk)
                    total += len(chunk)
            if number % 5000 == 0:
                print(f"Packed {number}/{len(rows)} source files", flush=True)
    result = {"schema": 1, "status": "completed", "source": str(source), "output": str(output),
              "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
              "seconds": round(time.monotonic() - timer, 3), "files": len(rows),
              "source_logical_bytes": total, "zip_bytes": output.stat().st_size,
              "runtime_build_id": inventory["current_runtime_build_id"],
              "rom_images_included": False, "md5_sha_calculated": False,
              "image_readback_performed": False, "all_source_materials_included": True}
    args.record.parent.mkdir(parents=True, exist_ok=True)
    args.record.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
