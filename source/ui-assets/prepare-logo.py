"""Restore the original GIF with genuine waifu2x CUnet 2x and retain alpha.

Eight rotated/reflected inferences are averaged at the original crop resolution.
Target-size luma enhancement is bounded and restricted to the opaque interior.
Separately prefiltered native DPI sprites live in <=2048px PNG atlas pages;
all original GIF disposal, transparency and delay information remains intact.
No neural network or model is needed when the resulting desktop EXE runs.
"""

from io import BytesIO
from pathlib import Path
import argparse
import json
import math
import struct
import sys
import time

from PIL import Image, ImageChops, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("C:/Users/a1510/Desktop/1793111103420.gif")
SIZES = (48, 60, 64, 72, 80, 90, 96, 100, 120, 125, 128, 144, 150, 160, 192, 200, 240, 256, 384, 512)
GUTTER = 4
ATLAS_WIDTH = 2048
RESEARCH = ROOT / "validation/logo-superresolution-20261116"
MODEL_COMMIT = "a86cfb043e6482b5f08778a114df9b5faf6e73b7"
NCNN_COMMIT = "7e36d25cb153092ba87a60530455c7376fedf452"
NCNN_VERSION = "1.0.20261020"
NATIVE_SCALES = (1, 1.25, 1.5, 1.5625, 1.875, 2, 2.5, 3)


def gif_records(raw):
    """Inspect real GIF descriptors/GCEs without assuming full-canvas frames."""
    if raw[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("The source is not a GIF")
    width, height, flags, background, _aspect = struct.unpack_from("<HHBBB", raw, 6)
    cursor = 13 + (3 * (1 << ((flags & 7) + 1)) if flags & 0x80 else 0)
    prefix = raw[:cursor]
    records, gce = [], None

    def sub_blocks(position):
        while raw[position]:
            position += raw[position] + 1
        return position + 1

    while raw[cursor] != 0x3B:
        start = cursor
        marker = raw[cursor]
        cursor += 1
        if marker == 0x21:
            label = raw[cursor]
            cursor += 1
            cursor = sub_blocks(cursor)
            if label == 0xF9:
                packed, delay, transparent_index = struct.unpack_from("<BHB", raw, start + 3)
                gce = {
                    "raw": raw[start:cursor],
                    "disposal": (packed >> 2) & 7,
                    "duration_ms": delay * 10,
                    "transparency_index": transparent_index if packed & 1 else None,
                }
        elif marker == 0x2C:
            left, top, frame_width, frame_height, packed = struct.unpack_from("<HHHHB", raw, cursor)
            cursor += 9
            if packed & 0x80:
                cursor += 3 * (1 << ((packed & 7) + 1))
            cursor = sub_blocks(cursor + 1)
            control = gce or {"raw": b"", "disposal": 0, "duration_ms": 0, "transparency_index": None}
            records.append({
                **control,
                "rect": [left, top, left + frame_width, top + frame_height],
                "local_palette": bool(packed & 0x80),
                "standalone": prefix + control["raw"] + raw[start:cursor] + b"\x3b",
            })
            gce = None
        else:
            raise ValueError(f"Unknown GIF record 0x{marker:02x} at {start}")
    return {"canvas": [width, height], "background_index": background}, records


def alpha_resize(frame, crop, size):
    # Filter colors in premultiplied alpha. Hidden transparent RGB cannot leave
    # colored/dark fringes in the reconstructed, straight-alpha embedded PNG.
    return frame.crop(crop).convert("RGBa").resize((size, size), Image.Resampling.LANCZOS).convert("RGBA")


def opaque_luma_detail(frame):
    """Bound enhancement to +/-12/255 without changing alpha or color ratios."""
    import cv2
    import numpy as np
    rgba = np.asarray(frame, dtype=np.uint8).copy()
    rgb = rgba[:, :, :3].astype(np.float32)
    luminance = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    lowpass = cv2.GaussianBlur(luminance, (0, 0), 0.60, borderType=cv2.BORDER_REFLECT_101)
    detail = luminance - lowpass
    correction = np.clip(detail * 0.9, -12.0, 12.0)
    correction[np.abs(detail) < 2.0] = 0
    # A one-texel safety band protects every translucent silhouette pixel.
    interior = cv2.erode(np.uint8(rgba[:, :, 3] == 255), np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
    correction *= interior
    maximum = np.max(rgb, axis=2)
    minimum = np.min(rgb, axis=2)
    correction = np.minimum(correction, 255.0 - maximum)
    correction = np.maximum(correction, -minimum)
    rgba[:, :, :3] = np.uint8(np.clip(np.rint(rgb + correction[:, :, None]), 0, 255))
    return Image.fromarray(rgba)


class CUnetRestorer:
    def __init__(self, model_dir, library_dir, gpu):
        import cv2
        import numpy as np
        sys.path.insert(0, str(library_dir))
        import ncnn
        if ncnn.__version__ != NCNN_VERSION:
            raise ValueError(f"Use recorded ncnn {NCNN_VERSION}; got {ncnn.__version__}")
        self.cv2, self.np, self.ncnn, self.gpu = cv2, np, ncnn, gpu
        self.net = ncnn.Net()
        self.net.opt.use_vulkan_compute = gpu >= 0
        self.net.opt.num_threads = 8
        if gpu >= 0:
            self.net.set_vulkan_device(gpu)
        if self.net.load_param(str(model_dir / "scale2.0x_model.param")) or self.net.load_model(str(model_dir / "scale2.0x_model.bin")):
            raise ValueError("Cannot load the recorded official waifu2x CUnet pure 2x model")
        self.device_name = ncnn.get_gpu_info(gpu).device_name() if gpu >= 0 else "CPU"

    def infer(self, rgb):
        np = self.np
        h, w, _ = rgb.shape
        # Match nihui/waifu2x-ncnn-vulkan's CUnet border and 4px alignment.
        padded = np.pad(rgb, ((18, 18 + (-h % 4)), (18, 18 + (-w % 4)), (0, 0)), mode="edge")
        buffer = np.ascontiguousarray(padded.transpose(2, 0, 1))
        mat = self.ncnn.Mat(buffer).clone()
        with self.net.create_extractor() as extractor:
            if extractor.input("Input1", mat):
                raise ValueError("ncnn input failed")
            status, output = extractor.extract("Eltwise4")
            if status:
                raise ValueError(f"ncnn output failed: {status}")
            restored = np.array(output, copy=True).transpose(1, 2, 0)[:h * 2, :w * 2]
        if restored.shape != (h * 2, w * 2, 3) or not np.isfinite(restored).all():
            raise ValueError("Invalid CUnet output")
        return restored

    def restore(self, frame):
        np, cv2 = self.np, self.cv2
        rgba = np.asarray(frame, dtype=np.uint8)
        rgb = rgba[:, :, :3].copy()
        transparent = np.uint8(rgba[:, :, 3] == 0)
        # The GIF's hidden RGB is magenta. Extend visible edge colors before
        # inference so the model never sees a matte around the real contour.
        _, labels = cv2.distanceTransformWithLabels(transparent, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        visible = rgb[transparent == 0]
        rgb[transparent != 0] = visible[labels[transparent != 0] - 1]
        rgb = rgb.astype(np.float32) / 255.0
        accumulator = np.zeros((frame.height * 2, frame.width * 2, 3), dtype=np.float32)
        for mirror in (False, True):
            transformed = np.fliplr(rgb) if mirror else rgb
            for turns in range(4):
                restored = self.infer(np.rot90(transformed, turns))
                restored = np.rot90(restored, -turns)
                if mirror:
                    restored = np.fliplr(restored)
                accumulator += restored / 8.0
        result = Image.fromarray(np.uint8(np.clip(np.rint(accumulator * 255.0), 0, 255)))
        # Restore the original mask using a deterministic filter, never a model.
        result.putalpha(frame.getchannel("A").resize(result.size, Image.Resampling.LANCZOS))
        return result

    def close(self):
        self.net.clear()
        del self.net
        if self.gpu >= 0:
            # Destroy after the Net: Python bindings otherwise retain a Vulkan
            # device during interpreter shutdown and can return an abnormal exit.
            self.ncnn.destroy_gpu_instance()


def gpu_linear_resize(frame, size):
    """Emulate GPU two-by-two filtering, without Pillow's minification lowpass."""
    source = frame.convert("RGBa")
    pixels = source.load()
    output = Image.new("RGBa", (size, size))
    target = output.load()
    for y in range(size):
        fy = (y + 0.5) * source.height / size - 0.5
        y0, dy = math.floor(fy), fy - math.floor(fy)
        y0, y1 = max(0, min(y0, source.height - 1)), max(0, min(y0 + 1, source.height - 1))
        for x in range(size):
            fx = (x + 0.5) * source.width / size - 0.5
            x0, dx = math.floor(fx), fx - math.floor(fx)
            x0, x1 = max(0, min(x0, source.width - 1)), max(0, min(x0 + 1, source.width - 1))
            neighbors = (pixels[x0, y0], pixels[x1, y0], pixels[x0, y1], pixels[x1, y1])
            weights = ((1 - dx) * (1 - dy), dx * (1 - dy), (1 - dx) * dy, dx * dy)
            target[x, y] = tuple(round(sum(pixel[channel] * weight for pixel, weight in zip(neighbors, weights))) for channel in range(4))
    return output.convert("RGBA")


def native_uv_error(rectangles, atlas_size):
    """Bound float32 edge-UV error at native first/last fragment centers."""
    def f32(value):
        return struct.unpack("<f", struct.pack("<f", value))[0]

    maximum = 0.0
    checks = 0
    for size, bounds in rectangles.items():
        for paged in bounds:
            rectangle = paged[1:]
            page_size = atlas_size[paged[0]]
            for axis, atlas_length in enumerate(page_size):
                first, last = rectangle[axis], rectangle[axis + 2]
                uv0, uv1 = f32(first / atlas_length), f32(last / atlas_length)
                for pixel in (0, size - 1):
                    fraction = f32((pixel + 0.5) / size)
                    uv = f32(uv0 + f32(fraction * f32(uv1 - uv0)))
                    actual = f32(f32(uv * atlas_length) - 0.5)
                    maximum = max(maximum, abs(actual - (first + pixel)))
                    checks += 1
    if maximum > 0.001:
        raise ValueError(f"Native atlas UVs drift from texel centers by {maximum}px")
    return maximum, checks


def checker(size, dark=False):
    result = Image.new("RGBA", size)
    draw = ImageDraw.Draw(result)
    colors = ((27, 38, 54, 255), (37, 49, 66, 255)) if dark else ((234, 240, 248, 255), (248, 251, 255, 255))
    for y in range(0, size[1], 8):
        for x in range(0, size[0], 8):
            draw.rectangle((x, y, x + 7, y + 7), fill=colors[(x // 8 + y // 8) % 2])
    return result


def save_contact_sheet(sprites, evidence):
    columns, cell_width, cell_height = 7, 144, 166
    rows = math.ceil(len(sprites[128]) / columns)
    result = Image.new("RGB", (columns * cell_width, rows * cell_height + 32), (241, 245, 251))
    draw = ImageDraw.Draw(result)
    draw.text((12, 10), "Original GIF animation / CUnet 2x TTA restored / 27 frames / 100 ms each", fill=(27, 38, 54))
    for index, sprite in enumerate(sprites[128]):
        x, y = (index % columns) * cell_width + 8, (index // columns) * cell_height + 36
        background = checker(sprite.size, dark=index % 2 == 1)
        result.paste(Image.alpha_composite(background, sprite).convert("RGB"), (x, y))
        draw.text((x, y + 132), f"{index:02d} / {index * 100:04d} ms", fill=(27, 38, 54))
    result.save(evidence / "logo-clarity-contact-sheet.png")


def save_sampling_sheet(frame, crop, sprites, evidence):
    # Include equal64px comparisons and the final80px regular header. Display
    # the original physical size beside explicitly nearest-magnified evidence.
    old = alpha_resize(frame, crop, 64)
    restored = sprites[64][0]
    larger = sprites[80][0]
    result = Image.new("RGB", (984, 748), (241, 245, 251))
    draw = ImageDraw.Draw(result)
    labels = ("Before: original -> 64 / Lanczos", "CUnet 2x TTA + bounded detail / 64", "Final regular mark: restored / 80")
    for column, (sprite, label) in enumerate(zip((old, restored, larger), labels)):
        x = column * 328 + 12
        draw.text((x, 12), label, fill=(27, 38, 54))
        for row, dark in enumerate((False, True)):
            y = row * 356 + 38
            composite = Image.alpha_composite(checker(sprite.size, dark), sprite).convert("RGB")
            result.paste(composite, (x, y))
            result.paste(composite.resize((256, 256), Image.Resampling.NEAREST), (x + 62, y + 76))
    result.save(evidence / "logo-clarity-sampling.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--dest", type=Path, default=ROOT / "app/assets")
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "reports")
    parser.add_argument("--model-dir", type=Path, default=RESEARCH / "waifu2x-source/models/models-cunet")
    parser.add_argument("--ncnn-libs", type=Path, default=RESEARCH / "python-libs")
    parser.add_argument("--gpu", type=int, default=1, help="ncnn Vulkan device id; -1 uses CPU")
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    args.evidence_dir.mkdir(parents=True, exist_ok=True)

    source_bytes = args.source.read_bytes()
    raw_info, records = gif_records(source_bytes)
    frames, durations, compositing_checks = [], [], []
    with Image.open(BytesIO(source_bytes)) as source:
        source_size = source.size
        source_loop = source.info.get("loop")
        for index in range(source.n_frames):
            # Sequential seek applies each actual disposal method and local
            # frame rectangle before yielding a complete transparent canvas.
            source.seek(index)
            frame = source.convert("RGBA").copy()
            duration = int(source.info.get("duration", 0))
            if duration <= 0:
                raise ValueError(f"Frame {index} has no positive GIF delay")
            frames.append(frame)
            durations.append(duration)
            record = records[index]
            if duration != record["duration_ms"]:
                raise ValueError(f"Frame {index} delay does not match its GIF GCE")
            if record["disposal"] == 2:
                # This input uses restore-to-background for every frame. Decode
                # each raw local descriptor alone as an independent reference;
                # comparing alpha plus visible RGB catches stale prior content.
                with Image.open(BytesIO(record["standalone"])) as isolated:
                    reference = isolated.convert("RGBA")
                    alpha_matches = ImageChops.difference(reference.getchannel("A"), frame.getchannel("A")).getbbox() is None
                    visible_matches = ImageChops.difference(reference.convert("RGBa"), frame.convert("RGBa")).getbbox(alpha_only=False) is None
                if not alpha_matches or not visible_matches:
                    raise ValueError(f"Frame {index} disposal/composition does not match the isolated raw descriptor")
                compositing_checks.append(index)

    boxes = [frame.getchannel("A").getbbox() for frame in frames]
    boxes = [box for box in boxes if box is not None]
    if not boxes or len(records) != len(frames):
        raise ValueError("The GIF has no visible content or inconsistent frame counts")
    left, top = min(box[0] for box in boxes), min(box[1] for box in boxes)
    right, bottom = max(box[2] for box in boxes), max(box[3] for box in boxes)
    side = max(right - left, bottom - top) + 24
    center_x, center_y = (left + right) / 2, (top + bottom) / 2
    crop = (round(center_x - side / 2), round(center_y - side / 2),
            round(center_x + side / 2), round(center_y + side / 2))
    restoration_seconds, restored_frames = [], []
    restorer = CUnetRestorer(args.model_dir, args.ncnn_libs, args.gpu)
    device_name = restorer.device_name
    try:
        for index, frame in enumerate(frames):
            started = time.perf_counter()
            restored = restorer.restore(frame.crop(crop))
            restored_frames.append(restored)
            restoration_seconds.append(time.perf_counter() - started)
            print(json.dumps({"restored_frame": index, "dimensions": list(restored.size), "seconds": restoration_seconds[-1], "tta_passes": 8}), flush=True)
    finally:
        restorer.close()
    full_crop = (0, 0, restored_frames[0].width, restored_frames[0].height)
    sprites = {size: [opaque_luma_detail(alpha_resize(frame, full_crop, size)) for frame in restored_frames] for size in SIZES}

    # Multiple conservative-size pages preserve high DPI and a512px fallback.
    # Frames change only UV/page; every page is uploaded once, not per frame.
    rectangles, x, y, shelf_height, page_index, page_heights = {}, 0, 0, 0, 0, []
    for size in reversed(SIZES):
        cell = size + GUTTER * 2
        rectangles[size] = []
        for _ in frames:
            if x + cell > ATLAS_WIDTH:
                y += shelf_height
                x, shelf_height = 0, 0
            if y + cell > ATLAS_WIDTH:
                page_heights.append(y + shelf_height)
                page_index += 1
                x, y, shelf_height = 0, 0, 0
            rectangles[size].append([page_index, x + GUTTER, y + GUTTER, x + GUTTER + size, y + GUTTER + size])
            x += cell
            shelf_height = max(shelf_height, cell)
    page_heights.append(y + shelf_height)
    atlases = [Image.new("RGBA", (ATLAS_WIDTH, height), (0, 0, 0, 0)) for height in page_heights]
    for size, bounds in rectangles.items():
        for sprite, rectangle in zip(sprites[size], bounds):
            atlases[rectangle[0]].paste(sprite, (rectangle[1], rectangle[2]))
    sprites[256][0].save(args.dest / "logo.png", optimize=True)
    atlas_files = ["logo-atlas.png"] + [f"logo-atlas-{index}.png" for index in range(1, len(atlases))]
    for atlas, name in zip(atlases, atlas_files):
        atlas.save(args.dest / name, optimize=True)
    (args.dest / "logo-pages.rs").write_text(
        "// Generated by reports/prepare-logo.py; <=2048px baked CUnet/DPI pages.\n"
        "const EMBEDDED_LOGO_PAGES: &[&[u8]] = &[\n"
        + "".join(f'    include_bytes!("{name}"),\n' for name in atlas_files)
        + "];\n", encoding="utf-8")

    manifest = {
        "schema": 3,
        "source": str(args.source), "source_size": list(source_size),
        "alpha": "original GIF mask; Lanczos 2x mask; premultiplied native resampling; straight RGBA PNG",
        "crop": list(crop), "gutter_px": GUTTER,
        "atlases": [{"file": name, "size": list(atlas.size)} for name, atlas in zip(atlas_files, atlases)],
        "frames": len(frames), "loop": source_loop,
        "durations_ms": durations, "total_duration_ms": sum(durations),
        "variants": [{"size_px": size, "rectangles": rectangles[size]} for size in SIZES],
        "uv": "content rectangle pixel edges; snapped physical draw bounds put fragment centers on texel centers",
        "logical_sizes": [64, 80], "native_scales": list(NATIVE_SCALES),
        "restoration": {
            "repository": "https://github.com/nihui/waifu2x-ncnn-vulkan", "commit": MODEL_COMMIT,
            "model": "models-cunet/scale2.0x_model.bin", "noise": -1, "scale": 2,
            "tta_passes": 8, "source_crop_size": [side, side], "restored_size": list(restored_frames[0].size),
            "inference": f"Tencent/ncnn {NCNN_VERSION}", "ncnn_commit": NCNN_COMMIT,
            "detail": "opaque interior only; luma Gaussian sigma0.60, gain0.90, threshold2, max12/255; alpha unchanged",
            "temporal": "original27frames100ms; no interpolation or crossfade",
        },
    }
    (args.dest / "logo-frames.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    gutter_checks, roundtrip_checks, partial_alpha, alpha_checks, contour_color_checks = 0, 0, {}, 0, 0
    decoded = []
    for name in atlas_files:
        with Image.open(args.dest / name) as png:
            decoded.append(png.convert("RGBA"))
    for size, bounds in rectangles.items():
        partial_alpha[size] = []
        for index, paged in enumerate(bounds):
            page, *rectangle = paged
            sprite = sprites[size][index]
            if decoded[page].crop(rectangle).tobytes() != sprite.tobytes():
                raise ValueError(f"Frame {index} / {size}px changed in the PNG atlas")
            roundtrip_checks += 1
            unsharpened = alpha_resize(restored_frames[index], full_crop, size)
            if sprite.getchannel("A").tobytes() != unsharpened.getchannel("A").tobytes():
                raise ValueError("Interior detail enhancement altered silhouette alpha")
            alpha_checks += 1
            import numpy as np
            before, after = np.asarray(unsharpened), np.asarray(sprite)
            boundary = before[:, :, 3] < 255
            if not np.array_equal(before[boundary], after[boundary]):
                raise ValueError("Interior detail enhancement altered transparent boundary colors")
            contour_color_checks += 1
            l, t, r, b = rectangle
            for gutter_box in ((l - GUTTER, t - GUTTER, r + GUTTER, t),
                               (l - GUTTER, b, r + GUTTER, b + GUTTER),
                               (l - GUTTER, t, l, b), (r, t, r + GUTTER, b)):
                if decoded[page].crop(gutter_box).getchannel("A").getbbox() is not None:
                    raise ValueError(f"Frame {index} / {size}px has a nontransparent neighboring gutter")
                gutter_checks += 1
            histogram = sprite.getchannel("A").histogram()
            partial_alpha[size].append(sum(histogram[1:255]))
    source_unchanged = args.source.read_bytes() == source_bytes
    if not source_unchanged:
        raise ValueError("The source GIF changed while generating assets")
    uv_error, uv_checks = native_uv_error(rectangles, [atlas.size for atlas in atlases])

    validation = {
        "source": str(args.source), "source_bytes": len(source_bytes), "source_byte_equality_after": source_unchanged,
        "gif": {**raw_info, "loop": source_loop,
                "records": [{key: record[key] for key in ("rect", "disposal", "duration_ms", "transparency_index", "local_palette")} for record in records]},
        "isolated_raw_frame_compositing_checks": compositing_checks,
        "durations_preserved": durations == [record["duration_ms"] for record in records],
        "total_duration_ms": sum(durations),
        "atlas_pages": [{"file": name, "size": list(atlas.size), "gpu_bytes": atlas.width * atlas.height * 4,
                         "png_bytes": (args.dest / name).stat().st_size} for name, atlas in zip(atlas_files, atlases)],
        "atlas_gpu_bytes": sum(atlas.width * atlas.height * 4 for atlas in atlases),
        "atlas_png_bytes": sum((args.dest / name).stat().st_size for name in atlas_files),
        "variant_sizes_px": list(SIZES), "transparent_gutter_px": GUTTER,
        "png_roundtrip_frame_checks": roundtrip_checks, "transparent_gutter_checks": gutter_checks,
        "detail_enhancement_alpha_equality_checks": alpha_checks,
        "detail_enhancement_translucent_rgb_equality_checks": contour_color_checks,
        "native_float32_uv_checks": uv_checks, "native_float32_uv_max_error_texels": uv_error,
        "partial_alpha_pixel_counts": partial_alpha,
        "native_pixel_coverage": [{"logical": logical, "scale": scale, "physical": int(logical * scale),
                                   "exact_variant": int(logical * scale) in SIZES}
                                  for logical in (64, 80) for scale in NATIVE_SCALES],
        "restoration": {**manifest["restoration"], "device": device_name,
                        "per_frame_seconds": restoration_seconds, "total_seconds": sum(restoration_seconds)},
        "gpu_validation": "pending parent build and framebuffer inspection; these are CPU asset checks",
    }
    (args.evidence_dir / "logo-clarity-validation.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    save_contact_sheet(sprites, args.evidence_dir)
    save_sampling_sheet(frames[0], crop, sprites, args.evidence_dir)
    print(json.dumps({"frames": len(frames), "crop": list(crop), "atlases": [list(atlas.size) for atlas in atlases], "sizes": list(SIZES),
                      "total_duration_ms": sum(durations), "source_unchanged": source_unchanged,
                      "composition_checks": len(compositing_checks), "frame_checks": roundtrip_checks,
                      "gutter_checks": gutter_checks, "gpu_bytes": validation["atlas_gpu_bytes"],
                      "png_bytes": validation["atlas_png_bytes"], "restoration_seconds": sum(restoration_seconds)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
