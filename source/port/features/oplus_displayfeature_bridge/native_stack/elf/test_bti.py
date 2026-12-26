"""Execute the generated AIDL seam with guarded ELF pages and negative controls."""
from pathlib import Path
import argparse
import json
import resource
import signal
import struct
import subprocess
import tempfile

import patch

CONVERTER = "_ZN7android8hardware7sensors14implementation20convertToSensorEventERKN4aidl7android8hardware7sensors5EventEP15sensors_event_t"


def verify(sensor, tools, work):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    raw = Path(sensor).read_bytes()
    image, report = patch.patch_sensor(raw, tools, work)
    elf = patch.ELF(image)
    addresses = {name: int(value["address"], 16) for name, value in report["symbols"].items()}
    seam = report["seam"]
    start, slot = int(seam["address"], 16), int(seam["callback_bss"], 16)
    symbols = {k: int(v, 16) for k, v in seam["symbols"].items()}
    poll_sym = elf.symbol(patch.SYM_SEN_POLL)
    poll_off = elf.offset(poll_sym["addr"], poll_sym["size"], True)
    poll_words = struct.unpack_from(f"<{poll_sym['size'] // 4}I", image, poll_off)
    # Extract live pollFmq prologue (paciasp .. add x29, sp, #...) so BTI test matches any stack frame size.
    prologue_end = next(
        (i + 1 for i, w in enumerate(poll_words[:16])
         if (d := patch.decode_add_sub_imm(w)) and d[0] and not d[1] and not d[2] and d[3] == 29 and d[4] == 31),
        8,
    )
    poll_setup_off = seam.get("poll_setup_offset", 0x354)
    poll_epilogue_off = seam.get("poll_epilogue_offset", 0x374)
    conv_bytes = poll_epilogue_off - poll_setup_off
    ep_start_idx = poll_epilogue_off // 4
    ep_end_idx = next(
        (i + 1 for i in range(ep_start_idx, min(len(poll_words), ep_start_idx + 20)) if poll_words[i] == 0xD65F03C0),
        ep_start_idx + 9,
    )
    ep_bytes = (ep_end_idx - ep_start_idx) * 4
    definitions = dict(cwb_callback_slot=slot, original_activate=addresses["activate"], original_batch=addresses["batch"],
                       original_prepare=addresses["prepare"], original_connect=addresses["connect"],
                       original_conversion=addresses["poll"] + poll_setup_off, original_epilogue=addresses["poll"] + poll_epilogue_off,
                       original_converter=elf.symbol(CONVERTER)["addr"], cwb_init_entry=symbols["cwb_init_entry"],
                       cwb_batch_entry=symbols["cwb_batch_entry"])
    # Every included function fragment comes from the newly generated candidate.
    fragments = {"activate": (addresses["activate"], elf.symbol(patch.SYM_SEN_ACTIVATE)["size"]),
                 "batch": (addresses["batch"], elf.symbol(patch.SYM_SEN_BATCH)["size"]),
                 "prepare": (addresses["prepare"], elf.symbol(patch.SYM_SEN_PREPARE)["size"]),
                 "connect_prologue": (addresses["connect"], 40),
                 "poll_prologue": (addresses["poll"], prologue_end * 4),
                 "conversion": (definitions["original_conversion"], conv_bytes),
                 "poll_epilogue": (definitions["original_epilogue"], ep_bytes),
                 "converter": (definitions["original_converter"], elf.symbol(CONVERTER)["size"]),
                 "seam": (start, seam["size"])}
    for name, (addr, size) in fragments.items():
        (work / (name + ".bin")).write_bytes(image[elf.offset(addr, size):elf.offset(addr, size) + size])
    ro = elf.section(".rodata")
    (work / "original_ro.bin").write_bytes(elf.section_data(ro))
    native, aidl = bytearray(), bytearray()
    for handle, typ, tag, values in [(0x106A5, 5, 4, [2.58]), (0x6A5, 33171070, 10, [2.57, *range(10, 151, 10)]), (99, 1, 0, [1., 2., 3.])]:
        a, n = bytearray(96), bytearray(104)
        struct.pack_into("<qiiB", a, 0, 123456789, handle, typ, tag)
        struct.pack_into("<iiiiq", n, 0, 104, handle, typ, 0, 123456789)
        for i, value in enumerate(values):
            struct.pack_into("<f", a, 24 + i * 4, value)
            struct.pack_into("<f", n, 24 + i * 4, value)
        if typ == 1:
            a[36] = n[36] = 3
        aidl += a
        native += n
    (work / "aidl_events.bin").write_bytes(aidl)
    (work / "native_events.bin").write_bytes(native)
    sections = {"ro": ro["addr"], "activate": addresses["activate"], "batch": addresses["batch"],
                "conversion": definitions["original_conversion"], "epilogue": definitions["original_epilogue"],
                "real_converter": definitions["original_converter"], "connect": addresses["connect"], "prepare": addresses["prepare"],
                "log": elf.plt("__android_log_print"), "dlopen": elf.plt("dlopen"), "dlsym": elf.plt("dlsym"),
                "wake": elf.plt("_ZN7android8hardware9EventFlag4wakeEj"), "converter": elf.plt(CONVERTER),
                "status": elf.plt("_ZN7android8hardware7sensors14implementation15convertToStatusEN3ndk13ScopedAStatusE"),
                "destructor": elf.plt("AStatus_delete"), "seam": start, "slot": slot}
    scaffold = patch.align(slot + 24, 0x100000)
    sections.update(text=scaffold, data=scaffold + 0x4000, **{"note.gnu.property": scaffold + 0x10000})
    source = (patch.HERE / "test_aidl_seam.S").read_text(encoding="utf-8")
    old_poll_pro = (
        "paciasp\nsub sp,sp,#240\nstp x29,x30,[sp,#160]\nstr x25,[sp,#176]\n"
        "stp x24,x23,[sp,#192]\nstp x22,x21,[sp,#208]\nstp x20,x19,[sp,#224]\nadd x29,sp,#160"
    )
    patch.require(source.count(old_poll_pro) == 2, "poll prologue fixture placeholder absent")
    source = source.replace(old_poll_pro, '.incbin "poll_prologue.bin"')
    pac = source.replace("test_control:\nbti c", "test_control:\npaciasp")
    patch.require(pac != source, "PAC landing fixture replacement absent")
    pac = pac.replace("mov x16,x5\nbr x16", "autiasp\nmov x16,x5\nbr x16").replace("mov x16,x6\nbr x16", "autiasp\nmov x16,x6\nbr x16")
    pac = pac.replace("mov x0,#0\nret\ntest_hal_activate:", "mov x0,#0\nautiasp\nret\ntest_hal_activate:")
    cases = []
    for landing, assembly in [("bti_c", source), ("paciasp", pac)]:
        asm, obj = work / (landing + ".S"), work / (landing + ".o")
        asm.write_text(assembly, encoding="utf-8")
        patch.run([tools["clang"], "-target", "aarch64-linux-gnu", "-c", asm, "-o", obj], work)
        for slide in (0, 0x1200000):
            ld, target = work / "fixture.ld", work / f"fixture-{landing}-{slide:x}"
            ld.write_text("ENTRY(_start)\nSECTIONS {\n" + "".join(f". = {addr + slide:#x}; .{name} : {{ *(.{name}) }}\n" for name, addr in sorted(sections.items(), key=lambda item: item[1])) +
                          "/DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) } }\n" + "".join(f"{name} = {addr + slide:#x};\n" for name, addr in definitions.items()), encoding="utf-8")
            patch.run([tools["ld.lld"], "-static", "-T", ld, "--build-id=none", obj, "-o", target], work)
            blob = target.read_bytes()
            fixture = patch.ELF(blob)
            notes = [s for s in fixture.segments if s["type"] == 0x6474E553]
            patch.require(len(notes) == 1, "fixture lacks PT_GNU_PROPERTY; BTI would not be enforced")
            marker = struct.pack("<III4sIII", 4, 16, 5, b"GNU\0", 0xC0000000, 4, 3)
            note = notes[0]["offset"]
            patch.require(blob[note:note + len(marker)] == marker, "BTI and PAC properties must both be enabled")
            control = fixture.symbol("test_control")["addr"]
            word = fixture.unpack("<I", fixture.offset(control, 4))[0]
            patch.require(word == (0xD503245F if landing == "bti_c" else 0xD503233F), "wrong callback landing instruction")
            pos = fixture.offset(symbols["cwb_dispatch_control"] + slide, 32)
            negative = bytearray(blob)
            for offset, register in [(12, 8), (16, 8)]:
                value = struct.unpack_from("<I", negative, pos + offset)[0]
                struct.pack_into("<I", negative, pos + offset, value & ~31 | register)
            struct.pack_into("<I", negative, pos + 28, 0xD61F0100)
            unguarded = bytearray(negative)
            struct.pack_into("<I", unguarded, note + 24, 2)
            outcomes = {}
            for name, data, expected in [("fixed", blob, 0), ("old_guarded", negative, -signal.SIGILL), ("old_unguarded", unguarded, 0)]:
                executable = work / (target.name + "-" + name)
                executable.write_bytes(data)
                executable.chmod(0o755)
                result = subprocess.run(["qemu-aarch64", "-cpu", "max", str(executable)], capture_output=True, text=True, timeout=20, cwd=work)
                outcomes[name] = result.returncode
                patch.require(result.returncode == expected, f"BTI regression {landing}/{slide:#x}/{name}: exit {result.returncode}, expected {expected}; {result.stderr}")
            cases.append(dict(landing=landing, load_bias=hex(slide), **outcomes))
    return dict(all_passed=True, cases=cases, actual_bti_enforcement=True,
                coverage="actual generated AIDL converter/loop/activate/batch/prepare/connect; loader failures, partial exports, bypass and ABI preservation", device_execution=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sensor", required=True, type=Path)
    parser.add_argument("--toolchain", type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="op13-bti-test-") as temp:
        result = verify(args.sensor, patch.tool_bin(args.toolchain), Path(temp))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
