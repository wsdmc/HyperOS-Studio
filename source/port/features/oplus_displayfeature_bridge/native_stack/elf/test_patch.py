"""Read-only integration and rejection checks using supplied current ELF inputs."""
from pathlib import Path
import argparse
import json
import struct
import tempfile

import patch


def relocated(raw, bias):
    """Synthetic ELF VMA relocation, preserving code and section file offsets."""
    e = patch.ELF(raw)
    data = bytearray(raw)
    for s in e.segments:
        if s["memsz"] and s["type"] != 0x6474E551:
            pos = e.phoff + s["index"] * 56
            struct.pack_into("<QQ", data, pos + 16, s["addr"] + bias, s["paddr"] + bias)
    shoff = e.header[5]
    for s in e.sections:
        if s["flags"] & 2:
            struct.pack_into("<Q", data, shoff + s["index"] * 64 + 16, s["addr"] + bias)
        if s["type"] in (2, 11):
            for pos in range(s["offset"], s["offset"] + s["size"], 24):
                section = struct.unpack_from("<H", data, pos + 6)[0]
                if 0 < section < len(e.sections) and e.sections[section]["flags"] & 2:
                    value = struct.unpack_from("<Q", data, pos + 8)[0]
                    struct.pack_into("<Q", data, pos + 8, value + bias)
        if s["type"] == 4:
            for pos in range(s["offset"], s["offset"] + s["size"], 24):
                value = struct.unpack_from("<Q", data, pos)[0]
                struct.pack_into("<Q", data, pos, value + bias)
    return bytes(data)


def verify(project, tools, work):
    project = Path(project)
    rows, sources = [], {}
    mapper = (project / "vendor/lib64/hw/mapper.qti.so").read_bytes()
    for kind, choices in patch.TARGETS.items():
        existing = [project / name for name in choices if (project / name).is_file()]
        patch.require(len(existing) == 1, "integration test needs each current component")
        sources[kind] = existing[0].read_bytes()

    def reject(call, name):
        try:
            call()
        except patch.Reject:
            rows.append(name)
        else:
            raise AssertionError("accepted invalid input: " + name)

    for kind, raw in sources.items():
        def build(blob):
            if kind == "sf":
                return patch.patch_sf(blob, mapper, tools, work)
            if kind == "sensor":
                return patch.patch_sensor(blob, tools, work)
            return patch.patch_misf(blob)
        output, report = build(raw)
        twice, _ = build(output)
        assert twice == output
        rows.append(kind + "-idempotent")
        e = patch.ELF(raw)
        allocated = [(s["offset"], s["offset"] + s["size"]) for s in e.sections if s["type"] != 8 and s["flags"] & 2]
        names = e.section(".shstrtab")
        pos = names["offset"] + e.raw[names["offset"]:names["offset"] + names["size"]].index(b".shstrtab") + 1
        assert not any(a <= pos < b for a, b in allocated)
        modified = bytearray(raw)
        modified[pos] ^= 1
        preserved, _ = build(modified)
        expected = bytearray(output)
        expected[pos] ^= 1
        assert preserved == expected
        rows.append(kind + "-unrelated-byte-preserved")
        first_win = next(w for w in report["windows"] if w.get("symbol"))
        symbol = e.symbol(first_win["symbol"])
        bad = bytearray(raw)
        # Corrupt the actual semantic hook instruction so dynamic analysis rejects it.
        bad[first_win["offset"]:first_win["offset"] + 4] = b"\x00\x00\x00\x00"
        reject(lambda: build(bad), kind + "-unknown-function-rejected")
        dynsym = e.section(".dynsym")
        symbol_pos = next(pos for pos in range(dynsym["offset"], dynsym["offset"] + dynsym["size"], 24)
                          if e.unpack("<Q", pos + 8)[0] == symbol["addr"] and e.unpack("<Q", pos + 16)[0] == symbol["size"])
        spare = next(pos for pos in range(dynsym["offset"] + 24, dynsym["offset"] + dynsym["size"], 24) if pos != symbol_pos)
        duplicate = bytearray(raw)
        duplicate[spare:spare + 24] = raw[symbol_pos:symbol_pos + 24]
        struct.pack_into("<Q", duplicate, spare + 8, symbol["addr"] + 4)
        reject(lambda: build(duplicate), kind + "-ambiguous-symbol-rejected")
        moved = relocated(raw, 0x2000000)
        relocated_output, moved_report = build(moved)
        assert build(relocated_output)[0] == relocated_output
        for label, binding in report["symbols"].items():
            assert int(moved_report["symbols"][label]["address"], 16) == int(binding["address"], 16) + 0x2000000
        rows.append(kind + "-symbol-vma-relocation")
        if kind == "sensor":
            patched_elf = patch.ELF(output)
            dispatch = int(report["seam"]["symbols"]["cwb_dispatch_control"], 16)
            pos = patched_elf.offset(dispatch, 32)
            legacy = bytearray(output)
            for off in (12, 16):
                word = struct.unpack_from("<I", legacy, pos + off)[0]
                struct.pack_into("<I", legacy, pos + off, word & ~31 | 8)
            struct.pack_into("<I", legacy, pos + 28, 0xD61F0100)
            upgraded, _ = build(legacy)
            assert upgraded == output and sum(a != b for a, b in zip(legacy, upgraded)) == 3
            rows.append("sensor-v05-three-register-byte-upgrade")
            partial = bytearray(output)
            poll_site = report["sites"]["poll"]
            poll_sym = e.symbol(poll_site["symbol"])
            site = e.offset(poll_sym["addr"] + poll_site["offset"], 4)
            partial[site:site + 4] = raw[site:site + 4]
            reject(lambda: build(partial), "sensor-partial-seam-rejected")
    bad_mapper = bytearray(mapper)
    ro = patch.ELF(mapper).section(".rodata")
    bad_mapper[ro["offset"]:ro["offset"] + 12] = b"CustomTuning"
    reject(lambda: patch.patch_sf(sources["sf"], bad_mapper, tools, work), "unknown-mapper-rejected")
    bad_layout = bytearray(mapper)
    m_elf = patch.ELF(mapper)
    m_load = next(s for s in m_elf.segments if s["type"] == 1)
    bad_layout[m_elf.phoff + m_load["index"] * 56 + 8] ^= 1
    reject(lambda: patch.patch_sf(sources["sf"], bad_layout, tools, work), "unknown-mapper-layout-rejected")
    root = work / "empty-project"
    root.mkdir()
    empty = patch.generate(root, work / "missing-output")
    assert len(empty["skipped"]) == 3 and not empty["targets"]
    rows.append("missing-components-skipped")
    for relative in patch.TARGETS["misf"]:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(sources["misf"])
    reject(lambda: patch.generate(root, work / "ambiguous-output"), "ambiguous-target-rejected")
    assert not (work / "ambiguous-output").exists()
    rows.append("rejection-publishes-no-candidates")
    return dict(all_passed=True, tests=len(rows), cases=rows, real_project_written=False, device_execution=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--toolchain", type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="op13-elf-tests-") as temporary:
        result = verify(args.project, patch.tool_bin(args.toolchain), Path(temporary))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
