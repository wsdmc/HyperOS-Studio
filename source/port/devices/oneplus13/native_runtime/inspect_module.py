"""Inspect module ABI evidence without modifying the module or hashing files."""
import argparse
import json
import struct
from pathlib import Path


def inspect(path):
    data = path.read_bytes()
    if data[:6] != b"\x7fELF\x02\x01":
        raise ValueError("Expected little-endian ELF64")
    shoff = struct.unpack_from("<Q", data, 40)[0]
    shsize, shnum, shstr = struct.unpack_from("<HHH", data, 58)
    headers = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * shsize) for i in range(shnum)]
    sh = headers[shstr]
    names = data[sh[4]:sh[4] + sh[5]]
    sections = {}
    section_headers = {}
    for header in headers:
        name = names[header[0]:].split(b"\0", 1)[0].decode()
        sections[name] = data[header[4]:header[4] + header[5]]
        section_headers[name] = header
    versions = {}
    version_data = sections.get("__versions", b"")
    if len(version_data) % 64:
        raise ValueError("Malformed basic modversions")
    for offset in range(0, len(version_data), 64):
        name = version_data[offset + 8:offset + 64].split(b"\0", 1)[0].decode()
        if name in versions:
            raise ValueError("Duplicate version symbol: " + name)
        versions[name] = hex(struct.unpack_from("<Q", version_data, offset)[0])
    if "__version_ext_names" in sections or "__version_ext_crcs" in sections:
        ext_names = sections.get("__version_ext_names", b"").rstrip(b"\0").split(b"\0")
        ext_crcs = sections.get("__version_ext_crcs", b"")
        if len(ext_crcs) != 4 * len(ext_names):
            raise ValueError("Malformed extended modversions")
        for name, crc in zip(ext_names, struct.unpack("<" + "I" * len(ext_names), ext_crcs)):
            versions[name.decode()] = hex(crc)
    modinfo = [entry.decode("utf-8", "replace") for entry in sections.get(".modinfo", b"").split(b"\0") if entry]
    undefined = []
    exported = []
    strings = sections.get(".strtab", b"")
    symtab = sections.get(".symtab", b"")
    for offset in range(0, len(symtab), 24):
        name_offset, info, other, index, value, size = struct.unpack_from("<IBBHQQ", symtab, offset)
        name = strings[name_offset:].split(b"\0", 1)[0].decode("utf-8", "replace")
        if index == 0 and name:
            undefined.append(name)
        if name.startswith("__ksymtab_"):
            exported.append(name.removeprefix("__ksymtab_"))
    return {"input": str(path), "size": len(data), "elf_type": struct.unpack_from("<H", data, 16)[0], "elf_machine": struct.unpack_from("<H", data, 18)[0], "modinfo": modinfo, "versions": versions, "version_count": len(versions), "undefined_symbols": sorted(undefined), "undefined_without_version": sorted(set(undefined) - set(versions)), "exports": sorted(exported), "section_sizes": {name: header[5] for name, header in section_headers.items() if name in (".text", ".modinfo", "__versions", "__version_ext_names", "__version_ext_crcs")}, "hash_computed": False, "module_modified": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("module", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    report = inspect(args.module)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
