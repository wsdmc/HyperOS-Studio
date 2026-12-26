"""Read class definitions and compare APK payloads. This module never signs an APK."""
from __future__ import annotations

import copy
import re
import shutil
import struct
import zipfile
from pathlib import Path, PurePosixPath

DEX = re.compile(r"classes(?:([2-9]|[1-9][0-9]+))?\.dex\Z")
V1 = re.compile(r"META-INF/(?:[^/]+\.(?:SF|RSA|DSA|EC)|SIG-[^/]+)\Z", re.I)
CLOCK_HELPER = "Lcom/miui/keyguard/editor/utils/Op13ClockOverlap;"
SETTINGS = "Lcom/android/settingslib/drawer/TileUtils;"
CALCULATE = "Lcom/miui/keyguard/editor/utils/CalculateWorker;"
EVALUATE = "Lcom/miui/clock/utils/avoid/DepthAvoidEvaluator;"
TARGETS = {
    "settings": ("system_ext/priv-app/Settings/Settings.apk", [SETTINGS]),
    "aod": ("product/priv-app/MIUIAod/MIUIAod.apk", [
        CALCULATE,
        "Lcom/miui/keyguard/editor/utils/HierarchyImageAvoidController;",
        "Lcom/miui/keyguard/editor/edit/wallpaper/HierarchyImageView;",
    ]),
    "systemui": ("system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk", [
        EVALUATE, "Lcom/android/keyguard/depth/KeyguardDepthInteractor$updateAvoidStatus$1;"
    ]),
}
def require(ok, why):
    if not ok:
        raise ValueError(why)


def number(name):
    m = DEX.fullmatch(name)
    require(m, f"Invalid DEX member: {name}")
    return int(m[1] or 1)


def dexname(n):
    return "classes.dex" if n == 1 else f"classes{n}.dex"


def smalidir(name):
    n = number(name)
    return "smali" if n == 1 else f"smali_classes{n}"


def safe_entries(z):
    names = z.namelist()
    require(len(names) == len(set(names)), "Duplicate ZIP member")
    for name in names:
        pp = PurePosixPath(name)
        require(name and not pp.is_absolute() and ".." not in pp.parts and "\\" not in name
                and "\0" not in name and name.rstrip("/") == pp.as_posix(), f"Invalid ZIP path: {name!r}")
    return names


def classes(raw):
    require(len(raw) >= 0x70 and raw[:4] == b"dex\n" and raw[7] == 0
            and raw[4:7] in (b"035", b"037", b"038", b"039", b"040"),
            "Unsupported DEX header or container")
    size, header, endian = struct.unpack_from("<III", raw, 32)
    require(size == len(raw) and header == 0x70 and endian == 0x12345678, "Malformed DEX header")

    def table(at, width):
        count, start = struct.unpack_from("<II", raw, at)
        require(start % 4 == 0 and start + count * width <= size, "Out-of-bounds DEX table")
        return count, start

    sc, so = table(56, 4)
    tc, to = table(64, 4)
    cc, co = table(96, 32)
    out = set()
    for n in range(cc):
        ti = struct.unpack_from("<I", raw, co + 32*n)[0]
        require(ti < tc, "Invalid class type index")
        si = struct.unpack_from("<I", raw, to + 4*ti)[0]
        require(si < sc, "Invalid class string index")
        offset = struct.unpack_from("<I", raw, so + 4*si)[0]
        for _ in range(5):
            require(offset < size, "Invalid MUTF-8 length")
            octet = raw[offset]
            offset += 1
            if octet < 128:
                break
        else:
            raise ValueError("Invalid ULEB128 length")
        end = raw.find(b"\0", offset)
        require(end > offset and raw[offset:offset+1] == b"L" and raw[end-1:end] == b";",
                "Invalid class descriptor")
        key = raw[offset:end]
        require(key not in out, "Duplicate class definition within a DEX")
        out.add(key)
    return out


def inventory(z, target):
    names = safe_entries(z)
    dexes = sorted((n for n in names if DEX.fullmatch(n)), key=number)
    require(dexes and [number(i) for i in dexes] == list(range(1, len(dexes)+1)), "Non-contiguous DEX set")
    mapped = {}
    for name in dexes:
        raw = z.read(name)
        # A previously modified stage must not masquerade as the stock segmentation pipeline.
        if target == "aod":
            require(b"Lorg/romcompat/aod/matting/" not in raw and b"romCompat$stockMatting" not in raw,
                    "AOD still contains the retired local segmentation patch; start from a clean ROM stage")
        for key in classes(raw):
            require(key not in mapped, "Duplicate class across DEX: " + repr(key))
            mapped[key] = name
    required = TARGETS[target][1]
    for d in required:
        require(d.encode() in mapped, f"Missing {d} in current {target} APK")
    found = {d: mapped[d.encode()] for d in required}
    if target == "aod":
        require(not any(n.startswith("assets/op13matting/") for n in names),
                "AOD still contains retired model assets; start from a clean ROM stage")
        if CLOCK_HELPER.encode() in mapped:
            found[CLOCK_HELPER] = mapped[CLOCK_HELPER.encode()]
    return dexes, found, mapped


def signature_entries(z):
    names = safe_entries(z)
    excluded = {n for n in names if V1.fullmatch(n)}
    # A signed JAR manifest may be removed for external v3 signing; do not remove
    # an unrelated manifest registered as a normal resource.
    if excluded and "META-INF/MANIFEST.MF" in names:
        mf = z.read("META-INF/MANIFEST.MF")
        require(b"-Digest:" in mf and b"Name: " in mf, "Unrecognized JAR signing manifest")
        excluded.add("META-INF/MANIFEST.MF")
    return excluded


def transfer(zout, zsrc, info, source=None):
    zi = copy.copy(info)
    # Old alignments are offset-specific. The SDK zipalign pass recreates them.
    zi.extra = b""
    with zout.open(zi, "w") as dst:
        if source is None:
            stream = zsrc.open(info)
        else:
            stream = Path(source).open("rb")
        with stream:
            shutil.copyfileobj(stream, dst, length=1024 * 1024)


def unsigned(source, out, changes):
    with zipfile.ZipFile(source) as before, zipfile.ZipFile(out, "x", allowZip64=False) as after:
        skip = signature_entries(before)
        for info in before.infolist():
            if info.filename not in skip:
                transfer(after, before, info, changes.get(info.filename))
        for name in sorted(set(changes) - set(before.namelist())):
            zi = zipfile.ZipInfo(name, (2009, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED if name.endswith((".so", ".dex", ".onnx")) else zipfile.ZIP_DEFLATED
            zi.create_system, zi.external_attr = 3, 0o100644 << 16
            transfer(after, before, zi, changes[name])
        after.comment = before.comment
    return skip


def payloads_equal(a, b):
    with a as left, b as right:
        while True:
            x, y = left.read(1 << 20), right.read(1 << 20)
            if x != y:
                return False
            if not x:
                return True


def compare(source, result, changed=(), added=(), removed=()):
    """Compare every entry's uncompressed bytes, compression method and sequence."""
    changes, added, removed = set(changed), set(added), set(removed)
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(result) as b:
        na, nb = safe_entries(a), safe_entries(b)
        require(set(nb)-set(na) == added and set(na)-set(nb) == removed, "ZIP membership differs from contract")
        require([n for n in na if n not in removed] == [n for n in nb if n not in added], "ZIP order changed")
        require(a.comment == b.comment, "ZIP comment changed")
        for n in na:
            if n in removed:
                continue
            ia, ib = a.getinfo(n), b.getinfo(n)
            require(ia.compress_type == ib.compress_type, f"Compression changed: {n}")
            if n not in changes:
                require(ia.file_size == ib.file_size and ia.CRC == ib.CRC
                        and payloads_equal(a.open(n), b.open(n)), f"Payload differs: {n}")


def unchanged_control(source, output, name):
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(output) as b:
        require(payloads_equal(a.open(name), b.open(name)), f"Version / manifest mismatch: {name}")

