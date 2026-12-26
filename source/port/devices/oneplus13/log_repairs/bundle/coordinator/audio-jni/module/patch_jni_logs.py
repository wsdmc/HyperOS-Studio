"""Patch four confirmed A2DP fixed logs in a current AArch64 JNI ELF.

Symbols, mini debug, actual calls and argument provenance are read from this
input. No old address, file offset or compiler register assignment is used to
select an edit. Unsupported control flow fails before candidate publication.
"""
from __future__ import annotations

import argparse
from io import BytesIO
import json
import lzma
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile


TRANSPORT = "_ZN9bluetooth5audio17HalVersionManager15GetHalTransportEv"
ENQUEUE = "_ZL33btif_a2dp_source_enqueue_callbackP6BT_HDRmj"
CHROMIUM = {
    "is_hal_enabled": "_ZN9bluetooth5audio4a2dp14is_hal_enabledEv",
    "read": "_ZN9bluetooth5audio4a2dp4readEPhj",
}
GUARD = "_ZN7logging22ShouldCreateLogMessageEi"
CTOR = "_ZN7logging10LogMessageC1EPKcii"
DTOR = "_ZN7logging10LogMessageD1Ev"
LOCK = "_ZNSt3__15mutex4lockEv"
UNLOCK = "_ZNSt3__15mutex6unlockEv"
DELETE = "_ZdlPvm"
TIME = "_ZN9bluetooth6common23time_get_os_boottime_usEv"
VLOG = re.compile(r"^_ZN9bluetooth12log_internal4vlogE.+$")
PUT = re.compile(r"^_ZNSt3__124__put_character_sequence(?:B[0-9]+[a-zA-Z0-9_]+)?"
                 r"IcNS_11char_traitsIcEEEERNS_13basic_ostreamIT_T0_EES7_PKS4_m$")
NOP = bytes.fromhex("1f2003d5")
UNKNOWN = ("unknown",)
STACK = ("stack",)
SHADOW = ("shadow",)


class ContractError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ContractError(reason)


def one(values, label):
    values = list(values)
    require(len(values) == 1, f"{label}: expected one semantic candidate, found {len(values)}")
    return values[0]


def key(register):
    if register in {"wzr", "xzr"}:
        return "zr"
    if register in {"fp", "lr"}:
        return {"fp": "x29", "lr": "x30"}[register]
    return "sp" if register == "wsp" else "x" + register[1:] if register.startswith("w") else register


def width(register):
    return 32 if register.startswith("w") else 64


def narrow(value, bits):
    if isinstance(value, int):
        return value & ((1 << bits) - 1)
    if bits == 64 or value == UNKNOWN:
        return value
    if value[0] == "arg":
        return ("arg32", value[1])
    if value[0] == "arg32" or (value[0] == "load" and value[1] <= 32):
        return value
    return UNKNOWN


def plus(value, offset):
    if isinstance(value, int):
        return value + offset
    if value == UNKNOWN or not isinstance(offset, int):
        return UNKNOWN
    if offset == 0:
        return value
    if value[0] == "at":
        return ("at", value[1], value[2] + offset)
    return ("at", value, offset)


def stack_address(value):
    return value == STACK or (isinstance(value, tuple) and value[:2] == ("at", STACK))


def branch(site, destination, old=None):
    delta = destination - site
    require(delta % 4 == 0, "unaligned branch destination")
    if old is not None:
        word = int.from_bytes(old, "little")
        require(word & 0xff000010 == 0x54000000, "not a conditional branch")
        require(-(1 << 20) <= delta < 1 << 20, "conditional branch out of range")
        return struct.pack("<I", (word & 0xff00001f) | ((delta // 4 & 0x7ffff) << 5))
    require(-(1 << 27) <= delta < 1 << 27, "branch out of range")
    return struct.pack("<I", 0x14000000 | (delta // 4 & 0x3ffffff))


class Image:
    def __init__(self, data):
        self.data = data
        self.elf = ELFFile(BytesIO(data))
        require(self.elf.elfclass == 64 and self.elf.little_endian
                and self.elf["e_machine"] == "EM_AARCH64" and self.elf["e_type"] == "ET_DYN",
                "requires little-endian AArch64 ET_DYN ELF64")
        self.loads = [s for s in self.elf.iter_segments() if s["p_type"] == "PT_LOAD"]
        require(self.loads, "missing PT_LOAD mapping")
        for s in self.loads:
            require(0 <= s["p_offset"] <= len(data) and s["p_filesz"] <= s["p_memsz"]
                    and s["p_offset"] + s["p_filesz"] <= len(data), "invalid PT_LOAD range")
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        self.md.detail = True
        self.symbols = []
        self._symbols(self.elf)
        debug = self.elf.get_section_by_name(".gnu_debugdata")
        if debug is not None:
            decoder = lzma.LZMADecompressor()
            payload = decoder.decompress(debug.data(), max_length=32 * 1024 * 1024)
            require(decoder.eof and not decoder.unused_data, "invalid or oversized mini debug")
            self._symbols(ELFFile(BytesIO(payload)))
        self._functions = {}

    def _symbols(self, elf):
        for sec in elf.iter_sections():
            if sec["sh_type"] not in {"SHT_SYMTAB", "SHT_DYNSYM"}:
                continue
            for symbol in sec.iter_symbols():
                if (symbol["st_info"]["type"] == "STT_FUNC"
                        and symbol["st_shndx"] != "SHN_UNDEF" and symbol["st_size"]):
                    self.symbols.append((symbol.name, symbol["st_value"], symbol["st_size"]))

    def offset(self, address, size=1, executable=False):
        candidates = [s["p_offset"] + address - s["p_vaddr"] for s in self.loads
                      if s["p_vaddr"] <= address and address + size <= s["p_vaddr"] + s["p_filesz"]
                      and (not executable or s["p_flags"] & 1)]
        return one(candidates, f"VA mapping {address:#x}+{size}")

    def code(self, address, size):
        require(size > 0 and address % 4 == 0 and size % 4 == 0, "invalid instruction range")
        offset = self.offset(address, size, True)
        result = list(self.md.disasm(self.data[offset:offset + size], address))
        require(len(result) * 4 == size and all(i.size == 4 for i in result), "incomplete AArch64 decode")
        return result

    def definition(self, name):
        candidates = {(a, n) for s, a, n in self.symbols
                      if (name.fullmatch(s) if hasattr(name, "fullmatch") else s == name)}
        address, size = one(candidates, f"function {getattr(name, 'pattern', name)}")
        require(0 < size <= 65536, "function outside supported size")
        self.offset(address, size, True)
        return address, size

    def function(self, name):
        address, size = self.definition(name)
        if address not in self._functions:
            self._functions[address] = Flow(self.code(address, size))
        return self._functions[address]

    def call(self, instruction, name):
        return (instruction.mnemonic == "bl" and instruction.operands[0].type == ARM64_OP_IMM
                and instruction.operands[0].imm == self.definition(name)[0])

    def string(self, address):
        if not isinstance(address, int):
            return None
        try:
            offset = self.offset(address)
            end = self.data.index(0, offset, min(offset + 4096, len(self.data)))
            self.offset(address, end - offset + 1)
            return self.data[offset:end]
        except (ValueError, ContractError):
            return None


class Flow:
    def __init__(self, instructions):
        self.instructions = instructions
        self.by = {i.address: i for i in instructions}
        self.start, self.end = instructions[0].address, instructions[-1].address + 4
        self.edges = {}
        for i in instructions:
            if i.mnemonic in {"ret", "br"}:
                destinations = []
            elif i.mnemonic == "b":
                destinations = [i.operands[0].imm]
            elif i.mnemonic.startswith("b.") or i.mnemonic in {"tbz", "tbnz", "cbz", "cbnz"}:
                destinations = [i.address + 4, i.operands[-1].imm]
            else:
                destinations = [i.address + 4] if i.address + 4 < self.end else []
            require(all(x in self.by for x in destinations), "branch escapes current function symbol")
            self.edges[i.address] = destinations

    def paths(self, start, stop):
        require(start in self.by and stop in self.by, "unknown path endpoint")
        reaches = {stop}
        while True:
            previous = len(reaches)
            reaches.update(a for a, ends in self.edges.items() if any(e in reaches for e in ends))
            if len(reaches) == previous:
                break
        require(start in reaches, "no path to requested function point")
        paths = []

        def visit(address, trail):
            require(address not in trail and len(trail) < 2048 and len(paths) < 32,
                    "loop or unsupported path complexity")
            if address == stop:
                paths.append([self.by[a] for a in trail])
                return
            for end in self.edges[address]:
                if end in reaches:
                    visit(end, trail + [address])

        visit(start, [])
        return paths


class State:
    """Small strict AArch64 interpreter for the paths that may be removed."""
    def __init__(self):
        self.regs = {f"x{i}": ("arg", i) for i in range(8)}
        self.regs.update({f"x{i}": ("saved", i) for i in range(19, 31)})
        self.regs.update(sp=STACK, x18=SHADOW)
        self.memory = {}
        self.bytes = {}
        self.calls = []
        self.stores = []
        self.flags = None

    def clone(self):
        result = State()
        result.regs, result.memory, result.bytes = self.regs.copy(), self.memory.copy(), self.bytes.copy()
        result.flags = self.flags
        return result

    def get(self, register):
        return 0 if key(register) == "zr" else narrow(self.regs.get(key(register), UNKNOWN), width(register))

    def value(self, i, op):
        if op.type == ARM64_OP_IMM:
            return op.imm << op.shift.value
        if op.type == ARM64_OP_REG:
            require(not op.shift.value and not op.ext, "unsupported shifted/extended register")
            return self.get(i.reg_name(op.reg))
        return UNKNOWN

    def address(self, i, op):
        require(op.type == ARM64_OP_MEM and not op.mem.index, "unsupported indexed memory operand")
        return plus(self.get(i.reg_name(op.mem.base)), op.mem.disp)

    def load(self, address, bits):
        if (address, bits) in self.memory:
            return self.memory[address, bits]
        raw = [self.bytes.get(plus(address, n)) for n in range(bits // 8)]
        if all(x is not None for x in raw):
            return int.from_bytes(bytes(raw), "little")
        return ("load", bits, address)

    def store(self, address, bits, value, ins):
        require(address != UNKNOWN, "unknown memory write destination")
        self.stores.append((ins.address, address, bits, value))
        covered = {plus(address, n) for n in range(bits // 8)}
        for old_address, old_bits in list(self.memory):
            if covered.intersection(plus(old_address, n) for n in range(old_bits // 8)):
                del self.memory[old_address, old_bits]
        for point in covered:
            self.bytes.pop(point, None)
        self.memory[address, bits] = value
        if isinstance(value, int):
            for n, byte in enumerate(narrow(value, bits).to_bytes(bits // 8, "little")):
                self.bytes[plus(address, n)] = byte

    def step(self, i, result=UNKNOWN, stores="stack"):
        name, ops = i.mnemonic, i.operands
        strict = {"paciasp", "autiasp", "bti", "nop", "mov", "movk", "adrp", "adr", "add", "sub",
                  "mrs", "str", "stur", "strb", "strh", "stp", "ldr", "ldur", "ldrb", "ldrh", "ldp",
                  "lsr", "lsl", "and", "tst", "cmp", "csel", "csinc", "bl", "b", "tbz", "tbnz",
                  "cbz", "cbnz", "ret"}
        require(name in strict or name.startswith("b."), f"unmodelled instruction in proof path: {name} {i.op_str}")
        if name == "bl":
            self.calls.append((i.address, i.operands[0].imm, self.regs.copy()))
            for n in range(18):
                self.regs[f"x{n}"] = UNKNOWN
            self.regs.update(x0=result, x30=UNKNOWN)
            self.flags = None
            return
        assigned = {}
        if name in {"mov", "adr", "adrp"}:
            assigned[i.reg_name(ops[0].reg)] = self.value(i, ops[1])
        elif name == "movk":
            dest = i.reg_name(ops[0].reg)
            old = self.get(dest)
            assigned[dest] = ((old & ~(0xffff << ops[1].shift.value)) | self.value(i, ops[1])) if isinstance(old, int) else UNKNOWN
        elif name in {"add", "sub"}:
            lhs, rhs = self.value(i, ops[1]), self.value(i, ops[2])
            assigned[i.reg_name(ops[0].reg)] = plus(lhs, rhs if name == "add" else -rhs) if isinstance(rhs, int) else UNKNOWN
        elif name == "mrs":
            require("tpidr_el0" in i.op_str, "unexpected system register")
            assigned[i.reg_name(ops[0].reg)] = ("tls",)
        elif name in {"str", "stur", "strb", "strh", "stp", "ldr", "ldur", "ldrb", "ldrh", "ldp"}:
            pair = name in {"stp", "ldp"}
            memory_index = 2 if pair else 1
            address = self.address(i, ops[memory_index])
            bits = 8 if name.endswith("b") else 16 if name.endswith("h") else width(i.reg_name(ops[0].reg))
            loading = name.startswith("ld")
            for n in range(2 if pair else 1):
                location = plus(address, n * bits // 8)
                if loading:
                    assigned[i.reg_name(ops[n].reg)] = self.load(location, bits)
                else:
                    if stores == "none":
                        raise ContractError("unexpected state write inside skipped logging block")
                    require(stack_address(location) or location == SHADOW
                            or (isinstance(location, tuple) and location[:2] == ("at", SHADOW)),
                            "non-stack state write inside proof path")
                    self.store(location, bits, self.value(i, ops[n]), i)
            if i.writeback:
                base = i.reg_name(ops[memory_index].mem.base)
                require(base in {"sp", "x18"}, "unexpected memory writeback")
                assigned[base] = plus(self.get(base), ops[-1].imm) if len(ops) > memory_index + 1 else address
        elif name in {"lsl", "lsr", "and"}:
            lhs, rhs = self.value(i, ops[1]), self.value(i, ops[2])
            value = UNKNOWN
            if isinstance(lhs, int) and isinstance(rhs, int):
                value = lhs << rhs if name == "lsl" else lhs >> rhs if name == "lsr" else lhs & rhs
            elif name == "and" and isinstance(rhs, int) and isinstance(lhs, tuple) and lhs[:2] == ("load", 8) and rhs == 0xff:
                value = lhs
            assigned[i.reg_name(ops[0].reg)] = value
        elif name in {"cmp", "tst"}:
            lhs, rhs = self.value(i, ops[0]), self.value(i, ops[1])
            self.flags = ((lhs == rhs) if name == "cmp" else (lhs & rhs) == 0) if isinstance(lhs, int) and isinstance(rhs, int) else None
        elif name in {"csel", "csinc"}:
            condition = i.op_str.rsplit(", ", 1)[-1]
            require(condition in {"eq", "ne"} and self.flags is not None, "unproven conditional select")
            match = self.flags if condition == "eq" else not self.flags
            value = self.value(i, ops[1] if match else ops[2])
            assigned[i.reg_name(ops[0].reg)] = plus(value, 1) if name == "csinc" and not match else value
        for register in i.regs_access()[1]:
            normalized = key(i.reg_name(register))
            # Capstone also marks operand zero written for some CMP/TST aliases.
            # Architecturally these only set NZCV, never their source register.
            if normalized != "nzcv" and name not in {"cmp", "tst"}:
                self.regs[normalized] = UNKNOWN
        for register, value in assigned.items():
            self.regs[key(register)] = narrow(value, width(register))


def state_path(path, *, state=None, call_results=None, stores="stack"):
    state = State() if state is None else state.clone()
    for ins in path:
        state.step(ins, (call_results or {}).get(ins.operands[0].imm, UNKNOWN)
                   if ins.mnemonic == "bl" else UNKNOWN, stores=stores)
    return state


def dead_before_use(flow, start, register):
    """A changed saved register must be overwritten before any later use."""
    pending, visited = [start], set()
    while pending:
        address = pending.pop()
        if address in visited:
            continue
        visited.add(address)
        instruction = flow.by[address]
        reads, writes = instruction.regs_access()
        if register in {key(instruction.reg_name(r)) for r in reads}:
            return False
        if register in {key(instruction.reg_name(r)) for r in writes}:
            continue
        pending.extend(flow.edges[address])
    return True


def edit(image, name, ins, replacement, **details):
    offset = image.offset(ins.address, 4, True)
    old = image.data[offset:offset + 4]
    return {"name": name, "address": ins.address, "file_offset": offset,
            "old": old.hex(), "new": replacement.hex(),
            "status": "already_patched" if old == replacement else "patch", **details}


def source_location(image, state, pointer, source_suffix, function_name):
    require(stack_address(pointer), "source_location is not a local stack object")
    line = state.load(pointer, 32)
    source = image.string(state.load(plus(pointer, 8), 64))
    name = image.string(state.load(plus(pointer, 16), 64))
    require(isinstance(line, int) and 0 < line < 1000000, "source line is not a positive literal")
    require(source is not None and source.endswith(source_suffix) and name == function_name,
            "source_location file or function mismatch")
    return line


def transport_plan(image):
    flow = image.function(TRANSPORT)
    sender = one((i for i in flow.instructions if image.call(i, VLOG)), "transport vlog call")
    pairs = []
    for a, b in zip(flow.instructions, flow.instructions[1:]):
        if (a.mnemonic == "cmp" and len(a.operands) == 2
                and a.reg_name(a.operands[0].reg) == "w0"
                and a.operands[1].type == ARM64_OP_IMM and a.operands[1].imm == 2
                and b.mnemonic == "b.eq"):
            pairs.append((a, b))
    _, aidl = one(pairs, "AIDL transport comparison")
    cleanup_test = one((i for i in flow.instructions if sender.address < i.address < sender.address + 20
                       and i.mnemonic == "tbz" and i.operands[1].imm == 0), "transport string cleanup")
    join = cleanup_test.operands[-1].imm
    require(join > sender.address, "transport join precedes logging")
    before = state_path(one(flow.paths(flow.start, aidl.address), "transport prefix"))
    require(len(before.calls) == 1 and before.calls[0][1] == image.definition(LOCK)[0],
            "transport prefix is not a single mutex lock")
    locked = before.calls[0][2].get("x0", UNKNOWN)
    require(isinstance(locked, tuple) and locked[:2] == ("load", 64), "unknown transport manager lock")
    transport_value = before.get("w0")
    require(isinstance(transport_value, tuple) and transport_value[:2] == ("load", 8)
            and isinstance(transport_value[2], tuple) and transport_value[2][:2] == ("at", locked),
            "comparison does not consume locked transport field")
    current_destination = aidl.operands[0].imm
    patched = current_destination == join
    # The original AIDL short string remains in an already-patched input. Find
    # that exact data construction by its resulting stack string, never by a NOP
    # or a historical branch destination. HIDL/UNKNOWN paths remain unchanged.
    block_starts = {flow.start}
    for address, successors in flow.edges.items():
        if len(successors) != 1 or successors != [address + 4]:
            block_starts.update(successors)
            if address + 4 in flow.by:
                block_starts.add(address + 4)
    possible_starts = {current_destination} if not patched else {
        address for address in block_starts if aidl.address < address < sender.address}
    valid = []
    for start in possible_starts:
        if start == join:
            continue
        try:
            path = one(flow.paths(start, sender.address), "AIDL string path")
            state = state_path(path, state=before)
            require(not state.calls, "AIDL construction has unexpected calls")
            require(state.get("w0") == 6 and image.string(state.get("x1")) == b"bluetooth"
                    and image.string(state.get("x3")) == b"HAL Transport: {}"
                    and state.get("w4") == len(b"HAL Transport: {}"), "transport vlog parameters changed")
            source_location(image, state, state.get("x2"),
                            b"/system/audio_hal_interface/hal_version_manager.cc", b"GetHalTransport")
            argument_pack = state.get("x5")
            require(stack_address(argument_pack) and state.load(argument_pack, 64) == 1,
                    "transport format argument count is not one")
            formatted = state.load(plus(argument_pack, 8), 64)
            require(stack_address(formatted), "transport format argument is not a stack object")
            text, count = state.load(formatted, 64), state.load(plus(formatted, 8), 64)
            require(stack_address(text) and count == 4, "transport format argument is not AIDL length four")
            require(bytes(state.bytes.get(plus(text, n), 0xff) for n in range(5)) == b"AIDL\0",
                    "transport branch does not create exactly AIDL")
            require(state.load(plus(formatted, 16), 64) == 13
                    and state.load(plus(argument_pack, 16), 64) == 13,
                    "transport format argument kind changed")
            ranges = [(plus(text, -1), 24), (state.get("x2"), 24), (formatted, 24), (argument_pack, 24)]
            allowed_writes = {plus(base, n) for base, size in ranges for n in range(size)}
            require(all(plus(destination, n) in allowed_writes for _, destination, bits, _ in state.stores
                        for n in range(bits // 8)), "AIDL log modifies non-log stack/shadow state")
            valid.append((start, state, text))
        except ContractError:
            continue
    original_start, logged, aidl_text = one(valid, "fully verified AIDL log construction")
    require(patched or current_destination == original_start, "AIDL branch does not reach verified construction")
    # Cleanup is verified even though the known short-string branch bypasses it.
    cleanup = image.code(sender.address + 4, join - sender.address - 4)
    require([i.mnemonic for i in cleanup] == ["ldrb", "tbz", "ldr", "ldr", "and", "bl"],
            "transport cleanup layout changed")
    require(image.call(cleanup[-1], DELETE), "transport cleanup is not sized delete")
    cleanup_state = logged.clone()
    cleanup_state.step(sender)
    cleanup_state.step(cleanup[0], stores="none")
    flag = cleanup_state.value(cleanup[1], cleanup[1].operands[0])
    require(flag == 8 and cleanup[1].operands[-1].imm == join, "AIDL short-string cleanup branch changed")
    # Both the untouched and patched paths re-read the same transport under the
    # same lock. The branch only changes logging, not a forged return value.
    returns = one((i for i in flow.instructions if i.mnemonic == "ret"), "transport return")
    tail = one(flow.paths(join, returns.address), "transport join to return")
    end = state_path(tail, state=before)
    require(len(end.calls) == 1 and end.calls[0][1] == image.definition(UNLOCK)[0]
            and end.calls[0][2].get("x0") == locked and end.get("w0") == transport_value,
            "transport reload, unlock or returned field changed")
    original_end = state_path(tail, state=cleanup_state)
    require(len(original_end.calls) == 1 and original_end.calls[0][1] == image.definition(UNLOCK)[0]
            and original_end.calls[0][2].get("x0") == locked
            and original_end.get("w0") == transport_value,
            "original logged path changes reload/unlock/transport result")
    require(all(original_end.get(r) == end.get(r) for r in ["sp", "x18", *[f"x{i}" for i in range(19, 31)]]),
            "skipping AIDL log changes preserved register or stack state")
    return edit(image, "GetHalTransport_AIDL_only", aidl,
                branch(aidl.address, join, bytes(aidl.bytes)), function=flow.start,
                destination=join, logcall=sender.address, aidl_construction=original_start)


def enqueue_plan(image):
    flow = image.function(ENQUEUE)
    time_call = one((i for i in flow.instructions if image.call(i, TIME)), "enqueue entry time call")
    # After the preserved timestamp call, the first control-transfer site must
    # be the expected vlog or its exact NOP replacement with full arguments.
    candidates = []
    state = state_path(one(flow.paths(flow.start, time_call.address), "enqueue prefix"))
    state.step(time_call, ("timestamp",))
    for ins in flow.instructions:
        if ins.address <= time_call.address:
            continue
        if ins.mnemonic == "bl" or bytes(ins.bytes) == NOP:
            try:
                require(state.get("w0") == 4 and image.string(state.get("x1")) == b"bluetooth-a2dp"
                        and image.string(state.get("x3")) == b"btif_a2dp_source_enqueue_callback"
                        and state.get("w4") == len(b"btif_a2dp_source_enqueue_callback"),
                        "enqueue INFO vlog parameters changed")
                source_location(image, state, state.get("x2"),
                                b"/system/btif/src/btif_a2dp_source.cc", b"btif_a2dp_source_enqueue_callback")
                require(stack_address(state.get("x5")) and state.load(state.get("x5"), 64) == 0,
                        "enqueue format args are not empty")
                require(image.call(ins, VLOG) or bytes(ins.bytes) == NOP,
                        "enqueue call is not vlog or its exact replacement")
                # Preserved saved arguments/timestamp remain available to the
                # actual enqueue flow; the eliminated void logger result is not
                # consumed by its first conditional branch.
                saved = list(state.regs.get(f"x{n}") for n in range(19, 29))
                require(("arg", 0) in saved and ("arg", 1) in saved and ("timestamp",) in saved,
                        "enqueue input/timestamp register preservation changed")
                next_branch = one((i for i in flow.instructions if ins.address < i.address <= ins.address + 16
                                   and i.mnemonic.startswith("b.")), "enqueue dispatch branch")
                post = image.code(ins.address + 4, next_branch.address - ins.address - 4)
                require([i.mnemonic for i in post] == ["adrp", "ldrb", "cmp"], "enqueue dispatch prelude changed")
                require(post[-1].operands[1].type == ARM64_OP_IMM and post[-1].operands[1].imm == 1,
                        "enqueue dispatch comparison changed")
                dispatched = state.clone()
                for n in range(18):
                    dispatched.regs[f"x{n}"] = UNKNOWN
                for instruction in post[:-1]:
                    dispatched.step(instruction, stores="none")
                compared = dispatched.value(post[-1], post[-1].operands[0])
                require(isinstance(compared, tuple) and compared[:2] == ("load", 8)
                        and isinstance(compared[2], int), "enqueue dispatch consumes unproven logger result")
                candidates.append(ins)
                break
            except ContractError:
                if ins.mnemonic == "bl":
                    raise
        require(not (ins.mnemonic.startswith("b") or ins.mnemonic == "ret"),
                "unexpected control transfer before enqueue entry logger")
        state.step(ins)
    call = one(candidates, "enqueue verified call/replacement site")
    return edit(image, "enqueue_entry", call, NOP, function=flow.start, logcall=call.address)


def chromium_plan(image, message):
    flow = image.function(CHROMIUM[message])
    transport_call = one((i for i in flow.instructions if image.call(i, TRANSPORT)
                          and not any(j.mnemonic == "bl" and image.call(j, TRANSPORT)
                                      for j in flow.instructions if j.address < i.address)),
                         message + " first transport query")
    join = transport_call.address
    guards = []
    for ins in flow.instructions:
        if ins.address >= join or ins.mnemonic != "tbz" or len(ins.operands) != 3:
            continue
        if (ins.reg_name(ins.operands[0].reg) == "w0" and ins.operands[1].imm == 0
                and ins.operands[2].imm == join):
            check = flow.by.get(ins.address - 4)
            if check is not None:
                guards.append((check, ins))
    check, test = one(guards, message + " entry guard and join")
    require(image.call(check, GUARD) or (check.mnemonic == "b" and check.operands[0].imm == join),
            "entry guard is not ShouldCreateLogMessage or exact bypass")
    before = state_path(one(flow.paths(flow.start, check.address), message + " guard prefix"))
    require(not before.calls and before.get("w0") == 0, "entry guard is no longer fixed INFO")
    # Replay the original checked call for the retained, unreachable log body.
    # A patched branch must not change the validation state of caller-saved regs.
    logged = before.clone()
    for n in range(18):
        logged.regs[f"x{n}"] = UNKNOWN
    logged.regs["x30"] = UNKNOWN
    body = image.code(test.address + 4, join - test.address - 4)
    calls = [i for i in body if i.mnemonic == "bl"]
    require(len(calls) == 3 and image.call(calls[0], CTOR) and image.call(calls[1], PUT)
            and image.call(calls[2], DTOR), "entry log constructor/stream/destructor call changed")
    log_object = None
    for ins in body:
        require(ins.mnemonic == "bl" or not (ins.mnemonic.startswith("b") or ins.mnemonic == "ret"),
                "entry logging body is no longer straight-line")
        if ins.address == calls[0].address:
            source = image.string(logged.get("x1"))
            require(stack_address(logged.get("x0")) and source is not None
                    and source.endswith(b"/system/audio_hal_interface/a2dp_encoding.cc")
                    and isinstance(logged.get("w2"), int) and 0 < logged.get("w2") < 1000000
                    and logged.get("w3") == 0, "entry constructor object/file/line/INFO changed")
            log_object = logged.get("x0")
        elif ins.address == calls[1].address:
            require(logged.get("x0") == plus(log_object, 8) and image.string(logged.get("x1")) == message.encode()
                    and logged.get("x2") == len(message), "entry stream text/object/length changed")
        elif ins.address == calls[2].address:
            require(logged.get("x0") == log_object, "entry destructor object changed")
        logged.step(ins, stores="none")
    # The only modified instruction skips straight to the same transport call;
    # all actual read/transport dispatch code following it stays byte-identical.
    require(not logged.stores, "entry logging body contains state writes")
    for number in range(19, 30):
        register = f"x{number}"
        require(logged.get(register) == before.get(register) or dead_before_use(flow, join, register),
                f"skipped entry log changes later-used saved register {register}")
    return edit(image, message + "_entry", check, branch(check.address, join),
                function=flow.start, destination=join, logcalls=[i.address for i in calls])


def plan(data):
    image = Image(data)
    edits = [transport_plan(image), enqueue_plan(image)]
    edits.extend(chromium_plan(image, name) for name in CHROMIUM)
    require(len({e["file_offset"] for e in edits}) == 4, "overlapping JNI edit sites")
    return edits


def patch(data):
    edits = plan(data)
    result = bytearray(data)
    for e in edits:
        result[e["file_offset"]:e["file_offset"] + 4] = bytes.fromhex(e["new"])
    result = bytes(result)
    if result != data:
        repeated = plan(result)
        require(all(e["status"] == "already_patched" for e in repeated), "result does not match exact patched state")
        require([(e["name"], e["file_offset"], e["new"]) for e in repeated]
                == [(e["name"], e["file_offset"], e["new"]) for e in edits], "result rediscovered different edit sites")
    return result, edits


patch_bytes = patch


def no_aliases(path):
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        require(not item.is_symlink() and not (hasattr(item, "is_junction") and item.is_junction()),
                f"symlink/junction path rejected: {item}")
    return path


def temporary_bytes(destination, contents, source=None):
    descriptor, name = tempfile.mkstemp(prefix=".jni-candidate-", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        if source is not None:
            shutil.copystat(source, name, follow_symlinks=False)
            if hasattr(os, "chown"):
                identity = source.stat()
                os.chown(name, identity.st_uid, identity.st_gid)
        return Path(name)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    temporary_output = temporary_report = None
    try:
        source, output, report = map(no_aliases, (args.input, args.output, args.report))
        require(source.is_file(), "input is not a regular file")
        require(output.parent.is_dir() and report.parent.is_dir(), "output/report parents must already exist")
        require(not output.exists() and not report.exists(), "use new candidate and report paths")
        require(len({source, output, report}) == 3, "input/candidate/report paths must be different")
        result, edits = patch(source.read_bytes())
        record = {"schema": 1, "input": str(source), "output": str(output), "edits": edits,
                  "scope": "AIDL announcement, enqueue INFO, is_hal_enabled/read INFO entries only",
                  "runtime_verified": False, "apex_built": False, "input_symbols": "current ELF and mini debug",
                  "status": "already_patched" if all(e["status"] == "already_patched" for e in edits) else "patched"}
        temporary_output = temporary_bytes(output, result, source)
        temporary_report = temporary_bytes(report, (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode())
        # Both files are fully written before publishing either. A publication
        # failure is nonzero and must never be treated as an applied APEX.
        os.replace(temporary_output, output)
        temporary_output = None
        os.replace(temporary_report, report)
        temporary_report = None
        print(f"JNI {record['status']}: {sum(e['status'] == 'patch' for e in edits)} instruction(s)")
        return 0
    except (ValueError, OSError, KeyError, TypeError, lzma.LZMAError, ELFError) as error:
        print(f"JNI candidate rejected: {error}", file=sys.stderr)
        return 1
    finally:
        for temporary in (temporary_output, temporary_report):
            if temporary is not None:
                temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
