"""Lightweight ELF ambiguity and current camera engine regressions; no ROM writes."""
from pathlib import Path
import os
import struct
import unittest

from native import (
    Elf,
    Rebaser,
    Unsupported,
    audit_native,
    build_yuv_helper,
    patch_basic,
    patch_yuv,
)
from advanced import (
    COMMON_CUSTOM_STREAM_SIZES,
    PRIVILEGED_CAMERA_PACKAGES,
    build_sat_helper,
    build_stream_size_helper,
    inspect_round_buffer_frame,
    patch_gbs,
    patch_server,
)
from bridge_guard import REQUIRED_CLIENT_EXPORTS, reusable_bridge

ROOT = Path(__file__).resolve().parent


def fixture(records=(("anchor", 0x8000, 32),), code=None, bias=0, object_file=False):
    """Independent ELF with explicit function records and two nonoverlapping LOADs."""
    code = code if code is not None else struct.pack("<8I", *[0xD2800000 | (i << 5) for i in range(8)])
    text_offset, strings_offset = 0x1000, 0x2000
    strings, symbols = bytearray(b"\0"), bytearray(24)
    for name, address, size in records:
        name_index = len(strings)
        strings += name.encode() + b"\0"
        symbols += struct.pack("<IBBHQQ", name_index, 0x12, 0, 1, address + bias, size)
    symbol_offset = strings_offset + len(strings) + (-len(strings) % 8)
    section_offset = symbol_offset + len(symbols)
    section_names = b"\0.dynstr\0.dynsym\0"
    names_offset = section_offset
    section_offset += len(section_names) + (-len(section_names) % 8)
    data = bytearray(section_offset + 5 * 64)
    ident = b"\x7fELF" + bytes((2, 1, 1)) + bytes(9)
    struct.pack_into("<16sHHIQQQIHHHHHH", data, 0, ident, 1 if object_file else 3, 183,
                     1, 0, 64, section_offset, 0, 64, 56, 0 if object_file else 2, 64, 5, 4)
    if not object_file:
        struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, text_offset, 0x8000 + bias,
                         0x8000 + bias, len(code), len(code), 0x1000)
        struct.pack_into("<IIQQQQQQ", data, 120, 1, 4, strings_offset, 0x10000 + bias,
                         0x10000 + bias, len(strings), len(strings), 0x1000)
    data[text_offset:text_offset + len(code)] = code
    data[strings_offset:strings_offset + len(strings)] = strings
    data[symbol_offset:symbol_offset + len(symbols)] = symbols
    data[names_offset:names_offset + len(section_names)] = section_names
    sections = ((0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
                (0, 1, 6, 0x8000 + bias, text_offset, len(code), 0, 0, 4, 0),
                (1, 3, 0, 0, strings_offset, len(strings), 0, 0, 1, 0),
                (9, 11, 0, 0, symbol_offset, len(symbols), 2, 1, 8, 24),
                (0, 3, 0, 0, names_offset, len(section_names), 0, 0, 1, 0))
    for index, row in enumerate(sections):
        struct.pack_into("<IIQQQQIIQQ", data, section_offset + index * 64, *row)
    return bytes(data)


class ElfGuards(unittest.TestCase):
    def test_normal_layout_and_equal_symbol_duplicates(self):
        image = Elf(fixture((("anchor", 0x8000, 32), ("anchor", 0x8000, 32))))
        self.assertEqual(image.symbols["anchor"], (0x8000, 32))
        self.assertEqual(image.offset(0x8004, 4), 0x1004)
        self.assertEqual(image.containing(0x8004), ("anchor", 0x8000, 32))
        self.assertEqual(image.read(0x8000, 4), struct.pack("<I", 0xD2800000))

    def test_same_name_distinct_ranges_never_select_a_candidate(self):
        image = Elf(fixture((("anchor", 0x8000, 16), ("anchor", 0x8010, 16))))
        self.assertEqual(len(image.symbols.ranges["anchor"]), 2)
        with self.assertRaisesRegex(Unsupported, "同名"):
            image.symbols["anchor"]
        with self.assertRaisesRegex(Unsupported, "多个范围"):
            image.containing(0x8004)
        old = Elf(fixture((("anchor", 0x8000, 16),)))
        with self.assertRaisesRegex(Unsupported, "同名"):
            Rebaser(old, image).locate(0x8004, before=1, after=2)

    def test_equal_range_aliases_fold_but_overlapping_ranges_reject(self):
        image = Elf(fixture((("C2", 0x8000, 32), ("C1", 0x8000, 32))))
        self.assertEqual(image.containing(0x8004), ("C1", 0x8000, 32))
        image = Elf(fixture((("outer", 0x8000, 32), ("inner", 0x8004, 16))))
        with self.assertRaisesRegex(Unsupported, "范围歧义"):
            image.containing(0x8008)

    def test_unambiguous_alias_does_not_hide_an_ambiguous_name(self):
        image = Elf(fixture((("alias", 0x8000, 16), ("anchor", 0x8000, 16), ("anchor", 0x8010, 16))))
        with self.assertRaisesRegex(Unsupported, "多个范围"):
            image.containing(0x8004)

    def test_wrong_abi_is_rejected(self):
        data = bytearray(fixture())
        struct.pack_into("<H", data, 18, 62)
        with self.assertRaisesRegex(Unsupported, "ARM64"):
            Elf(data)
        data = bytearray(fixture())
        data[5] = 2
        with self.assertRaises(Unsupported):
            Elf(data)

    def test_overlapping_load_mappings_reject(self):
        for change in ("virtual", "file", "identical", "bss"):
            data = bytearray(fixture())
            if change in ("virtual", "identical"):
                struct.pack_into("<Q", data, 120 + 16, 0x8000)
                struct.pack_into("<Q", data, 120 + 40, 32)
            if change in ("file", "identical"):
                struct.pack_into("<Q", data, 120 + 8, 0x1000)
            if change == "bss":
                struct.pack_into("<Q", data, 64 + 40, 0x9000)
            with self.subTest(change=change), self.assertRaisesRegex(Unsupported, "重叠"):
                Elf(data)

    def test_function_bounds_permissions_and_invalid_read(self):
        for change in ("unaligned", "outside", "nonexec", "filesz", "memsz"):
            data = bytearray(fixture())
            section_offset = struct.unpack_from("<Q", data, 40)[0]
            symtab = struct.unpack_from("<Q", data, section_offset + 3 * 64 + 24)[0]
            if change == "unaligned": struct.pack_into("<Q", data, symtab + 24 + 8, 0x8001)
            elif change == "outside": struct.pack_into("<Q", data, symtab + 24 + 16, 36)
            elif change == "nonexec": struct.pack_into("<I", data, 64 + 4, 4)
            elif change == "filesz": struct.pack_into("<Q", data, 64 + 32, len(data) + 1)
            else: struct.pack_into("<Q", data, 64 + 40, 16)
            with self.subTest(change=change), self.assertRaises(Unsupported):
                image = Elf(data)
                if change in ("unaligned", "outside"):
                    image.containing(image.symbols["anchor"][0])
        image = Elf(fixture())
        for address, size in ((0x8000, 0), (-1, 4), (0x8000, -1), (0x801e, 4)):
            with self.subTest(address=address, size=size), self.assertRaises(Unsupported):
                image.offset(address, size)

    def test_relocatable_helper_object_remains_supported(self):
        image = Elf(fixture((("helper", 0, 32),), object_file=True))
        self.assertEqual(image.symbols["helper"], (0, 32))
        with self.assertRaises(Unsupported):
            image.offset(0, 4)

    def test_rebaser_moved_function_and_duplicate_window_rejection(self):
        old = Elf(fixture())
        moved = Elf(fixture(bias=0x4000))
        self.assertEqual(Rebaser(old, moved).locate(0x8010, before=2, after=3), 0xC010)
        code = old.read(0x8000, 32) * 2
        duplicate = Elf(fixture((("anchor", 0x8000, 64),), code))
        with self.assertRaisesRegex(Unsupported, "不唯一"):
            Rebaser(old, duplicate).locate(0x8010, before=2, after=3)


class CurrentCameraEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rom = Path(os.environ.get("CAMERA_NATIVE_TEST_OS4", "/mnt/e/MIO/XiaoMi-Release"))
        cls.assets = ROOT / "assets"
        if not cls.rom.is_dir():
            raise unittest.SkipTest("current untouched OS4 unavailable")

    def read(self, relative):
        for system in ("system/system", "system"):
            path = self.rom / system / relative
            if path.is_file():
                return path.read_bytes()
        self.fail("missing current OS4 " + relative)

    def test_current_and_baseline_elves_preserve_all_function_records(self):
        for name in ("cameraserver", "libandroid.so", "libnativewindow.so",
                     "libstagefright_bufferqueue_helper.so", "libcamera_client.so"):
            relative = ("bin/" if name == "cameraserver" else "lib64/") + name
            image = Elf(self.read(relative))
            self.assertTrue(image.loads)
            self.assertTrue(image.symbols)
            baseline = Elf((self.assets / "baseline" / name).read_bytes())
            self.assertTrue(baseline.symbols)
        # Current mini debug contains two initializer functions of this name;
        # they are retained, and cannot silently become a name anchor.
        image = Elf(self.read("lib64/libandroid.so"))
        if len(image.symbols.ranges.get("__cxx_global_var_init", ())) > 1:
            with self.assertRaises(Unsupported):
                image.symbols["__cxx_global_var_init"]

    def test_current_basic_yuv_and_gbs_generation_in_memory(self):
        server = self.read("bin/cameraserver")
        output, report = patch_basic(server, (self.assets / "baseline/cameraserver").read_bytes(), "cameraserver")
        self.assertEqual(len(output), len(server))
        self.assertEqual(len(report["edits"]), 3)
        for name in ("libandroid.so", "libnativewindow.so"):
            current = self.read("lib64/" + name)
            output, report = patch_yuv(current, (self.assets / "baseline" / name).read_bytes(),
                                      (self.assets / "helpers" / (name + ".bin")).read_bytes(), name)
            self.assertEqual(len(output), len(current))
            self.assertEqual(len(report["edits"]), 2)
        current = self.read("lib64/libstagefright_bufferqueue_helper.so")
        output, report = patch_gbs(current, (self.assets / "baseline/libstagefright_bufferqueue_helper.so").read_bytes(),
                                  self.read("lib64/libgui.so"))
        self.assertEqual(len(output), len(current))
        self.assertIn("allowUnlimitedSlots", report["consumer_slot"])

    def test_current_donor_chi_and_private_dependency_elves(self):
        from core import Rom
        from vendor_catalog import inspect_rom
        donor = Path(os.environ.get("CAMERA_NATIVE_TEST_DONOR", "/mnt/e/MIO/OnePlus13-ColorOS17"))
        if not donor.is_dir():
            self.skipTest("current donor unavailable")
        rom = Rom(str(donor))
        result = inspect_rom(rom)
        self.assertEqual(result["package"]["type"], 0)
        self.assertEqual(result["package"]["count"], 128)
        for relative in ("odm/lib64/libAlgoInterface.so", "odm/lib64/libAlgoProcess.so",
                         "odm/lib64/libsharebuffer_impl.so", "vendor/lib64/libui.so", "vendor/lib64/libutils.so"):
            path = rom.find(relative)
            self.assertIsNotNone(path, relative)
            self.assertTrue(Elf(path.read_bytes()).loads)

    def test_server_full_hooks_and_client_guard_in_memory(self):
        current = self.read("bin/cameraserver")
        output, report = patch_server(current, (self.assets / "baseline/cameraserver").read_bytes(),
                                      (self.assets / "helpers/sat.bin").read_bytes(),
                                      (self.assets / "helpers/xpan.bin").read_bytes(), 0x80000001)
        self.assertEqual(len(output), len(current))
        self.assertEqual(len(report["hook_edges"]), 4)
        self.assertIn("libsatbridge.so", Elf(output).needed)
        self.assertEqual(report["stream_size_gate"]["size_pairs"], len(COMMON_CUSTOM_STREAM_SIZES))
        self.assertEqual(report["stream_size_gate"]["orientations"], len(COMMON_CUSTOM_STREAM_SIZES) * 2)
        self.assertIn("com.oplus.camera", report["stream_size_gate"]["packages"])
        self.assertIn("com.vivo.camera", report["stream_size_gate"]["packages"])
        self.assertIn("com.android.camera", report["stream_size_gate"]["packages"])
        client = self.read("lib64/libcamera_client.so")
        self.assertTrue(reusable_bridge(client, (self.assets / "baseline/libcamera_client.so").read_bytes())["reused"])

    def test_stream_size_helper_executes_package_and_size_rules_and_ota_register_remap(self):
        def simulate(blob, helper_va, normal_va, preserve_va, regs, mem):
            """Execute the generated AArch64 helper blob instruction-by-instruction."""
            from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
            md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
            ins_map = {i.address: (i.mnemonic, i.op_str) for i in md.disasm(blob, helper_va)}
            pc = helper_va
            nzcv = (False, False, False, False)  # N, Z, C, V

            def rget(name):
                if name in ("xzr", "wzr"):
                    return 0
                idx = int(name[1:])
                val = regs.get(idx, 0)
                return (val & 0xffffffff) if name.startswith("w") else (val & 0xffffffffffffffff)

            def rset(name, val):
                idx = int(name[1:])
                regs[idx] = (val & 0xffffffff) if name.startswith("w") else (val & 0xffffffffffffffff)

            def sub32_flags(a, b):
                a &= 0xffffffff
                b &= 0xffffffff
                res = (a - b) & 0xffffffff
                n = bool(res & 0x80000000)
                z = (res == 0)
                c = (a >= b)
                v = bool(((a ^ b) & (a ^ res)) & 0x80000000)
                return res, (n, z, c, v)

            def read_mem(addr, size):
                if helper_va <= addr and addr + size <= helper_va + len(blob):
                    off = addr - helper_va
                    return blob[off:off + size]
                return bytes(mem[addr + k] for k in range(size))

            for _ in range(4000):
                if pc in (normal_va, preserve_va):
                    return pc
                mn, op = ins_map[pc]
                parts = [p.strip() for p in op.split(",")]
                if mn == "sub":
                    rset(parts[0], (rget(parts[1]) - int(parts[2].lstrip("#"), 0)) & 0xffffffff)
                    pc += 4
                elif mn == "cmp":
                    rhs = int(parts[1].lstrip("#"), 0) if parts[1].startswith("#") else rget(parts[1])
                    _, nzcv = sub32_flags(rget(parts[0]), rhs)
                    pc += 4
                elif mn == "b.ls":
                    _, z, c, _ = nzcv
                    pc = int(parts[0].lstrip("#"), 0) if (not c or z) else (pc + 4)
                elif mn == "b.ne":
                    pc = int(parts[0].lstrip("#"), 0) if not nzcv[1] else (pc + 4)
                elif mn == "b.eq":
                    pc = int(parts[0].lstrip("#"), 0) if nzcv[1] else (pc + 4)
                elif mn == "b":
                    pc = int(parts[0].lstrip("#"), 0)
                elif mn == "cbz":
                    pc = int(parts[1].lstrip("#"), 0) if rget(parts[0]) == 0 else (pc + 4)
                elif mn == "cbnz":
                    pc = int(parts[1].lstrip("#"), 0) if rget(parts[0]) != 0 else (pc + 4)
                elif mn == "adr":
                    rset(parts[0], int(parts[1].lstrip("#"), 0))
                    pc += 4
                elif mn == "mov":
                    rset(parts[0], rget(parts[1]))
                    pc += 4
                elif mn == "ldr" and op.endswith("], #4"):
                    rn = parts[1].strip("[]")
                    addr = rget(rn)
                    rset(parts[0], struct.unpack("<I", read_mem(addr, 4))[0])
                    rset(rn, addr + 4)
                    pc += 4
                elif mn == "ldr":
                    rn = parts[1].strip("[]")
                    rset(parts[0], struct.unpack("<Q", read_mem(rget(rn), 8))[0])
                    pc += 4
                elif mn == "ldrb" and op.endswith("], #1"):
                    rn = parts[1].strip("[]")
                    addr = rget(rn)
                    rset(parts[0], read_mem(addr, 1)[0])
                    rset(rn, addr + 1)
                    pc += 4
                elif mn == "ldrb":
                    rn = parts[1].strip("[]")
                    rset(parts[0], read_mem(rget(rn), 1)[0])
                    pc += 4
                elif mn == "and":
                    rset(parts[0], rget(parts[1]) & 0xffff)
                    pc += 4
                elif mn == "lsr":
                    rset(parts[0], rget(parts[1]) >> 16)
                    pc += 4
                elif mn == "stp":
                    base_reg = int(parts[2].lstrip("[x"))
                    disp = int(parts[3].rstrip("]").lstrip("#"), 0)
                    slot = rget(f"x{base_reg}") + disp
                    raw = struct.pack("<II", rget(parts[0]), rget(parts[1]))
                    for k, byte_val in enumerate(raw):
                        mem[slot + k] = byte_val
                    pc += 4
                else:
                    self.fail(f"unexpected instruction in helper: {mn} {op}")
            self.fail("helper simulation exceeded step budget")

        # Verify both current HyperOS register assignment AND a simulated OTA register reassignment!
        for frame in (
            dict(width_reg=21, height_reg=19, format_reg=20, pkg_reg=24,
                 store_word=0x293b57b3, slot_off=-0x28),  # stp w19, w21, [x29, #-0x28]
            dict(width_reg=25, height_reg=23, format_reg=26, pkg_reg=27,
                 store_word=0x293a67b7, slot_off=-0x30),  # stp w23, w25, [x29, #-0x30]
        ):
            blob, _, _ = build_stream_size_helper(0x387e00, 0x2d11d0, 0x2d1270, frame)

            def run_case(pkg_str, fmt, w, h):
                mem = {}
                fp = 0x7fff0000
                for k in range(8):
                    mem[fp + frame["slot_off"] + k] = 0xff
                pkg_obj = 0
                if pkg_str is not None:
                    pkg_obj = 0x50000000
                    cstr = 0x50001000
                    for k, b in enumerate(struct.pack("<Q", cstr)):
                        mem[pkg_obj + k] = b
                    for k, b in enumerate(pkg_str.encode("ascii") + b"\0"):
                        mem[cstr + k] = b
                regs = {
                    9: 0xdeadbeef,
                    frame["width_reg"]: w,
                    frame["height_reg"]: h,
                    frame["format_reg"]: fmt,
                    frame["pkg_reg"]: pkg_obj,
                    29: fp,
                }
                dest = simulate(blob, 0x387e00, 0x2d11d0, 0x2d1270, regs, mem)
                # w9 must ALWAYS stay untouched across helper!
                self.assertEqual(regs[9], 0xdeadbeef)
                saved_h, saved_w = struct.unpack(
                    "<ii", bytes(mem[fp + frame["slot_off"] + k] for k in range(8))
                )
                return dest, saved_w, saved_h

            # 1. All 5 OnePlus Camera aspect-ratio preview & capture sizes + arbitrary future ratio
            for w, h in [(1440, 1440), (2136, 1200), (2136, 788), (2640, 1200),
                         (3072, 3072), (4096, 2304), (4096, 1512), (4096, 1864), (2999, 1333)]:
                for fmt in (0x21, 0x22, 0x23, 0x36):
                    dest, sw, sh = run_case("com.oplus.camera", fmt, w, h)
                    self.assertEqual((dest, sw, sh), (0x2d1270, w, h))

            # 2. Vivo Camera (both com.vivo.camera and OriginOS com.android.camera) arbitrary custom ratios
            for pkg in ("com.vivo.camera", "com.android.camera"):
                for fmt in (0x22, 0x23, 0x36):
                    dest, sw, sh = run_case(pkg, fmt, 2712, 1134)
                    self.assertEqual((dest, sw, sh), (0x2d1270, 2712, 1134))

            # 3. Cloned/custom package hitting bidirectional size table (both landscape & portrait, even RAW fmt=0x25)
            for w, h in [(1920, 864), (864, 1920), (7872, 2912), (2912, 7872),
                         (1920, 804), (804, 1920), (4080, 2720), (2720, 4080), (1440, 1440)]:
                dest, sw, sh = run_case("com.custom.modcam", 0x25, w, h)
                self.assertEqual((dest, sw, sh), (0x2d1270, w, h))

            # 4. Normal 3rd-party app with arbitrary screen size NOT in table -> MUST go to `normal` (0x2d11d0)!
            for pkg in ("com.tencent.mm", "com.oplus.camera.fake", "", None):
                dest, sw, sh = run_case(pkg, 0x23, 1080, 2217)
                self.assertEqual((dest, sw, sh), (0x2d11d0, -1, -1))

    def test_audit_native_succeeds_without_baseline_on_current_rom(self):
        from core import NATIVE
        for rel, sites in NATIVE.items():
            sub = rel.removeprefix("system/")
            _, rows = audit_native(self.read(sub), None, sites)
            self.assertEqual(len(rows), len(sites), rel)
            for row in rows:
                self.assertEqual(row.get("state"), "定位成功，待语义/ABI复核", f"{rel}: {row}")

    def test_dynamic_bridge_guard_allows_ota_recompiled_client_and_rejects_abi_break(self):
        baseline_client = (self.assets / "baseline/libcamera_client.so").read_bytes()
        img = Elf(baseline_client)
        text_sec = img.elf.get_section_by_name(".text")
        self.assertIsNotNone(text_sec)
        ota_client = bytearray(baseline_client)
        # Flip an instruction byte inside .text while keeping ELF/exports intact.
        ota_client[int(text_sec["sh_offset"]) + 16] ^= 0x01
        guard = reusable_bridge(bytes(ota_client), baseline_client)
        self.assertTrue(guard["reused"])
        self.assertFalse(guard["byte_identical"])
        self.assertEqual(tuple(guard["verified_exports"]), REQUIRED_CLIENT_EXPORTS)

        # Corrupting a required C++/Binder symbol in .dynstr must fail closed.
        broken = bytearray(baseline_client)
        needle = REQUIRED_CLIENT_EXPORTS[0].encode("ascii")
        pos = broken.find(needle)
        self.assertGreater(pos, 0)
        broken[pos] = ord("X")
        with self.assertRaisesRegex(Unsupported, "缺少桥接所需动态符号"):
            reusable_bridge(bytes(broken), baseline_client)


class DynamicStubSimulations(unittest.TestCase):
    def test_dynamic_sat_and_configure_stubs_preserve_registers_flags_and_alignment(self):
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        helper_va = 0x389000
        plt_targets = {
            "dlopen": 0x388e28,
            "dlsym": 0x388e40,
            "strcmp": 0x385738,
            "metadata_update": 0x385fa8,
        }
        fn_register_client = 0x70001000
        fn_op13_inject = 0x70002000
        fn_get_current = 0x70003000

        def read_cstr(blob, addr):
            off = addr - helper_va
            end = blob.index(0, off)
            return blob[off:end].decode("ascii")

        def run_stub(blob, entry_va, exit_va, init_regs, init_nzcv, mem, current_pkg="com.oplus.camera"):
            ins_map = {}
            for off in range(0, len(blob), 4):
                ins = next(md.disasm(blob[off:off + 4], helper_va + off), None)
                if ins is not None:
                    ins_map[helper_va + off] = (ins.mnemonic, ins.op_str)
            regs = dict(init_regs)
            nzcv = init_nzcv
            pc = entry_va
            calls = []

            def rget(name):
                if name in ("xzr", "wzr"):
                    return 0
                if name == "sp":
                    return regs["sp"] & 0xffffffffffffffff
                idx = int(name[1:])
                val = regs.get(idx, 0)
                return (val & 0xffffffff) if name.startswith("w") else (val & 0xffffffffffffffff)

            def rset(name, val):
                if name == "sp":
                    regs["sp"] = val & 0xffffffffffffffff
                    return
                idx = int(name[1:])
                regs[idx] = (val & 0xffffffff) if name.startswith("w") else (val & 0xffffffffffffffff)

            def mwrite(addr, raw):
                for k, b in enumerate(raw):
                    mem[addr + k] = b

            def mread(addr, n):
                return bytes(mem.get(addr + k, 0) for k in range(n))

            def trash_caller_saved():
                for cr in range(0, 19):
                    regs[cr] = 0xbad0000000000000 | cr
                return (not nzcv[0], not nzcv[1], not nzcv[2], not nzcv[3])

            handles = {1: "libsatbridge.so", 2: "libop13tag.so"}
            for _ in range(2000):
                if pc == exit_va:
                    return regs, nzcv, calls
                if pc in (plt_targets["dlopen"], plt_targets["dlsym"], plt_targets["strcmp"],
                          plt_targets["metadata_update"], fn_register_client, fn_op13_inject, fn_get_current):
                    self.assertEqual(regs["sp"] & 0xf, 0, f"unaligned SP at call 0x{pc:x}")
                    arg0, arg1, arg2, arg3 = regs.get(0, 0), regs.get(1, 0), regs.get(2, 0), regs.get(3, 0)
                    nzcv = trash_caller_saved()
                    if pc == plt_targets["dlopen"]:
                        lib = read_cstr(blob, arg0)
                        calls.append(("dlopen", lib, arg1 & 0xffffffff))
                        regs[0] = 1 if lib == "libsatbridge.so" else (2 if lib == "libop13tag.so" else 0)
                    elif pc == plt_targets["dlsym"]:
                        sym = read_cstr(blob, arg1)
                        calls.append(("dlsym", handles.get(arg0), sym))
                        regs[0] = {
                            "oplus_pkg_register_client": fn_register_client,
                            "op13_inject": fn_op13_inject,
                            "oplus_pkg_get_current": fn_get_current,
                        }.get(sym, 0)
                    elif pc == fn_register_client:
                        calls.append(("oplus_pkg_register_client", arg0))
                    elif pc == fn_op13_inject:
                        calls.append(("op13_inject", arg0))
                    elif pc == fn_get_current:
                        calls.append(("oplus_pkg_get_current",))
                        if current_pkg is None:
                            regs[0] = 0
                            regs[1] = 0
                        else:
                            pkg_va = 0x60001000
                            mwrite(pkg_va, current_pkg.encode("ascii") + b"\0")
                            regs[0] = pkg_va
                            regs[1] = len(current_pkg) + 1
                    elif pc == plt_targets["strcmp"]:
                        s1_bytes = bytearray()
                        p = arg0
                        while mem.get(p, 0):
                            s1_bytes.append(mem[p])
                            p += 1
                        s1 = s1_bytes.decode("ascii")
                        s2 = read_cstr(blob, arg1)
                        calls.append(("strcmp", s1, s2))
                        regs[0] = 0 if s1 == s2 else 1
                    elif pc == plt_targets["metadata_update"]:
                        val = read_cstr(blob, arg2)
                        calls.append(("metadata_update", arg0, arg1 & 0xffffffff, val, arg3))
                        regs[0] = 0
                    pc = regs[30]
                    continue

                mn, op = ins_map[pc]
                parts = [p.strip() for p in op.split(",")] if op else []
                if mn in ("bti", "nop"):
                    pc += 4
                elif mn == "sub":
                    rset(parts[0], rget(parts[1]) - int(parts[2].lstrip("#"), 0))
                    pc += 4
                elif mn == "add":
                    rset(parts[0], rget(parts[1]) + int(parts[2].lstrip("#"), 0))
                    pc += 4
                elif mn == "mov" and parts[1].startswith("#"):
                    rset(parts[0], int(parts[1].lstrip("#"), 0))
                    pc += 4
                elif mn == "movk":
                    imm = int(parts[1].lstrip("#"), 0)
                    shift = int(parts[2].split("#")[1], 0)
                    cur = rget(parts[0]) & ~(0xffff << shift)
                    rset(parts[0], cur | (imm << shift))
                    pc += 4
                elif mn == "mov":
                    rset(parts[0], rget(parts[1]))
                    pc += 4
                elif mn == "adr":
                    rset(parts[0], int(parts[1].lstrip("#"), 0))
                    pc += 4
                elif mn == "mrs" and parts[1].lower() == "nzcv":
                    bits = (int(nzcv[0]) << 31) | (int(nzcv[1]) << 30) | (int(nzcv[2]) << 29) | (int(nzcv[3]) << 28)
                    rset(parts[0], bits)
                    pc += 4
                elif mn == "msr" and parts[0].lower() == "nzcv":
                    v = rget(parts[1])
                    nzcv = (bool(v & (1 << 31)), bool(v & (1 << 30)), bool(v & (1 << 29)), bool(v & (1 << 28)))
                    pc += 4
                elif mn == "stp" and op.endswith("!"):
                    rn = parts[2].lstrip("[")
                    disp = int(parts[3].rstrip("]!").lstrip("#"), 0)
                    addr = rget(rn) + disp
                    rset(rn, addr)
                    mwrite(addr, struct.pack("<QQ", rget(parts[0]), rget(parts[1])))
                    pc += 4
                elif mn == "stp":
                    rn = parts[2].strip("[]")
                    disp = int(parts[3].rstrip("]").lstrip("#"), 0) if len(parts) > 3 else 0
                    mwrite(rget(rn) + disp, struct.pack("<QQ", rget(parts[0]), rget(parts[1])))
                    pc += 4
                elif mn == "ldp" and "]," in op:
                    rn = parts[2].strip("[]")
                    disp = int(parts[3].lstrip("#"), 0)
                    addr = rget(rn)
                    v1, v2 = struct.unpack("<QQ", mread(addr, 16))
                    rset(parts[0], v1)
                    rset(parts[1], v2)
                    rset(rn, addr + disp)
                    pc += 4
                elif mn == "ldp":
                    rn = parts[2].strip("[]")
                    disp = int(parts[3].rstrip("]").lstrip("#"), 0) if len(parts) > 3 else 0
                    v1, v2 = struct.unpack("<QQ", mread(rget(rn) + disp, 16))
                    rset(parts[0], v1)
                    rset(parts[1], v2)
                    pc += 4
                elif mn == "str":
                    rn = parts[1].strip("[]")
                    disp = int(parts[2].rstrip("]").lstrip("#"), 0) if len(parts) > 2 else 0
                    if parts[0].startswith("w"):
                        mwrite(rget(rn) + disp, struct.pack("<I", rget(parts[0])))
                    else:
                        mwrite(rget(rn) + disp, struct.pack("<Q", rget(parts[0])))
                    pc += 4
                elif mn == "ldr":
                    rn = parts[1].strip("[]")
                    disp = int(parts[2].rstrip("]").lstrip("#"), 0) if len(parts) > 2 else 0
                    rset(parts[0], struct.unpack("<Q", mread(rget(rn) + disp, 8))[0])
                    pc += 4
                elif mn == "bl":
                    self.assertEqual(regs["sp"] & 0xf, 0)
                    regs[30] = pc + 4
                    pc = int(parts[0].lstrip("#"), 0)
                elif mn == "blr":
                    self.assertEqual(regs["sp"] & 0xf, 0)
                    target = rget(parts[0])
                    regs[30] = pc + 4
                    pc = target
                elif mn == "b":
                    pc = int(parts[0].lstrip("#"), 0)
                elif mn == "cbz":
                    pc = int(parts[1].lstrip("#"), 0) if rget(parts[0]) == 0 else (pc + 4)
                elif mn == "cbnz":
                    pc = int(parts[1].lstrip("#"), 0) if rget(parts[0]) != 0 else (pc + 4)
                elif mn == "ret":
                    pc = regs[30]
                else:
                    self.fail(f"unexpected instruction at 0x{pc:x}: {mn} {op}")
            self.fail("stub simulation exceeded step budget")

        # Simulate newhyper/OTA remapped registers: c1 attr=x20 (+0x18), c2 attr=x20 (+0x20, pre_displaced=True),
        # cfg this=x21, params=x19, displaced `ldr x9, [x21, #0x310]`.
        c1_info = dict(va=0x1107d8, attr_reg=20, pkg_off=0x18,
                       displaced_word=0xf90223ff, pre_displaced=False)  # str xzr, [sp, #0x440]
        c2_info = dict(va=0x11f84c, attr_reg=20, pkg_off=0x20,
                       displaced_word=0xaa0403f4, pre_displaced=True)   # mov x20, x4
        cfg_info = dict(va=0x2154bc, this_reg=21, params_reg=19, field_off=0x310,
                        displaced_word=0xf9418aa9)                      # ldr x9, [x21, #0x310]

        for injector, pkg_tag in [(("libop13tag.so", "op13_inject"), None), (None, 0x8117002e)]:
            blob, offsets, _ = build_sat_helper(
                helper_va, c1_info, c2_info, cfg_info, plt_targets,
                package_tag=pkg_tag, configure_injector=injector,
            )
            base_regs = {r: 0x1111000000000000 | (r * 0x101) for r in range(31)}
            base_regs["sp"] = 0x7ffff000
            base_regs[20] = 0x55000000
            base_regs[4] = 0x56000000
            base_regs[21] = 0x57000000
            base_regs[19] = 0x58000000
            init_nzcv = (True, False, True, False)

            # 1) C1 trampoline
            mem = {}
            for k in range(8):
                mem[0x7ffff000 + 0x440 + k] = 0xaa
            out_regs, out_nzcv, calls = run_stub(
                blob, helper_va + offsets["c1"], c1_info["va"] + 4, base_regs, init_nzcv, mem,
            )
            self.assertEqual(out_regs, base_regs)
            self.assertEqual(out_nzcv, init_nzcv)
            self.assertEqual(struct.unpack("<Q", bytes(mem[0x7ffff000 + 0x440 + k] for k in range(8)))[0], 0)
            self.assertIn(("oplus_pkg_register_client", 0x55000018), calls)

            # 2) C2 trampoline (with pre_displaced mov x20, x4!)
            mem = {}
            out_regs, out_nzcv, calls = run_stub(
                blob, helper_va + offsets["c2"], c2_info["va"] + 4, base_regs, init_nzcv, mem,
            )
            expected_c2 = dict(base_regs)
            expected_c2[20] = base_regs[4]
            self.assertEqual(out_regs, expected_c2)
            self.assertEqual(out_nzcv, init_nzcv)
            self.assertIn(("oplus_pkg_register_client", 0x56000020), calls)

            # 3) Configure trampoline
            mem = {}
            for k, b in enumerate(struct.pack("<Q", 0xcafebabe12345678)):
                mem[0x57000000 + 0x310 + k] = b
            out_regs, out_nzcv, calls = run_stub(
                blob, helper_va + offsets["cfg"], cfg_info["va"] + 4, base_regs, init_nzcv, mem,
            )
            expected_cfg = dict(base_regs)
            expected_cfg[9] = 0xcafebabe12345678
            self.assertEqual(out_regs, expected_cfg)
            self.assertEqual(out_nzcv, init_nzcv)
            if injector is not None:
                self.assertIn(("op13_inject", 0x58000000), calls)
            else:
                self.assertIn(("metadata_update", 0x58000000, 0x8117002e, "com.oplus.camera", 17), calls)

    def test_dynamic_yuv_helper_preserves_caller_regs_and_classifies_all_formats(self):
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        helper_va = 0x46700
        yuv_lock_va = 0x40e48
        rgb_lock_va = 0x40ea4
        cls_hook_va = 0x40f5c
        # Test with a caller-saved fmt_reg (w8) to prove full caller-saved preservation!
        info = dict(
            fmt_reg=8,
            yuv_lock_va=yuv_lock_va,
            rgb_lock_va=rgb_lock_va,
            cls_hook_va=cls_hook_va,
            cls_displaced_word=0x52870b09,  # mov w9, #0x3858
        )
        blob, _ = build_yuv_helper(helper_va, info)
        ins_map = {i.address: (i.mnemonic, i.op_str) for i in md.disasm(blob, helper_va)}

        def eval_format(fmt_val, aosp_is_yuv=False):
            regs = {r: 0x2222000000000000 | r for r in range(31)}
            regs["sp"] = 0x7fffe000
            regs[8] = fmt_val
            mem = {}
            pc = helper_va
            nzcv = (False, False, False, False)

            def rget(name):
                if name == "sp":
                    return regs["sp"]
                idx = int(name[1:])
                val = regs[idx]
                return (val & 0xffffffff) if name.startswith("w") else (val & 0xffffffffffffffff)

            def rset(name, val):
                if name == "sp":
                    regs["sp"] = val & 0xffffffffffffffff
                    return
                idx = int(name[1:])
                regs[idx] = (val & 0xffffffff) if name.startswith("w") else (val & 0xffffffffffffffff)

            def sub32(a, b):
                a &= 0xffffffff
                b &= 0xffffffff
                res = (a - b) & 0xffffffff
                return res, (bool(res & 0x80000000), res == 0, a >= b,
                             bool(((a ^ b) & (a ^ res)) & 0x80000000))

            for _ in range(1000):
                if pc in (yuv_lock_va, rgb_lock_va):
                    return pc, regs
                if pc == cls_hook_va + 4:
                    # Verify w0 still holds fmt_val and w9 executed cls_displaced_word!
                    self.assertEqual(regs[0] & 0xffffffff, fmt_val & 0xffffffff)
                    self.assertEqual(regs[9] & 0xffffffff, 0x3858)
                    # Simulate rest of AHardwareBuffer_formatIsYuv trashing x1..x11
                    for r in range(1, 12):
                        regs[r] = 0xdead0000 | r
                    regs[0] = 1 if aosp_is_yuv else 0
                    pc = regs[30]
                    continue
                mn, op = ins_map[pc]
                parts = [p.strip() for p in op.split(",")] if op else []
                if mn in ("bti", "nop"):
                    pc += 4
                elif mn == "sub":
                    rset(parts[0], rget(parts[1]) - int(parts[2].lstrip("#"), 0))
                    pc += 4
                elif mn == "add":
                    rset(parts[0], rget(parts[1]) + int(parts[2].lstrip("#"), 0))
                    pc += 4
                elif mn == "stp":
                    disp = int(parts[3].rstrip("]").lstrip("#"), 0) if len(parts) > 3 else 0
                    addr = rget("sp") + disp
                    raw = struct.pack("<QQ", rget(parts[0]), rget(parts[1]))
                    for k, b in enumerate(raw):
                        mem[addr + k] = b
                    pc += 4
                elif mn == "ldp":
                    disp = int(parts[3].rstrip("]").lstrip("#"), 0) if len(parts) > 3 else 0
                    addr = rget("sp") + disp
                    v1, v2 = struct.unpack("<QQ", bytes(mem[addr + k] for k in range(16)))
                    rset(parts[0], v1)
                    rset(parts[1], v2)
                    pc += 4
                elif mn == "mov" and parts[1].startswith("#"):
                    rset(parts[0], int(parts[1].lstrip("#"), 0))
                    pc += 4
                elif mn == "movk":
                    imm = int(parts[1].lstrip("#"), 0)
                    sh = int(parts[2].split("#")[1], 0)
                    rset(parts[0], (rget(parts[0]) & ~(0xffff << sh)) | (imm << sh))
                    pc += 4
                elif mn == "mov":
                    rset(parts[0], rget(parts[1]))
                    pc += 4
                elif mn == "eor":
                    rset(parts[0], rget(parts[1]) ^ rget(parts[2]))
                    pc += 4
                elif mn == "lsr":
                    rset(parts[0], (rget(parts[1]) >> (rget(parts[2]) & 31)) & 0xffffffff)
                    pc += 4
                elif mn == "cmp":
                    rhs = int(parts[1].lstrip("#"), 0) if parts[1].startswith("#") else rget(parts[1])
                    _, nzcv = sub32(rget(parts[0]), rhs)
                    pc += 4
                elif mn == "b.hi":
                    pc = int(parts[0].lstrip("#"), 0) if (nzcv[2] and not nzcv[1]) else (pc + 4)
                elif mn == "b.eq":
                    pc = int(parts[0].lstrip("#"), 0) if nzcv[1] else (pc + 4)
                elif mn == "b.ne":
                    pc = int(parts[0].lstrip("#"), 0) if not nzcv[1] else (pc + 4)
                elif mn == "tbnz":
                    bit = int(parts[1].lstrip("#"), 0)
                    pc = int(parts[2].lstrip("#"), 0) if ((rget(parts[0]) >> bit) & 1) else (pc + 4)
                elif mn == "bl":
                    self.assertEqual(regs["sp"] & 0xf, 0)
                    regs[30] = pc + 4
                    pc = int(parts[0].lstrip("#"), 0)
                elif mn == "b":
                    pc = int(parts[0].lstrip("#"), 0)
                elif mn == "ret":
                    pc = regs[30]
                else:
                    self.fail(f"unexpected YUV helper insn: {mn} {op}")
            self.fail("YUV simulation exceeded step budget")

        for yuv_fmt in (0x7fa30c00, 0x7fa30c01, 0x7fa30c03, 0x7fa30c04, 0x7fa30c06,
                        0x7fa30c07, 0x7fa30c09, 0x7fa30c0a, 0x113, 0x114, 0x116, 0x124):
            dest, out_regs = eval_format(yuv_fmt)
            self.assertEqual(dest, yuv_lock_va)
            self.assertEqual(out_regs[0], 0x2222000000000000)
            self.assertEqual(out_regs[1], 0x2222000000000001)
            self.assertEqual(out_regs["sp"], 0x7fffe000)

        for non_oem in (0x7fa30c02, 0x7fa30c05, 0x7fa30c08, 0x115, 0x1):
            dest, out_regs = eval_format(non_oem, aosp_is_yuv=False)
            self.assertEqual(dest, rgb_lock_va)
            self.assertEqual(out_regs[0], 0x2222000000000000)
            self.assertEqual(out_regs[1], 0x2222000000000001)

        dest, _ = eval_format(0x23, aosp_is_yuv=True)
        self.assertEqual(dest, yuv_lock_va)


if __name__ == "__main__":
    unittest.main()
