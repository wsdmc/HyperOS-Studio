#!/usr/bin/env python3
"""Install the verified SM8750 /product/ai/taiyi bundle into the ROM project.

Replaces donor SM8975/QNN-v85 Taiyi NPU models, plugins, and configs under
product/ai/taiyi with the OnePlus 13 (SM8750 / QNN v2.36.0 v79) assets, while
dynamically preserving higher config `version` numbers from future Xiaomi OTAs
(max(bundled_version, donor_version)) and retaining any new pure-CPU Taiyi
capabilities added by future Xiaomi releases.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[2]
if str(PORT / "tools") not in sys.path:
    sys.path.insert(0, str(PORT / "tools"))

from partition_metadata import (  # noqa: E402
    merge_metadata,
    read_lines,
    remove_prefix,
    write_lines,
)

# Donor NPU/SoC tokens that are incompatible with SM8750 (QNN v79)
INCOMPATIBLE_NPU_TOKENS = ("8975", "v85", "v2_47", "qcom_qnn", "qnn_minn")


def must(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError("Taiyi 8750 install: " + message)


def resolve_product_metadata(port: Path, project: Path) -> tuple[Path, Path]:
    script = (
        'set -euo pipefail\n'
        'source "$1/tools/tools.sh"\n'
        'init_port_env "$2" >/dev/null\n'
        'get_part_contexts_path product\n'
        'get_part_fsconfig_path product\n'
    )
    port_arg = port.as_posix() if os.name == "nt" else str(port)
    proj_arg = project.as_posix() if os.name == "nt" else str(project)
    out = subprocess.check_output(
        ["bash", "-c", script, "taiyi-meta", port_arg, proj_arg],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    must(len(lines) == 2, f"Unexpected product metadata paths: {lines}")
    return Path(lines[0]), Path(lines[1])


def escape_context_path(rel_posix: str) -> str:
    return "/" + re.sub(r"([.+*?^$()\[\]{}|\\])", r"\\\1", rel_posix)


def _scan_donor_taiyi(project: Path, bundled_apis: set[str]) -> tuple[dict[str, int], dict[str, bytes]]:
    """Inspect existing donor taiyi tree before replacement for OTA version bumps & new CPU APIs."""
    donor_versions: dict[str, int] = {}
    preserved_extra_files: dict[str, bytes] = {}
    for root in (project / "product/ai/taiyi", project / "mi_ext/product/ai/taiyi"):
        cfg_dir = root / "config"
        if not cfg_dir.is_dir() or cfg_dir.is_symlink():
            continue
        for cfg_file in sorted(cfg_dir.glob("*.json")):
            if not cfg_file.is_file() or cfg_file.is_symlink():
                continue
            try:
                data = json.loads(cfg_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            api = data.get("api")
            ver = data.get("version")
            if isinstance(api, str) and isinstance(ver, int):
                donor_versions[api] = max(donor_versions.get(api, 0), ver)
            # If future Xiaomi OTA adds a brand-new pure-CPU API not in our 37-file SM8750 bundle, keep it
            parent_api = str(data.get("parent") or "")
            raw_text = cfg_file.read_text(encoding="utf-8", errors="ignore").lower()
            if (
                isinstance(api, str)
                and api not in bundled_apis
                and not any(tok in raw_text or tok in cfg_file.name.lower() or tok in parent_api.lower() for tok in INCOMPATIBLE_NPU_TOKENS)
            ):
                preserved_extra_files[f"config/{cfg_file.name}"] = cfg_file.read_bytes()
                plugin_info = data.get("plugin")
                if isinstance(plugin_info, dict) and isinstance(plugin_info.get("id"), str):
                    pid = plugin_info["id"]
                    pdir = root / "plugin" / pid
                    if pdir.is_dir() and not pdir.is_symlink():
                        for pf in sorted(pdir.rglob("*")):
                            if pf.is_file() and not pf.is_symlink():
                                preserved_extra_files[pf.relative_to(root).as_posix()] = pf.read_bytes()
                for minfo in data.get("models") or []:
                    if isinstance(minfo, dict) and isinstance(minfo.get("id"), str):
                        mid = minfo["id"]
                        mdir = root / "model" / mid
                        if mdir.is_dir() and not mdir.is_symlink():
                            for mf in sorted(mdir.rglob("*")):
                                if mf.is_file() and not mf.is_symlink():
                                    preserved_extra_files[mf.relative_to(root).as_posix()] = mf.read_bytes()
    return donor_versions, preserved_extra_files


def install(port: Path, project: Path, record_dir: Path) -> dict:
    port = port.resolve(strict=True)
    project = project.resolve(strict=True)
    record_dir = record_dir.resolve()
    record_dir.mkdir(parents=True, exist_ok=True)

    assets_root = HERE / "assets/taiyi"
    must(assets_root.is_dir(), f"Missing bundled Taiyi 8750 assets: {assets_root}")
    asset_files = sorted(p for p in assets_root.rglob("*") if p.is_file())
    must(len(asset_files) == 37, f"Expected 37 Taiyi 8750 asset files, found {len(asset_files)}")

    bundled_apis: set[str] = set()
    for src in (assets_root / "config").glob("*.json"):
        data = json.loads(src.read_text(encoding="utf-8"))
        if isinstance(data.get("api"), str):
            bundled_apis.add(data["api"])

    donor_versions, extra_cpu_files = _scan_donor_taiyi(project, bundled_apis)

    contexts_path, fsconfig_path = resolve_product_metadata(port, project)
    target_root = project / "product/ai/taiyi"

    deleted = []
    if target_root.exists() or target_root.is_symlink():
        must(not target_root.is_symlink(), f"Refusing symlinked target: {target_root}")
        for old in sorted(target_root.rglob("*")):
            if old.is_file() or old.is_symlink():
                deleted.append(old.relative_to(project).as_posix())
        shutil.rmtree(target_root)

    ai_dir = project / "product/ai"
    ai_dir.mkdir(parents=True, exist_ok=True)
    os.chown(ai_dir, 0, 0)
    os.chmod(ai_dir, 0o755)

    target_root.mkdir(parents=True, exist_ok=True)
    os.chown(target_root, 0, 0)
    os.chmod(target_root, 0o755)

    fsconfig_rows = [
        "product/ai 0 0 0755",
        "product/ai/taiyi 0 0 0755",
    ]
    contexts_rows = [
        "/product/ai u:object_r:system_file:s0",
        "/product/ai/taiyi u:object_r:system_file:s0",
        "/product/ai/taiyi(/.*)? u:object_r:system_file:s0",
    ]

    installed = []
    version_bumps: dict[str, tuple[int, int]] = {}
    seen_dirs: set[str] = set()

    def _write_one(rel_sub: Path, payload: bytes) -> None:
        dst = target_root / rel_sub
        for parent in sorted(rel_sub.parents, key=lambda p: len(p.parts)):
            if str(parent) == ".":
                continue
            d_path = target_root / parent
            d_rel = d_path.relative_to(project).as_posix()
            if d_rel not in seen_dirs:
                d_path.mkdir(parents=True, exist_ok=True)
                os.chown(d_path, 0, 0)
                os.chmod(d_path, 0o755)
                fsconfig_rows.append(f"{d_rel} 0 0 0755")
                contexts_rows.append(f"{escape_context_path(d_rel)} u:object_r:system_file:s0")
                seen_dirs.add(d_rel)
        dst.write_bytes(payload)
        os.chown(dst, 0, 0)
        os.chmod(dst, 0o644)
        f_rel = dst.relative_to(project).as_posix()
        installed.append(f_rel)
        fsconfig_rows.append(f"{f_rel} 0 0 0644")
        contexts_rows.append(f"{escape_context_path(f_rel)} u:object_r:system_file:s0")

    for src in asset_files:
        rel_sub = src.relative_to(assets_root)
        payload = src.read_bytes()
        if rel_sub.parts[0] == "config" and rel_sub.suffix == ".json":
            cfg = json.loads(payload.decode("utf-8"))
            api = cfg.get("api")
            cur_ver = cfg.get("version")
            if isinstance(api, str) and isinstance(cur_ver, int) and donor_versions.get(api, 0) > cur_ver:
                new_ver = donor_versions[api]
                cfg["version"] = new_ver
                payload = (json.dumps(cfg, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
                version_bumps[rel_sub.name] = (cur_ver, new_ver)
        _write_one(rel_sub, payload)

    for extra_rel, payload in sorted(extra_cpu_files.items()):
        if not (target_root / extra_rel).exists():
            _write_one(Path(extra_rel), payload)

    cleaned_fs = remove_prefix(read_lines(fsconfig_path), "fsconfig", "product/ai/taiyi")
    write_lines(fsconfig_path, merge_metadata(fsconfig_rows, cleaned_fs, "fsconfig"), "fsconfig", preserve_from=fsconfig_path)

    cleaned_ctx = remove_prefix(read_lines(contexts_path), "contexts", "/product/ai/taiyi")
    write_lines(contexts_path, merge_metadata(contexts_rows, cleaned_ctx, "contexts"), "contexts", preserve_from=contexts_path)

    summary = {
        "status": "installed",
        "asset_files": len(installed),
        "deleted_donor_files": len(deleted),
        "ota_config_version_bumps": version_bumps,
        "preserved_extra_cpu_files": sorted(extra_cpu_files.keys()),
        "installed": installed,
        "deleted": deleted,
    }
    (record_dir / "taiyi-8750.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=Path, default=PORT)
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--record", type=Path, required=True)
    args = p.parse_args()
    summary = install(args.port, args.project, args.record)
    print(f"Taiyi 8750 installed: {summary['asset_files']} files (replaced {summary['deleted_donor_files']} donor files)")


if __name__ == "__main__":
    main()
