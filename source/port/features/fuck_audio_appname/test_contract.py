#!/usr/bin/env python3
"""Host-side contract tests for semantic audio appname patching."""

from __future__ import annotations

import importlib.util
from dataclasses import fields
from pathlib import Path
import sys
import struct
import os
import tempfile
import unittest


MODULE_DIR = Path(__file__).resolve().parent
PATCHER_PATH = MODULE_DIR / "patch_audio_appname.py"
SPEC = importlib.util.spec_from_file_location("patch_audio_appname", PATCHER_PATH)
assert SPEC is not None and SPEC.loader is not None
PATCHER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PATCHER
SPEC.loader.exec_module(PATCHER)


class AudioAppnamePatchContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project_dir = Path(os.environ.get("AUDIO_TEST_PROJECT", str(MODULE_DIR.parents[2] / "project")))
        cls.library_dir = cls.project_dir / "system_ext/lib64"
        missing = [
            name for name in PATCHER.LIBRARIES if not (cls.library_dir / name).is_file()
        ]
        if missing:
            raise unittest.SkipTest(
                "current project libraries are unavailable: " + ", ".join(missing)
            )

    def _read(self, library_name: str) -> bytes:
        return (self.library_dir / library_name).read_bytes()

    def _original_fixture(self, library_name: str, spec: object) -> bytes:
        data = bytearray(self._read(library_name))
        inspection = PATCHER._locate_sites(data, spec, library_name)
        if inspection.state == "patched":
            for site in inspection.sites:
                data[site.offset : site.offset + 4] = PATCHER.BLR_X8
        self.assertEqual(PATCHER.inspect_data(bytes(data), spec), "original")
        return bytes(data)

    def test_contract_has_exact_eight_sites_and_no_file_allowlist(self) -> None:
        self.assertEqual(
            PATCHER.LIBRARIES["libaudiopolicymanagerimpl.so"].site_count, 3
        )
        self.assertEqual(
            PATCHER.LIBRARIES["libmiaudiopolicymanager.so"].site_count, 5
        )
        self.assertEqual(sum(spec.site_count for spec in PATCHER.LIBRARIES.values()), 8)
        self.assertEqual(
            tuple(field.name for field in fields(PATCHER.LibrarySpec)),
            ("filename", "functions"),
        )
        for spec in PATCHER.LIBRARIES.values():
            self.assertFalse(hasattr(spec, "size"))

    def test_patch_changes_only_eight_declared_instructions_and_is_idempotent(self) -> None:
        for library_name, spec in PATCHER.LIBRARIES.items():
            with self.subTest(library=library_name), tempfile.TemporaryDirectory() as temp:
                staged = Path(temp) / library_name
                staged.write_bytes(self._original_fixture(library_name, spec))
                before = staged.read_bytes()
                original_inspection = PATCHER.inspect_file(staged, spec)
                self.assertEqual(original_inspection.state, "original")
                original_sites = {site.offset for site in original_inspection.sites}
                self.assertEqual(len(original_sites), spec.site_count)

                PATCHER.patch_file(staged, spec)
                after = staged.read_bytes()
                patched_inspection = PATCHER.inspect_file(staged, spec)
                self.assertEqual(patched_inspection.state, "patched")
                self.assertEqual(
                    {site.offset for site in patched_inspection.sites}, original_sites
                )
                changed_indexes = {
                    index for index, (old, new) in enumerate(zip(before, after)) if old != new
                }
                expected_indexes = {
                    index
                    for offset in original_sites
                    for index in range(offset, offset + len(PATCHER.ARM64_NOP))
                }
                self.assertEqual(changed_indexes, expected_indexes)
                first_patched = after
                PATCHER.patch_file(staged, spec)
                self.assertEqual(staged.read_bytes(), first_patched)

    def test_appended_nonsemantic_tail_and_length_change_are_allowed(self) -> None:
        for library_name, spec in PATCHER.LIBRARIES.items():
            with self.subTest(library=library_name), tempfile.TemporaryDirectory() as temp:
                staged = Path(temp) / library_name
                original = self._original_fixture(library_name, spec)
                # Bytes beyond the last PT_LOAD/section data do not participate
                # in any semantic anchor; their presence must not become a
                # hidden file-size allow-list.
                staged.write_bytes(original + b"contract-tail-padding")
                before = staged.read_bytes()
                inspection = PATCHER.inspect_file(staged, spec)
                self.assertEqual(inspection.state, "original")
                offsets = {site.offset for site in inspection.sites}
                PATCHER.patch_file(staged, spec)
                after = staged.read_bytes()
                self.assertEqual(PATCHER.inspect_file(staged, spec).state, "patched")
                self.assertEqual(after[len(original) :], before[len(original) :])
                changed_indexes = {
                    index for index, (old, new) in enumerate(zip(before, after)) if old != new
                }
                self.assertEqual(
                    changed_indexes,
                    {
                        index
                        for offset in offsets
                        for index in range(offset, offset + len(PATCHER.ARM64_NOP))
                    },
                )

    def test_mixed_state_is_rejected_without_writing(self) -> None:
        for library_name, spec in PATCHER.LIBRARIES.items():
            with self.subTest(library=library_name), tempfile.TemporaryDirectory() as temp:
                staged = Path(temp) / library_name
                staged.write_bytes(self._original_fixture(library_name, spec))
                inspection = PATCHER.inspect_file(staged, spec)
                data = bytearray(staged.read_bytes())
                data[inspection.sites[0].offset : inspection.sites[0].offset + 4] = PATCHER.ARM64_NOP
                staged.write_bytes(data)
                before = staged.read_bytes()
                with self.assertRaises(PATCHER.PatchError):
                    PATCHER.patch_file(staged, spec)
                self.assertEqual(staged.read_bytes(), before)

    def test_unknown_call_instruction_is_rejected_without_writing(self) -> None:
        for library_name, spec in PATCHER.LIBRARIES.items():
            with self.subTest(library=library_name), tempfile.TemporaryDirectory() as temp:
                staged = Path(temp) / library_name
                staged.write_bytes(self._original_fixture(library_name, spec))
                inspection = PATCHER.inspect_file(staged, spec)
                data = bytearray(staged.read_bytes())
                data[inspection.sites[0].offset : inspection.sites[0].offset + 4] = b"\0\0\0\0"
                staged.write_bytes(data)
                before = staged.read_bytes()
                with self.assertRaises(PATCHER.PatchError):
                    PATCHER.patch_file(staged, spec)
                self.assertEqual(staged.read_bytes(), before)

    def test_real_parameter_keys_and_call_targets_are_required(self):
        for library_name, spec in PATCHER.LIBRARIES.items():
            original = self._original_fixture(library_name, spec)
            for key in (b"appname", b"dynamic_audio_usecase_pkg"):
                if key not in original:
                    continue
                # Leave an unrelated copy of the real key in the ELF tail;
                # mere presence cannot justify the modified call parameter.
                mutated = original.replace(key, b"z" * len(key)) + key + b"=unrelated\0"
                with self.subTest(library=library_name, key=key), self.assertRaises(PATCHER.PatchError):
                    PATCHER.inspect_data(mutated, spec)
            mutated = original.replace(b"_ZN7android7String8C1EPKc", b"_ZN7android7String8Z1EPKc")
            with self.subTest(library=library_name, change="constructor-symbol"), self.assertRaises(PATCHER.PatchError):
                PATCHER.inspect_data(mutated, spec)

    def test_wrong_architecture_is_rejected(self) -> None:
        for library_name, spec in PATCHER.LIBRARIES.items():
            with self.subTest(library=library_name), tempfile.TemporaryDirectory() as temp:
                staged = Path(temp) / library_name
                data = bytearray(self._original_fixture(library_name, spec))
                data[18:20] = (62).to_bytes(2, "little")  # EM_X86_64.
                staged.write_bytes(data)
                with self.assertRaises(PATCHER.PatchError):
                    PATCHER.inspect_file(staged, spec)

def fixture(spec, prefix=0, rename=False, stack_shift=0):
    """Independent ELF with real String8 relocation and parameter construction."""
    text = bytearray(b"\0" * prefix)
    symbols, sites, calls = [], [], []
    mapping = {8: 10, 9: 11, 19: 21, 20: 22, 22: 24, 25: 27}
    rodata = b"appname=+fixture\0dynamic_audio_usecase_pkg=fixture\0"
    def instruction(value):
        word = int.from_bytes(value, "little")
        decoded = PATCHER._decode_anchor(value)
        if rename:
            shifts = (0, 16) if decoded[0] == "mov" else (0, 5)
            for shift in shifts:
                reg = (word >> shift) & 31
                word = (word & ~(31 << shift)) | (mapping.get(reg, reg) << shift)
        if stack_shift and decoded[0] in ("add", "sub") and decoded[2][1] in (29, 31):
            word += stack_shift << 10
        return word.to_bytes(4, "little")
    for function in spec.functions:
        start = len(text)
        for pattern in function.patterns:
            for _ in range(pattern.count):
                # The source literal is connected to the same stack object
                # passed as X2, through a real String8 C-string constructor.
                address = 0x20000 + (len(b"appname=+fixture\0") if pattern.name == "app-output-primary" else 0)
                pc = 0x8000 + len(text)
                immediate = (address - pc) & 0x1fffff
                text += struct.pack("<I", 0x10000001 | ((immediate & 3) << 29) | ((immediate >> 2) << 5))
                parameter = next(value for value in pattern.before if PATCHER._decode_anchor(value)[0] in ("add", "sub")
                                 and PATCHER._decode_anchor(value)[2][0] == 2)
                constructor = int.from_bytes(instruction(parameter), "little") & ~31
                text += struct.pack("<I", constructor)
                calls.append(len(text));text += b"\0" * 4
                text += b"".join(instruction(value) for value in pattern.before)
                sites.append(0x1000 + len(text))
                text += (0xD63F0000 | ((10 if rename else 8) << 5)).to_bytes(4, "little")
                text += b"".join(instruction(value) for value in pattern.after)
                text += PATCHER.ARM64_NOP * 2
        text += struct.pack("<I", 0xD65F03C0)
        symbols.append((function.symbol, 0x8000 + start, len(text) - start))
        text += PATCHER.ARM64_NOP * 4
    plt_offset = len(text)
    plt_va = 0x8000 + plt_offset
    got = 0x21000
    delta = (got - (plt_va & ~4095)) >> 12
    text += struct.pack("<IIII", 0x90000010 | ((delta & 3) << 29) | (((delta >> 2) & 0x7ffff) << 5),
                        0xF9400211, 0x91000210, 0xD61F0220)
    for call in calls:
        pc = 0x8000 + call
        struct.pack_into("<I", text, call, 0x94000000 | (((plt_va - pc) // 4) & 0x3ffffff))
    strings, symtab = bytearray(b"\0"), bytearray(b"\0" * 24)
    for name, value, size in symbols:
        index = len(strings);strings += name.encode() + b"\0"
        symtab += struct.pack("<IBBHQQ", index, 0x12, 0, 1, value, size)
    ctor_index = len(symbols) + 1
    index = len(strings);strings += b"_ZN7android7String8C1EPKc\0"
    symtab += struct.pack("<IBBHQQ", index, 0x12, 0, 0, 0, 0)
    data = bytearray(0x1000) + text
    while len(data) % 0x1000: data += b"\0"
    ro_offset = len(data);data += rodata
    string_offset = len(data);data += strings
    while len(data) % 8: data += b"\0"
    sym_offset = len(data);data += symtab
    rela_offset = len(data);data += struct.pack("<QQq", got, ctor_index << 32 | 1026, 0)
    names_offset = len(data);data += b"\0.plt\0.shstrtab\0"
    section_offset = len(data)
    sections = [
        (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        (0, 1, 6, 0x8000, 0x1000, plt_offset, 0, 0, 4, 0),
        (0, 3, 0, 0, string_offset, len(strings), 0, 0, 1, 0),
        (0, 11, 0, 0, sym_offset, len(symtab), 2, 1, 8, 24),
        (1, 1, 6, plt_va, 0x1000 + plt_offset, 16, 0, 0, 4, 0),
        (0, 4, 0, 0, rela_offset, 24, 3, 0, 8, 24),
        (0, 1, 2, 0x20000, ro_offset, len(rodata), 0, 0, 1, 0),
        (6, 3, 0, 0, names_offset, 16, 0, 0, 1, 0),
    ]
    for section in sections: data += struct.pack("<IIQQQQIIQQ", *section)
    ident = b"\x7fELF" + bytes([2, 1, 1]) + bytes(9)
    struct.pack_into("<16sHHIQQQIHHHHHH", data, 0, ident, 3, 183, 1, 0, 64, section_offset, 0, 64, 56, 2, 64, 8, 7)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0x1000, 0x8000, 0x8000, len(text), len(text), 0x1000)
    struct.pack_into("<IIQQQQQQ", data, 120, 1, 4, ro_offset, 0x20000, 0x20000, len(rodata), len(rodata), 0x1000)
    return data, sites


class PortableLayoutTests(unittest.TestCase):
    def test_moved_functions_registers_and_stack(self):
        for spec in PATCHER.LIBRARIES.values():
            for prefix, rename, shift in [(0, False, 0), (0x240, False, 0), (0x380, True, 16)]:
                with self.subTest(library=spec.filename, prefix=prefix, rename=rename):
                    data, sites = fixture(spec, prefix, rename, shift)
                    inspection = PATCHER._locate_sites(data, spec, spec.filename)
                    self.assertEqual([s.offset for s in inspection.sites], sites)
                    self.assertEqual(inspection.state, "original")
                    for offset in sites: data[offset:offset + 4] = PATCHER.ARM64_NOP
                    self.assertEqual(PATCHER.inspect_data(data, spec), "patched")

    def test_wrong_call_register_and_slot_rejected(self):
        spec = next(iter(PATCHER.LIBRARIES.values()))
        for change in ("call", "slot", "opcode", "parameter"):
            data, sites = fixture(spec, rename=True, stack_shift=16)
            offset = sites[0]
            if change == "call": data[offset:offset + 4] = (0xD63F0000 | (12 << 5)).to_bytes(4, "little")
            elif change == "slot":
                word = int.from_bytes(data[offset - 4:offset], "little") + (1 << 10)
                data[offset - 4:offset] = word.to_bytes(4, "little")
            elif change == "opcode": data[offset:offset + 4] = b"\0" * 4
            else:
                # MOV x0 is an ABI argument, not a freely renameable temporary.
                word = int.from_bytes(data[offset - 20:offset - 16], "little")
                data[offset - 20:offset - 16] = ((word & ~31) | 4).to_bytes(4, "little")
            with self.subTest(change=change), self.assertRaises(PATCHER.PatchError):
                PATCHER.inspect_data(data, spec)

    def test_string_presence_without_argument_flow_is_rejected(self):
        spec = next(iter(PATCHER.LIBRARIES.values()))
        original, sites = fixture(spec)
        for change in ("literal", "destination", "call", "architecture", "stack-write"):
            data = bytearray(original)
            first = data.find(b"dynamic_audio_usecase_pkg=fixture")
            if change == "literal":
                data[first:first + 23] = b"x" * 23
                data += b"dynamic_audio_usecase_pkg=unrelated\0"
            elif change == "destination":
                # Constructor writes a different stack slot from the X2
                # object. Everything in the local virtual-call anchor stays.
                offset = 0x1004
                word = int.from_bytes(data[offset:offset + 4], "little")
                struct.pack_into("<I", data, offset, word + (8 << 10))
            elif change == "call":
                struct.pack_into("<I", data, 0x1008, 0xD503201F)
            elif change == "stack-write":
                # Replace the first vtable load with a write into the already
                # constructed String8. Test the provenance stage independently
                # so the local opcode guard cannot mask this failure.
                parameter = PATCHER._decode_anchor(spec.functions[0].patterns[0].before[2])
                sign = -1 if parameter[0] == "sub" else 1
                obj = ("stack", parameter[2][1], sign * parameter[3])
                word = 0xF80003A0 | ((obj[2] & 511) << 12)
                struct.pack_into("<I", data, 0x100c, word)
                loads, symbols = PATCHER._parse_elf(data, spec.filename)
                symbol = PATCHER._find_function_symbol(symbols, spec.functions[0].symbol, spec.filename)
                located = [PATCHER.LocatedSite(spec.functions[0].patterns[0].name, sites[0], "original")]
                with self.assertRaises(PATCHER.PatchError):
                    PATCHER._parameter_sources(data, loads, symbol, located, PATCHER._string_call_targets(data))
                continue
            else:
                struct.pack_into("<H", data, 18, 62)
            with self.subTest(change=change), self.assertRaises(PATCHER.PatchError):
                PATCHER.inspect_data(data, spec)

    def test_symbol_function_boundary_and_duplicate_symbol_rejected(self):
        spec = next(iter(PATCHER.LIBRARIES.values()))
        data, _ = fixture(spec)
        header = struct.unpack_from("<16sHHIQQQIHHHHHH", data)
        symtab = struct.unpack_from("<IIQQQQIIQQ", data, header[6] + 3 * 64)[4]
        # A function ending at its call may not scan into the next function.
        struct.pack_into("<Q", data, symtab + 24 + 16, 24)
        with self.assertRaises(PATCHER.PatchError): PATCHER.inspect_data(data, spec)
        with self.assertRaises(PATCHER.PatchError):
            PATCHER._find_function_symbol((PATCHER.FunctionSymbol("f", 1, 4),
                                           PATCHER.FunctionSymbol("f", 9, 4)), "f", "fixture")
        with self.assertRaises(PATCHER.PatchError):
            PATCHER._executable_range_for_address((
                PATCHER.ProgramLoad(0, 100, 0, 100, 1),
                PATCHER.ProgramLoad(200, 100, 0, 100, 1)), 4, 4)


if __name__ == "__main__":
    unittest.main()
