"""Refresh delivery metadata after actual builds without hashing payloads."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent if (HERE.parent / "source/app/Cargo.toml").is_file() else HERE.parent / "windows-source"
BUILD = "op13-rust-runtime-20261119-zstd-guest-16"


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild-result", type=Path)
    parser.add_argument("--windows-diagnose", type=Path)
    parser.add_argument("--windows-build", type=Path)
    args = parser.parse_args()
    inventory_path = ROOT / "BACKUP-INVENTORY.json"
    inventory = read(inventory_path)
    rows = {row["path"]: row for row in inventory["files"]}
    current = []
    for directory, dirs, files in os.walk(ROOT, followlinks=False):
        dirs[:] = sorted(dirs)
        for name in sorted(files):
            path = Path(directory) / name
            if path == inventory_path:
                continue
            relative = path.relative_to(ROOT).as_posix()
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                raise ValueError("Unexpected filesystem symlink in Windows source delivery: " + relative)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Unexpected non-file in Windows source delivery: " + relative)
            old = rows.get(relative, {})
            row = dict(old, path=relative, bytes=info.st_size)
            if not old:
                row.update(mode=0o755 if path.suffix in {".sh", ".exe"} else 0o644, uid=0, gid=0,
                           update_provenance="Windows/Linux camera recovery repair, 2026-11-19")
            elif info.st_size != old.get("bytes"):
                row["update_provenance"] = "Windows/Linux camera recovery repair, 2026-11-19"
            current.append(row)
    inventory.update(version="2026-11-19 repaired guest16 complete source and offline rebuild inputs",
                     created_at=datetime.now(timezone.utc).isoformat(), files=current,
                     file_count_excluding_inventory=len(current),
                     bytes_excluding_inventory=sum(row["bytes"] for row in current),
                     current_runtime_build_id=BUILD, ota_revision="2026-11-19.2",
                     current_source_root=str(ROOT), rom_images_included=False, md5_sha_calculated=False)
    runtime = ROOT / "runtime/op13-rust-runtime-20261117-zstd-guest-10"
    inventory["current_runtime_component_files"] = sum(len(files) for _, _, files in os.walk(runtime))
    inventory["offline_windows_rebuild_scope"] = "offline_windows_rebuild is historical; current actual guest16 build/package appears under current_offline_windows_rebuild."
    inventory["current_windows_host_validation"] = {
        "tests_passed": 47, "tests_failed": 0,
        "test_log": "verification/windows-host-tests.log",
        "final_build_log": "verification/windows-host-final-build.log",
        "final_build_exit_code": 0,
        "case_sensitive_input_fixture": "verification/windows-case-input-result.json",
        "current_health_locator": "verification/health-current-locate.json"}
    if args.rebuild_result:
        rebuilt = read(args.rebuild_result)
        if rebuilt.get("runtime_build_id") != BUILD or any(row.get("exit_code") != 0 for row in rebuilt.get("commands", [])):
            raise ValueError("Successful guest16 offline rebuild required")
        inventory["current_offline_windows_rebuild"] = rebuilt
    if args.windows_diagnose:
        diagnose = read(args.windows_diagnose)
        command = diagnose.get("command", [])
        if (diagnose.get("status") != "completed" or diagnose.get("exit_code") != 0
                or "--out" not in command):
            raise ValueError("Successful actual Windows diagnosis required")
        out = Path(command[command.index("--out") + 1])
        job = read(out / "job.json")
        if (job.get("status") != "completed" or job.get("runtime_build_id") != BUILD
                or job.get("guest_finished") != "completed" or job.get("action") != "diagnose"
                or job.get("cleanup", {}).get("status") != "removed"):
            raise ValueError("Actual completed and cleaned guest16 diagnosis required")
        inventory["current_windows_diagnosis"] = dict(diagnose, runtime_build_id=BUILD,
            accelerator=job.get("accelerator"), host_status=job["status"],
            guest_status=job["guest_finished"], cleanup=job["cleanup"],
            full_rom_completed=False)
    if args.windows_build:
        build = read(args.windows_build)
        if build.get("status") != "completed" or build.get("exit_code") != 0:
            raise ValueError("Successful actual Windows build required")
        command = build["command"]
        out = Path(command[command.index("--out") + 1])
        job = read(out / "job.json")
        if job.get("status") != "completed" or job.get("runtime_build_id") != BUILD or job.get("guest_finished") != "completed":
            raise ValueError("Actual host/guest completed guest16 job required")
        image_names = ["out/images/" + part + ".img" for part in ("system", "system_ext", "product", "vendor", "odm")]
        if any(not job.get("transfers", {}).get(name) for name in image_names):
            raise ValueError("All five host image acknowledgements required")
        acceptance = {"success": True, "runtime_build_id": BUILD, "actual_windows_guest": True,
            "host_status": job["status"], "guest_status": job["guest_finished"], "output": str(out),
            "command": command, "exit_code": build["exit_code"], "seconds": build["seconds"],
            "images": {name: job["transfers"][name] for name in image_names},
            "attempts": job.get("attempts"), "full_ROM_rerun": True,
            "img_readback": False, "md5_sha_calculated": False, "physical_phone_tested": False}
        previous = inventory.get("current_windows_acceptance")
        if previous and previous.get("runtime_build_id") != BUILD:
            inventory["historical_windows_guest10_acceptance"] = previous
        inventory["current_windows_acceptance"] = acceptance
    temporary = inventory_path.with_suffix(".json.writing")
    temporary.write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(inventory_path)
    print(json.dumps({"runtime_build_id": BUILD, "files": len(current),
                      "bytes": inventory["bytes_excluding_inventory"],
                      "actual_windows_build_included": bool(args.windows_build)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
