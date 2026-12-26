"""Set state-specific SystemUI rings to one stroke while preserving each outer edge."""
from __future__ import annotations

import argparse
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from PIL import Image

PORT = Path(__file__).resolve().parents[2]


def read_spec(path: Path) -> dict:
    spec = json.loads(path.read_text())
    required = {"density", "display_density", "target_stroke", "resources"}
    if set(spec) != required or not isinstance(spec["resources"], list) or not spec["resources"]:
        raise ValueError("Ring specification fields are invalid")
    if any(not isinstance(spec[k], (int, float)) or isinstance(spec[k], bool)
           or not math.isfinite(spec[k]) or spec[k] <= 0 for k in required - {"resources"}):
        raise ValueError("Ring specification numbers must be finite and positive")
    names = []
    for row in spec["resources"]:
        if set(row) != {"resource", "width", "height", "outer_diameter", "original_stroke"}:
            raise ValueError("State-specific ring specification fields are invalid")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", row["resource"]):
            raise ValueError("Invalid resource name")
        names.append(row["resource"])
        if any(not isinstance(row[k], (int, float)) or isinstance(row[k], bool)
               or not math.isfinite(row[k]) or row[k] <= 0 for k in set(row) - {"resource"}):
            raise ValueError("Ring dimensions must be finite and positive")
        if row["width"] != row["height"] or row["outer_diameter"] > row["width"]:
            raise ValueError("Expected a centered circular asset")
        if not spec["target_stroke"] < row["original_stroke"] < row["outer_diameter"] / 2:
            raise ValueError("Target stroke must be smaller than the official source stroke")
    if len(names) != len(set(names)):
        raise ValueError("Duplicate ring resource specification")
    return spec


def resource_entries(dump: str, resource: str, density: int) -> list[str]:
    """Use the resource table, not ZIP directory spelling or an obfuscated filename."""
    blocks = []
    current = None
    all_refs = {}
    for line in dump.splitlines():
        match = re.match(r"\s+resource\s+0x[0-9a-f]+\s+(\S+)", line)
        if match:
            current = {"name": match[1], "files": []}
            blocks.append(current)
            continue
        match = re.match(r"\s+\(([^)]*)\)\s+\(file\)\s+(\S+)(?:\s+.*)?$", line)
        if match and current is not None:
            current["files"].append((match[1], match[2]))
            all_refs.setdefault(match[2], set()).add(current["name"])
    matches = [b for b in blocks if b["name"] == "drawable/" + resource]
    if len(matches) != 1:
        raise ValueError("Named ring resource is missing or ambiguous")
    files = matches[0]["files"]
    if len(files) != 2 or {c for c, _ in files} != {"", f"{density}dpi"}:
        raise ValueError("Ring must have exactly the default and requested DPI variants")
    entries = [entry for _, entry in files]
    if len(set(entries)) != 2:
        raise ValueError("Ring variants unexpectedly share the same ZIP entry")
    for entry in entries:
        p = PurePosixPath(entry)
        if p.is_absolute() or ".." in p.parts or not entry.startswith("res/") or p.suffix not in {".png", ".webp"}:
            raise ValueError("Unexpected or unsafe ring bitmap path: " + entry)
        if all_refs[entry] != {"drawable/" + resource}:
            raise ValueError("Ring image is shared with another resource: " + entry)
    # Stable configuration order allows source and target ZIP paths to differ.
    return [dict(files)[config] for config in ("", f"{density}dpi")]


def axis_strokes(image: Image.Image, peak: int) -> list[float]:
    alpha = image.getchannel("A")
    w, h = image.size
    return [sum(alpha.getpixel((x, h // 2)) for x in range(start, end)) / peak
            for start, end in [(0, w // 2), (w // 2, w)]] + [
        sum(alpha.getpixel((w // 2, y)) for y in range(start, end)) / peak
        for start, end in [(0, h // 2), (h // 2, h)]]


def thin_image(image: Image.Image, spec: dict) -> tuple[Image.Image, dict]:
    """Only remove inner alpha; keep every pixel beyond the new inner edge unchanged."""
    image = image.convert("RGBA")
    if image.size != (spec["width"], spec["height"]):
        raise ValueError("Ring canvas no longer matches the device specification")
    w, h = image.size
    cx, cy = w / 2, h / 2
    outer = spec["outer_diameter"] / 2
    target_stroke = spec["target_stroke"]
    inner = outer - target_stroke
    alpha = image.getchannel("A")
    bbox = alpha.getbbox()
    expected_bbox = (int(cx - outer), int(cy - outer), int(cx + outer), int(cy + outer))
    if bbox != expected_bbox:
        raise ValueError(f"Outer circle bounds changed: {bbox}, expected {expected_bbox}")
    peak = max(alpha.getdata())
    if not peak or alpha.getpixel((w // 2, h // 2)):
        raise ValueError("Expected a nonempty ring with a transparent center")
    before_widths = axis_strokes(image, peak)
    measured = sum(before_widths) / len(before_widths)
    if any(abs(v - measured) > 0.08 for v in before_widths):
        raise ValueError("Current circle has inconsistent axis stroke widths")
    if measured < target_stroke - 0.08:
        raise ValueError("Current ring is thinner than requested; refusing to invent missing pixels")
    old_inner = outer - measured
    already_target = all(abs(v - target_stroke) <= 0.08 for v in before_widths)
    pixels = list(image.getdata())
    output = pixels.copy()
    margin = math.sqrt(0.5)
    samples = 32
    for y in range(h):
        for x in range(w):
            index = y * w + x
            red, green, blue, a = pixels[index]
            radius = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
            if a and (radius > outer + margin or radius < old_inner - margin):
                raise ValueError("Source alpha lies outside the specified circular ring")
            if old_inner + margin < radius < outer - margin and a != peak:
                raise ValueError("Source ring contains unexpected transparent gaps")
            if already_target or not a or radius - margin >= inner:
                continue
            if radius + margin <= inner:
                new_alpha = 0
            else:
                outside = sum((x + (sx + 0.5) / samples - cx) ** 2
                              + (y + (sy + 0.5) / samples - cy) ** 2 >= inner ** 2
                              for sy in range(samples) for sx in range(samples))
                new_alpha = min(a, round(peak * outside / (samples * samples)))
            output[index] = (red, green, blue, new_alpha)
    result = Image.new("RGBA", image.size)
    result.putdata(output)
    widths = axis_strokes(result, peak)
    if any(abs(v - target_stroke) > 0.08 for v in widths):
        raise ValueError("Generated inner edge does not meet target thickness")
    if result.getchannel("A").getbbox() != bbox:
        raise ValueError("Thinning changed the outer circle")
    exterior_unchanged = all(pixels[y*w+x] == output[y*w+x]
        for y in range(h) for x in range(w)
        if math.hypot(x+0.5-cx, y+0.5-cy) >= inner + margin)
    if not exterior_unchanged:
        raise ValueError("Outer-edge pixels changed")
    return result, {"status": "already_target" if already_target else "generated_from_current",
                    "canvas": [w, h], "center": [cx, cy], "outer_bbox": list(bbox),
                    "outer_diameter": outer*2, "target_inner_diameter": inner*2,
                    "target_stroke": target_stroke, "before_axis_strokes": before_widths,
                    "after_axis_strokes": widths, "peak_alpha": peak,
                    "exterior_pixels_unchanged": exterior_unchanged,
                    "modified_pixels": sum(a != b for a, b in zip(pixels, output))}


def validate_current(source: Image.Image, current: Image.Image, row: dict) -> None:
    """Allow earlier inner-alpha thinning, never overwrite a different outer edge."""
    source, current = source.convert("RGBA"), current.convert("RGBA")
    if current.size != source.size or current.getchannel("A").getbbox() != source.getchannel("A").getbbox():
        raise ValueError("Current ring geometry differs from the official source")
    cx, cy = source.width / 2, source.height / 2
    outer_band = row["outer_diameter"] / 2 - 1
    for index, (old, now) in enumerate(zip(source.getdata(), current.getdata())):
        x, y = index % source.width, index // source.width
        radius = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
        if radius >= outer_band and now != old:
            raise ValueError("Current outer-edge pixels differ from the official source")
        if now[3] > old[3] or (now[3] and now[:3] != old[:3]):
            raise ValueError("Current bitmap contains changes other than inner alpha removal")


def encode_bitmap(image: Image.Image, kind: str) -> bytes:
    buffer = io.BytesIO()
    if kind == "PNG":
        image.save(buffer, format="PNG", compress_level=9)
    elif kind == "WEBP":
        image.save(buffer, format="WEBP", lossless=True, exact=True, method=6)
    else:
        raise ValueError("Unsupported ring bitmap encoding")
    encoded = buffer.getvalue()
    with Image.open(io.BytesIO(encoded)) as decoded:
        if decoded.convert("RGBA").tobytes() != image.tobytes():
            raise ValueError("Ring encoding changed RGBA pixels")
    return encoded


def patch_archive(candidate: Path, report: Path, spec_path: Path) -> dict:
    candidate = Path(candidate)
    if candidate.is_symlink() or not candidate.is_file():
        raise ValueError("Expected a regular APK candidate")
    candidate, report = candidate.resolve(strict=True), Path(report).resolve()
    spec = read_spec(Path(spec_path))
    report.mkdir(parents=True, exist_ok=True)
    commands = []

    def run(label, command, cwd=None):
        command = list(map(str, command))
        result = subprocess.run(command, cwd=cwd, text=True, encoding="utf-8", errors="replace", capture_output=True)
        commands.append({"label": label, "command": command, "exit_code": result.returncode})
        (report / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
        (report / (label + ".log")).write_text(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(label + " failed: " + result.stderr[-1500:])
        return result.stdout

    # Resolve the same repository-configured Apktool/zipalign as native DEX builds.
    port_arg = PORT.as_posix() if os.name == "nt" else str(PORT)
    configuration = run("tools", ["bash", "-c", '''set -euo pipefail
source "$1/tools/toolchain.sh"
toolchain_resolve_apktool
toolchain_resolve_zipalign
printf '%s\\n' "$PORT_TOOL_ZIPALIGN" "${PORT_TOOL_APKTOOL_COMMAND[@]}"
''', "fod-ring", port_arg]).splitlines()
    zipalign, *apktool = configuration
    if len(apktool) != 3 or apktool[:2] != ["java", "-jar"]:
        raise ValueError("Ring resource lookup requires the configured Apktool JAR")
    with tempfile.TemporaryDirectory(prefix="oplus-fod-ring-") as temporary:
        work = Path(temporary)
        aapt_entry = "prebuilt/windows/aapt2.exe" if os.name == "nt" else "prebuilt/linux/aapt2"
        aapt2 = work / ("aapt2.exe" if os.name == "nt" else "aapt2")
        with zipfile.ZipFile(apktool[2]) as jar:
            aapt2.write_bytes(jar.read(aapt_entry))
        aapt2.chmod(0o755)
        dump = run("resource-table", [aapt2, "dump", "resources", candidate])
        selections = []
        for row in spec["resources"]:
            current_entries = resource_entries(dump, row["resource"], spec["density"])
            selections.extend((row, entry) for entry in current_entries)
        entries = [entry for _, entry in selections]
        if len(entries) != len(set(entries)):
            raise ValueError("State resources share selected ZIP entries")
        result = {"resources": [row["resource"] for row in spec["resources"]], "entries": entries,
                  "density": spec["density"], "resource_table_changed": False,
                  "new_signature": False, "images": {}, "spec": spec,
                  "image_source": "current_archive",
                  "display_stroke": spec["target_stroke"] * spec["display_density"] / spec["density"]}
        changed = []
        expected_pixels = {}
        with zipfile.ZipFile(candidate) as archive:
            if len(archive.namelist()) != len(set(archive.namelist())):
                raise ValueError("APK contains duplicate ZIP members")
            for index, (row, entry) in enumerate(selections):
                data = archive.read(entry)
                with Image.open(io.BytesIO(data)) as decoded:
                    if decoded.format not in {"PNG", "WEBP"}:
                        raise ValueError("Named ring entry is not PNG or WEBP")
                    current_format = decoded.format
                    before = decoded.convert("RGBA")
                after, metrics = thin_image(before, dict(row, target_stroke=spec["target_stroke"]))
                metrics.update(resource=row["resource"], source_entry=entry,
                               display_outer_diameter=row["outer_diameter"] * spec["display_density"] / spec["density"],
                               current_axis_strokes=axis_strokes(before, metrics["peak_alpha"]))
                same = after.tobytes() == before.tobytes()
                metrics["status"] = "already_target" if same else "thinned_current_image"
                result["images"][entry] = metrics
                before.save(report / f"variant-{index}-before.png")
                after.save(report / f"variant-{index}-after.png")
                expected_pixels[entry] = after.tobytes()
                if not same:
                    changed.append(entry)
                    destination = work / entry
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(encode_bitmap(after, current_format))
        result["changed_entries"] = changed
        result["status"] = "already_target" if not changed else "patched"
        (report / "changed.entries").write_text("\n".join(changed) + ("\n" if changed else ""), encoding="utf-8", newline="\n")
        if changed:
            patched, aligned = work / "patched.apk", work / "aligned.apk"
            shutil.copyfile(candidate, patched)
            run("replace-images", ["zip", "-q", "-0", patched, *changed], cwd=work)
            _bp = (lambda p: Path(p).as_posix()) if os.name == "nt" else (lambda p: p)
            contract = ["bash", "-c", 'source "$1/tools/apk_patcher.sh"\napk_patcher_compare_contract "$2" "$3" "$4"',
                        "fod-ring", _bp(PORT), _bp(candidate)]
            run("contract-before-align", contract + [_bp(patched), _bp(report / "changed.entries")])
            run("zipalign", [zipalign, "-f", "-P", "16", "4", patched, aligned])
            signing = PORT / "tools/apk_signing_block.py"
            block = work / "signing.before"
            run("signing-extract", [sys.executable, "-B", signing, "extract", candidate, block])
            run("signing-insert", [sys.executable, "-B", signing, "insert", aligned, block])
            run("contract-after-align", contract + [_bp(aligned), _bp(report / "changed.entries")])
            with zipfile.ZipFile(aligned) as archive:
                for entry in changed:
                    with Image.open(io.BytesIO(archive.read(entry))) as final:
                        if final.convert("RGBA").tobytes() != expected_pixels[entry]:
                            raise ValueError("Final ring payload differs from generated pixels")
            fd, staging_name = tempfile.mkstemp(prefix="." + candidate.name + ".ring-", dir=candidate.parent)
            os.close(fd)
            staging = Path(staging_name)
            try:
                shutil.copyfile(aligned, staging)
                shutil.copystat(candidate, staging)
                os.replace(staging, candidate)
            finally:
                staging.unlink(missing_ok=True)
        (report / "ring.json").write_text(json.dumps(result, indent=2) + "\n")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("spec", type=Path)
    args = parser.parse_args()
    print(json.dumps(patch_archive(args.candidate, args.report, args.spec), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile) as error:
        raise SystemExit("FOD ring patch stopped: " + str(error))
