#!/usr/bin/env python3
"""Remove one proven local-latency INFO guard from the current AArch64 ELF.

No input offsets, instruction addresses, or library copies are embedded here.
Unknown layouts deliberately fail.  Mini debug symbols, when present, are read
from this input rather than from a cached disassembly.
"""

from __future__ import annotations

import argparse
import io
import json
import lzma
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection
from elftools.common.exceptions import ELFError


FUNCTION = ("_ZN4aidl7android8hardware9bluetooth5audio21BluetoothAudioSession"
            "23GetPresentationPositionERNS3_20PresentationPositionE")
READY = ("_ZN4aidl7android8hardware9bluetooth5audio21BluetoothAudioSession"
         "14IsSessionReadyEv")
SHOULD = "_ZN7android4base9ShouldLogENS0_11LogSeverityEPKc"
CTOR = "_ZN7android4base10LogMessageC1EPKcjNS0_11LogSeverityES3_i"
STREAM = "_ZN7android4base10LogMessage6streamEv"
DTOR = "_ZN7android4base10LogMessageD1Ev"
USHORT = "_ZNSt3__113basic_ostreamIcNS_11char_traitsIcEEElsEt"
LOCK = "_ZNSt3__115recursive_mutex4lockEv"
UNLOCK = "_ZNSt3__115recursive_mutex6unlockEv"
DELETE = "_ZdlPv"
TO_STRING = ("_ZN4aidl7android8hardware9bluetooth5audioL8toStringE"
             "NS3_11SessionTypeE")
PUT_PATTERN = re.compile(
    r"^_ZNSt3__124__put_character_sequence(?:B[0-9]+[a-zA-Z0-9_]+)?"
    r"IcNS_11char_traitsIcEEEERNS_13basic_ostreamIT_T0_EES7_PKS4_m$")
TAG = b"BTAudioSessionAidl"
MESSAGE = b" Return local latency value: "
ZERO_W0 = bytes.fromhex("e0031f2a")  # MOV W0, WZR: the only accepted patched state.
UNKNOWN = ("unknown",)
THIS = ("arg", 0)
OUTPUT = ("arg", 1)


class PatchError(ValueError):
    pass


def require(test, reason):
    if not test:
        raise PatchError(reason)


def reg_name(ins, operand):
    return ins.reg_name(operand.reg)


def key(name):
    if name in ("wzr", "xzr"):
        return "zr"
    return "x" + name[1:] if name.startswith("w") else name


def plus(value, offset):
    if isinstance(value, int):
        return value + offset
    if value == UNKNOWN:
        return UNKNOWN
    if not offset:
        return value
    if value[0] == "at":
        return ("at", value[1], value[2] + offset)
    return ("at", value, offset)


def field(value, width, base):
    if not (isinstance(value, tuple) and len(value) == 3
            and value[0] == "load" and value[1] == width):
        return None
    address = value[2]
    if address == base:
        return 0
    if isinstance(address, tuple) and address[:2] == ("at", base):
        return address[2]
    return None


class Elf:
    def __init__(self, data):
        self.data = data
        self.elf = ELFFile(io.BytesIO(data))
        require(self.elf.elfclass == 64 and self.elf.little_endian
                and self.elf["e_machine"] == "EM_AARCH64"
                and self.elf["e_type"] == "ET_DYN", "需要 AArch64 little-endian ET_DYN ELF")
        self.loads = [s for s in self.elf.iter_segments() if s["p_type"] == "PT_LOAD"]
        require(self.loads, "没有 PT_LOAD 映射")
        for segment in self.loads:
            require(0 <= segment["p_offset"] <= len(data)
                    and segment["p_filesz"] <= segment["p_memsz"]
                    and segment["p_offset"] + segment["p_filesz"] <= len(data),
                    "无效 PT_LOAD 文件范围")
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        self.md.detail = True
        self.symbols = []
        self._symbols_from(self.elf)
        debug = self.elf.get_section_by_name(".gnu_debugdata")
        if debug is not None:
            decoder = lzma.LZMADecompressor()
            payload = decoder.decompress(debug.data(), max_length=16 * 1024 * 1024)
            require(decoder.eof and not decoder.unused_data,
                    "mini debug ELF 无法完整解析或超过 16 MiB")
            self._symbols_from(ELFFile(io.BytesIO(payload)))
        self.got = {}
        for section in self.elf.iter_sections():
            if not isinstance(section, RelocationSection):
                continue
            symbols = self.elf.get_section(section["sh_link"])
            for relocation in section.iter_relocations():
                if relocation["r_info_type"] not in (1025, 1026):
                    continue
                symbol = symbols.get_symbol(relocation["r_info_sym"])
                address = relocation["r_offset"]
                self.offset(address, 8)
                require(address not in self.got, "GOT 槽含多个动态绑定")
                self.got[address] = symbol.name

    def _symbols_from(self, elf):
        for section in elf.iter_sections():
            if section["sh_type"] not in ("SHT_SYMTAB", "SHT_DYNSYM"):
                continue
            for symbol in section.iter_symbols():
                if (symbol["st_info"]["type"] == "STT_FUNC"
                        and symbol["st_shndx"] != "SHN_UNDEF" and symbol["st_size"]):
                    self.symbols.append((symbol.name, symbol["st_value"], symbol["st_size"]))

    def offset(self, address, size=1, executable=False):
        matches = [s["p_offset"] + address - s["p_vaddr"] for s in self.loads
                   if s["p_vaddr"] <= address and address + size <= s["p_vaddr"] + s["p_filesz"]
                   and (not executable or s["p_flags"] & 1)]
        require(len(matches) == 1, f"VA {address:#x} 大小 {size} 映射数={len(matches)}")
        return matches[0]

    def code(self, address, size):
        offset = self.offset(address, size, executable=True)
        instructions = list(self.md.disasm(self.data[offset:offset + size], address))
        require(len(instructions) * 4 == size and all(i.size == 4 for i in instructions),
                f"无法完整解码 AArch64 指令: {address:#x}, {size} 字节")
        return instructions

    def string(self, address):
        if not isinstance(address, int):
            return None
        try:
            offset = self.offset(address)
            end = self.data.index(0, offset, min(offset + 4096, len(self.data)))
            self.offset(address, end + 1 - offset)
            return self.data[offset:end]
        except (PatchError, ValueError):
            return None

    def function(self):
        matches = {(address, size) for name, address, size in self.symbols if name == FUNCTION}
        require(len(matches) == 1, f"目标函数定义数={len(matches)}，需要唯一非空定义")
        address, size = matches.pop()
        require(address % 4 == 0 and size % 4 == 0 and 0 < size <= 65536,
                "目标函数范围未知")
        return self.code(address, size)

    def binding(self, address):
        # Resolve actual PLT instructions against GOT relocations. Never use
        # section order, ordinal * stride, or a previously observed PLT address.
        instructions = self.code(address, 16)
        a, load, add, branch = instructions
        if [i.mnemonic for i in instructions] == ["adrp", "ldr", "add", "br"]:
            ao, lo, do, bo = (i.operands for i in instructions)
            if (len(ao) == 2 and len(lo) == 2 and len(do) == 3 and len(bo) == 1
                    and ao[0].type == ARM64_OP_REG and ao[1].type == ARM64_OP_IMM
                    and lo[0].type == ARM64_OP_REG and lo[1].type == ARM64_OP_MEM
                    and all(o.type == ARM64_OP_REG for o in do[:2])
                    and do[2].type == ARM64_OP_IMM and bo[0].type == ARM64_OP_REG
                    and reg_name(a, ao[0]) == reg_name(add, do[0]) == reg_name(add, do[1])
                    == load.reg_name(lo[1].mem.base)
                    and reg_name(load, lo[0]) == reg_name(branch, bo[0])
                    and lo[1].mem.index == 0 and lo[1].mem.disp == do[2].imm
                    and not do[2].shift.value):
                return self.got.get(ao[1].imm + lo[1].mem.disp)
        names = {n for n, a, _ in self.symbols if a == address}
        return next(iter(names)) if len(names) == 1 else None


class State:
    """Conservative register provenance; every unmodelled write kills its value."""

    def __init__(self, registers=None):
        self.regs = dict(registers or {})
        self.stores = []
        self.calls = []

    def clone(self):
        return State(self.regs)

    def get(self, name):
        value = 0 if key(name) == "zr" else self.regs.get(key(name), UNKNOWN)
        return self.narrow(value) if name.startswith("w") else value

    @staticmethod
    def narrow(value):
        if isinstance(value, int):
            return value & 0xffffffff
        if value in (UNKNOWN, ("ready",), ("shouldlog",)):
            return value
        if isinstance(value, tuple) and value[0] == "load" and value[1] <= 32:
            return value
        # A W-register assignment zero-extends only 32 bits. In particular this
        # cannot preserve a session, output, stream, stack, or errno pointer.
        return UNKNOWN

    def operand(self, ins, op):
        if op.type == ARM64_OP_REG:
            return self.get(reg_name(ins, op))
        if op.type == ARM64_OP_IMM:
            return op.imm << op.shift.value
        return UNKNOWN

    def address(self, ins, memory):
        if memory.index:
            return UNKNOWN
        return plus(self.get(ins.reg_name(memory.base)), memory.disp)

    def step(self, ins, elf, call_result=UNKNOWN, strict=False):
        ops, name = ins.operands, ins.mnemonic
        if strict:
            require(name in {
                "paciasp", "autiasp", "mov", "movk", "adr", "adrp", "add", "sub",
                "ldr", "ldur", "ldrb", "ldrh", "ldp", "umull", "mrs", "csel",
                "str", "stur", "strb", "strh", "stp", "bl", "blr", "orr", "lsr",
                "tst", "cmp", "tbz", "tbnz", "cbz", "cbnz", "b", "b.ne", "ret"
            } and not ins.writeback, f"证明路径含未知或带写回的指令: {ins.address:#x}, {name}")
        before = dict(self.regs)
        value = UNKNOWN
        if name in ("mov", "adr", "adrp") and len(ops) == 2:
            value = self.operand(ins, ops[1])
        elif name == "movk" and len(ops) == 2:
            old = self.operand(ins, ops[0])
            if isinstance(old, int):
                shift = ops[1].shift.value
                value = (old & ~(0xffff << shift)) | (ops[1].imm << shift)
        elif name in ("add", "sub") and len(ops) == 3:
            lhs, rhs = self.operand(ins, ops[1]), self.operand(ins, ops[2])
            if isinstance(rhs, int):
                value = plus(lhs, rhs if name == "add" else -rhs)
        elif name in ("ldr", "ldur", "ldrb", "ldrh") and len(ops) == 2:
            if ops[1].type == ARM64_OP_MEM:
                width = {"ldrb": 8, "ldrh": 16}.get(name,
                         32 if reg_name(ins, ops[0]).startswith("w") else 64)
                value = ("load", width, self.address(ins, ops[1].mem))
        elif name == "umull" and len(ops) == 3:
            value = ("mul", self.operand(ins, ops[1]), self.operand(ins, ops[2]))
        elif name == "mrs" and "tpidr_el0" in ins.op_str:
            value = ("tls",)
        elif name == "csel" and len(ops) == 3:
            value = ("select", self.operand(ins, ops[1]), self.operand(ins, ops[2]))
        elif name in ("str", "stur", "strb", "strh") and len(ops) == 2:
            if ops[1].type == ARM64_OP_MEM:
                width = {"strb": 8, "strh": 16}.get(name,
                         32 if reg_name(ins, ops[0]).startswith("w") else 64)
                self.stores.append((ins.address, self.address(ins, ops[1].mem),
                                    self.operand(ins, ops[0]), width))
        elif name == "stp" and len(ops) >= 3 and ops[2].type == ARM64_OP_MEM:
            width = 32 if reg_name(ins, ops[0]).startswith("w") else 64
            self.stores.extend((ins.address, plus(self.address(ins, ops[2].mem), j * width // 8),
                                self.operand(ins, ops[j]), width) for j in range(2))
        if name in ("bl", "blr"):
            binding = elf.binding(ops[0].imm) if name == "bl" else None
            self.calls.append((ins.address, binding, before))
            for index in range(19):
                self.regs[f"x{index}"] = UNKNOWN
            self.regs["x30"] = UNKNOWN
            self.regs["x0"] = call_result
            return
        for register in ins.regs_access()[1]:
            self.regs[key(ins.reg_name(register))] = UNKNOWN
        if ops and ops[0].type == ARM64_OP_REG and name not in (
                "str", "stur", "strb", "strh", "stp", "cmp", "tst",
                "tbz", "tbnz", "cbz", "cbnz", "ret", "br"):
            dest = reg_name(ins, ops[0])
            if dest.startswith("w"):
                value = self.narrow(value)
            if isinstance(value, int):
                value &= (1 << (32 if dest.startswith("w") else 64)) - 1
            self.regs[key(dest)] = value


class Flow:
    def __init__(self, instructions):
        self.instructions = instructions
        self.by = {i.address: i for i in instructions}
        self.start = instructions[0].address
        self.end = instructions[-1].address + 4
        self.edges = {}
        for ins in instructions:
            name = ins.mnemonic
            if name in ("ret", "br"):
                successors = []
            elif name == "b":
                successors = [ins.operands[0].imm]
            elif name.startswith("b.") or name in ("tbz", "tbnz", "cbz", "cbnz"):
                successors = [ins.address + 4, ins.operands[-1].imm]
            else:
                successors = [ins.address + 4] if ins.address + 4 < self.end else []
            require(all(x in self.by for x in successors),
                    f"函数内跳转超出已定义范围: {ins.address:#x}")
            self.edges[ins.address] = successors

    def paths(self, start, stop, all_exits=False):
        reachable = {stop}
        while True:
            new = {a for a, edges in self.edges.items() if any(e in reachable for e in edges)}
            if new <= reachable:
                break
            reachable |= new
        require(start in reachable, f"没有路径 {start:#x} -> {stop:#x}")
        paths = []

        def walk(address, trail):
            require(len(paths) < 32 and len(trail) < 1024, "控制流复杂度超出已验证范围")
            if address == stop:
                paths.append([self.by[a] for a in trail])
                return
            require(address not in trail, "目标路径存在循环")
            edges = self.edges[address]
            if all_exits:
                require(edges and all(e in reachable for e in edges),
                        f"日志块存在不回到成功出口的路径: {address:#x}")
            for successor in edges:
                if successor in reachable:
                    walk(successor, trail + [address])

        walk(start, [])
        return paths


def is_test(ins, mnemonic, register, bit):
    return (ins.mnemonic == mnemonic and len(ins.operands) == 3
            and ins.operands[0].type == ARM64_OP_REG
            and reg_name(ins, ins.operands[0]) == register
            and ins.operands[1].imm == bit)


def literal_calls(elf, flow):
    # Basic-block boundaries also reset constant provenance. In particular an
    # ADRP never survives a branch or an intervening overwrite by accident.
    boundaries = {flow.start}
    for address, successors in flow.edges.items():
        if len(successors) != 1 or successors != [address + 4]:
            boundaries.update(successors)
            if address + 4 in flow.by:
                boundaries.add(address + 4)
    state, candidates = State(), []
    for ins in flow.instructions:
        if ins.address in boundaries:
            state = State()
        if ins.mnemonic in ("bl", "blr") and elf.string(state.get("x1")) == MESSAGE:
            require(state.get("x2") == len(MESSAGE), "目标日志字符串长度参数不符")
            candidates.append(ins.address)
        state.step(ins, elf)
    require(len(candidates) == 1, f"目标日志有效字符串调用数={len(candidates)}，需要唯一调用")
    return candidates[0]


def validate_prefix(elf, flow, guard):
    paths = flow.paths(flow.start, guard)
    require(len(paths) == 1, f"打印 guard 前路径数={len(paths)}，不能证明唯一赋值")
    state = State({"x0": THIS, "x1": OUTPUT, "sp": ("stack",)})
    conditions = []
    for ins in paths[0]:
        if ins.mnemonic in ("tbz", "tbnz", "cbz", "cbnz") or ins.mnemonic.startswith("b."):
            conditions.append((ins, state.operand(ins, ins.operands[0])))
        result = ("ready",) if ins.mnemonic == "bl" and elf.binding(ins.operands[0].imm) == READY else UNKNOWN
        state.step(ins, elf, result, strict=True)
    require([name for _, name, _ in state.calls] == [LOCK, READY],
            "guard 前调用链不再是 lock -> IsSessionReady")
    require(all(args.get("x0") == THIS for _, _, args in state.calls),
            "lock/IsSessionReady 接收者不是原始 session")
    require(len(conditions) == 2 and is_test(conditions[0][0], "tbz", "w0", 0)
            and conditions[0][1] == ("ready",), "未确认 session-ready false 分支")
    flag_test, flag_value = conditions[1]
    flag_offset = field(flag_value, 8, THIS)
    require(flag_test.mnemonic == "cbz" and flag_offset is not None,
            "未确认本地 latency 缓存标志与远程查询分支")
    output_stores = [(address, value, width) for address, destination, value, width in state.stores
                     if destination == OUTPUT]
    require(len(output_stores) == 1, "本地 latency 赋值不是唯一输出字段写入")
    store, value, width = output_stores[0]
    require(width == 64 and isinstance(value, tuple) and value[0] == "mul" and value[2] == 1000000,
            "输出不是缓存 latency × 1000000")
    latency_offset = field(value[1], 16, THIS)
    require(latency_offset is not None, "latency 不是原始 session 的 uint16 字段")
    for _, destination, _, _ in state.stores:
        require(destination == OUTPUT or destination == ("stack",)
                or (isinstance(destination, tuple) and destination[:2] == ("at", ("stack",))),
                "guard 前有不能证明安全的内存写入")
    require(state.get("w0") == 2 and elf.string(state.get("x1")) == TAG,
            "ShouldLog 参数不是 INFO 和 BTAudioSessionAidl")
    require(store < guard, "latency 赋值未发生在日志 guard 前")
    return state, {"latency_field": latency_offset, "cache_flag_field": flag_offset,
                   "latency_store_va": store, "not_ready_va": conditions[0][0].operands[-1].imm,
                   "remote_query_va": flag_test.operands[-1].imm}


def validate_logging(elf, flow, start, join, state, result_register, literal, layout):
    paths = flow.paths(start, join, all_exits=True)
    constructor_sites = set()
    for path in paths:
        current = state.clone()
        current.step(flow.by[layout["guard_va"]], elf, ("shouldlog",), strict=True)
        stream_value, log_object, string_object = None, None, None
        calls, put_count, literal_seen = [], 0, 0
        for ins in path:
            if ins.mnemonic not in ("bl", "blr"):
                current.step(ins, elf, strict=True)
                continue
            require(ins.mnemonic == "bl", "日志块出现间接调用")
            name = elf.binding(ins.operands[0].imm)
            result = UNKNOWN
            if name and PUT_PATTERN.fullmatch(name):
                name = "put"
            calls.append(name)
            args = [current.get(f"x{x}") for x in range(6)]
            if name == "__errno":
                result = ("errno",)
            elif name == CTOR:
                filename = elf.string(args[1])
                require(args[3] == 2 and elf.string(args[4]) == TAG,
                        "目标 LogMessage 构造级别/tag 不是 INFO/BTAudioSessionAidl")
                require(filename is not None and b"BluetoothAudioSession" in filename
                        and isinstance(args[2], int) and 0 < args[2] < 1000000
                        and args[5] == 0xffffffff, "LogMessage 文件/行号/error 参数不符")
                require(isinstance(args[0], tuple) and args[0][:2] == ("at", ("stack",)),
                        "LogMessage 对象不是栈对象")
                log_object = args[0]
                constructor_sites.add(ins.address)
            elif name == STREAM:
                require(log_object is not None and args[0] == log_object, "stream 对象流不符")
                stream_value = ("stream", log_object)
                result = stream_value
            elif name == "put":
                require(stream_value is not None and args[0] == stream_value,
                        "字符串插入未使用目标 LogMessage stream")
                if put_count == 0:
                    require(elf.string(args[1]) == b"GetPresentationPosition" and args[2] == 23,
                            "日志函数名前缀不符")
                if ins.address == literal:
                    literal_seen += 1
                    require(put_count == 3 and elf.string(args[1]) == MESSAGE
                            and args[2] == len(MESSAGE), "本地 latency 文字/参数流不符")
                put_count += 1
                result = stream_value
            elif name == TO_STRING:
                require(isinstance(args[0], tuple) and args[0][:2] == ("at", ("stack",))
                        and field(args[1], 8, THIS) is not None, "session type 字符串参数流不符")
                string_object = args[0]
                layout["session_type_field"] = field(args[1], 8, THIS)
            elif name == USHORT:
                require(args[0] == stream_value and field(args[1], 16, THIS) == layout["latency_field"],
                        "日志数值不是赋值使用的同一个 latency 字段")
                result = stream_value
            elif name == DELETE:
                require(string_object is not None and args[0] == ("load", 64, plus(string_object, 16)),
                        "日志块释放的不是 session type 临时字符串")
            elif name == DTOR:
                require(log_object is not None and args[0] == log_object, "LogMessage 析构对象不符")
            else:
                raise PatchError(f"日志块未知调用: {ins.address:#x}, {name!r}")
            current.step(ins, elf, result, strict=True)
        expected = ["__errno", CTOR, STREAM, "put", "put", TO_STRING, "put", "put", USHORT]
        require(calls in (expected + [DTOR], expected + [DELETE, DTOR]), "日志调用顺序/数量不符")
        require(literal_seen == 1 and put_count == 4, "日志路径没有唯一消费目标文字")
        require(current.get(result_register) == 1, "日志 true 路径未返回同一个成功结果")
        require(len(current.stores) == 1 and current.stores[0][1:] ==
                (("errno",), ("load", 32, ("errno",)), 32), "日志块未精确恢复 errno 或有额外状态写入")
    require(len(constructor_sites) == 1, "目标日志构造点不唯一")
    layout["constructor_va"] = constructor_sites.pop()
    layout["logging_paths"] = len(paths)


def analyze(data):
    elf = Elf(data)
    flow = Flow(elf.function())
    literal = literal_calls(elf, flow)
    candidates = []
    for ins in flow.instructions:
        if not is_test(ins, "tbnz", "w0", 0):
            continue
        zero = flow.by.get(ins.address + 4)
        branch = flow.by.get(ins.address + 8)
        if zero is None or branch is None or zero.mnemonic != "mov" or branch.mnemonic != "b":
            continue
        if (len(zero.operands) != 2 or zero.operands[0].type != ARM64_OP_REG
                or zero.operands[1].type != ARM64_OP_IMM or zero.operands[1].imm != 1):
            continue
        target, join = ins.operands[-1].imm, branch.operands[0].imm
        try:
            paths = flow.paths(target, join, all_exits=True)
        except PatchError:
            continue
        if all(any(i.address == literal for i in path) for path in paths):
            candidates.append((ins, zero, branch, target, join))
    require(len(candidates) == 1, f"目标日志 guard 候选数={len(candidates)}，需要唯一候选")
    condition, success, jump, target, join = candidates[0]
    guard = flow.by.get(condition.address - 4)
    require(guard is not None, "目标日志 guard 缺失")
    original = guard.mnemonic == "bl" and elf.binding(guard.operands[0].imm) == SHOULD
    patched = bytes(guard.bytes) == ZERO_W0
    require(original or patched, "guard 原指令既非 ShouldLog 调用，也非本补丁 MOV W0,WZR")
    state, layout = validate_prefix(elf, flow, guard.address)
    layout.update(guard_va=guard.address, guard_file_offset=elf.offset(guard.address, 4, True),
                  function_va=flow.start, function_size=flow.end - flow.start,
                  literal_call_va=literal, log_entry_va=target, success_join_va=join,
                  condition_va=condition.address)
    result_register = reg_name(success, success.operands[0])
    require(result_register.startswith("w") and 19 <= int(result_register[1:]) <= 28,
            "成功结果未使用独立 callee-saved 寄存器")
    validate_logging(elf, flow, target, join, state, result_register, literal, layout)
    state.step(guard, elf, 0, strict=True)
    state.step(success, elf, strict=True)
    returns = [i for i in flow.instructions if i.mnemonic == "ret"]
    require(len(returns) == 1, "返回出口不唯一")
    epilogues = flow.paths(join, returns[0].address)
    require(len(epilogues) == 1, "成功出口到返回存在多个路径")
    current = state.clone()
    for ins in epilogues[0]:
        current.step(ins, elf, strict=True)
    require([name for _, name, _ in current.calls] == [UNLOCK]
            and current.calls[0][2].get("x0") == THIS and current.get("x0") == 1,
            "跳过日志后不能证明 session 解锁及原有成功返回")
    require(not current.stores, "成功返回路径出现额外状态写入")
    layout["result_register"] = result_register
    return elf, layout, "already_patched" if patched else "patched"


def patch_bytes(data):
    """Return a candidate and report; input is immutable and never written here."""
    elf, layout, status = analyze(data)
    offset = layout["guard_file_offset"]
    before = data[offset:offset + 4]
    output = data if status == "already_patched" else data[:offset] + ZERO_W0 + data[offset + 4:]
    # Re-resolve the actual resulting ELF, including all flow/argument checks.
    if status == "patched":
        _, after_layout, after_status = analyze(output)
        require(after_status == "already_patched" and after_layout == layout,
                "候选重复解析没有识别到同一个已修 guard")
    return output, {"schema": 1, "status": status, "target_symbol": FUNCTION,
                    "target_message": MESSAGE.decode(), "input_size": len(data),
                    "changed_instructions": 0 if status == "already_patched" else 1,
                    "original_instruction_hex": before.hex(), "candidate_instruction_hex": ZERO_W0.hex(),
                    "layout": layout, "boundaries": ["no_device_validation", "single_current_ELF_instruction"]}


def no_symlinks(path):
    absolute = Path(os.path.abspath(path))
    for part in (absolute, *absolute.parents):
        require(not part.is_symlink(), f"不接受符号链接路径: {part}")
    return absolute


def write_candidate(path, data, source):
    destination = no_symlinks(path)
    require(destination.parent.is_dir(), f"候选父目录不存在: {destination.parent}")
    require(not destination.exists() or destination.is_file(), "候选输出不是普通文件")
    source_stat = source.stat()
    fd, temporary = tempfile.mkstemp(prefix=".audio-hal-", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.chown(temporary, source_stat.st_uid, source_stat.st_gid)
        os.chmod(temporary, stat.S_IMODE(source_stat.st_mode))
        shutil.copystat(source, temporary, follow_symlinks=False)
        require(os.stat(temporary).st_uid == source_stat.st_uid
                and os.stat(temporary).st_gid == source_stat.st_gid
                and stat.S_IMODE(os.stat(temporary).st_mode) == stat.S_IMODE(source_stat.st_mode),
                "候选属主/模式未保持输入值")
        require(all(os.getxattr(source, name) == os.getxattr(temporary, name)
                    for name in os.listxattr(source)), "候选没有保持全部输入 xattrs")
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        source, output, report = map(no_symlinks, (args.input, args.output, args.report))
        require(source.is_file(), "输入不是普通文件")
        require(len({source, output, report}) == 3, "输入、候选和记录路径必须独立")
        require(report.parent.is_dir() and output.parent.is_dir(), "输出父目录不存在")
        require(not report.exists() or report.is_file(), "记录路径不是普通文件")
        if output.exists():
            require(not os.path.samefile(source, output), "候选输出与输入为同一个文件")
        if report.exists():
            require(not os.path.samefile(source, report)
                    and not (output.exists() and os.path.samefile(output, report)), "记录路径与库文件重合")
        candidate, record = patch_bytes(source.read_bytes())
        record["input"] = str(source)
        record["output"] = str(output)
        # All recognition and destination checks have passed before mutation.
        write_candidate(output, candidate, source)
        report.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"audio-hal: {record['status']}, {record['changed_instructions']} instruction(s)")
        return 0
    except (PatchError, ELFError, OSError, ValueError, TypeError, KeyError, lzma.LZMAError) as error:
        print(f"audio-hal: 拒绝修改: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
