#!/usr/bin/env python3
"""Safely disable the private appname setParameters calls in two ARM64 ELFs.

The patch intentionally has no release-wide file digest or file-size allow-list.
Every input is checked as an ELF64/AArch64 object and call sites are located by
exported function symbols plus instruction-level semantic anchors. Harmless
layout shifts are therefore allowed, while an ambiguous OTA is rejected.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import os
import stat
import struct
import sys


BLR_X8 = bytes.fromhex("00 01 3f d6")
ARM64_NOP = bytes.fromhex("1f 20 03 d5")

PT_LOAD = 1
PF_X = 1
SHT_SYMTAB = 2
SHT_DYNSYM = 11
STT_FUNC = 2


class PatchError(ValueError):
    """An input is not an unambiguous supported library state."""


@dataclass(frozen=True)
class PatternContract:
    name: str
    before: tuple[bytes, ...]
    after: tuple[bytes, ...]
    count: int


@dataclass(frozen=True)
class FunctionContract:
    symbol: str
    patterns: tuple[PatternContract, ...]


@dataclass(frozen=True)
class LibrarySpec:
    filename: str
    functions: tuple[FunctionContract, ...]

    @property
    def site_count(self) -> int:
        return sum(
            pattern.count
            for function in self.functions
            for pattern in function.patterns
        )


@dataclass(frozen=True)
class ProgramLoad:
    file_offset: int
    file_size: int
    virtual_address: int
    virtual_size: int
    flags: int

    @property
    def executable(self) -> bool:
        return bool(self.flags & PF_X)


@dataclass(frozen=True)
class FunctionSymbol:
    name: str
    value: int
    size: int


@dataclass(frozen=True)
class LocatedSite:
    pattern_name: str
    offset: int
    state: str


@dataclass(frozen=True)
class Inspection:
    state: str
    sites: tuple[LocatedSite, ...]


def _instruction(hex_word: str) -> bytes:
    if len(hex_word) != 8:
        raise AssertionError(f"not an AArch64 instruction: {hex_word}")
    try:
        return int(hex_word, 16).to_bytes(4, "little")
    except ValueError as exc:
        raise AssertionError(f"not an AArch64 instruction: {hex_word}") from exc


def _pattern(name: str, before: str, after: str, count: int) -> PatternContract:
    before_words = tuple(_instruction(word) for word in before.split())
    after_words = tuple(_instruction(word) for word in after.split())
    if not before_words or not after_words or count <= 0:
        raise AssertionError(f"invalid pattern contract: {name}")
    return PatternContract(name, before_words, after_words, count)


# These anchors encode the C++ call operation instead of a release-wide file
# digest: load the stream object's vtable, fetch release slot 0x68 (setParameters),
# invoke it, then continue with the adjacent String object. Each match is also
# constrained to its exported function's symbol range and executable PT_LOAD.
LIBRARIES = {
    "libaudiopolicymanagerimpl.so": LibrarySpec(
        filename="libaudiopolicymanagerimpl.so",
        functions=(
            FunctionContract(
                symbol=(
                    "_ZN7android22AudioPolicyManagerImpl19setAppNameParameterERKNS_2spINS_21TrackClientDescriptorEEEPNS_26AudioPolicyClientInterfaceERKNS1_INS_23SwAudioOutputDescriptorEEEb"
                ),
                patterns=(
                    _pattern(
                        "app-output-primary",
                        "f9400328 aa1903e0 d10083a2 2a1f03e1 2a1f03e3 f9403508",
                        "d100a3a0",
                        1,
                    ),
                    _pattern(
                        "app-output-secondary",
                        "f94002c8 f9400329 aa1903e0 d10083a2 2a1f03e3 b940e101 f9403528",
                        "d10083a0",
                        1,
                    ),
                ),
            ),
            FunctionContract(
                symbol=(
                    "_ZN7android22AudioPolicyManagerImpl28setParametersForSystemClientENS_2spINS_22RecordClientDescriptorEEEPNS_26AudioPolicyClientInterfaceEib"
                ),
                patterns=(
                    _pattern(
                        "system-client-output",
                        "f9400288 910063a2 aa1403e0 2a1303e1 2a1f03e3 f9403508",
                        "910063a0",
                        1,
                    ),
                ),
            ),
        ),
    ),
    "libmiaudiopolicymanager.so": LibrarySpec(
        filename="libmiaudiopolicymanager.so",
        functions=(
            FunctionContract(
                symbol="_ZN7android20MiAudioPolicyManager10startInputEi",
                patterns=(
                    _pattern(
                        "input-start-primary",
                        "f94002c8 910023e2 aa1603e0 2a1303e1 2a1f03e3 f9403508",
                        "910023e0",
                        1,
                    ),
                    _pattern(
                        "input-start-secondary",
                        "f9404280 910043e2 2a1303e1 2a1f03e3 f9400008 f9403508",
                        "910043e0",
                        2,
                    ),
                ),
            ),
            FunctionContract(
                symbol="_ZN7android20MiAudioPolicyManager9stopInputEi",
                patterns=(
                    _pattern(
                        "input-stop",
                        "f9404260 910063e2 2a1403e1 2a1f03e3 f9400008 f9403508",
                        "910063e0",
                        2,
                    ),
                ),
            ),
        ),
    ),
}


def _read_struct(
    fmt: str, data: bytes, offset: int, description: str
) -> tuple[int, ...]:
    size = struct.calcsize(fmt)
    if offset < 0 or offset + size > len(data):
        raise PatchError(f"truncated ELF {description}")
    return struct.unpack_from(fmt, data, offset)


def _parse_elf(
    data: bytes, filename: str
) -> tuple[tuple[ProgramLoad, ...], tuple[FunctionSymbol, ...]]:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise PatchError(f"{filename}: not an ELF file")
    if data[4] != 2 or data[5] != 1:
        raise PatchError(f"{filename}: expected ELF64 little-endian")

    (
        _ident,
        elf_type,
        machine,
        _version,
        _entry,
        program_offset,
        section_offset,
        _flags,
        header_size,
        program_size,
        program_count,
        section_size,
        section_count,
        section_string_index,
    ) = _read_struct("<16sHHIQQQIHHHHHH", data, 0, "header")
    if elf_type != 3 or machine != 183:
        raise PatchError(f"{filename}: expected an AArch64 shared object")
    if header_size != 64 or program_size != 56 or section_size != 64:
        raise PatchError(f"{filename}: unsupported ELF header layout")
    if program_count == 0 or program_offset + program_count * program_size > len(data):
        raise PatchError(f"{filename}: invalid program-header table")

    loads: list[ProgramLoad] = []
    for index in range(program_count):
        (
            segment_type,
            flags,
            file_offset,
            virtual_address,
            _physical_address,
            file_size,
            virtual_size,
            _align,
        ) = _read_struct(
            "<IIQQQQQQ",
            data,
            program_offset + index * program_size,
            f"program header {index}",
        )
        if segment_type != PT_LOAD:
            continue
        if file_offset + file_size > len(data) or file_size > virtual_size:
            raise PatchError(f"{filename}: invalid PT_LOAD bounds")
        loads.append(
            ProgramLoad(file_offset, file_size, virtual_address, virtual_size, flags)
        )
    if not any(load.executable and load.file_size for load in loads):
        raise PatchError(f"{filename}: no executable PT_LOAD segment")

    if section_count == 0:
        raise PatchError(
            f"{filename}: missing section table needed for semantic symbols"
        )
    if section_offset + section_count * section_size > len(data):
        raise PatchError(f"{filename}: invalid section-header table")
    if section_string_index >= section_count:
        raise PatchError(f"{filename}: invalid section-name string-table index")

    sections: list[tuple[int, ...]] = []
    for index in range(section_count):
        sections.append(
            _read_struct(
                "<IIQQQQIIQQ",
                data,
                section_offset + index * section_size,
                f"section header {index}",
            )
        )

    def section_bytes(index: int) -> bytes:
        (
            _name,
            _kind,
            _flags,
            _address,
            offset,
            size,
            _link,
            _info,
            _align,
            _entry_size,
        ) = sections[index]
        if offset + size > len(data):
            raise PatchError(f"{filename}: section {index} exceeds file bounds")
        return data[offset : offset + size]

    # Reading the shstrtab as well catches a corrupt section-name reference even
    # though symbol matching below only needs each symbol table's linked strtab.
    section_bytes(section_string_index)

    def string_at(table: bytes, index: int) -> str:
        if index < 0 or index >= len(table):
            return ""
        end = table.find(b"\0", index)
        if end < 0:
            return ""
        return table[index:end].decode("utf-8", errors="replace")

    symbols: list[FunctionSymbol] = []
    for index, section in enumerate(sections):
        (
            _name,
            kind,
            _flags,
            _address,
            _offset,
            size,
            link,
            _info,
            _align,
            entry_size,
        ) = section
        if kind not in (SHT_SYMTAB, SHT_DYNSYM):
            continue
        if entry_size != 24 or size % entry_size != 0 or link >= section_count:
            raise PatchError(
                f"{filename}: invalid symbol-table layout at section {index}"
            )
        string_table = section_bytes(link)
        symbol_data = section_bytes(index)
        for symbol_offset in range(0, len(symbol_data), entry_size):
            name_index, info, _other, symbol_section, value, symbol_size = _read_struct(
                "<IBBHQQ", symbol_data, symbol_offset, "symbol entry"
            )
            if (info & 0xF) != STT_FUNC or symbol_section == 0:
                continue
            name = string_at(string_table, name_index)
            if name:
                symbols.append(FunctionSymbol(name, value, symbol_size))
    # A binary may retain both .dynsym and .symtab. Identical records are one
    # semantic symbol, while same-name records with different ranges remain
    # deliberately ambiguous and are rejected by _find_function_symbol.
    unique_symbols = tuple(dict.fromkeys(symbols))
    return tuple(loads), unique_symbols


def _executable_range_for_address(
    loads: tuple[ProgramLoad, ...], address: int, size: int
) -> tuple[int, int] | None:
    if size <= 0:
        return None
    ranges = []
    for load in loads:
        if load.executable and load.virtual_address <= address and address + size <= load.virtual_address + load.file_size:
            start = load.file_offset + address - load.virtual_address
            ranges.append((start, start + size))
    if len(ranges) > 1:
        raise PatchError("ambiguous executable PT_LOAD mapping")
    return ranges[0] if ranges else None


def _find_function_symbol(
    symbols: tuple[FunctionSymbol, ...], symbol_name: str, filename: str
) -> FunctionSymbol:
    matches = [symbol for symbol in symbols if symbol.name == symbol_name]
    if len(matches) != 1:
        raise PatchError(
            f"{filename}: semantic function anchor is missing or ambiguous: "
            f"{symbol_name}"
        )
    if matches[0].size <= 0:
        raise PatchError(
            f"{filename}: function anchor has no safe range: {symbol_name}"
        )
    return matches[0]


def _decode_anchor(instruction: bytes) -> tuple[str, int, tuple[int, ...], int]:
    """Decode only operations used to prepare the verified virtual call.

    Registers are compared by data-flow identity, not by their encoded number.
    ABI argument registers, SP/FP and zero registers remain fixed. The virtual
    interface slot is intentionally fixed: changing its ABI needs new evidence.
    """
    word = int.from_bytes(instruction, "little")
    kind = word & 0xFFC00000
    if kind in (0xF9400000, 0xB9400000):
        width = 64 if kind == 0xF9400000 else 32
        return "ldr", width, (word & 31, (word >> 5) & 31), ((word >> 10) & 4095) * (width // 8)
    kind = word & 0xFFE0FFE0
    if kind in (0xAA0003E0, 0x2A0003E0):
        return "mov", 64 if kind == 0xAA0003E0 else 32, (word & 31, (word >> 16) & 31), 0
    kind = word & 0xFF800000
    if kind in (0x91000000, 0xD1000000):
        immediate = ((word >> 10) & 4095) << (12 if word & (1 << 22) else 0)
        return "add" if kind == 0x91000000 else "sub", 64, (word & 31, (word >> 5) & 31), immediate
    raise PatchError("unsupported instruction in virtual-call anchor")


def _matches_at(
    data: bytes,
    offset: int,
    before: tuple[bytes, ...],
    after: tuple[bytes, ...],
    target: bytes,
) -> bool:
    before_start = offset - len(before) * 4
    after_start = offset + 4
    if before_start < 0 or after_start + len(after) * 4 > len(data):
        return False
    actual_call = data[offset:offset + 4]
    if target == ARM64_NOP and actual_call != ARM64_NOP:
        return False
    if target == BLR_X8 and int.from_bytes(actual_call, "little") & 0xFFFFFC1F != 0xD63F0000:
        return False
    registers: dict[int, int] = {}
    stack_slots: dict[tuple[str, int, int], tuple[str, int, int]] = {}

    def bind(expected: int, actual: int) -> bool:
        if expected in (0, 1, 2, 3, 29, 31):
            return actual == expected
        if actual in (0, 1, 2, 3, 29, 31):
            return False
        if expected in registers:
            return registers[expected] == actual
        if actual in registers.values():
            return False
        registers[expected] = actual
        return True

    pairs = [(instruction, data[before_start + i * 4:before_start + i * 4 + 4])
             for i, instruction in enumerate(before)]
    pairs += [(instruction, data[after_start + i * 4:after_start + i * 4 + 4])
              for i, instruction in enumerate(after)]
    try:
        for expected_bytes, actual_bytes in pairs:
            expected = _decode_anchor(expected_bytes)
            actual = _decode_anchor(actual_bytes)
            if expected[:2] != actual[:2] or len(expected[2]) != len(actual[2]):
                return False
            if not all(bind(a, b) for a, b in zip(expected[2], actual[2])):
                return False
            if expected[0] in ("add", "sub") and expected[2][1] in (29, 31):
                slot = (expected[0], expected[2][1], expected[3])
                value = (actual[0], actual[2][1], actual[3])
                if slot in stack_slots and stack_slots[slot] != value:
                    return False
                if slot not in stack_slots and value in stack_slots.values():
                    return False
                stack_slots[slot] = value
            elif expected[3] != actual[3]:
                return False
    except PatchError:
        return False
    return actual_call == ARM64_NOP or bind(8, (int.from_bytes(actual_call, "little") >> 5) & 31)



def _string_call_targets(data: bytes) -> dict[int, str]:
    """Resolve String8 calls from relocation names and actual PLT instructions."""
    header = _read_struct("<16sHHIQQQIHHHHHH", data, 0, "header")
    sections = [_read_struct("<IIQQQQIIQQ", data, header[6] + i * header[11], "section")
                for i in range(header[12])]
    names = sections[header[13]]
    strings = data[names[4]:names[4] + names[5]]
    def name(index):
        end = strings.find(b"\0", index)
        return strings[index:end] if end >= 0 else b""
    plts = [row for row in sections if name(row[0]) == b".plt"]
    if len(plts) != 1:
        raise PatchError("missing or ambiguous PLT needed for String8 provenance")
    slots = {}
    for row in sections:
        if row[1] != 4:
            continue
        if row[9] != 24 or row[5] % 24 or row[6] >= len(sections):
            raise PatchError("unsupported String8 relocation table")
        symbols = sections[row[6]]
        if symbols[6] >= len(sections):
            raise PatchError("invalid relocation symbol strings")
        table = sections[symbols[6]]
        for off in range(row[4], row[4] + row[5], 24):
            target, info, _ = _read_struct("<QQq", data, off, "relocation")
            if info & 0xffffffff != 1026:
                continue
            index = info >> 32
            if index * 24 + 24 > symbols[5]:
                raise PatchError("invalid PLT symbol index")
            sym = _read_struct("<IBBHQQ", data, symbols[4] + index * 24, "PLT symbol")
            begin = table[4] + sym[0]
            end = data.find(b"\0", begin, table[4] + table[5])
            if end < 0:
                raise PatchError("invalid PLT symbol name")
            symbol = data[begin:end].decode("ascii", errors="replace")
            if target in slots:
                raise PatchError("ambiguous PLT relocation")
            slots[target] = symbol
    result = {}
    row = plts[0]
    for off in range(row[4], row[4] + row[5] - 15, 4):
        a, b, c, d = _read_struct("<IIII", data, off, "PLT instructions")
        if a & 0x9f00001f != 0x90000010 or b & 0xffc003ff != 0xf9400211:
            continue
        pc = row[3] + off - row[4]
        immediate = ((a >> 5) & 0x7ffff) << 2 | ((a >> 29) & 3)
        if immediate & (1 << 20): immediate -= 1 << 21
        page = (pc & ~4095) + (immediate << 12)
        target = page + ((b >> 10) & 4095) * 8
        if target not in slots:
            continue
        if c & 0xffc003ff != 0x91000210 or d != 0xd61f0220:
            raise PatchError("unsupported String8 PLT trampoline")
        if page + ((c >> 10) & 4095) != target:
            raise PatchError("PLT address mismatch")
        result[pc] = slots[target]
        if off >= row[4] + 4 and _read_struct("<I", data, off - 4, "PLT BTI")[0] == 0xD503245F:
            result[pc - 4] = slots[target]
    return result


def _parameter_sources(data, loads, symbol, sites, calls):
    """Conservatively propagate String8 prefixes through this function's CFG.

    Track actual ADR/ADRP literals, stack objects, constructors, append/setTo and
    copies into X2. Unknown paths stay unknown; mere string presence is irrelevant.
    Only the reviewed ARM64 operation subset is accepted as evidence.
    """
    start, end = _executable_range_for_address(loads, symbol.value, symbol.size)
    wanted = {site.offset for site in sites}
    unknown = frozenset({None})
    empty = frozenset({b""})
    states = {}
    queue = []
    # Track FP/SP address arithmetic from the current prologue; no release
    # stack displacement is used as an object identity.
    initial = [None] * 31 + [("stack", 31, 0)]
    initial[29] = ("stack", 29, 0)

    def push(off, regs, objects):
        if not start <= off < end or off % 4:
            raise PatchError("unsupported parameter control-flow edge")
        state = (tuple(regs), objects)
        previous = states.get(off)
        if previous is not None:
            merged_regs = tuple(a if a == b else None for a, b in zip(previous[0], regs))
            merged_objects = {key: previous[1].get(key, unknown) | objects.get(key, unknown)
                              for key in previous[1].keys() | objects.keys()}
            state = (merged_regs, merged_objects)
            if state == previous:
                return
        states[off] = state
        queue.append(off)

    def literal(value):
        if not value or value[0] != "literal":
            return unknown
        address = value[1]
        hits = [load for load in loads if not load.executable and
                load.virtual_address <= address < load.virtual_address + load.file_size]
        if len(hits) != 1:
            return unknown
        load = hits[0]
        off = load.file_offset + address - load.virtual_address
        stop = data.find(b"\0", off, min(off + 512, load.file_offset + load.file_size))
        if stop < 0:
            return unknown
        return frozenset({bytes(data[off:stop])})

    def content(objects, pointer):
        return objects.get(pointer, unknown) if pointer and pointer[0] == "stack" else unknown

    def append_prefix(left, right):
        result = set()
        for a in left:
            for b in right:
                # Once the parameter key is fixed, later package/value appends
                # cannot change it. Unknown leading data cannot prove a key.
                if a is not None and b"=" in a:
                    result.add(a)
                elif a is not None and b is not None:
                    result.add(a + b if len(a) + len(b) <= 512 else None)
                else:
                    result.add(None)
        return frozenset(result)

    def sign(value, bits):
        return value - (1 << bits) if value & (1 << (bits - 1)) else value

    push(start, initial, {})
    steps = 0
    while queue:
        off = queue.pop(0)
        regs, old_objects = states[off]
        regs, objects = list(regs), dict(old_objects)
        word = int.from_bytes(data[off:off + 4], "little")
        pc = symbol.value + off - start
        successors = [off + 4] if off + 4 < end else []
        if word & 0x7c000000 == 0x14000000:
            target = off + sign(word & 0x3ffffff, 26) * 4
            if word & 0x80000000:  # BL
                target_va = pc + sign(word & 0x3ffffff, 26) * 4
                name = calls.get(target_va, "")
                this = regs[0]
                if name.startswith("_ZN7android7String8") and this is not None and this[0] == "stack":
                    if name in ("_ZN7android7String8C1EPKc", "_ZN7android7String85setToEPKc"):
                        objects[this] = (content(objects, regs[1]) if regs[1] and regs[1][0] == "stack" and regs[1][1] == -1 else literal(regs[1]))
                    elif name == "_ZN7android7String8C1Ev":
                        objects[this] = empty
                    elif name in ("_ZN7android7String8C1ERKS0_", "_ZN7android7String85setToERKS0_"):
                        objects[this] = content(objects, regs[1])
                    elif name == "_ZN7android7String86appendEPKc":
                        objects[this] = append_prefix(content(objects, this), content(objects, regs[1]) if regs[1] and regs[1][0] == "stack" and regs[1][1] == -1 else literal(regs[1]))
                    elif name == "_ZN7android7String86appendERKS0_":
                        objects[this] = append_prefix(content(objects, this), content(objects, regs[1]))
                    elif name == "_ZN7android7String8D1Ev":
                        objects.pop(this, None)
                    else:
                        objects[this] = unknown
                else:
                    # Unknown calls receiving an object as this or as an ABI
                    # return-storage pointer cannot preserve proven contents.
                    for pointer in (this, regs[8]):
                        if pointer and pointer[0] == "stack":
                            objects[pointer] = unknown
                regs[:19] = [None] * 19
            else:
                successors = [target] if start <= target < end else []
        elif word & 0xff000010 == 0x54000000 or word & 0x7e000000 == 0x34000000:
            successors.append(off + sign((word >> 5) & 0x7ffff, 19) * 4)
        elif word & 0x7e000000 == 0x36000000:
            successors.append(off + sign((word >> 5) & 0x3fff, 14) * 4)
        elif word & 0xfffffc1f in (0xd65f0000, 0xd61f0000):
            successors = []
        elif word & 0xfffffc1f == 0xd63f0000:
            # The private virtual call consumes X2 but cannot mutate String8.
            if off not in wanted and regs[0] and regs[0][0] == "stack":
                objects[regs[0]] = unknown
            regs[:19] = [None] * 19
        elif word & 0x1f000000 == 0x10000000:  # ADR / ADRP
            value = sign(((word >> 5) & 0x7ffff) << 2 | ((word >> 29) & 3), 21)
            address = (pc & ~4095) + (value << 12) if word & 0x80000000 else pc + value
            regs[word & 31] = ("literal", address)
        elif word & 0xff800000 in (0x91000000, 0xd1000000):
            dst, source = word & 31, (word >> 5) & 31
            immediate = ((word >> 10) & 4095) << (12 if word & (1 << 22) else 0)
            if word & 0xff800000 == 0xd1000000: immediate = -immediate
            base = regs[source]
            regs[dst] = ((base[0], base[1], base[2] + immediate) if base and base[0] == "stack"
                         else ("literal", base[1] + immediate) if base and base[0] == "literal" else None)
        elif word & 0xffe0ffe0 == 0xaa0003e0:  # MOV Xd, Xm
            dst = word & 31
            if dst not in (29, 31): regs[dst] = regs[(word >> 16) & 31]
        elif word & 0xffe00c00 == 0x9a800000:  # CSEL pointers
            left, right = regs[(word >> 5) & 31], regs[(word >> 16) & 31]
            dst = word & 31
            if left == right:
                regs[dst] = left
            elif left and right and left[0] == right[0] == "literal":
                # Both actual literals must be read; store their alternative
                # prefix through a synthetic stack-like value.
                pointer = ("stack", -1, pc)
                objects[pointer] = literal(left) | literal(right)
                regs[dst] = pointer
            else:
                regs[dst] = None
        else:
            # Stores and compares do not redefine a pointer register. For all
            # other unknown operations discard the destination conservatively.
            is_store = ((word & 0x3b000000) == 0x39000000 and not word & (1 << 22)
                        or (word & 0x3b200000) == 0x38000000 and not word & (1 << 22)
                        or (word & 0x3a000000) == 0x28000000 and not word & (1 << 22))
            if is_store:
                base = regs[(word >> 5) & 31]
                if base and base[0] == "stack":
                    displacement = None
                    if word & 0x3b000000 == 0x39000000:
                        displacement = ((word >> 10) & 4095) * (1 << (word >> 30))
                    elif word & 0x3b200000 == 0x38000000:
                        displacement = sign((word >> 12) & 511, 9)
                    elif word & 0x3a000000 == 0x28000000:
                        displacement = sign((word >> 15) & 127, 7) * (8 if word & 0x80000000 else 4)
                    for pointer in list(objects):
                        if pointer[:2] == base[:2] and (displacement is None or
                                pointer[2] - 16 < base[2] + displacement < pointer[2] + 8):
                            objects[pointer] = unknown
            hint = word & 0xfffff01f == 0xd503201f
            dst = word & 31
            if not is_store and not hint and dst not in (29, 31):
                regs[dst] = None
        for successor in dict.fromkeys(successors):
            push(successor, regs, objects)
        steps += 1
        if steps > symbol.size * 16:
            raise PatchError("parameter provenance did not converge")
    for site in sites:
        prefixes = content(states[site.offset][1], states[site.offset][0][2]) if site.offset in states else unknown
        allowed = b"dynamic_audio_usecase_pkg" if site.pattern_name == "app-output-primary" else b"appname"
        if not prefixes or any(value is None or value.split(b"=", 1)[0] != allowed or b"=" not in value
                               for value in prefixes):
            raise PatchError(f"unproven parameter key at {site.pattern_name}: {prefixes}")

def _locate_sites(data: bytes, spec: LibrarySpec, filename: str) -> Inspection:
    loads, symbols = _parse_elf(data, filename)
    located: list[LocatedSite] = []
    seen_offsets: set[int] = set()
    string_calls = _string_call_targets(data)

    for function in spec.functions:
        symbol = _find_function_symbol(symbols, function.symbol, filename)
        function_range = _executable_range_for_address(loads, symbol.value, symbol.size)
        if function_range is None:
            raise PatchError(
                f"{filename}: function anchor is outside executable PT_LOAD: "
                f"{function.symbol}"
            )
        function_start, function_end = function_range
        function_sites = []
        if function_start % 4 or symbol.value % 4 or symbol.size % 4 or function_end <= function_start:
            raise PatchError(f"{filename}: unaligned function anchor: {function.symbol}")

        for pattern in function.patterns:
            candidates: list[LocatedSite] = []
            first_offset = function_start + len(pattern.before) * 4
            last_offset = function_end - len(pattern.after) * 4 - 4
            for offset in range(first_offset, last_offset + 1, 4):
                state: str | None = None
                if _matches_at(
                    data, offset, pattern.before, pattern.after, BLR_X8
                ):
                    state = "original"
                elif _matches_at(
                    data, offset, pattern.before, pattern.after, ARM64_NOP
                ):
                    state = "patched"
                if state is not None:
                    candidates.append(LocatedSite(pattern.name, offset, state))
            if len(candidates) != pattern.count:
                raise PatchError(
                    f"{filename}: semantic anchor {pattern.name} found "
                    f"{len(candidates)} sites, expected {pattern.count}"
                )
            for candidate in candidates:
                if candidate.offset in seen_offsets:
                    raise PatchError(
                        f"{filename}: semantic anchors overlap at "
                        f"0x{candidate.offset:x}"
                    )
                seen_offsets.add(candidate.offset)
                located.append(candidate)
                function_sites.append(candidate)
        _parameter_sources(data, loads, symbol, function_sites, string_calls)

    if len(located) != spec.site_count:
        raise PatchError(
            f"{filename}: found {len(located)} call sites, expected {spec.site_count}"
        )
    states = {site.state for site in located}
    if states == {"original"}:
        overall_state = "original"
    elif states == {"patched"}:
        overall_state = "patched"
    else:
        raise PatchError(
            f"{filename}: call sites are in a mixed original/patched state"
        )
    return Inspection(
        overall_state, tuple(sorted(located, key=lambda site: site.offset))
    )


def inspect_data(data: bytes, spec: LibrarySpec) -> str:
    """Validate an ELF and return ``original`` or ``patched``."""

    return _locate_sites(data, spec, spec.filename).state


def read_regular_file(path: Path) -> bytes:
    if path.is_symlink():
        raise PatchError(f"refusing to patch a symlink: {path}")
    try:
        file_stat = path.stat()
    except FileNotFoundError as exc:
        raise PatchError(f"file does not exist: {path}") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise PatchError(f"not a regular file: {path}")
    return path.read_bytes()


def inspect_file(path: Path, spec: LibrarySpec) -> Inspection:
    return _locate_sites(read_regular_file(path), spec, path.name)


def patch_file(path: Path, spec: LibrarySpec) -> str:
    data = read_regular_file(path)
    inspection = _locate_sites(data, spec, path.name)
    if inspection.state == "patched":
        return inspection.state

    patched_data = bytearray(data)
    for site in inspection.sites:
        patched_data[site.offset : site.offset + 4] = ARM64_NOP
    patched_inspection = _locate_sites(bytes(patched_data), spec, path.name)
    if patched_inspection.state != "patched":
        raise PatchError(
            f"{path.name}: generated output did not pass semantic verification"
        )

    with path.open("r+b") as output_file:
        for site in inspection.sites:
            output_file.seek(site.offset)
            output_file.write(ARM64_NOP)
        output_file.flush()
        os.fsync(output_file.fileno())

    if _locate_sites(read_regular_file(path), spec, path.name).state != "patched":
        raise PatchError(
            f"{path.name}: written output did not pass semantic verification"
        )
    return "patched"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Strictly locate and patch HyperOS ARM64 audio appname calls."
    )
    parser.add_argument("action", choices=("check", "patch"))
    parser.add_argument("--library", required=True, choices=tuple(LIBRARIES))
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument(
        "--expected",
        choices=("any", "original", "patched"),
        default="any",
        help="accepted state for the check action",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    spec = LIBRARIES[args.library]
    try:
        if args.action == "patch":
            if args.expected != "any":
                raise PatchError("--expected is only valid with the check action")
            state = patch_file(args.file, spec)
        else:
            inspection = inspect_file(args.file, spec)
            state = inspection.state
            if args.expected != "any" and state != args.expected:
                raise PatchError(
                    f"{spec.filename}: state is {state}, expected {args.expected}"
                )
    except (OSError, PatchError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
