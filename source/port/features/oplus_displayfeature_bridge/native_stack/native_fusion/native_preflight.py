"""Read current ELF symbols and validate the sensor ABI used by the fusion bridge.

No target execution, hashes, fixed virtual addresses, or binary mutations.
This validates a finite observed layout contract, not arbitrary future ABI.
"""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.elf.elffile import ELFFile


ON_FIRST = "_ZN7android13SensorService10onFirstRefEv"
INSTANCE = "_ZN7android9SingletonINS_12SensorDeviceEE9sInstanceE"
LOCK = "_ZN7android9SingletonINS_12SensorDeviceEE5sLockE"
LIST = "_ZN7android12SensorDevice13getSensorListEPPK8sensor_t"
MAGIC_INV_13 = 0x4EC4EC4EC4EC4EC5  # Multiplicative inverse of 13 mod 2^64 (104 == 8 * 13).


def sleb(data, at):
    value = shift = 0
    while True:
        if at >= len(data) or shift >= 70:
            raise ValueError("malformed packed relocation")
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            if byte & 0x40:
                value |= -(1 << shift)
            return value, at


def packed_relocations(data):
    if data[:4] != b"APS2":
        raise ValueError("unknown Android relocation encoding")
    at = 4
    count, at = sleb(data, at)
    offset, at = sleb(data, at)
    addend = 0
    result = []
    while len(result) < count:
        group, at = sleb(data, at)
        flags, at = sleb(data, at)
        if group <= 0 or len(result) + group > count or flags & ~15:
            raise ValueError("invalid packed relocation group")
        if flags & 2:
            delta, at = sleb(data, at)
        if flags & 1:
            info, at = sleb(data, at)
        if flags & 8 and flags & 4:
            adelta, at = sleb(data, at)
        for _ in range(group):
            if not flags & 2:
                delta, at = sleb(data, at)
            offset += delta
            if not flags & 1:
                info, at = sleb(data, at)
            if flags & 8:
                if not flags & 4:
                    adelta, at = sleb(data, at)
                addend += adelta
            else:
                addend = 0
            result.append((offset, info >> 32, info & 0xFFFFFFFF, addend))
    if len(result) != count or at != len(data):
        raise ValueError("packed relocation count mismatch")
    return result


class Image:
    def __init__(self, path):
        self.path = Path(path)
        self.bytes = self.path.read_bytes()
        self.elf = ELFFile(io.BytesIO(self.bytes))
        if self.elf["e_machine"] != "EM_AARCH64" or self.elf.elfclass != 64:
            raise ValueError("fusion bridge requires ELF64 AArch64")
        self.syms = list(self.elf.get_section_by_name(".dynsym").iter_symbols())
        self.named = {s.name: s for s in self.syms}
        self.reloc = {}
        for sec in self.elf.iter_sections():
            if sec["sh_type"] == 0x60000002:
                symtab = self.elf.get_section(sec["sh_link"]) if sec["sh_link"] else None
                for off, idx, typ, add in packed_relocations(sec.data()):
                    name = (symtab.get_symbol(idx).name if symtab else self.syms[idx].name) if idx else None
                    self.reloc[off] = (name, add, typ)
            elif sec["sh_type"] == "SHT_RELA":
                symtab = self.elf.get_section(sec["sh_link"]) if sec["sh_link"] else None
                for r in sec.iter_relocations():
                    idx = r["r_info_sym"]
                    name = (symtab.get_symbol(idx).name if symtab else self.syms[idx].name) if idx else None
                    self.reloc[r["r_offset"]] = (name, r["r_addend"], r["r_info_type"])
        self.cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.cs.detail = True

    def read(self, va, size):
        hits = [
            seg for seg in self.elf.iter_segments()
            if seg["p_type"] == "PT_LOAD" and seg["p_vaddr"] <= va and va + size <= seg["p_vaddr"] + seg["p_filesz"]
        ]
        if len(hits) != 1:
            raise ValueError("requested code/data range is not uniquely file-backed")
        seg = hits[0]
        off = seg["p_offset"] + va - seg["p_vaddr"]
        return self.bytes[off:off + size]

    def symbol(self, name):
        rows = [s for s in self.syms if s.name == name and s["st_shndx"] != "SHN_UNDEF"]
        if len(rows) != 1:
            raise ValueError("missing/ambiguous symbol: " + name)
        return rows[0]

    def body(self, name, cap=None):
        s = self.symbol(name)
        size = s["st_size"] if cap is None else min(cap, s["st_size"])
        return list(self.cs.disasm(self.read(s["st_value"], size), s["st_value"]))

    def got_references(self, insns):
        regs = {}
        out = []
        for ins in insns:
            ops = ins.operands
            if ins.mnemonic == "adrp" and len(ops) == 2:
                regs[ins.reg_name(ops[0].reg)] = ops[1].imm
            elif ins.mnemonic == "add" and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
                src = ins.reg_name(ops[1].reg)
                dst = ins.reg_name(ops[0].reg)
                if src in regs:
                    regs[dst] = regs[src] + ops[2].imm
                else:
                    regs.pop(dst, None)
            elif ins.mnemonic == "ldr" and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
                base = ins.reg_name(ops[1].mem.base)
                dst = ins.reg_name(ops[0].reg)
                if base in regs and ops[1].mem.index == 0:
                    slot = regs[base] + ops[1].mem.disp
                    rel = self.reloc.get(slot)
                    if rel:
                        out.append({
                            "instruction": ins.address,
                            "slot": slot,
                            "symbol": rel[0],
                            "addend": rel[1],
                            "type": rel[2],
                        })
                regs.pop(dst, None)
            else:
                _reads, writes = ins.regs_access()
                for wreg in writes:
                    regs.pop(ins.reg_name(wreg), None)
        return out


def _verify_get_sensor_list_body(insns):
    """Symbolically verify getSensorList stores vector.begin to *list and returns (end - begin) / 104."""
    if not insns or insns[-1].mnemonic != "ret":
        return False
    regs = {"x0": "this", "x1": "out_list"}
    consts = {}
    stored_begin = False
    for ins in insns[:-1]:
        mn = ins.mnemonic
        ops = ins.operands
        if mn in ("bti", "nop", "paciasp", "autiasp"):
            continue
        if mn == "ldr" and len(ops) == 2 and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_MEM:
            dst = ins.reg_name(ops[0].reg)
            mem = ops[1].mem
            base = regs.get(ins.reg_name(mem.base))
            if base == "this" and mem.index == 0 and mem.disp == 0x18:
                regs[dst] = "vec_begin"
                consts.pop(dst, None)
                continue
            if base == "this" and mem.index == 0 and mem.disp == 0x20:
                regs[dst] = "vec_end"
                consts.pop(dst, None)
                continue
            return False
        if mn == "ldp" and len(ops) == 3 and ops[2].type == ARM64_OP_MEM:
            mem = ops[2].mem
            if regs.get(ins.reg_name(mem.base)) == "this" and mem.index == 0 and mem.disp == 0x18:
                d0, d1 = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
                regs[d0], regs[d1] = "vec_begin", "vec_end"
                consts.pop(d0, None)
                consts.pop(d1, None)
                continue
            return False
        if mn == "str" and len(ops) == 2 and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_MEM:
            src = regs.get(ins.reg_name(ops[0].reg))
            mem = ops[1].mem
            if src == "vec_begin" and regs.get(ins.reg_name(mem.base)) == "out_list" and mem.index == 0 and mem.disp == 0:
                stored_begin = True
                continue
            return False
        if mn == "sub" and len(ops) == 3 and all(o.type == ARM64_OP_REG for o in ops):
            dst, lhs, rhs = (ins.reg_name(o.reg) for o in ops)
            if regs.get(lhs) == "vec_end" and regs.get(rhs) == "vec_begin":
                regs[dst] = "byte_diff"
                consts.pop(dst, None)
                continue
            return False
        if mn in ("asr", "lsr") and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
            dst, src = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            if regs.get(src) == "byte_diff" and ops[2].imm == 3:
                regs[dst] = "qword_diff"
                consts.pop(dst, None)
                continue
            return False
        if mn in ("mov", "movz") and len(ops) == 2 and ops[0].type == ARM64_OP_REG:
            dst = ins.reg_name(ops[0].reg)
            if ops[1].type == ARM64_OP_IMM:
                shift = ops[1].shift.value if ops[1].shift.type else 0
                consts[dst] = ((ops[1].imm << shift) if mn == "movz" else ops[1].imm) & 0xFFFFFFFFFFFFFFFF
                regs.pop(dst, None)
                continue
            if ops[1].type == ARM64_OP_REG:
                src = ins.reg_name(ops[1].reg)
                if src in regs:
                    regs[dst] = regs[src]
                    consts.pop(dst, None)
                elif src in consts:
                    consts[dst] = consts[src]
                    regs.pop(dst, None)
                else:
                    return False
                continue
        if mn == "movk" and len(ops) == 2 and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_IMM:
            dst = ins.reg_name(ops[0].reg)
            shift = ops[1].shift.value if ops[1].shift.type else 0
            prev = consts.get(dst, 0)
            consts[dst] = ((prev & ~(0xFFFF << shift)) | ((ops[1].imm & 0xFFFF) << shift)) & 0xFFFFFFFFFFFFFFFF
            regs.pop(dst, None)
            continue
        if mn == "mul" and len(ops) == 3 and all(o.type == ARM64_OP_REG for o in ops):
            dst, a, b = (ins.reg_name(o.reg) for o in ops)
            if (regs.get(a) == "qword_diff" and consts.get(b) == MAGIC_INV_13) or (
                regs.get(b) == "qword_diff" and consts.get(a) == MAGIC_INV_13
            ):
                regs[dst] = "count_104"
                consts.pop(dst, None)
                continue
            return False
        if mn in ("udiv", "sdiv") and len(ops) == 3 and all(o.type == ARM64_OP_REG for o in ops):
            dst, a, b = (ins.reg_name(o.reg) for o in ops)
            if (regs.get(a) == "byte_diff" and consts.get(b) == 104) or (
                regs.get(a) == "qword_diff" and consts.get(b) == 13
            ):
                regs[dst] = "count_104"
                consts.pop(dst, None)
                continue
            return False
        return False
    return stored_begin and regs.get("x0") == "count_104"


def sensor_contract(path):
    img = Image(path)
    on = img.body(ON_FIRST)
    lst = img.body(LIST)
    if img.symbol(INSTANCE)["st_size"] != 8 or img.symbol(LOCK)["st_size"] != 40:
        raise ValueError("SensorDevice singleton pointer/lock layout changed")
    if not _verify_get_sensor_list_body(lst):
        raise ValueError("getSensorList does not match verified sensor_t vector/104-byte stride contract")
    candidates = []
    for i in on:
        if i.mnemonic != "bl" or not i.operands or i.operands[0].type != ARM64_OP_IMM:
            continue
        addr = i.operands[0].imm
        try:
            raw = img.read(addr, 192)
            body = []
            for ins in img.cs.disasm(raw, addr):
                body.append(ins)
                if ins.mnemonic == "ret":
                    break
            refs = img.got_references(body)
        except ValueError:
            continue
        names = {r["symbol"] for r in refs}
        if INSTANCE in names and LOCK in names:
            candidates.append({
                "caller": i.address,
                "target": addr,
                "got_references": refs,
                "body": [{"address": x.address, "mnemonic": x.mnemonic, "operands": x.op_str} for x in body],
            })
    unique = {x["target"]: x for x in candidates}
    if len(unique) != 1:
        raise ValueError("onFirstRef SensorDevice::getInstance candidate missing/ambiguous")
    getter = next(iter(unique.values()))
    required = [
        ON_FIRST,
        INSTANCE,
        LOCK,
        LIST,
        "_ZN7android12SensorDevice8activateEPvii",
        "_ZN7android12SensorDevice5batchEPviill",
        "_ZN7android13SensorService14registerSensorENSt3__110shared_ptrINS_15SensorInterfaceEEEbbi",
    ]
    for name in required:
        img.symbol(name)
    return {
        "path": str(img.path),
        "status": "passed-static-contract",
        "machine": "AArch64",
        "sensor_stride": 104,
        "singleton_getter": getter,
        "symbols": {n: {"va": img.symbol(n)["st_value"], "size": img.symbol(n)["st_size"]} for n in required},
        "rawlist_body": [{"address": x.address, "mnemonic": x.mnemonic, "operands": x.op_str} for x in lst],
        "limitations": [
            "Addresses are derived from this input and are not reusable patch constants.",
            "Runtime hook BTI/PAC/prologue safety and other SensorService/SensorInterface fields require separate checks.",
            "This finite getSensorList/body contract rejects future layout drift rather than guaranteeing it.",
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("sensorservice", type=Path)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    result = sensor_contract(a.sensorservice)
    a.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "output": str(a.output), "getter": hex(result["singleton_getter"]["target"])}))


if __name__ == "__main__":
    main()
