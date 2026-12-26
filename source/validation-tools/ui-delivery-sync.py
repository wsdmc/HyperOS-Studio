"""Preview or sync a declared host UI version, baked logo assets and evidence.

Default mode writes reviewable documents, a diff and a copy plan under reports.
Only --apply changes the existing delivery's selected documents/source/evidence.
It never packages, launches a GUI, invokes the old finalizer, modifies manifest
state, accesses a runtime/ROM payload, computes a digest or schedules shutdown.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime
import difflib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import sys


DEFAULT_TASK = Path(__file__).absolute().parent.parent
DEFAULT_DELIVERY = Path("E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop")
RUNTIME = "op13-rust-runtime-20261116-zstd-guest-08"
LIMIT = 32 * 1024 * 1024
MODEL_COMMIT = "a86cfb043e6482b5f08778a114df9b5faf6e73b7"
NCNN_COMMIT = "7e36d25cb153092ba87a60530455c7376fedf452"
SIZES = [48, 60, 64, 72, 80, 90, 96, 100, 120, 125, 128, 144, 150, 160, 192, 200, 240, 256, 384, 512]
SMALL_TYPES = {".rs", ".wgsl", ".md", ".tmpl", ".json", ".txt", ".log", ".py", ".ps1", ".diff", ".png", ".toml", ".lock", ".tsv", ".csv"}
DOCUMENTS = ("README.md", "source/REBUILD.md", "THIRD_PARTY.md", "RESULTS.md")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def absolute(path):
    return Path(os.path.abspath(path))


def checked(path, boundary, *, existing=False, directory=False, owned=False):
    path, boundary = absolute(path), absolute(boundary)
    require(path.is_relative_to(boundary), "Selected path escaped its boundary: " + str(path))
    require(":" not in str(path)[len(path.drive):] and "\x00" not in str(path), "Invalid regular path: " + str(path))
    for node in (path, *path.parents):
        if os.path.lexists(node):
            info = node.lstat()
            require(not stat.S_ISLNK(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400),
                    "Refusing a link/reparse point: " + str(node))
            if node != path:
                require(stat.S_ISDIR(info.st_mode), "Selected parent is not a directory: " + str(node))
    if existing:
        require(path.is_dir() if directory else path.is_file(), "Required selected path is missing: " + str(path))
    if owned and os.path.lexists(path):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                "Selected destination must be a singly owned regular file: " + str(path))
    return path


def relative_path(value):
    require(isinstance(value, str) and value, "An evidence destination must be a nonempty relative path")
    path = PurePosixPath(value)
    require(not path.is_absolute() and path.as_posix() == value and ".." not in path.parts and
            "\\" not in value and ":" not in value and value != ".", "Unsafe relative path: " + value)
    return path


def small_file(path, boundary, *, model=False):
    path = checked(path, boundary, existing=True)
    selected_type = path.suffix.lower() in SMALL_TYPES or path.name in {"LICENSE", "COPYING", "NOTICE"}
    if model:
        require(path.name in {"scale2.0x_model.bin", "scale2.0x_model.param"} and
                path.is_relative_to(absolute(boundary) / "validation/logo-superresolution-20261116/waifu2x-source/models/models-cunet"),
                "Only the recorded pure2x CUnet model is eligible")
        selected_type = path.suffix.lower() in {".bin", ".param"}
    require(selected_type,
            "Unselected file type (payloads are never eligible): " + str(path))
    require(path.stat().st_size <= LIMIT, "Selected file exceeds 32 MiB: " + str(path))
    return path


def read_json(path, boundary):
    return json.loads(small_file(path, boundary).read_text(encoding="utf-8-sig"))


def identity(path):
    info = path.stat()
    return tuple(getattr(info, key) for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns"))


def png_dimensions(path):
    with path.open("rb") as stream:
        header = stream.read(24)
    require(len(header) == 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR",
            "Selected framebuffer/asset is not a PNG: " + str(path))
    return list(struct.unpack(">II", header[16:24]))


def normalized_bytes(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def read_text(path):
    raw = path.read_bytes()
    return raw.decode("utf-16" if raw[:2] in {b"\xff\xfe", b"\xfe\xff"} else "utf-8-sig")


def input_path(task, value):
    require(isinstance(value, str) and value, "Expected a nonempty evidence path")
    path = Path(value)
    return absolute(path if path.is_absolute() else task / path)


def json_pointer(document, pointer):
    require(isinstance(pointer, str) and pointer.startswith("/"), "A recorded check needs a JSON pointer")
    value = document
    for part in pointer[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", type=Path, default=DEFAULT_TASK)
    parser.add_argument("--delivery", type=Path, default=DEFAULT_DELIVERY)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--preview-directory", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    task, delivery = absolute(args.task), absolute(args.delivery)
    checked(task, task, existing=True, directory=True)
    checked(delivery, delivery, existing=True, directory=True)
    inputs_path = input_path(task, str(args.inputs or task / "reports/ui-delivery-inputs.json"))
    inputs = read_json(inputs_path, task)
    host = inputs.get("host_version")
    require(inputs.get("schema") == 1 and isinstance(host, str) and re.fullmatch(r"final\d{2,}", host) and
            inputs.get("runtime_build_id") == RUNTIME,
            "An explicit host finalNN and the immutable guest08 runtime are required")
    evidence_prefix, screenshot_prefix = "evidence/ui-" + host, "screenshots/ui-" + host
    minimum_tests = inputs.get("minimum_release_tests")
    require(type(minimum_tests) is int and minimum_tests > 0, "Declare the expected minimum release tests for this host")
    preview = absolute(args.preview_directory or task / ("reports/ui-delivery-" + host + "-preview"))
    checked(preview, task / "reports")
    require(preview.name.startswith("ui-delivery-"), "Preview directory must have the ui-delivery- prefix")

    pending, validations, plan, destinations = [], {}, [], set()

    def add(origin, destination, *, category):
        parsed = relative_path(destination)
        allowed = destination in DOCUMENTS or destination == "evidence/reports/ui-delivery-sync-result.json" or any(
            destination.startswith(prefix) for prefix in (
                "source/app/src/", "source/app/vendor/egui_glass/", "source/app/assets/logo-",
                "source/ui-assets/", "source/validation-tools/ui-delivery-", evidence_prefix + "/", screenshot_prefix + "/"))
        if destination.startswith("evidence/ui-history/"):
            allowed = True
        require(allowed, "Destination is outside this UI source/evidence scope: " + destination)
        require(parsed.name not in {"STATE", "STATE.json", "DELIVERY.json", "SHUTDOWN.json"}, "Delivery state is never eligible")
        origin = small_file(origin, task, model=category == "asset-model")
        target = checked(delivery / parsed.as_posix(), delivery, owned=True)
        require(destination not in destinations, "Duplicate selected destination: " + destination)
        destinations.add(destination)
        if origin.suffix.lower() == ".json":
            read_json(origin, task)
        elif origin.suffix.lower() == ".py":
            ast.parse(origin.read_text(encoding="utf-8-sig"), filename=str(origin))
        plan.append({"source": origin, "destination": destination, "target": target,
                     "bytes": origin.stat().st_size, "identity": identity(origin), "category": category})
        return destination

    def evidence(value, destination):
        return add(input_path(task, value), destination, category="evidence")

    # Read only the existing authoritative JSON; do not follow any IMG paths.
    previous = read_json(delivery / "DELIVERY.json", delivery)
    rom = previous.get("rom", {})
    require(previous.get("runtime_build_id") == RUNTIME and rom.get("success") is True and
            rom.get("host_exit_code") == 0 and rom.get("job_id") == "op13-1794755216-03f41b84fbae" and
            "host-release-final-05" in str(rom.get("host", "")), "Expected historical final05/guest08 ROM provenance is missing")
    preserved_rom = normalized_bytes(small_file(delivery / "evidence/reports/rom-full-RESULTS.md", delivery))
    rom_before = json.loads(json.dumps(rom))
    validations["historical_rom"] = {"host": "final05", "runtime_build_id": RUNTIME, "job_id": rom["job_id"],
                                    "success_record_reused": True, "new_rom_run": False}

    # Existing Cargo graph, fonts and tiny_http source stay in place. A direct
    # comparison catches scope drift without touching the toolchain or runtime.
    for relative in ("Cargo.toml", "Cargo.lock"):
        current = small_file(task / "app" / relative, task)
        delivered = small_file(delivery / "source/app" / relative, delivery)
        require(normalized_bytes(current) == normalized_bytes(delivered), "Cargo graph changed; refresh licenses before UI sync: " + relative)
    validations["cargo_graph_unchanged"] = True

    for folder, extensions in (("app/src", {".rs"}), ("app/vendor/egui_glass", {".rs", ".wgsl", ".md", ".json", ".toml"})):
        root = checked(task / folder, task, existing=True, directory=True)
        for directory, dirs, files in os.walk(root, followlinks=False):
            for name in dirs:
                checked(Path(directory) / name, root, existing=True, directory=True)
            for name in sorted(files):
                origin = Path(directory) / name
                require(origin.suffix.lower() in extensions or name in {"LICENSE", "COPYING", "NOTICE"},
                        "Unexpected file in selected UI source tree: " + str(origin))
                add(origin, "source/" + origin.relative_to(task).as_posix(), category="host-source")

    logo_path = small_file(task / "app/assets/logo-frames.json", task)
    logo = read_json(logo_path, task)
    restore = logo.get("restoration", {})
    pages = logo.get("atlases", [])
    names = ["logo-atlas.png"] + [f"logo-atlas-{index}.png" for index in range(1, 7)]
    require(logo.get("schema") == 3 and logo.get("frames") == 27 and logo.get("durations_ms") == [100] * 27 and
            logo.get("total_duration_ms") == 2700 and logo.get("loop") == 0 and len(pages) == 7 and
            [row.get("file") for row in pages] == names and
            [row.get("size_px") for row in logo.get("variants", [])] == SIZES and
            restore.get("commit") == MODEL_COMMIT and restore.get("ncnn_commit") == NCNN_COMMIT and
            restore.get("noise") == -1 and restore.get("scale") == 2 and restore.get("tta_passes") == 8,
            "Current baked logo provenance or complete seven-page/20-size animation differs")
    for row in pages:
        origin = small_file(task / "app/assets" / row["file"], task)
        dimensions = png_dimensions(origin)
        require(dimensions == row.get("size") and all(0 < size <= 2048 for size in dimensions), "Atlas exceeds the recorded texture bound")
        add(origin, "source/app/assets/" + row["file"], category="baked-logo")
    add(logo_path, "source/app/assets/logo-frames.json", category="baked-logo")
    page_source = small_file(task / "app/assets/logo-pages.rs", task)
    require(re.findall(r'include_bytes!\("([^"]+)"\)', page_source.read_text(encoding="utf-8-sig")) == names,
            "Generated Rust logo page declarations do not match all seven PNGs")
    add(page_source, "source/app/assets/logo-pages.rs", category="baked-logo")
    add(task / "reports/prepare-logo.py", "source/ui-assets/prepare-logo.py", category="asset-source")
    add(task / "reports/logo-clarity-validation.json", evidence_prefix + "/logo-clarity-validation.json", category="evidence")
    cpu_logo = read_json(task / "reports/logo-clarity-validation.json", task)
    require(cpu_logo.get("source_byte_equality_after") is True and cpu_logo.get("durations_preserved") is True and
            cpu_logo.get("variant_sizes_px") == SIZES and cpu_logo.get("restoration", {}).get("commit") == MODEL_COMMIT,
            "Original GIF preservation or asset-generation evidence failed")
    validations["logo_asset_provenance"] = {"frames": 27, "duration_ms": 2700, "tta_passes": 8, "scale": 2,
                                            "sizes": 20, "pages": 7, "max_texture_side": 2048,
                                            "original_gif_unchanged_from_record": True,
                                            "cpu_gpu_note_retained": cpu_logo.get("gpu_validation")}
    for name in ("logo-clarity-sampling.png", "logo-clarity-contact-sheet.png"):
        add(task / "reports" / name, evidence_prefix + "/" + name, category="asset-comparison")
    add(task / "reports/ui-delivery-sync.py", "source/validation-tools/ui-delivery-sync.py", category="delivery-source")
    add(inputs_path, "source/validation-tools/ui-delivery-inputs.json", category="delivery-source")
    for name in ("README", "THIRD_PARTY", "RESULTS"):
        add(task / f"reports/ui-delivery-{name}.md.tmpl", f"source/validation-tools/ui-delivery-{name}.md.tmpl", category="delivery-source")

    host_path = None
    if inputs.get("host_path"):
        # Host identity is metadata only; EXE bytes are never opened here.
        host_path = checked(input_path(task, inputs["host_path"]), task, existing=True)
        release_number = host.removeprefix("final")
        require(host_path.name == "op13-desktop.exe" and host_path.suffix == ".exe" and
                "host-release-final-" + release_number in host_path.parts,
                "Frozen host path does not identify the declared host version")
    else:
        pending.append("host_path")
    for kind in ("build", "tests"):
        log_value, exit_value = inputs.get(kind + "_log"), inputs.get(kind + "_exit")
        if not log_value or not exit_value:
            pending.append(kind + " evidence")
            continue
        log = small_file(input_path(task, log_value), task)
        exit_path = small_file(input_path(task, exit_value), task)
        require(read_text(exit_path).strip() == "0", kind + " exit evidence is not zero")
        log_text = read_text(log)
        require(host in log.name and host in exit_path.name, "Current build/test evidence belongs to another host version")
        summary = {"exit_code": 0, "log": evidence(log_value, f"{evidence_prefix}/{kind}.log"),
                   "exit": evidence(exit_value, f"{evidence_prefix}/{kind}-exit.txt")}
        if kind == "tests":
            matches = re.findall(r"test result: ok\. (\d+) passed; 0 failed;", log_text)
            require(matches and max(map(int, matches)) >= minimum_tests, "The final UI test log lacks its declared success count")
            summary["passed_tests"] = max(map(int, matches))
        else:
            require(re.search(r"Finished\s+[`']?release[`']?\s+profile", log_text), "Final release build completion line is missing")
        validations[kind] = summary

    package = None
    if inputs.get("package_report"):
        package = read_json(input_path(task, inputs["package_report"]), task)
        require(package.get("exit_code") == 0 and package.get("runtime_build_id") == RUNTIME and
                isinstance(package.get("package_bytes"), int) and isinstance(package.get("host_bytes"), int) and
            package["package_bytes"] > package["host_bytes"] > 0, "Current package report failed or changed runtime")
        require(host_path is not None and absolute(package.get("host", "")) == host_path and
                package["host_bytes"] == host_path.stat().st_size, "Package does not identify the selected frozen host")
        validations["package"] = {"exit_code": 0, "host_version": host, "runtime_build_id": RUNTIME,
                                  "package_bytes": package["package_bytes"], "host_bytes": package["host_bytes"],
                                  "report": evidence(inputs["package_report"], evidence_prefix + "/package.json")}
    else:
        pending.append("package_report")

    portable_result = f"[待 {host} 最终封包便携运行验收。]"
    if inputs.get("portable_report") and package is not None:
        portable = read_json(input_path(task, inputs["portable_report"]), task)
        require(portable.get("success") is True and portable.get("runtime_build_id") == RUNTIME and
                portable.get("package_bytes") == package["package_bytes"] and
                portable.get("empty_path") is True and portable.get("external_runtime_env") is False and
                portable.get("cache_reused_without_resource_rewrites") is True,
                "Current packed portable run failed or does not identify this package")
        portable_path = checked(input_path(task, portable.get("portable_executable")), task, existing=True)
        require(portable_path.stat().st_size == package["package_bytes"], "Portable executable size differs from this package")
        commands = portable.get("commands", [])
        names = {row.get("name") for row in commands}
        require({"inventory", "extract-first", "extract-reuse", "diagnose-whpx", "diagnose-tcg",
                 "cleanup-unowned-refused"}.issubset(names) and
                all(row.get("passed") is True and row.get("exit_code") == row.get("expected_exit_code") for row in commands),
                "Current portable command acceptance is incomplete")
        for accelerator in ("whpx", "tcg"):
            result = portable.get(accelerator, {})
            require(result.get("status") == "completed" and result.get("runtime_build_id") == RUNTIME and
                    result.get("cleanup", {}).get("status") == "removed", "Portable guest/cleanup failed: " + accelerator)
        portable_link = evidence(inputs["portable_report"], evidence_prefix + "/portable.json")
        validations["portable"] = {"success": True, "host_version": host, "report": portable_link,
                                   "package_bytes": portable["package_bytes"], "empty_path": True,
                                   "external_runtime_env": False, "cache_reused_without_resource_rewrites": True}
        timing = {row["name"]: row["seconds"] for row in commands}
        portable_result = (f"[{host} 便携验收]({portable_link})：最终单 EXE 在空 PATH、无外部运行时变量和中文/空格/emoji 目录下通过；"
                           f"首次展开 {timing['extract-first']:.3f} 秒，缓存复用 {timing['extract-reuse']:.3f} 秒，"
                           f"WHPX {timing['diagnose-whpx']:.3f} 秒、TCG {timing['diagnose-tcg']:.3f} 秒。"
                           "两种 guest 均成功清理工作盘，无归属目录清理按预期拒绝。")
    else:
        pending.append("portable_report")

    gui_results = []
    for index, entry in enumerate(inputs.get("gui", []), 1):
        require(isinstance(entry, dict) and entry.get("role") in {"visual", "media", "packed"}, "GUI evidence needs visual/media/packed role")
        label, role = entry.get("label"), entry["role"]
        require(isinstance(label, str) and re.fullmatch(r"[a-z0-9-]+", label), "GUI evidence label must be a short path-safe name")
        result_path = input_path(task, entry.get("result"))
        result = read_json(result_path, task)
        require(result.get("success") is True, "GUI result did not pass: " + label)
        require(isinstance(entry.get("summary"), str) and entry["summary"].strip(), "Provide the actual reviewed GUI scope: " + label)
        frames = result.get("frames", [])
        require(isinstance(frames, list) and frames, "GUI evidence lacks actual framebuffer records: " + label)
        executable = result.get("executable")
        if role in {"visual", "media"}:
            require(host_path is not None and executable and absolute(executable) == host_path,
                    "Current visual/media report must identify the declared host: " + label)
        else:
            require(package is not None and executable and absolute(executable) == absolute(package.get("output", "")),
                    "Packed GUI report identifies a different executable")
            require(result.get("exit_code") == 0, "Packed native GUI did not exit zero")
        if entry.get("visual_reviewed") is not True:
            pending.append("human framebuffer review: " + label)
        result_dest = evidence(entry["result"], f"{evidence_prefix}/{label}/result.json")
        selected = entry.get("selected_frames", list(range(len(frames))))
        require(isinstance(selected, list) and selected and all(type(item) is int and 0 <= item < len(frames) for item in selected),
                "Selected GUI frame indices are invalid: " + label)
        selected_rows = []
        for frame_index in sorted(set(selected)):
            frame = frames[frame_index]
            png = small_file(input_path(task, frame.get("png")), task)
            metadata_value = frame.get("metadata")
            require(metadata_value, "GUI framebuffer lacks its captured metadata: " + label)
            meta_path = small_file(input_path(task, metadata_value), task)
            meta = read_json(meta_path, task)
            dimensions = png_dimensions(png)
            require(meta.get("framebuffer_size") == dimensions and meta.get("state") == "idle" and
                    meta.get("images_received", 0) == 0 and meta.get("log_rows_received", 0) == 0,
                    "Frame is not an actual idle native GUI capture: " + str(png))
            prefix = f"{screenshot_prefix}/{label}-{frame_index:03d}"
            png_dest = add(png, prefix + ".png", category="native-framebuffer")
            metadata_dest = add(meta_path, prefix + ".json", category="framebuffer-metadata")
            selected_rows.append({"index": frame_index, "png": png_dest, "metadata": metadata_dest,
                                  "framebuffer_size": dimensions, "preset": meta.get("theme_preset"),
                                  "theme": meta.get("theme"), "zoom": meta.get("zoom"),
                                  "native_pixels_per_point": meta.get("native_pixels_per_point")})
        gui_results.append({"role": role, "label": label, "result": result_dest, "summary": entry["summary"].strip(),
                            "visual_reviewed": entry.get("visual_reviewed") is True,
                            "reported_frame_count": len(frames), "selected_frames": selected_rows})
    for role in ("visual", "packed"):
        if not any(row["role"] == role for row in gui_results):
            pending.append(role + " native GUI evidence")
    validations["gui"] = gui_results

    logo_report_link = evidence_prefix + "/logo-superresolution.md"
    if inputs.get("logo_report"):
        sr_path = small_file(input_path(task, inputs["logo_report"]), task)
        require(sr_path.suffix == ".md", "Logo provenance/license report must be a readable Markdown report")
        sr_text = sr_path.read_text(encoding="utf-8-sig")
        require("CUnet" in sr_text and ("waifu2x" in sr_text or "ncnn" in sr_text), "Logo report does not describe the actual restoration")
        logo_report_link = add(sr_path, logo_report_link, category="asset-provenance")
    else:
        pending.append("logo_report")
    license_summary = inputs.get("sr_license_summary")
    if not isinstance(license_summary, str) or not license_summary.strip():
        license_summary = "[待真实超分报告填入工具许可证、模型权重来源与适用条款；此处不推定权重许可。]"
        pending.append("sr_license_summary")
    else:
        license_summary = license_summary.strip()
    notice_records = []
    for entry in inputs.get("sr_notices", []):
        require(isinstance(entry, dict) and isinstance(entry.get("name"), str) and
                re.fullmatch(r"[A-Za-z0-9_.-]+", entry["name"]), "A selected SR notice needs a safe filename")
        origin = small_file(input_path(task, entry.get("source")), task)
        require(origin.suffix.lower() in {".md", ".txt"} or origin.name in {"LICENSE", "COPYING", "NOTICE"},
                "Only readable original SR notices are eligible")
        notice_records.append(add(origin, "source/ui-assets/notices/" + entry["name"], category="original-notice"))
    if not notice_records:
        pending.append("sr_notices")
    validations["sr_notices"] = notice_records
    model_records = []
    for entry in inputs.get("sr_models", []):
        require(isinstance(entry, dict) and entry.get("name") in {"scale2.0x_model.bin", "scale2.0x_model.param"},
                "Only the recorded pure2x CUnet model files are eligible")
        origin = small_file(input_path(task, entry.get("source")), task, model=True)
        expected_bytes = 2776400 if entry["name"].endswith(".bin") else 7310
        require(origin.stat().st_size == expected_bytes, "Recorded CUnet model size differs")
        model_records.append(add(origin, "source/ui-assets/models-cunet/" + entry["name"], category="asset-model"))
    if model_records:
        require(len(model_records) == 2, "Source asset model needs both recorded param and bin files")
        require(notice_records and inputs.get("logo_report") and inputs.get("sr_license_summary"),
                "Model source redistribution needs the actual provenance report and original notices")
    validations["source_asset_models"] = model_records
    historical_results = []
    for entry in inputs.get("history_evidence", []):
        require(isinstance(entry, dict) and isinstance(entry.get("host_version"), str) and
                re.fullmatch(r"final\d{2,}", entry["host_version"]) and entry["host_version"] != host,
                "Historical evidence must declare a different actual host version")
        label = entry.get("label")
        require(isinstance(label, str) and re.fullmatch(r"[a-z0-9-]+", label), "Historical evidence needs a safe label")
        origin = small_file(input_path(task, entry.get("source")), task)
        require(isinstance(entry.get("summary"), str) and entry["summary"].strip(), "State the actual historical evidence scope")
        checks = entry.get("equals", {})
        observed = {}
        if checks:
            require(origin.suffix.lower() == ".json" and isinstance(checks, dict), "Historical equals checks need a JSON report")
            document = read_json(origin, task)
            for pointer, expected in checks.items():
                value = json_pointer(document, pointer)
                require(type(value) is type(expected) and value == expected, "Historical evidence does not match its recorded outcome: " + label)
                observed[pointer] = value
        suffix = origin.suffix.lower() or ".txt"
        destination = add(origin, f"evidence/ui-history/{entry['host_version']}/{label}{suffix}", category="historical-evidence")
        historical_results.append({"host_version": entry["host_version"], "label": label, "report": destination,
                                   "summary": entry["summary"].strip(), "observed": observed,
                                   "counts_as_current_validation": False})
    validations["historical_ui"] = historical_results
    for entry in inputs.get("behavior_checks", []):
        require(isinstance(entry, dict) and isinstance(entry.get("label"), str) and
                re.fullmatch(r"[a-z0-9-]+", entry["label"]), "Current behavior evidence needs a safe label")
        origin = small_file(input_path(task, entry.get("source")), task)
        document = read_json(origin, task)
        require(document.get("success") is True and host_path is not None and document.get("executable") and
                absolute(document["executable"]) == host_path,
                "Current behavior report must pass for the actual frozen host: " + entry["label"])
        require(entry.get("host_version") == host and isinstance(entry.get("equals"), dict) and entry["equals"],
                "Behavior checks need this host version and explicit observed JSON values")
        observed = {}
        for pointer, expected in entry["equals"].items():
            value = json_pointer(document, pointer)
            require(type(value) is type(expected) and value == expected, "Current behavior evidence check failed: " + entry["label"])
            observed[pointer] = value
        require(entry.get("summary"), "Describe the actually verified behavior")
        if entry.get("visual_reviewed") is not True:
            pending.append("human behavior review: " + entry["label"])
        destination = add(origin, f"{evidence_prefix}/{entry['label']}.json", category="behavior-evidence")
        validations.setdefault("behavior", []).append({"label": entry["label"], "report": destination,
                                                        "observed": observed, "summary": entry["summary"]})
    expected_behaviors = inputs.get("required_behavior_labels", [])
    require(isinstance(expected_behaviors, list) and all(isinstance(item, str) and re.fullmatch(r"[a-z0-9-]+", item)
                                                       for item in expected_behaviors), "Invalid required behavior labels")
    completed_behaviors = {row["label"] for row in validations.get("behavior", [])}
    for label in expected_behaviors:
        if label not in completed_behaviors:
            pending.append("current behavior evidence: " + label)
    for entry in inputs.get("extra_evidence", []):
        require(isinstance(entry, dict) and isinstance(entry.get("destination"), str) and
                entry["destination"].startswith("current/"), "Extra evidence uses current/ relative destination")
        evidence(entry.get("source"), evidence_prefix + "/" + entry["destination"].removeprefix("current/"))

    if validations.get("build") and validations.get("tests") and package is not None:
        app_result = (f"单 EXE 为 {package['package_bytes']:,} B，冻结宿主为 {package['host_bytes']:,} B；"
                      f"{validations['tests']['passed_tests']}/{validations['tests']['passed_tests']} release tests 通过，"
                      "release build 和封包均退出 0。运行不需预装 WSL、Python、Java 或联网补工具。")
    else:
        app_result = f"[待 {host} 最终 release build、tests 和封包结果；本文为未应用的文档预览。]"
    visual_rows = [row for row in gui_results if row["role"] in {"visual", "packed"}]
    gui_result = " ".join(f"[{row['label']}]({row['result']})：{row['summary']}" for row in visual_rows)
    if not gui_result:
        gui_result = f"[待 {host} 原生 GUI、玻璃边界和最终封包实际 framebuffer 证据。]"
    for row in validations.get("behavior", []):
        gui_result += f" [{row['label']}]({row['report']})：{row['summary']}"
    media_rows = [row for row in gui_results if row["role"] == "media"]
    media_result = " ".join(f"[{row['label']}]({row['result']})：{row['summary']}" for row in media_rows)
    if not media_result:
        media_result = f"本轮没有将历史媒体结果改称为 {host} 新的视频实测；当前媒体复验范围以 UI 证据目录中的报告为准。"
    historical_result = " ".join(f"[{row['host_version']} {row['label']}]({row['report']})：{row['summary']}" for row in historical_results)
    if not historical_result:
        historical_result = "历史 UI 与便携验收证据保留其原版本来源，不计作当前宿主验收。"
    values = {"APP_RESULT": app_result, "GUI_RESULT": gui_result, "MEDIA_RESULT": media_result,
              "PORTABLE_RESULT": portable_result,
              "HISTORICAL_UI_RESULT": historical_result, "HOST": host, "EVIDENCE_PREFIX": evidence_prefix,
              "SCREENSHOT_PREFIX": screenshot_prefix, "LOGO_REPORT_LINK": logo_report_link, "SR_LICENSE_SUMMARY": license_summary}
    rendered = {}
    for name in ("README", "THIRD_PARTY", "RESULTS"):
        template = small_file(task / f"reports/ui-delivery-{name}.md.tmpl", task).read_text(encoding="utf-8-sig")
        for key, value in values.items():
            template = template.replace("{{" + key + "}}", value)
        require("{{" not in template, "Unfilled template token")
        rendered[name + ".md"] = template

    rebuild_path = small_file(delivery / "source/REBUILD.md", delivery)
    rebuild = rebuild_path.read_text(encoding="utf-8-sig")
    intro = (f"宿主源位于 `app/`，当前交付为 {host}；运行时仍为 `{RUNTIME}`。"
             "使用 Rust 1.100.0、`x86_64-pc-windows-gnu` 和相应 GNU 链接工具。"
             "Cargo 锁文件、本地修改依赖、字体及既有 guest08 文本源保留。"
             f" {app_result} 本轮更新宿主全景跟随、光照范围、外观控制与紧凑布局，继续使用既有标志超分资产。"
             "运行组件与 ROM 保持历史来源；真实 ROM 全流程成功记录属于历史 final05/guest08。")
    require(rebuild.startswith("# 源码与重建\n\n") and "宿主源位于" in rebuild.split("\n\n")[1], "Existing REBUILD structure changed")
    paragraphs = rebuild.split("\n\n")
    paragraphs[1] = intro
    rebuild = "\n\n".join(paragraphs)
    rebuild = rebuild.replace("包括 `build-guest08-runtime.py`、`assemble-guest08-runtime.py`、最终 wrapper、finalizer 和关机交接脚本。",
                              "包括 `build-guest08-runtime.py`、`assemble-guest08-runtime.py` 和历史 wrapper/finalizer。历史收尾脚本不属于本轮 UI 更新入口。")
    old_sync = "当前精选同步入口是 `refresh-delivery-guest08.py`，完整清单见 `../evidence/reports/delivery-guest08-source-sync.json`。"
    historical_sync = "guest08 历史文本源同步为 `refresh-delivery-guest08.py`，清单见 `../evidence/reports/delivery-guest08-source-sync.json`。"
    require(old_sync in rebuild or historical_sync in rebuild, "Historical source synchronization section changed")
    if old_sync in rebuild:
        rebuild = rebuild.replace(old_sync, historical_sync +
                                  f"本轮 {host} 宿主 UI 的精选同步使用 `validation-tools/ui-delivery-sync.py`，最终清单见 `../evidence/reports/ui-delivery-sync-result.json`。")
    else:
        rebuild = re.sub(r"本轮 final\d{2,} 宿主 UI 的精选同步使用", f"本轮 {host} 宿主 UI 的精选同步使用", rebuild)
    marker = "最终候选为 final05/guest08" if "最终候选为 final05/guest08" in rebuild else "本轮标志生成源码位于"
    require(marker in rebuild, "Existing REBUILD UI tail changed; review before applying")
    rebuild = rebuild[:rebuild.index(marker)]
    model_note = ("本次选用的 CUnet `scale2.0x_model.param/.bin` 保留在 `ui-assets/models-cunet/`，仅用于开发期资产重建。"
                  if model_records else "选用的模型权重没有加入此次精选源码同步，可从报告记录的提交取得。")
    rebuild_gui_result = gui_result.replace("](evidence/", "](../evidence/")
    rebuild += ("本轮标志生成源码位于 `ui-assets/prepare-logo.py`，生成后的七页 PNG、`logo-frames.json`、`logo-pages.rs` 位于 `app/assets/`。"
                + model_note + "原用户 GIF 和 Python 依赖不会加入此精选源码树；应用 EXE 已嵌入生成资产，直接重建宿主可以复用这些资产。"
                "重新生成时准备标志超分报告记录的模型、Python/ncnn 版本与原 GIF，在独立目录执行参数化命令：\n\n"
                "```powershell\n"
                "python -B '.\\ui-assets\\prepare-logo.py' `\n"
                "    --source '<原用户 GIF 路径>' `\n"
                "    --dest '<独立候选 app/assets 目录>' `\n"
                "    --evidence-dir '<独立资产证据目录>' `\n"
                "    --model-dir '<记录提交的 models-cunet 目录>' `\n"
                "    --ncnn-libs '<ncnn 1.0.20261020 Python 库目录>' `\n"
                "    --gpu 1\n"
                "```\n\n"
                "`--gpu 1` 是本机本次 Vulkan 设备编号，应按复现环境选择；`--gpu -1` 可使用 CPU，无法据此承诺 GPU/CPU 位级结果一致。"
                "超分先对原 562×562 内容裁切执行实际 CUnet 到 1124×1124；恢复原 alpha 后以预乘 alpha 过滤生成目标尺寸，"
                "仅在不透明内部施加有界亮度细节增强。27 帧与原延时保留，七页边长均不超过 2048。"
                "模型来源、工具许可证及权重条款见 [标志超分报告](../" + logo_report_link + ")；原始 notice 在 `ui-assets/notices/`。\n\n"
                f"{app_result}\n\n{portable_result.replace('](evidence/', '](../evidence/')}\n\n{rebuild_gui_result}\n\n"
                f"本轮 {host} 的实际 GUI metadata 记录原生系统 DPI、应用 zoom、鼠标/点光和渲染器；PNG 需要实际视觉审阅。"
                "历史空 PATH、便携运行、缓存复用、WHPX/TCG 与清理证据保留其原版本来源。"
                "图片、视频、裁切、图片/视频 MPKG、独立主题恢复与媒体重启验收属于历史 final08，本轮未重新执行这些媒体验收。\n\n"
                "全景映射以保存的 `Crop` 为基准，先计算基础裁切，再用独立 overscan 预留全景移动余量。"
                "调整跟随强度保留裁切基准，crop 达到边缘时仍可双向移动；`parallax = 0` 关闭跟随与额外余量。"
                "预览使用完整玻璃材质、独立背景映射及自身 clip，显示跟随；拖动 crop 时暂停跟随。\n\n"
                "光照设置新增 `light_radius`，默认 110、范围 1..150 逻辑像素，表示亮度减半处的半径。"
                "范围同时调节玻璃面散射与动态亮边；点光位置来自真实鼠标坐标，圆角轮廓保持原定义。"
                "鼠标离窗时冻结最后 center，仅 fade alpha，动态 intensity 最终为 0；重入即更新到当前鼠标位置。"
                "“恢复光照默认”恢复范围、高度、强度和粗糙度；旧配置缺字段时使用默认值。"
                "外观首屏的全景跟随与光照范围使用两条全宽滑杆、独立数值输入和主题色轨道。"
                "目录选择按钮宽 40 逻辑像素并使用固定行布局；source scroll 设置 AlwaysVisible、关闭 floating，紧凑布局减少空白。"
                "八主题、16 个独立媒体/裁切槽、每套主题独立 reset 与七页标志 atlas 保留。"
                "当前实际验收见上面的版本化 GUI/行为报告；历史 final08 成功不计作本轮复验。\n\n"
                + historical_result.replace("](evidence/", "](../evidence/") + "\n\n"
                "完整真实 ROM 二十阶段、策略、五 IMG、双方 ACK 与清理成功属于历史 final05/guest08；本轮不重跑 ROM 或旧 finalizer。"
                "本轮最终文档与精选同步没有读取 IMG、计算摘要或操作手机；没有新的关机授权，旧关机交接不适用于本轮。\n")
    require("shutdown" not in rebuild.lower() and "关机交接脚本" not in rebuild, "Current REBUILD still recommends the old shutdown handoff")
    rendered["source/REBUILD.md"] = rebuild

    # Preflight all document paths before generating the review artifacts.
    before_documents = {}
    for relative, content in rendered.items():
        path = checked(delivery / relative, delivery, existing=True, owned=True)
        before_documents[relative] = path.read_text(encoding="utf-8-sig")
        require("{{" not in content, "Document still has unresolved tokens")
    missing = sorted(set(pending))
    if args.apply:
        require(not missing, host + " evidence is incomplete; preview is allowed, --apply is blocked: " + ", ".join(missing))
    report_destination = checked(delivery / "evidence/reports/ui-delivery-sync-result.json", delivery, owned=True)
    preview.mkdir(parents=True, exist_ok=True)
    for relative, content in rendered.items():
        path = checked(preview / relative, preview, owned=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    diff = "".join(line for relative in DOCUMENTS for line in difflib.unified_diff(
        before_documents[relative].splitlines(keepends=True), rendered[relative].splitlines(keepends=True),
        fromfile="a/" + relative, tofile="b/" + relative))
    checked(preview / "ui-delivery-documents.diff", preview, owned=True).write_text(diff, encoding="utf-8")

    report = {"schema": 1, "owner": "op13-rust-desktop", "recorded_at": datetime.now().astimezone().isoformat(),
              "mode": "applied" if args.apply else "preview", "host_version": host, "runtime_build_id": RUNTIME,
              "inputs": str(inputs_path), "missing_evidence": missing, "validations": validations,
              "file_count": len(plan), "logical_bytes": sum(row["bytes"] for row in plan),
              "per_file_bound_bytes": LIMIT, "documents": list(DOCUMENTS),
              "immutable_scope": {"delivery_manifest_modified": False, "historical_rom_modified": False,
                                  "runtime_modified": False, "executable_packaged_or_copied": False,
                                  "rom_or_runtime_payload_read": False, "digests_computed": False,
                                  "phone_operated": False, "shutdown_scheduled": False}, "files": []}
    for row in plan:
        require(identity(row["source"]) == row["identity"], "Selected source changed during preflight: " + str(row["source"]))
        record = {"source": str(row["source"]), "destination": row["destination"], "bytes": row["bytes"], "category": row["category"]}
        if args.apply:
            target = checked(row["target"], delivery, owned=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_file() and target.read_bytes() == row["source"].read_bytes():
                record["action"] = "already-equal"
            else:
                shutil.copyfile(row["source"], target)
                require(target.read_bytes() == row["source"].read_bytes(), "Selected file copy was incomplete")
                record["action"] = "copied"
            record["direct_content_equal"] = True
        else:
            record["action"] = "planned"
        report["files"].append(record)
    if args.apply:
        for relative, content in rendered.items():
            path = checked(delivery / relative, delivery, owned=True)
            require(path.read_text(encoding="utf-8-sig") == before_documents[relative], "Delivery document changed after review generation")
            path.write_text(content, encoding="utf-8")
        require(read_json(delivery / "DELIVERY.json", delivery).get("rom") == rom_before and
                normalized_bytes(small_file(delivery / "evidence/reports/rom-full-RESULTS.md", delivery)) == preserved_rom,
                "Historical ROM provenance changed during selected UI sync")
    report_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    checked(preview / "ui-delivery-copy-plan.json", preview, owned=True).write_text(report_text, encoding="utf-8")
    if args.apply:
        report_destination.parent.mkdir(parents=True, exist_ok=True)
        report_destination.write_text(report_text, encoding="utf-8")
    print(json.dumps({"mode": report["mode"], "preview": str(preview), "selected_files": len(plan),
                      "logical_bytes": report["logical_bytes"], "missing_evidence": missing}, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError, TypeError) as error:
        print("UI delivery sync failed: " + str(error), file=sys.stderr)
        sys.exit(1)
