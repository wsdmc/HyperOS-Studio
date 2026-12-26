"""Keep file references in a rebuilt resource table on the original APK entries.

Resource identity is package, type/name, numeric ID and configuration. Only
global string-pool file paths change; all resource values and package chunks
remain byte-for-byte intact. This does not rebuild or sign an APK.
"""
from pathlib import Path, PurePosixPath
import argparse
import json
import os
import re
import struct
import subprocess
import tempfile
import zipfile


def resources(dump):
    package = identity = None
    result = {}
    for line in dump.splitlines():
        match = re.fullmatch(r"Package name=(\S+) id=([0-9a-fA-F]+)", line)
        if match:
            package = match[1]
            continue
        match = re.fullmatch(r"    resource (0x[0-9a-fA-F]+) (\S+)(?: .*)?", line)
        if match:
            if package is None:
                raise ValueError("Resource appears before package")
            identity = (package, match[2], int(match[1], 16))
            continue
        match = re.fullmatch(r"      \(([^)]*)\) \(file\) (\S+)(?: type=\S+)?", line)
        if match:
            if identity is None:
                raise ValueError("File appears before resource")
            key = (*identity, match[1])
            if key in result:
                raise ValueError("Duplicate resource/configuration: " + str(key))
            path = PurePosixPath(match[2])
            if path.is_absolute() or ".." in path.parts or not match[2].startswith("res/"):
                raise ValueError("Unsafe resource entry: " + match[2])
            result[key] = match[2]
        elif "(file)" in line:
            raise ValueError("Unrecognized resource-file declaration: " + line)
    if not result:
        raise ValueError("No resource-file declarations found")
    return result


def path_mapping(current, reference, members, reference_members):
    replacements = {}
    changed = []
    for key, path in current.items():
        if path in members:
            continue
        source = reference.get(key)
        if source is None:
            raise ValueError("Missing exact reference resource/configuration: " + str(key))
        if source not in reference_members or source not in members:
            raise ValueError("Reference path absent from original APK: " + source)
        if path in replacements and replacements[path] != source:
            raise ValueError("One path maps to different source entries: " + path)
        replacements[path] = source
        changed.append({"package": key[0], "resource": key[1], "id": hex(key[2]),
                        "configuration": key[3], "before": path, "after": source})
    # A string shared by another resource may only keep the same exact mapping.
    for key, path in current.items():
        if path in replacements and reference.get(key) != replacements[path]:
            raise ValueError("Shared resource path has an ambiguous mapping: " + path)
    return replacements, changed


def length(data, offset, utf8):
    unit = 1 if utf8 else 2
    value = int.from_bytes(data[offset:offset + unit], "little")
    offset += unit
    high = 0x80 if utf8 else 0x8000
    if value & high:
        extra = int.from_bytes(data[offset:offset + unit], "little")
        value = ((value & (high - 1)) << (8 if utf8 else 16)) | extra
        offset += unit
    return value, offset


def encoded_length(value, utf8):
    if utf8:
        if value >= 0x8000:
            raise ValueError("String exceeds UTF-8 resource length")
        return bytes([(value >> 8) | 0x80, value & 0xff]) if value >= 0x80 else bytes([value])
    return struct.pack("<HH", (value >> 16) | 0x8000, value & 0xffff) if value >= 0x8000 else struct.pack("<H", value)


def rewrite_paths(data, replacements):
    if not replacements:
        return data
    root_type, root_header, root_size = struct.unpack_from("<HHI", data)
    if root_type != 2 or root_size != len(data):
        raise ValueError("Invalid resource table header")
    offset = root_header
    pools = []
    while offset < len(data):
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        if size < header or header < 8 or offset + size > len(data):
            raise ValueError("Invalid resource table chunk")
        if kind == 1:
            pools.append((offset, header, size))
        offset += size
    if len(pools) != 1:
        raise ValueError("Expected one global resource string pool")
    start, header, size = pools[0]
    pool = data[start:start + size]
    count, styles, flags, strings_start, styles_start = struct.unpack_from("<IIIII", pool, 8)
    if header < 28 or strings_start < header + 4 * (count + styles):
        raise ValueError("Invalid global string-pool layout")
    utf8 = bool(flags & 0x100)
    strings_end = styles_start if styles_start else size
    values, raw, found = [], [], set()
    for index in range(count):
        pos = strings_start + struct.unpack_from("<I", pool, header + 4 * index)[0]
        begin = pos
        units, pos = length(pool, pos, utf8)
        if utf8:
            byte_count, pos = length(pool, pos, True)
            text = pool[pos:pos + byte_count].decode("utf-8")
            end = pos + byte_count + 1
            terminator = b"\0"
        else:
            byte_count = units * 2
            text = pool[pos:pos + byte_count].decode("utf-16le")
            end = pos + byte_count + 2
            terminator = b"\0\0"
        if end > strings_end or pool[end - len(terminator):end] != terminator:
            raise ValueError("Invalid resource string terminator")
        if len(text.encode("utf-16le")) // 2 != units:
            raise ValueError("Invalid resource string length")
        new = replacements.get(text, text)
        values.append(new)
        if new == text:
            raw.append(pool[begin:end])
        else:
            found.add(text)
            encoded = new.encode("utf-8" if utf8 else "utf-16le")
            raw.append(encoded_length(len(new.encode("utf-16le")) // 2, utf8)
                       + (encoded_length(len(encoded), True) if utf8 else b"")
                       + encoded + terminator)
    if found != set(replacements):
        raise ValueError("Mapped path is absent from global string pool")
    if flags & 1 and values != sorted(values):
        raise ValueError("Path update would invalidate sorted string-pool flag")
    rewritten = bytearray(pool[:strings_start])
    chunks = bytearray()
    for index, encoded in enumerate(raw):
        struct.pack_into("<I", rewritten, header + 4 * index, len(chunks))
        chunks.extend(encoded)
    chunks.extend(b"\0" * (-(strings_start + len(chunks)) % 4))
    rewritten.extend(chunks)
    if styles_start:
        struct.pack_into("<I", rewritten, 24, len(rewritten))
        rewritten.extend(pool[styles_start:])
    struct.pack_into("<I", rewritten, 4, len(rewritten))
    out = bytearray(data[:start] + rewritten + data[start + size:])
    struct.pack_into("<I", out, 4, len(out))
    if out[start + len(rewritten):] != data[start + size:]:
        raise ValueError("Non-string resource chunks changed")
    return bytes(out)


def _load_fastzip():
    try:
        import apk_patcher_fastzip
        return apk_patcher_fastzip
    except ImportError:
        import importlib.util

        tool_path = Path(__file__).resolve().with_name("apk_patcher_fastzip.py")
        spec = importlib.util.spec_from_file_location("apk_patcher_fastzip", tool_path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        return module


def repair(container, table, reference, output, report, apktool):
    container, table, reference, apktool = map(Path, (container, table, reference, apktool))
    for path in (container, table, reference, apktool):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected regular input file: " + str(path))
    output, report = Path(output), Path(report)
    if output.is_symlink() or report.is_symlink() or output.resolve() in {p.resolve() for p in (container, table, reference, apktool)}:
        raise ValueError("Unsafe output destination")
    with tempfile.TemporaryDirectory(prefix="apk-resource-paths-") as temporary:
        work = Path(temporary)
        aapt_entry = "prebuilt/windows/aapt2.exe" if os.name == "nt" else "prebuilt/linux/aapt2"
        aapt = work / ("aapt2.exe" if os.name == "nt" else "aapt2")
        with zipfile.ZipFile(apktool) as archive:
            aapt.write_bytes(archive.read(aapt_entry))
        aapt.chmod(0o755)
        commands = []

        def dump(path):
            command = [str(aapt), "dump", "resources", str(path)]
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
            commands.append({"command": command, "exit_code": result.returncode})
            if result.returncode:
                raise ValueError("Resource dump failed: " + result.stderr[-1000:])
            return result.stdout

        before_dump, source_dump = dump(table), dump(reference)
        current, source = resources(before_dump), resources(source_dump)
        with zipfile.ZipFile(container) as original, zipfile.ZipFile(table) as rebuilt, zipfile.ZipFile(reference) as ref:
            for archive in (original, rebuilt, ref):
                if len(archive.namelist()) != len(set(archive.namelist())):
                    raise ValueError("APK contains duplicate ZIP entries")
            original_members = set(original.namelist())
            ref_members = set(ref.namelist())
            mapping, changes = path_mapping(current, source, original_members, ref_members)
            before = rebuilt.read("resources.arsc")
            after = rewrite_paths(before, mapping)
        check = work / "verify.apk"
        _load_fastzip().patch_archive(
            container,
            check,
            {"resources.arsc": after},
            replace_compression="match",
            align=1,
            page_align=1,
            signing_block_mode="none",
        )
        expected = {key: mapping.get(value, value) for key, value in current.items()}
        after_dump = dump(check)
        if resources(after_dump) != expected:
            raise ValueError("Resource identity, configuration or paths changed unexpectedly")
        expected_dump = before_dump
        for old, new in mapping.items():
            expected_dump = expected_dump.replace("(file) " + old, "(file) " + new)
        if after_dump != expected_dump:
            raise ValueError("Non-path resource values changed")
        missing = sorted(set(expected.values()) - original_members)
        if missing:
            raise ValueError("Unresolved resource-file references: " + str(missing))
        result = {"status": "repaired" if changes else "already_valid", "container": str(container.resolve()),
                  "table": str(table.resolve()), "reference": str(reference.resolve()),
                  "file_reference_count": len(current), "changed_paths": changes,
                  "missing_file_references_after": 0, "resource_values_preserved": True,
                  "package_chunks_preserved": True, "commands": commands}
        output.parent.mkdir(parents=True, exist_ok=True)
        report.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(after)
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("container", "table", "reference", "output", "report", "apktool"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        result = repair(**vars(args))
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, struct.error) as error:
        parser.exit(1, str(error) + "\n")
    print("资源表路径检查：%s，修复 %d 项，缺失引用 0。" % (result["status"], len(result["changed_paths"])))


if __name__ == "__main__":
    main()
