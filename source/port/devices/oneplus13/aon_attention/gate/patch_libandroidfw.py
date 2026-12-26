#!/usr/bin/env python3
"""Live ARM64 ELF patcher for system/system/lib64/libandroidfw.so.

Exposes android.miui:bool/config_aon_screen_off_available=true dynamically
when ro.miui.support.aon.faceaoc=1, resolving stack-frame offsets, registers,
PLT entries, and resource IDs live from the current ROM inputs so future Xiaomi
OTA builds require zero hardcoded offset maintenance.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path
import platform
import re
import struct
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.elf.elffile import ELFFile

NAMESPACE = "android.miui"
GATE = "config_aon_screen_off_available"
GET_RESOURCE = "_ZNK7android13AssetManager211GetResourceEjbt"
GET_NAME = "_ZNK7android13AssetManager215GetResourceNameEj"
FIND_ENTRY = "_ZNK7android13AssetManager29FindEntryEjtbb"
TO_NAME = "_ZN7android14ToResourceNameERKNS_13StringPoolRefES2_NSt3__117basic_string_viewIcNS3_11char_traitsIcEEEE"
NOP_BRANCH = 0x14000000
NOP_CALL = 0x94000000
PROPERTY_GET = "__system_property_get"
JNI_METHOD = b"nativeGetResourceValue\0"
JNI_SIGNATURE = b"(JISLandroid/util/TypedValue;Z)I\0"
AOC_PROP_BYTES = b"ro.miui.support.aon.faceaoc\0"


def check(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def exactly_one(items, what: str):
    candidates = list(items)
    check(len(candidates) == 1, f"expected one {what}, found {len(candidates)}")
    return candidates[0]


def aapt_report(executable: Path, *args: str) -> str:
    return subprocess.check_output([str(executable), *args], text=True, encoding="utf-8")


def resource_ids(aapt: Path, apk: Path, prop: Path) -> tuple[dict[str, int], dict[str, str]]:
    props_map = {}
    for line in prop.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            props_map[k.strip()] = v.strip()
    version = props_map.get("ro.product.build.version.incremental", "")
    fingerprint = props_map.get("ro.product.build.fingerprint", "")
    check(bool(version), "product build.prop missing ro.product.build.version.incremental")

    badging = aapt_report(aapt, "dump", "badging", str(apk))
    check(
        re.search(r"^package: name='com\.miui\.rom'(?:\s|$)", badging) is not None,
        "APK must be com.miui.rom framework-ext-res",
    )
    lines = aapt_report(aapt, "dump", "resources", str(apk)).splitlines()
    ids: dict[str, int] = {}
    namespace = ""
    names = (GATE, "config_aon_screen_on_available", "config_aon_anti_burn_available")
    for pos, line in enumerate(lines):
        package = re.fullmatch(r"\s*Package name=(\S+) id=[0-9a-fA-F]+\s*", line)
        if package:
            namespace = package[1]
        res = re.fullmatch(r"\s*resource (0x[\da-fA-F]{8}) bool/(\S+)\s+PUBLIC\s*", line)
        if namespace != NAMESPACE or not res or res[2] not in names:
            continue
        check(res[2] not in ids, f"duplicate bool/{res[2]}")
        values = []
        i = pos + 1
        while i < len(lines) and re.match(r"\s*\(", lines[i]):
            values.append(lines[i].strip())
            i += 1
        check(values == ["() false"], f"expected default-false bool/{res[2]}, found {values}")
        ids[res[2]] = int(res[1], 16)
    check(set(ids) == set(names) and len(set(ids.values())) == len(names), "missing/aliased MIUI resource IDs")
    check((ids[GATE] & 0xFFFF0000) == (ids[names[1]] & 0xFFFF0000), "screen resources not in same boolean type")
    return ids, {"incremental": version, "fingerprint": fingerprint}


def branch(source: int, dest: int, opcode: int = NOP_BRANCH) -> bytes:
    off = dest - source
    check(off % 4 == 0 and -(1 << 27) <= off < (1 << 27), "ARM64 branch is not encodable")
    return struct.pack("<I", opcode | ((off // 4) & 0x3FFFFFF))


class Library:
    def __init__(self, data: bytes):
        self.data = data
        self.elf = ELFFile(BytesIO(data))
        check(
            self.elf.elfclass == 64
            and self.elf.little_endian
            and self.elf["e_machine"] == "EM_AARCH64"
            and self.elf["e_type"] == "ET_DYN",
            "expected little-endian AArch64 DSO",
        )
        self.dis = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        self.dis.detail = True
        self.loads = sorted(
            [(i, s) for i, s in enumerate(self.elf.iter_segments()) if s["p_type"] == "PT_LOAD"],
            key=lambda x: x[1]["p_vaddr"],
        )

    def read(self, address: int, amount: int) -> bytes:
        f = self.offset(address, amount)
        return self.data[f : f + amount]

    def offset(self, address: int, amount: int = 4, execute: bool = False) -> int:
        _, s = exactly_one(
            [
                (i, s)
                for i, s in self.loads
                if s["p_vaddr"] <= address and address + amount <= s["p_vaddr"] + s["p_filesz"]
            ],
            f"file-backed PT_LOAD for {address:#x}",
        )
        check(not execute or s["p_flags"] == 5, "location is outside an RX-only LOAD")
        return s["p_offset"] + address - s["p_vaddr"]

    def decode(self, address: int, width: int):
        instructions = list(self.dis.disasm(self.read(address, width), address))
        check(len(instructions) * 4 == width, f"non-instruction bytes at {address:#x}")
        return instructions

    def function(self, name: str):
        rows = self.elf.get_section_by_name(".dynsym").get_symbol_by_name(name) or []
        sym = exactly_one(rows, f"dynamic function {name}")
        addr, size = sym["st_value"], sym["st_size"]
        check(
            sym["st_info"]["type"] == "STT_FUNC" and sym["st_shndx"] != "SHN_UNDEF" and 0 < size < 65_536,
            f"missing or unexpected function {name}",
        )
        self.offset(addr, size, execute=True)
        return self.decode(addr, size)

    def jump_slot(self, stub: int, name: str) -> int:
        instructions = self.decode(stub, 16)
        # Accept optional BTI landing pad (`bti c` / `hint #34`) on PLT stubs
        if instructions[0].mnemonic in ("bti", "hint"):
            instructions = self.decode(stub + 4, 16)
        check(
            [i.mnemonic for i in instructions] == ["adrp", "ldr", "add", "br"] and instructions[3].op_str == "x17",
            "unknown PLT form",
        )
        page = instructions[0].operands[1].imm
        disp = instructions[1].operands[1].mem.disp
        check(
            [i.op_str.split(", ")[0] for i in instructions[:3]] == ["x16", "x17", "x16"]
            and instructions[2].operands[2].imm == disp
            and instructions[1].op_str.startswith("x17, [x16"),
            "PLT argument layout changed",
        )
        got = page + disp
        rela = self.elf.get_section_by_name(".rela.plt")
        r = exactly_one((r for r in rela.iter_relocations() if r["r_offset"] == got), "PLT relocation")
        symtab = self.elf.get_section(rela["sh_link"])
        check(r["r_info_type"] == 1026 and symtab.get_symbol(r["r_info_sym"]).name == name, f"call is not bound to {name}")
        return got

    def import_plt(self, name: str) -> int:
        rela = self.elf.get_section_by_name(".rela.plt")
        symbols = self.elf.get_section(rela["sh_link"])
        target = exactly_one(
            (
                r["r_offset"]
                for r in rela.iter_relocations()
                if r["r_info_type"] == 1026 and symbols.get_symbol(r["r_info_sym"]).name == name
            ),
            f"{name} JUMP_SLOT",
        )
        plt = self.elf.get_section_by_name(".plt")
        instructions = self.decode(plt["sh_addr"], plt["sh_size"])
        entries = []
        for idx in range(len(instructions) - 3):
            a, b = instructions[idx], instructions[idx + 1]
            if (
                a.mnemonic == "adrp"
                and a.op_str.startswith("x16, ")
                and b.mnemonic == "ldr"
                and b.op_str.startswith("x17, [x16")
                and a.operands[1].imm + b.operands[1].mem.disp == target
                and [i.mnemonic for i in instructions[idx : idx + 4]] == ["adrp", "ldr", "add", "br"]
            ):
                stub_addr = instructions[idx - 1].address if idx > 0 and instructions[idx - 1].mnemonic in ("bti", "hint") else a.address
                entries.append(stub_addr)
        address = exactly_one(entries, f"{name} PLT entry")
        check(self.jump_slot(address, name) == target, "import GOT mismatch")
        return address


def text(i) -> str:
    return f"{i.mnemonic} {i.op_str}".strip()


def immediate(i) -> int:
    check(i.operands[-1].type == ARM64_OP_IMM, "branch operand is not a direct target")
    return i.operands[-1].imm


def reg_num(name: str) -> int | None:
    m = re.fullmatch(r"[wx](\d+)", name)
    return int(m.group(1)) if m else None


def check_jni(runtime: Library) -> dict[str, int]:
    rodata = runtime.elf.get_section_by_name(".rodata")
    native = exactly_one(re.finditer(re.escape(JNI_METHOD), rodata.data()), "nativeGetResourceValue name in JNI library")
    name = rodata["sh_addr"] + native.start()
    relro = runtime.elf.get_section_by_name(".data.rel.ro")
    entry = exactly_one(
        (x.start() for x in re.finditer(re.escape(struct.pack("<Q", name)), relro.data()) if x.start() % 8 == 0),
        "nativeGetResourceValue JNI row",
    )
    signature, func = struct.unpack_from("<QQ", relro.data(), entry + 8)
    check(runtime.read(signature, len(JNI_SIGNATURE)) == JNI_SIGNATURE, "AssetManager JNI signature drifted")
    # Dynamically scan bounded instruction window from JNI entry (without hardcoded 0x11c size)
    _, rx_seg = exactly_one(
        [(i, s) for i, s in runtime.loads if s["p_vaddr"] <= func < s["p_vaddr"] + s["p_filesz"]],
        "JNI function PT_LOAD",
    )
    max_window = min(0x400, (rx_seg["p_vaddr"] + rx_seg["p_filesz"] - func) & ~3)
    bl_targets = []
    for off in range(0, max_window, 4):
        chunk = list(runtime.dis.disasm(runtime.read(func + off, 4), func + off))
        if not chunk:
            break
        inst = chunk[0]
        if inst.mnemonic == "bl" and inst.operands[-1].type == ARM64_OP_IMM:
            try:
                runtime.jump_slot(inst.operands[-1].imm, GET_RESOURCE)
                bl_targets.append(inst.operands[-1].imm)
                break
            except ValueError:
                pass
    plt = exactly_one(bl_targets, "JNI GetResource PLT call")
    return {
        "asset_manager_value_va": func,
        "asset_manager_value_jni_row_va": relro["sh_addr"] + entry,
        "asset_manager_value_get_resource_plt_va": plt,
    }


def gnu_build_id(elf: ELFFile) -> str:
    notes = elf.get_section_by_name(".note.gnu.build-id")
    if notes is None:
        return ""
    descs = [n["n_desc"] for n in notes.iter_notes()]
    return descs[0] if descs else ""


def _resolve_x8_sp_offset(ins, call_idx: int) -> int:
    """Walk backwards from a `bl FindEntry` call to find how x8 = sp + offset was set."""
    for j in range(call_idx - 1, max(-1, call_idx - 24), -1):
        inst = ins[j]
        s = text(inst)
        if inst.mnemonic in ("bl", "blr", "ret") or s.startswith("b.") or inst.mnemonic in ("b", "cbz", "cbnz", "tbz", "tbnz"):
            break
        m_mov = re.fullmatch(r"mov x8, sp", s)
        if m_mov:
            return 0
        m_add = re.fullmatch(r"add x8, sp, #(0x[0-9a-fA-F]+|\d+)", s)
        if m_add:
            return int(m_add.group(1), 0)
    raise ValueError("unable to resolve x8 stack buffer offset before FindEntry call")


def _resolve_package_field_offset(name_ins, find_plt: int, to_name_plt: int) -> int:
    """Derive offsetof(FindEntryResult, package_name) dynamically from GetResourceName."""
    find_calls = [idx for idx, i in enumerate(name_ins) if i.mnemonic == "bl" and i.operands[-1].type == ARM64_OP_IMM and i.operands[-1].imm == find_plt]
    to_calls = [idx for idx, i in enumerate(name_ins) if i.mnemonic == "bl" and i.operands[-1].type == ARM64_OP_IMM and i.operands[-1].imm == to_name_plt]
    check(len(find_calls) >= 1 and len(to_calls) >= 1, "GetResourceName missing FindEntry or ToResourceName PLT call")
    f_idx = find_calls[0]
    t_idx = next((idx for idx in to_calls if idx > f_idx), -1)
    check(t_idx > f_idx, "ToResourceName does not follow FindEntry in GetResourceName")
    base_off = _resolve_x8_sp_offset(name_ins, f_idx)
    # Between FindEntry and ToResourceName, locate `ldr xP, [sp, #off]` followed by SSO `ldrb wF, [xP]` + `ldp ..., [xP, #8]`
    candidates = []
    window = name_ins[f_idx + 1 : t_idx]
    for k, inst in enumerate(window):
        m = re.fullmatch(r"ldr (x\d+), \[sp(?:, #(0x[0-9a-fA-F]+|\d+))?\]", text(inst))
        if not m:
            continue
        ptr_reg = m.group(1)
        sp_off = int(m.group(2), 0) if m.group(2) else 0
        tail_texts = [text(x) for x in window[k + 1 : k + 14]]
        has_sso_flag = any(re.fullmatch(rf"ldrb w\d+, \[{ptr_reg}\]", t) for t in tail_texts)
        has_sso_long = any(re.fullmatch(rf"ldp x\d+, x\d+, \[{ptr_reg}, #8\]", t) for t in tail_texts)
        sets_sv_x2 = any(t.startswith(("csinc x2,", "csel x2,")) for t in tail_texts)
        sets_sv_x3 = any(t.startswith(("csel x3,", "csinc x3,")) for t in tail_texts)
        if has_sso_flag and has_sso_long and sets_sv_x2 and sets_sv_x3 and sp_off >= base_off:
            candidates.append(sp_off - base_off)
    return exactly_one(candidates, "FindEntryResult::package_name offset in GetResourceName")


def model(library: Library) -> dict:
    get = library.function(GET_RESOURCE)
    name = library.function(GET_NAME)
    library.function(FIND_ENTRY)

    find_plt = library.import_plt(FIND_ENTRY)
    to_name_plt = library.import_plt(TO_NAME)

    # 1. Dynamically locate prologue register captures (`out_reg = x8`, `resid_reg = w1`) and FindEntry call in GetResource
    get_find_indices = [
        idx for idx, i in enumerate(get) if i.mnemonic == "bl" and i.operands[-1].type == ARM64_OP_IMM and i.operands[-1].imm == find_plt
    ]
    check(len(get_find_indices) >= 1, "GetResource does not call FindEntry PLT")
    first_find_idx = get_find_indices[0]

    out_reg = None
    resid_reg = None
    for inst in get[:first_find_idx]:
        s = text(inst)
        m_out = re.fullmatch(r"mov (x(?:19|2[0-8])), x8", s)
        if m_out:
            out_reg = m_out.group(1)
        m_res = re.fullmatch(r"mov (w(?:19|2[0-8])), w1", s)
        if m_res:
            resid_reg = m_res.group(1)
    check(out_reg is not None and resid_reg is not None, "could not resolve callee-saved out_reg or resid_reg in GetResource")

    find_sp_off = _resolve_x8_sp_offset(get, first_find_idx)
    pkg_field_off = _resolve_package_field_offset(name, find_plt, to_name_plt)
    pkg_sp_off = find_sp_off + pkg_field_off

    # 2. Dynamically locate the scalar selected-value commit block in GetResource
    # Look for `strb w_type, [out_reg, #0xc]` inside a commit sequence that also writes `[out_reg, #4]`/`#8` and `resid_reg`
    commit_hits = []
    for idx in range(first_find_idx + 1, len(get)):
        m_type = re.fullmatch(rf"strb (w\d+), \[{out_reg}, #0xc\]", text(get[idx]))
        if not m_type:
            continue
        type_w = m_type.group(1)
        block_end = min(len(get), idx + 16)
        block_texts = [text(x) for x in get[idx:block_end]]
        # Verify resid_reg is committed to out_reg in this block
        if not any(resid_reg in t and f"[{out_reg}," in t for t in block_texts):
            continue
        # Identify scalar data register written to [out_reg, #8] (either `stp w_cookie, w_data, [out_reg, #4]` or `str w_data, [out_reg, #8]`)
        data_w = None
        cookie_w = None
        for t in block_texts:
            m_stp = re.fullmatch(rf"stp (w\d+), (w\d+), \[{out_reg}, #4\]", t)
            if m_stp:
                cookie_w, data_w = m_stp.group(1), m_stp.group(2)
                break
            m_str = re.fullmatch(rf"str (w\d+), \[{out_reg}, #8\]", t)
            if m_str:
                data_w = m_str.group(1)
                break
        if data_w is None:
            continue
        commit_hits.append((idx, type_w, data_w, cookie_w))

    strb_idx, type_w, data_w, cookie_w = exactly_one(commit_hits, "scalar selected-value commit in GetResource")

    # 3. Locate hook instruction right before strb_idx (either `ldr data_w, [sp, #data_sp_off]` or already-patched `b <stub>`)
    already = False
    hook_idx = None
    data_sp_off = None
    if strb_idx >= 1 and get[strb_idx - 1].mnemonic == "b" and AOC_PROP_BYTES in library.data:
        already = True
        hook_idx = strb_idx - 1
        # Recover data_sp_off from the stub's first instruction
        stub_va = immediate(get[hook_idx])
        stub_first = library.decode(stub_va, 4)[0]
        m_ldr = re.fullmatch(rf"ldr {data_w}, \[sp(?:, #(0x[0-9a-fA-F]+|\d+))?\]", text(stub_first))
        check(m_ldr is not None, "existing stub does not start with expected scalar load")
        data_sp_off = int(m_ldr.group(1), 0) if m_ldr.group(1) else 0
    else:
        for back in range(strb_idx - 1, max(first_find_idx, strb_idx - 8), -1):
            t = text(get[back])
            if get[back].mnemonic in ("bl", "blr", "b", "cbz", "cbnz", "tbz", "tbnz") or t.startswith("b."):
                break
            m_ldr = re.fullmatch(rf"ldr {data_w}, \[sp(?:, #(0x[0-9a-fA-F]+|\d+))?\]", t)
            if m_ldr:
                hook_idx = back
                data_sp_off = int(m_ldr.group(1), 0) if m_ldr.group(1) else 0
                break
        check(hook_idx is not None and data_sp_off is not None, "could not locate scalar data stack load before commit")
        # Ensure nothing between hook_idx+1 and strb_idx clobbers data_w/type_w/out_reg/resid_reg
        for mid in range(hook_idx + 1, strb_idx):
            check(
                not re.search(rf"\b({data_w}|x{data_w[1:]}|{type_w}|x{type_w[1:]})\b", text(get[mid])),
                "intervening instruction touches data/type register before strb",
            )

    # 4. Dynamically choose 4 caller-saved scratch registers (from 11..17 excluding 16/17 PLT scratch and live regs)
    # Scan forward from strb_idx until the end of this return basic block (`ret` or unconditional `b`)
    tail_end = strb_idx
    while tail_end < len(get) and get[tail_end].mnemonic not in ("ret", "b"):
        tail_end += 1
    used_nums = {
        reg_num(out_reg),
        reg_num(resid_reg),
        reg_num(type_w),
        reg_num(data_w),
        reg_num(cookie_w) if cookie_w else -1,
    }
    for inst in get[hook_idx + 1 : min(len(get), tail_end + 1)]:
        for m_r in re.finditer(r"\b[wx](\d+)\b", text(inst)):
            used_nums.add(int(m_r.group(1)))
    scratch_pool = [r for r in (11, 12, 13, 14, 15, 9, 10, 8) if r not in used_nums]
    check(len(scratch_pool) >= 4, f"insufficient dead scratch registers at hook site (available: {scratch_pool})")
    scratch = scratch_pool[:4]

    # Pick save_pair_x for stp TYPE_X, SAVE_PAIR_X in stub
    type_num = reg_num(type_w)
    save_pair_num = reg_num(cookie_w) if cookie_w and reg_num(cookie_w) != type_num else next(
        r for r in range(8, 16) if r != type_num and r not in scratch and r != reg_num(data_w)
    )

    return {
        "already_patched": already,
        "gnu_build_id": gnu_build_id(library.elf),
        "function_va": get[0].address,
        "function_size": 4 * len(get),
        "hook_va": get[hook_idx].address,
        "resume_va": get[hook_idx + 1].address,
        "find_entry_plt": find_plt,
        "scalar_va": get[strb_idx].address,
        "abi": {
            "out_reg": out_reg,
            "resid_w": resid_reg,
            "type_w": type_w,
            "type_x": f"x{type_num}",
            "save_pair_x": f"x{save_pair_num}",
            "data_w": data_w,
            "data_sp_off": data_sp_off,
            "find_sp_off": find_sp_off,
            "pkg_field_off": pkg_field_off,
            "pkg_sp_off": pkg_sp_off,
            "scratch": scratch,
        },
    }


@dataclass(frozen=True)
class Cave:
    phdr: int
    va: int
    offset: int
    old_size: int
    new_size: int


def cave(library: Library, size: int) -> Cave:
    e = library.elf
    i, rx = exactly_one([(i, s) for i, s in library.loads if s["p_flags"] == 5], "RX-only PT_LOAD")
    following = exactly_one([s for n, s in library.loads if n == i + 1], "the following PT_LOAD")
    off, va, old, align = (rx[k] for k in ("p_offset", "p_vaddr", "p_filesz", "p_align"))
    check(
        e["e_phentsize"] == 56 and old == rx["p_memsz"] and align in (4096, 16384, 65536) and following["p_flags"] in (4, 6),
        "unsupported PT_LOAD layout",
    )
    check(
        off % align == va % align == 0 and following["p_offset"] % align == following["p_vaddr"] % align == 0,
        "unaligned PT_LOAD boundary",
    )
    d = e.get_section_by_name(".dynamic")
    for tag in d.iter_tags():
        check(
            tag.entry.d_tag != "DT_TEXTREL" and not (tag.entry.d_tag == "DT_FLAGS" and tag.entry.d_val & 4),
            "text relocations could alter RX contents",
        )
    tls_list = [s for s in e.iter_segments() if s["p_type"] == "PT_TLS"]
    tls_vaddr_end = 0
    for tls in tls_list:
        if tls["p_vaddr"] < following["p_vaddr"]:
            check(tls["p_filesz"] == 0, "unexpected initialized TLS in the RX tail")
            tls_vaddr_end = max(tls_vaddr_end, tls["p_vaddr"] + tls["p_memsz"])
    code_va = (max(va + old, tls_vaddr_end) + 15) & ~15
    code_off = off + code_va - va
    end_off, end_va = code_off + size, code_va + size
    page_boundary = (va + old + max(4096, align) - 1) & ~(max(4096, align) - 1)
    check(
        va + old < code_va
        and end_va <= page_boundary
        and end_va <= following["p_vaddr"]
        and end_off <= following["p_offset"],
        "no RX extension slot in the already-mapped segment tail",
    )
    check(end_off < len(library.data) and not any(library.data[off + old : end_off]), "RX extension would overwrite nonzero bytes")
    for s in e.iter_sections():
        sat, n = s["sh_addr"], s["sh_size"]
        if s["sh_flags"] & 2 and n:
            check(sat + n <= code_va or sat >= end_va, f"stub overlaps allocated section {s.name}")
        if s["sh_type"] != "SHT_NOBITS" and n:
            sof = s["sh_offset"]
            check(sof + n <= off + old or sof >= end_off, f"RX extension overlaps file section {s.name}")
    check(all(s["p_flags"] & 3 != 3 for _, s in library.loads), "unexpected writable executable segment")
    return Cave(e["e_phoff"] + i * e["e_phentsize"], code_va, code_off, old, end_off - off)


def ndk_env(clang: Path) -> dict[str, str]:
    import os
    env = os.environ.copy()
    lib64 = clang.resolve().parents[1] / "lib64"
    if lib64.is_dir():
        cur = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{lib64}:{cur}" if cur else str(lib64)
    return env


def build_stub(clang: Path, rid: int, abi: dict, require_aoc_property: bool = True) -> bytes:
    asm = Path(__file__).with_name("screen_off_gate.S")
    s0, s1, s2, s3 = abi["scratch"]
    defines = [
        f"-DMIUI_RESOURCE_ID={rid:#x}",
        f"-DMIO_AOC_PROPERTY={int(require_aoc_property)}",
        f"-DDATA_W={abi['data_w']}",
        f"-DRESID_W={abi['resid_w']}",
        f"-DTYPE_W={abi['type_w']}",
        f"-DTYPE_X={abi['type_x']}",
        f"-DSAVE_PAIR_X={abi['save_pair_x']}",
        f"-DDATA_SP_OFF={abi['data_sp_off']}",
        f"-DPKG_SP_OFF={abi['pkg_sp_off']:#x}",
        f"-DS0_W=w{s0}",
        f"-DS0_X=x{s0}",
        f"-DS1_W=w{s1}",
        f"-DS1_X=x{s1}",
        f"-DS2_W=w{s2}",
        f"-DS2_X=x{s2}",
        f"-DS3_X=x{s3}",
    ]
    with TemporaryDirectory() as tmp:
        obj = Path(tmp) / "stub.o"
        subprocess.run(
            [
                str(clang),
                "--target=aarch64-linux-android33",
                *defines,
                "-c",
                str(asm),
                "-o",
                str(obj),
            ],
            check=True,
            env=ndk_env(clang),
        )
        e = ELFFile(BytesIO(obj.read_bytes()))
        check(
            e["e_type"] == "ET_REL"
            and e["e_machine"] == "EM_AARCH64"
            and not any(s["sh_type"] in ("SHT_REL", "SHT_RELA") for s in e.iter_sections()),
            "stub contains relocations or has an unexpected target",
        )
        raw = e.get_section_by_name(".text").data()
        dis = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        first = list(dis.disasm(raw[:4], 0))
        expected_ldr = f"ldr {abi['data_w']}, [sp" + (f", #{abi['data_sp_off']:#x}]" if abi["data_sp_off"] >= 10 else (f", #{abi['data_sp_off']}]" if abi["data_sp_off"] else "]"))
        check(
            len(raw) % 4 == 0
            and len(raw) <= 448
            and len(first) == 1
            and text(first[0]) == expected_ldr
            and raw[-4:] == struct.pack("<I", NOP_BRANCH),
            f"unexpected stub entry ({text(first[0]) if first else 'none'} != {expected_ldr}), size or tail branch",
        )
        return raw


def construct(raw: bytes, clang: Path, rid: int, require_aoc_property: bool = True) -> tuple[bytes, dict]:
    lib = Library(raw)
    found = model(lib)
    if found["already_patched"]:
        return raw, found
    stub = build_stub(clang, rid, found["abi"], require_aoc_property)
    slot = cave(lib, len(stub))
    hook_va, resume_va = found["hook_va"], found["resume_va"]
    hook = lib.offset(hook_va, execute=True)
    changed = bytearray(raw)
    body = bytearray(stub[:-4] + branch(slot.va + len(stub) - 4, resume_va))
    if require_aoc_property:
        marker = struct.pack("<I", NOP_CALL)
        call_offset = exactly_one((n for n in range(0, len(stub), 4) if stub[n : n + 4] == marker), "stub property call")
        target = lib.import_plt(PROPERTY_GET)
        body[call_offset : call_offset + 4] = branch(slot.va + call_offset, target, NOP_CALL)
        found |= {"aoc_property_plt_va": target}
    changed[slot.offset : slot.offset + len(body)] = body
    changed[hook : hook + 4] = branch(hook_va, slot.va)
    struct.pack_into("<QQ", changed, slot.phdr + 32, slot.new_size, slot.new_size)
    patched = Library(bytes(changed))
    check(patched.offset(slot.va, len(body), execute=True) == slot.offset and len(changed) == len(raw), "patched ELF mapping or size is wrong")
    check(
        immediate(patched.decode(hook_va, 4)[0]) == slot.va
        and immediate(patched.decode(slot.va + len(body) - 4, 4)[0]) == resume_va,
        "patched branches do not connect to the selected continuation",
    )
    allowed = [(slot.phdr + 32, 16), (hook, 4), (slot.offset, len(body))]
    pos = 0
    for offset, length in sorted(allowed):
        check(raw[pos:offset] == changed[pos:offset], f"unexpected file modification before {offset:#x}")
        pos = offset + length
    check(raw[pos:] == changed[pos:], "unexpected file modification after stub")
    return bytes(changed), found | {
        "hook_file_offset": hook,
        "stub_va": slot.va,
        "stub_file_offset": slot.offset,
        "stub_size": len(body),
        "rx_sizes": [slot.old_size, slot.new_size],
        "rx_program_header_file_offset": slot.phdr,
        "byte_ranges": allowed,
    }


def patch_library(
    *,
    input_lib: Path,
    android_runtime: Path,
    framework_res: Path,
    product_props: Path,
    clang: Path,
    output_lib: Path,
    record_json: Path,
    aapt2: Path | None = None,
    apktool_jar: Path | None = None,
    require_aoc_property: bool = True,
) -> dict:
    check(not input_lib.is_symlink() and input_lib.is_file(), "expected regular input libandroidfw.so")
    check((aapt2 is None) != (apktool_jar is None), "supply exactly one of aapt2 or apktool_jar")
    jni = check_jni(Library(android_runtime.read_bytes()))
    with TemporaryDirectory() as tmp:
        if apktool_jar is not None:
            system = platform.system().lower()
            check(system in {"linux", "windows"}, "unsupported host platform for embedded aapt2")
            filename = "aapt2.exe" if system == "windows" else "aapt2"
            entry = f"prebuilt/{system}/{filename}"
            with ZipFile(apktool_jar) as archive:
                exe = Path(tmp) / filename
                exe.write_bytes(archive.read(entry))
                exe.chmod(0o755)
            source = f"{apktool_jar.resolve()}!{entry}"
        else:
            exe = aapt2.resolve(strict=True)
            source = str(exe)
        aapt_version = subprocess.check_output([str(exe), "version"], stderr=subprocess.STDOUT, text=True, encoding="utf-8").strip()
        ids, prop_meta = resource_ids(exe, framework_res, product_props)

    patched, details = construct(input_lib.read_bytes(), clang, ids[GATE], require_aoc_property)
    clang_version = subprocess.check_output(
        [str(clang), "--version"], text=True, encoding="utf-8", env=ndk_env(clang)
    ).splitlines()[0]
    report = {
        "status": "already_patched" if details.get("already_patched") else "patched",
        "baseline": prop_meta["incremental"],
        "fingerprint": prop_meta["fingerprint"],
        "resource": f"{NAMESPACE}:bool/{GATE}",
        "resource_ids": ids,
        "input": str(input_lib.resolve()),
        "framework_resources": str(framework_res.resolve()),
        "output": str(output_lib.resolve()),
        "android_runtime": str(android_runtime.resolve()),
        "jni_path": jni,
        "aapt2": source,
        "aapt2_version": aapt_version,
        "clang": str(clang),
        "clang_version": clang_version,
        "elf_patch": details,
    }
    output_lib.parent.mkdir(parents=True, exist_ok=True)
    record_json.parent.mkdir(parents=True, exist_ok=True)
    output_lib.write_bytes(patched)
    record_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--android-runtime", type=Path, required=True)
    p.add_argument("--framework-res", type=Path, required=True)
    p.add_argument("--product-props", type=Path, required=True)
    resource_tool = p.add_mutually_exclusive_group(required=True)
    resource_tool.add_argument("--aapt2", type=Path)
    resource_tool.add_argument("--apktool-jar", type=Path)
    p.add_argument("--clang", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--record", type=Path, required=True)
    p.add_argument("--no-require-aoc-property", action="store_true")
    args = p.parse_args()
    try:
        report = patch_library(
            input_lib=args.input,
            android_runtime=args.android_runtime,
            framework_res=args.framework_res,
            product_props=args.product_props,
            clang=args.clang,
            output_lib=args.output,
            record_json=args.record,
            aapt2=args.aapt2,
            apktool_jar=args.apktool_jar,
            require_aoc_property=not args.no_require_aoc_property,
        )
        print(f"libandroidfw: {report['status']} ({NAMESPACE}:bool/{GATE} = {report['resource_ids'][GATE]:#010x})")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        p.exit(1, f"AON libandroidfw gate failed: {exc}\n")


if __name__ == "__main__":
    main()
