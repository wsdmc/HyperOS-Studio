"""Build guarded display ELF candidates from the current partition tree.

No input path is written. Patch sites, live registers, stack slots, PLT/data
references, and trampoline layouts are discovered dynamically from each ELF's
symbols and AArch64 semantics so ROM/OTA rebuilds work across versions while
still failing closed whenever a required semantic anchor is missing or ambiguous.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent

NOP_WORD = 0xD503201F
NOP_BYTES = struct.pack("<I", NOP_WORD)
MOV_W0_WZR_WORD = 0x2A1F03E0
MOV_W0_WZR_BYTES = struct.pack("<I", MOV_W0_WZR_WORD)
PACIASP_WORD = 0xD503233F
BTI_C_WORD = 0xD503245F
MOVI_D_ALLONES_BASE = 0x2F07E7E0

# Semantic symbol constants (AOSP/HyperOS mangling).
SYM_SF_PAIR = "_ZN7android17compositionengine4impl19DisplayColorProfile12addColorModeERKNSt3__113unordered_mapINS_8hardware8graphics6common4V1_29ColorModeENS3_6vectorINS7_4V1_112RenderIntentENS3_9allocatorISC_EEEENS3_4hashIS9_EENS3_8equal_toIS9_EENSD_INS3_4pairIKS9_SF_EEEEEES9_SC_"
SYM_SF_PICKER = "_ZNK7android17compositionengine4impl6Output16pickColorProfileERKNS0_22CompositionRefreshArgsE"
SYM_SF_PRIVACY = "_ZN7android17compositionengine4impl6Output21writeCompositionStateERKNS0_22CompositionRefreshArgsE"
SYM_SF_METADATA = "_ZN7android5Layer16gatherBufferInfoEv"
SYM_SF_HDR = "_ZN7android20HdrLayerInfoReporter11addListenerERKNS_2spINS_3gui21IHdrLayerInfoListenerEEE"
SYM_SF_PRIVACY_DISPATCH = "_ZN7android20MiSurfaceFlingerStub14setPrivacyModeEPKNS_17compositionengine6OutputE"
SYM_SF_METADATA_READER = "_ZN26CustomTuningMetadataReader4readEPK13native_handleP55vendor_qti_hardware_display_common_CustomTuningMetadata"
SYM_SF_METADATA_DECODER = "_ZN27CustomTuningMetadataDecoder6decodeEPKhmP12DecodeResult"
SYM_SF_BEST_DS = "_ZNK7android17compositionengine4impl6Output16getBestDataspaceEPNS_8hardware8graphics6common4V1_29DataspaceEPb"
SYM_SF_HDR_VIRT = "_ZN7android20MiSurfaceFlingerStub24getHdrVirtualDisplayNameEv"
SYM_SF_SECURE_DISP = "_ZN7android26compositionengineextension18QtiOutputExtension19qtiHasSecureDisplayEPKNS_17compositionengine4impl6OutputE"
SYM_SF_VISIBLE_LAYER = "_ZN7android26compositionengineextension18QtiOutputExtension22qtiGetVisibleLayerInfoEPKNS_17compositionengine4impl6OutputE"
SYM_SF_FUNC_ENTRY_DTOR = "_ZN7android27SurfaceFlingerFunctionEntryD1Ev"
SYM_SF_TRACE_END = "_ZN16tracing_perfetto8traceEndEm"

SYM_MISF_GAME = "_ZN7android20MiSurfaceFlingerImpl22updateGameColorSettingENS_7String8EiRNS_17compositionengine18OutputColorSettingE"
SYM_MISF_FORWARD = "_ZN7android20MiSurfaceFlingerImpl25setDisplayFeatureGameModeEiRKNSt3__112basic_stringIcNS1_11char_traitsIcEENS1_9allocatorIcEEEE"
SYM_MISF_REPAINT = "_ZN7android14SurfaceFlinger15scheduleRepaintEv"
SYM_MISF_SEND_GAME = "_ZN18DisplayFeatureIntf15sendGamePkgNameEiiiRKNSt3__112basic_stringIcNS0_11char_traitsIcEENS0_9allocatorIcEEEE"

SYM_SEN_INIT = "_ZN7android13SensorService10threadLoopEv"
SYM_SEN_POLL = "_ZN7android20AidlSensorHalWrapper7pollFmqEP15sensors_event_tm"
SYM_SEN_ACTIVATE = "_ZN7android20AidlSensorHalWrapper8activateEib"
SYM_SEN_BATCH = "_ZN7android20AidlSensorHalWrapper5batchEill"
SYM_SEN_PREPARE = "_ZN7android20AidlSensorHalWrapper19prepareForReconnectEv"
SYM_SEN_CONNECT = "_ZN7android20AidlSensorHalWrapper7connectEPNS_17ISensorHalWrapper20SensorDeviceCallbackE"
SYM_SEN_CONVERT = "_ZN7android8hardware7sensors14implementation20convertToSensorEventERKN4aidl7android8hardware7sensors5EventEP15sensors_event_t"
SYM_SEN_STATUS = "_ZN7android8hardware7sensors14implementation15convertToStatusEN3ndk13ScopedAStatusE"
SYM_SEN_WAKE = "_ZN7android8hardware9EventFlag4wakeEj"

MISF_CDS_TABLE = struct.pack("<5i", 0, 263, 264, 265, 0)
HDR_SENTINEL_F32_PAIR = struct.pack("<ff", -1.0, 0.0)
HDR_SENTINEL_F32_SINGLE = struct.pack("<f", -1.0)
DATASPACE_SRGB = 0x08810000
DATASPACE_P3 = 0x088A0000
DATASPACE_BT2020 = 0x08860000


class Reject(ValueError):
    """An input does not satisfy a semantic patch contract."""


def require(condition, message):
    if not condition:
        raise Reject(message)


def one(items, message):
    items = list(items)
    require(len(items) == 1, message)
    return items[0]


def align(value, unit):
    return (value + unit - 1) & -unit


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def branch(at, target, link=False):
    delta = target - at
    require(delta % 4 == 0 and -(1 << 27) <= delta < (1 << 27), "branch is out of range")
    return struct.pack("<I", (0x94000000 if link else 0x14000000) | ((delta // 4) & 0x3FFFFFF))


# --- Pure-Python AArch64 instruction decoders ---

def decode_b(pc, w):
    if (w & 0xFC000000) == 0x14000000:
        return pc + signed(w & 0x3FFFFFF, 26) * 4
    return None


def decode_bl(pc, w):
    if (w & 0xFC000000) == 0x94000000:
        return pc + signed(w & 0x3FFFFFF, 26) * 4
    return None


def decode_bcond(pc, w):
    if (w & 0xFF000010) == 0x54000000:
        return (w & 0xF, pc + signed((w >> 5) & 0x7FFFF, 19) * 4)
    return None


def decode_cbz(pc, w):
    if (w & 0x7E000000) == 0x34000000:
        return (bool(w >> 31), bool((w >> 24) & 1), w & 31, pc + signed((w >> 5) & 0x7FFFF, 19) * 4)
    return None


def decode_tbz(pc, w):
    if (w & 0x7E000000) == 0x36000000:
        bit = ((w >> 31) << 5) | ((w >> 19) & 0x1F)
        return (bool((w >> 24) & 1), w & 31, bit, pc + signed((w >> 5) & 0x3FFF, 14) * 4)
    return None


def decode_adrp(pc, w):
    if (w & 0x9F000000) == 0x90000000:
        imm21 = (((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)
        return (w & 31, (pc & -4096) + (signed(imm21, 21) << 12))
    return None


def decode_adr(pc, w):
    if (w & 0x9F000000) == 0x10000000:
        imm21 = (((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)
        return (w & 31, pc + signed(imm21, 21))
    return None


def decode_add_sub_imm(w):
    if (w & 0x1F800000) == 0x11000000:
        is64 = bool(w >> 31)
        is_sub = bool((w >> 30) & 1)
        set_flags = bool((w >> 29) & 1)
        shift = 12 if ((w >> 22) & 1) else 0
        imm = ((w >> 10) & 0xFFF) << shift
        rn = (w >> 5) & 31
        rd = w & 31
        return (is64, is_sub, set_flags, rd, rn, imm)
    return None


def decode_cmp_imm(w):
    d = decode_add_sub_imm(w)
    if d and d[1] and d[2] and d[3] == 31:
        return (d[0], d[4], d[5])
    return None


def decode_cmp_reg(w):
    if (w & 0x7F20001F) == 0x6B00001F:
        return (bool(w >> 31), (w >> 5) & 31, (w >> 16) & 31, (w >> 22) & 3, (w >> 10) & 0x3F)
    return None


def decode_mov_reg(w):
    if (w & 0x7FE0FFE0) == 0x2A0003E0:
        return (bool(w >> 31), w & 31, (w >> 16) & 31)
    return None


def decode_movz(w):
    if (w & 0x7F800000) == 0x52800000:
        is64 = bool(w >> 31)
        hw = (w >> 21) & 3
        if not is64 and hw >= 2:
            return None
        return (is64, w & 31, ((w >> 5) & 0xFFFF) << (hw * 16))
    return None


def decode_ldr_str_uoff(w):
    # Returns (is_load, is_fp, size_bytes, rt, rn, byte_offset)
    op = w & 0xFFC00000
    table = {
        0xB9400000: (True, False, 4),
        0xF9400000: (True, False, 8),
        0xB9000000: (False, False, 4),
        0xF9000000: (False, False, 8),
        0xBD400000: (True, True, 4),
        0xFD400000: (True, True, 8),
        0xBD000000: (False, True, 4),
        0xFD000000: (False, True, 8),
    }
    if op in table:
        is_load, is_fp, scale = table[op]
        return (is_load, is_fp, scale, w & 31, (w >> 5) & 31, ((w >> 10) & 0xFFF) * scale)
    return None


def decode_ldur_stur(w):
    # Returns (is_load, is_fp, size_bytes, rt, rn, signed_offset)
    op = w & 0xFFE00C00
    table = {
        0xB8400000: (True, False, 4),
        0xF8400000: (True, False, 8),
        0xB8000000: (False, False, 4),
        0xF8000000: (False, False, 8),
        0xBC400000: (True, True, 4),
        0xFC400000: (True, True, 8),
        0xBC000000: (False, True, 4),
        0xFC000000: (False, True, 8),
    }
    if op in table:
        is_load, is_fp, size = table[op]
        return (is_load, is_fp, size, w & 31, (w >> 5) & 31, signed((w >> 12) & 0x1FF, 9))
    return None


def decode_str_post(w):
    op = w & 0xFFE00C00
    if op == 0xB8000400:
        return (4, w & 31, (w >> 5) & 31, signed((w >> 12) & 0x1FF, 9))
    if op == 0xF8000400:
        return (8, w & 31, (w >> 5) & 31, signed((w >> 12) & 0x1FF, 9))
    return None


def decode_ldr_literal(pc, w):
    op = w & 0xFF000000
    table = {0x18000000: (False, 4), 0x58000000: (False, 8), 0x1C000000: (True, 4), 0x5C000000: (True, 8)}
    if op in table:
        is_fp, size = table[op]
        return (is_fp, size, w & 31, pc + signed((w >> 5) & 0x7FFFF, 19) * 4)
    return None


def decode_csel(w):
    if (w & 0x7FE00C00) == 0x1A800000:
        return (bool(w >> 31), w & 31, (w >> 5) & 31, (w >> 16) & 31, (w >> 12) & 15)
    return None


def decode_cset(w):
    if (w & 0x7FE00C00) == 0x1A800400:
        rn, rm = (w >> 5) & 31, (w >> 16) & 31
        if rn == 31 and rm == 31:
            return (bool(w >> 31), w & 31, ((w >> 12) & 15) ^ 1)
    return None


def is_pc_relative(w):
    if (w & 0x7C000000) == 0x14000000:  # B / BL
        return True
    if (w & 0xFF000010) == 0x54000000:  # B.cond
        return True
    if (w & 0x7E000000) in (0x34000000, 0x36000000):  # CBZ/CBNZ/TBZ/TBNZ
        return True
    if (w & 0x1F000000) == 0x10000000:  # ADR / ADRP
        return True
    if (w & 0x3B000000) == 0x18000000:  # LDR literal / PRFM literal
        return True
    return False


def gp_reg_written(w):
    """Conservative GP register (0..30) written by common AArch64 instructions."""
    if w in (NOP_WORD, PACIASP_WORD, BTI_C_WORD):
        return set()
    if (w & 0xFC000000) == 0x94000000:  # BL clobbers caller-saved X0..X18, X30
        return set(range(19)) | {30}
    if (w & 0xFFFFFC1F) == 0xD63F0000:  # BLR clobbers caller-saved X0..X18, X30
        return set(range(19)) | {30}
    if (w & 0xFC000000) == 0x14000000 or (w & 0xFF000010) == 0x54000000:
        return set()
    if (w & 0x7E000000) in (0x34000000, 0x36000000):
        return set()
    if (w & 0x1F000000) == 0x10000000:  # ADR / ADRP
        rd = w & 31
        return {rd} if rd < 31 else set()
    d_add = decode_add_sub_imm(w)
    if d_add:
        rd = d_add[3]
        return {rd} if (rd < 31 and not (d_add[2] and rd == 31)) else set()
    if (w & 0x7F800000) in (0x52800000, 0x12800000, 0x72800000):  # MOVZ/MOVN/MOVK
        rd = w & 31
        return {rd} if rd < 31 else set()
    if (w & 0x1F800000) in (0x0A000000, 0x12000000, 0x0B000000):  # logical/add-sub shifted
        rd = w & 31
        return {rd} if rd < 31 else set()
    if (w & 0x7FE00000) == 0x1A800000:  # CSEL/CSINC/CSINV/CSNEG
        rd = w & 31
        return {rd} if rd < 31 else set()
    d_ls = decode_ldr_str_uoff(w)
    if d_ls:
        return {d_ls[3]} if (d_ls[0] and not d_ls[1] and d_ls[3] < 31) else set()
    d_lu = decode_ldur_stur(w)
    if d_lu:
        return {d_lu[3]} if (d_lu[0] and not d_lu[1] and d_lu[3] < 31) else set()
    # LDRB/LDRH unsigned offset
    if (w & 0xFFC00000) in (0x39400000, 0x79400000):
        rd = w & 31
        return {rd} if rd < 31 else set()
    # LDURB/LDURH
    if (w & 0xFFE00C00) in (0x38400000, 0x78400000):
        rd = w & 31
        return {rd} if rd < 31 else set()
    # LDP GP
    if (w & 0x3E400000) == 0x28400000:
        rt, rt2 = w & 31, (w >> 10) & 31
        return {r for r in (rt, rt2) if r < 31}
    # Stores do not write destination registers (ignore writeback on sp/x29)
    if (w & 0x3A000000) == 0x38000000 and ((w >> 22) & 3) == 0:
        return set()
    if (w & 0x3E400000) == 0x28000000:
        return set()
    return set()


def gp_reg_read_basic(w):
    """Conservative GP registers read by instructions inside a basic-block window."""
    if w in (NOP_WORD, PACIASP_WORD, BTI_C_WORD):
        return set()
    out = set()
    d_add = decode_add_sub_imm(w)
    if d_add:
        if d_add[4] < 31:
            out.add(d_add[4])
        return out
    d_cr = decode_cmp_reg(w)
    if d_cr:
        return {r for r in (d_cr[1], d_cr[2]) if r < 31}
    d_mov = decode_mov_reg(w)
    if d_mov:
        return {d_mov[2]} if d_mov[2] < 31 else set()
    d_ls = decode_ldr_str_uoff(w)
    if d_ls:
        if d_ls[4] < 31:
            out.add(d_ls[4])
        if not d_ls[0] and not d_ls[1] and d_ls[3] < 31:
            out.add(d_ls[3])
        return out
    d_lu = decode_ldur_stur(w)
    if d_lu:
        if d_lu[4] < 31:
            out.add(d_lu[4])
        if not d_lu[0] and not d_lu[1] and d_lu[3] < 31:
            out.add(d_lu[3])
        return out
    d_cbz = decode_cbz(0, w)
    if d_cbz:
        return {d_cbz[2]} if d_cbz[2] < 31 else set()
    d_tbz = decode_tbz(0, w)
    if d_tbz:
        return {d_tbz[1]} if d_tbz[1] < 31 else set()
    d_cs = decode_csel(w)
    if d_cs:
        return {r for r in (d_cs[2], d_cs[3]) if r < 31}
    if (w & 0x7F800000) == 0x72800000:  # MOVK reads rd
        return {w & 31} if (w & 31) < 31 else set()
    if (w & 0x1F800000) in (0x0A000000, 0x0B000000):  # logical / add-sub reg
        return {r for r in ((w >> 5) & 31, (w >> 16) & 31) if r < 31}
    if (w & 0x1F800000) == 0x12000000:  # logical imm
        rn = (w >> 5) & 31
        return {rn} if rn < 31 else set()
    return set()


def pick_scratch_regs(words, start_idx, count, avoid=(), lookahead=16):
    """Pick scratch regs (preferring w9, w10, ...) dead before overwrite."""
    candidates = [9, 10, 11, 12, 13, 14, 15, 8]
    chosen = []
    for reg in candidates:
        if reg in avoid:
            continue
        # Scan forward until reg is written or a branch/call ends the window.
        live = False
        for w in words[start_idx:start_idx + lookahead]:
            if reg in gp_reg_read_basic(w):
                live = True
                break
            if reg in gp_reg_written(w):
                break
            if (w & 0xFC000000) == 0x14000000 or w == 0xD65F03C0:
                break
        if not live:
            chosen.append(reg)
            if len(chosen) == count:
                return chosen
    require(False, "could not find sufficient dead scratch registers")


class ELF:
    """The small ELF64 subset needed for section/symbol/PLT contracts."""

    def __init__(self, raw):
        self.raw = bytes(raw)
        require(len(raw) >= 64 and raw[:7] == b"\x7fELF\x02\x01\x01", "little-endian ELF64 required")
        self.header = self.unpack("<HHIQQQIHHHHHH", 16)
        typ, machine, _, _, self.phoff, shoff, _, ehsize, phent, phnum, shent, shnum, shstr = self.header
        require(machine == 183 and typ in (2, 3) and ehsize == 64, "AArch64 ELF required")
        require(phent == 56 and 0 < phnum < 128 and shent == 64 and 0 < shnum < 4096 and shstr < shnum,
                "invalid ELF tables")
        self.segments = []
        for index in range(phnum):
            values = self.unpack("<IIQQQQQQ", self.phoff + index * phent)
            seg = dict(zip(("type", "flags", "offset", "addr", "paddr", "filesz", "memsz", "align"), values))
            seg["index"] = index
            if seg["type"] == 1:
                self.slice(seg["offset"], seg["filesz"])
                require(seg["memsz"] >= seg["filesz"] and seg["flags"] & 3 != 3, "invalid or writable executable LOAD")
                require(seg["align"] > 0 and seg["align"] & (seg["align"] - 1) == 0, "bad LOAD alignment")
                require((seg["addr"] - seg["offset"]) % seg["align"] == 0, "misaligned LOAD")
            self.segments.append(seg)
        self.sections = []
        for index in range(shnum):
            values = self.unpack("<IIQQQQIIQQ", shoff + index * shent)
            sec = dict(zip(("name_index", "type", "flags", "addr", "offset", "size", "link", "info", "align", "entsize"), values))
            sec["index"] = index
            if sec["type"] != 8:
                self.slice(sec["offset"], sec["size"])
            self.sections.append(sec)
        names = self.section_data(self.sections[shstr])
        for sec in self.sections:
            sec["name"] = self.string(names, sec["name_index"])
        self.symbols = {}
        self.symbol_tables = {}
        self.plt_cache = {}
        self._plt_by_addr = None
        self._plt_by_sym = None
        self._func_by_addr = None
        for sec in self.sections:
            if sec["type"] not in (2, 11):
                continue
            require(sec["entsize"] == 24 and sec["size"] % 24 == 0 and sec["link"] < shnum, "invalid symbol table")
            strings = self.section_data(self.sections[sec["link"]])
            entries = []
            for off in range(sec["offset"], sec["offset"] + sec["size"], 24):
                name, info, _, section, addr, size = self.unpack("<IBBHQQ", off)
                item = dict(name=self.string(strings, name), info=info, section=section, addr=addr, size=size)
                entries.append(item)
                if section and item["name"]:
                    key = (addr, size, info & 15)
                    self.symbols.setdefault(item["name"], {})[key] = item
            self.symbol_tables[sec["index"]] = entries

    def slice(self, off, size):
        require(0 <= off <= len(self.raw) and 0 <= size <= len(self.raw) - off, "ELF range outside file")
        return self.raw[off:off + size]

    def unpack(self, fmt, off):
        self.slice(off, struct.calcsize(fmt))
        return struct.unpack_from(fmt, self.raw, off)

    @staticmethod
    def string(data, off):
        require(0 <= off < len(data), "invalid ELF string offset")
        end = data.find(b"\0", off)
        require(end >= 0, "unterminated ELF string")
        return data[off:end].decode("utf-8", errors="surrogateescape")

    def section(self, name):
        items = [s for s in self.sections if s["name"] == name]
        require(len(items) == 1, f"missing or ambiguous ELF section: {name}")
        return items[0]

    def maybe_section(self, name):
        items = [s for s in self.sections if s["name"] == name]
        return items[0] if len(items) == 1 else None

    def section_data(self, sec):
        return self.slice(sec["offset"], sec["size"])

    def symbol(self, name):
        items = list(self.symbols.get(name, {}).values())
        require(len(items) == 1, f"missing or ambiguous ELF symbol: {name}")
        return items[0]

    def offset(self, addr, size=1, executable=False):
        hits = [s for s in self.segments if s["type"] == 1 and s["addr"] <= addr
                and addr + size <= s["addr"] + s["filesz"] and (not executable or s["flags"] & 1)]
        require(len(hits) == 1, f"unmapped or ambiguous address: {addr:#x}")
        return hits[0]["offset"] + addr - hits[0]["addr"]

    def maybe_offset(self, addr, size=1, executable=False):
        hits = [s for s in self.segments if s["type"] == 1 and s["addr"] <= addr
                and addr + size <= s["addr"] + s["filesz"] and (not executable or s["flags"] & 1)]
        if len(hits) != 1:
            return None
        return hits[0]["offset"] + addr - hits[0]["addr"]

    def _build_plt_index(self):
        if self._plt_by_addr is not None:
            return
        got_to_syms = {}
        sym_to_slots = {}
        for sec in self.sections:
            if sec["type"] != 4 or sec["link"] not in self.symbol_tables:
                continue
            require(sec["entsize"] == 24, "unsupported RELA entry")
            table = self.symbol_tables[sec["link"]]
            for off in range(sec["offset"], sec["offset"] + sec["size"], 24):
                target, info, _ = self.unpack("<QQq", off)
                if info & 0xFFFFFFFF == 1026:
                    require(info >> 32 < len(table), "invalid relocation symbol")
                    name = table[info >> 32]["name"]
                    got_to_syms.setdefault(target, []).append(name)
                    sym_to_slots.setdefault(name, []).append(target)
        plt_by_addr = {}
        plt_by_sym = {}
        sec = self.maybe_section(".plt")
        if sec is not None and sec["size"] >= 16:
            for delta in range(0, sec["size"] - 15, 4):
                at = sec["addr"] + delta
                a, b, c, d = self.unpack("<IIII", sec["offset"] + delta)
                if a & 0x9F00001F != 0x90000010 or b & 0xFFC003FF != 0xF9400211:
                    continue
                page = (at & -4096) + (signed(((a >> 5) & 0x7FFFF) << 2 | ((a >> 29) & 3), 21) << 12)
                got = page + ((b >> 10) & 4095) * 8
                names = got_to_syms.get(got)
                if not names:
                    continue
                require(c & 0xFFC003FF == 0x91000210 and d == 0xD61F0220, "unreviewed PLT trampoline")
                require(page + ((c >> 10) & 4095) == got, "PLT ADD/GOT mismatch")
                entry = at
                # Support BTI-prefixed PLT entries (`bti c; adrp x16; ldr x17; add x16; br x17`).
                if delta >= 32 and self.unpack("<I", sec["offset"] + delta - 4)[0] == BTI_C_WORD:
                    entry = at - 4
                for name in names:
                    plt_by_addr[at] = name
                    if entry != at:
                        plt_by_addr[entry] = name
                    plt_by_sym.setdefault(name, []).append(entry)
        self._plt_by_addr = plt_by_addr
        self._plt_by_sym = (plt_by_sym, sym_to_slots)

    def plt_map(self):
        self._build_plt_index()
        return self._plt_by_addr

    def plt(self, symbol):
        if symbol in self.plt_cache:
            return self.plt_cache[symbol]
        self._build_plt_index()
        plt_by_sym, sym_to_slots = self._plt_by_sym
        require(len(sym_to_slots.get(symbol, ())) == 1, f"missing or ambiguous JUMP_SLOT for {symbol}")
        matches = plt_by_sym.get(symbol, ())
        require(len(matches) == 1, f"missing or ambiguous PLT trampoline: {symbol}")
        self.plt_cache[symbol] = matches[0]
        return matches[0]

    def func_by_addr(self):
        if self._func_by_addr is None:
            mapping = {}
            for name, entries in self.symbols.items():
                for (addr, _size, typ) in entries:
                    if addr and typ == 2:
                        mapping.setdefault(addr, set()).add(name)
            self._func_by_addr = mapping
        return self._func_by_addr

    def call_names(self, target_va):
        names = set()
        plt_name = self.plt_map().get(target_va)
        if plt_name:
            names.add(plt_name)
        names.update(self.func_by_addr().get(target_va, ()))
        return names

    def func_words(self, name):
        sym = self.symbol(name)
        require(sym["info"] & 15 == 2 and sym["size"] >= 4 and sym["size"] % 4 == 0,
                f"invalid function symbol: {name}")
        off = self.offset(sym["addr"], sym["size"], executable=True)
        count = sym["size"] // 4
        words = list(struct.unpack_from(f"<{count}I", self.raw, off))
        return sym, off, words


class Candidate:
    def __init__(self, raw, kind):
        self.elf = ELF(raw)
        self.raw = bytes(raw)
        self.data = bytearray(raw)
        self.kind = kind
        self.windows = []
        self.bindings = {}
        self.preconditions = []

    def bind(self, label, sym, note):
        self.bindings[label] = dict(symbol=sym["name"], address=hex(sym["addr"]), size=sym["size"])
        self.preconditions.append(note)

    def write(self, off, before, after, reason, symbol=None):
        require(len(before) == len(after) and self.raw[off:off + len(after)] in (before, after), f"patch window mismatch: {reason}")
        require(not any(off < w["offset"] + w["length"] and w["offset"] < off + len(after) for w in self.windows), "overlapping patch windows")
        self.data[off:off + len(after)] = after
        self.windows.append(dict(offset=off, length=len(after), before=self.raw[off:off + len(after)].hex(), after=after.hex(),
                                 reason=reason, symbol=symbol, changed=self.raw[off:off + len(after)] != after))

    def finish(self):
        changed = {i for w in self.windows for i in range(w["offset"], w["offset"] + w["length"])}
        require(len(self.raw) == len(self.data) and all(a == b or i in changed for i, (a, b) in enumerate(zip(self.raw, self.data))),
                "unrelated bytes changed")
        after = ELF(self.data)
        for seg in self.elf.segments:
            if seg["type"] in (4, 0x6474E553):
                require(self.data[seg["offset"]:seg["offset"] + seg["filesz"]] == self.raw[seg["offset"]:seg["offset"] + seg["filesz"]],
                        "ELF notes including GNU BTI/PAC property must be retained")
        require(after.header == self.elf.header, "ELF header changed")
        return bytes(self.data), dict(status="unchanged" if self.raw == self.data else "patched", size=len(self.data), symbols=self.bindings,
                                      windows=self.windows, preconditions=self.preconditions,
                                      postconditions=["all bytes outside declared windows preserved", "ELF size, symbols, sections and notes preserved",
                                                      "GNU property retained; no weakening of BTI/PAC", "second application must produce identical bytes"])


def tool_bin(toolchain=None):
    if toolchain:
        root = Path(toolchain).resolve()
        require(root.is_dir(), "toolchain must be the LLVM bin directory")
        suffix = ".exe" if os.name == "nt" else ""
        tools = {name: (root / (name + suffix) if (root / (name + suffix)).is_file() else root / name)
                 for name in ("clang", "ld.lld", "llvm-objcopy")}
    else:
        tools = {name: Path(shutil.which(name) or "") for name in ("clang", "ld.lld", "llvm-objcopy")}
    require(all(p.is_file() for p in tools.values()), "clang, ld.lld and llvm-objcopy are required; pass --toolchain LLVM_BIN")
    return tools


def run(command, cwd=None):
    result = subprocess.run([str(x) for x in command], cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120)
    require(result.returncode == 0, f"tool failed ({result.returncode}): {result.stderr.strip() or result.stdout.strip()}")
    return result


def compile_seam_source(tools, stem, source_text, section, start, definitions, work):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    src = work / (stem + ".S")
    src.write_text(source_text, encoding="utf-8")
    return compile_seam(tools, src, section, start, definitions, work)


def compile_seam(tools, source, section, start, definitions, work):
    stem = Path(source).stem
    obj, elf, payload, script = [work / (stem + ext) for ext in (".o", ".elf", ".bin", ".ld")]
    script.write_text(f"SECTIONS {{ . = {start:#x}; {section} : {{ *({section if section != '.seam' else '.text.seam'}) }} /DISCARD/ : {{ *(.comment) *(.note*) *(.eh_frame*) }} }}\n" +
                      "".join(f"{name} = {value:#x};\n" for name, value in sorted(definitions.items())), encoding="utf-8")
    run([tools["clang"], "-target", "aarch64-linux-android33", "-c", source, "-o", obj])
    run([tools["ld.lld"], "-T", script, "--build-id=none", obj, "-o", elf])
    run([tools["llvm-objcopy"], "-O", "binary", f"--only-section={section}", elf, payload])
    linked = ELF(elf.read_bytes())
    return payload.read_bytes(), {name: list(values.values())[0]["addr"] for name, values in linked.symbols.items()}


def code_gap(c, granularity, min_size=16):
    e = c.elf
    rx_segments = sorted(
        (s for s in e.segments if s["type"] == 1 and (s["flags"] & 1) and not (s["flags"] & 2)),
        key=lambda s: s["addr"],
    )
    require(bool(rx_segments), "at least one non-writable PF_X LOAD required")
    executable = [s for s in e.sections if (s["flags"] & 6) == 6 and s["size"] > 0]
    require(
        executable and all(
            any(rx["addr"] <= s["addr"] and s["addr"] + s["size"] <= rx["addr"] + rx["filesz"] for rx in rx_segments)
            for s in executable
        ),
        "executable sections outside PF_X segments",
    )
    load_segments = sorted((s for s in e.segments if s["type"] == 1), key=lambda s: s["addr"])
    shoff = e.header[5]

    tail_candidates = []
    intra_candidates = []
    for rx in rx_segments:
        if rx["filesz"] != rx["memsz"]:
            continue
        higher_loads = [s["addr"] for s in load_segments if s["addr"] > rx["addr"]]
        if higher_loads:
            next_load = min(higher_loads)
        else:
            file_ceil = len(c.raw)
            if shoff > rx["offset"]:
                file_ceil = min(file_ceil, shoff)
            for s in e.sections:
                if s["type"] != 8 and not (s["flags"] & 2) and s["size"] > 0 and s["offset"] > rx["offset"]:
                    file_ceil = min(file_ceil, s["offset"])
            next_load = rx["addr"] + max(0, file_ceil - rx["offset"])

        seg_alloc = [
            s for s in e.sections
            if s["type"] != 8 and (s["flags"] & 2) and s["size"] > 0
            and s["addr"] < next_load and s["addr"] + s["size"] > rx["addr"]
        ]
        if not seg_alloc or not all(
            rx["addr"] <= s["addr"] and s["addr"] + s["size"] <= rx["addr"] + rx["filesz"]
            for s in seg_alloc
        ):
            continue
        original_end = max(s["addr"] + s["size"] for s in seg_alloc)
        occupied_end = original_end
        tls_ok = True
        for s in e.sections:
            if (s["flags"] & 0x400) and s["size"] > 0 and s["addr"] < next_load and s["addr"] + s["size"] > rx["addr"]:
                if s["type"] != 8:
                    tls_ok = False
                    break
                occupied_end = max(occupied_end, s["addr"] + s["size"])
        if not tls_ok:
            continue

        start = align(occupied_end, granularity)
        if next_load - start < min_size and granularity > 16:
            start = align(occupied_end, 16)
        if next_load > start:
            nobits_conflict = any(
                (s["flags"] & 2) and s["size"] > 0 and s["addr"] < next_load and s["addr"] + s["size"] > original_end
                and not ((s["flags"] & 0x400) and s["type"] == 8 and s["addr"] + s["size"] <= start)
                for s in e.sections
            )
            off = rx["offset"] + start - rx["addr"]
            if not nobits_conflict and off >= 0 and off + (next_load - start) <= len(c.raw):
                already_extended = rx["filesz"] > (original_end - rx["addr"])
                tail_candidates.append((rx, original_end, start, next_load, already_extended))

        # Also scan intra-segment alignment padding gaps between sections in rx as fallback.
        ordered_secs = sorted(seg_alloc, key=lambda s: s["addr"])
        for sa, sb in zip(ordered_secs, ordered_secs[1:]):
            gap_lo = align(sa["addr"] + sa["size"], granularity)
            if sb["addr"] - gap_lo < min_size and granularity > 16:
                gap_lo = align(sa["addr"] + sa["size"], 16)
            gap_hi = sb["addr"]
            if gap_hi - gap_lo >= min_size:
                off = rx["offset"] + gap_lo - rx["addr"]
                if off >= 0 and off + (gap_hi - gap_lo) <= len(c.raw):
                    intra_candidates.append((rx, rx["addr"] + rx["filesz"], gap_lo, gap_hi))

    extended = [cand[:4] for cand in tail_candidates if cand[4] and (cand[3] - cand[2]) >= min_size]
    if extended:
        return extended[0]
    fitting_tail = [cand[:4] for cand in tail_candidates if (cand[3] - cand[2]) >= min_size]
    if fitting_tail:
        return fitting_tail[0]
    if intra_candidates:
        return max(intra_candidates, key=lambda cand: cand[3] - cand[2])
    if tail_candidates:
        best = max(tail_candidates, key=lambda cand: cand[3] - cand[2])
        return best[:4]
    raise Reject("missing usable RX gap")


def extend_rx(c, rx, original_end, end, accepted_ends):
    original_size = original_end - rx["addr"]
    if end <= original_end and rx["filesz"] == original_size:
        c.preconditions.append(f"intra-segment PF_X gap used; RX size unchanged at {original_size:#x}")
        return
    if rx["filesz"] >= end - rx["addr"]:
        tail_off = rx["offset"] + (end - rx["addr"])
        tail_len = rx["filesz"] - (end - rx["addr"])
        if tail_len > 0 and c.raw[tail_off:tail_off + tail_len] == bytes(tail_len):
            c.preconditions.append(f"pre-padded PF_X segment already covers {end:#x}; RX size retained")
            return
    require(rx["filesz"] in {v - rx["addr"] for v in [original_end, *accepted_ends]}, "unknown RX segment extension")
    pos = c.elf.phoff + rx["index"] * 56 + 32
    before = c.raw[pos:pos + 16]
    c.write(pos, before, struct.pack("<QQ", end - rx["addr"], end - rx["addr"]), "extend RX only through verified code gap")
    c.preconditions.append(f"RX original end is executable section end; original size {original_size:#x}")


# --- Semantic capability guard for vendor mapper.qti.so ---

def mapper_contract(raw):
    """Verify current vendor mapper is QtiMapper5 without Xiaomi privacy or metadata 10055."""
    e = ELF(raw)
    require(e.header[0] == 3, "mapper must be a shared library (ET_DYN)")
    e.section(".text")
    rodata = e.section_data(e.section(".rodata"))
    dynstr = e.section_data(e.section(".dynstr"))
    get_priv_syms = [
        name for name in e.symbols
        if "QtiMapper5" in name and "GetMetadataPrivate" in name
    ]
    get_meta_syms = [
        name for name in e.symbols
        if "QtiMapper5" in name and "getMetadata" in name
    ]
    require(bool(get_priv_syms) and bool(get_meta_syms), "unknown mapper implementation: missing QtiMapper5 metadata exports")
    # Ensure vendor mapper does NOT advertise Xiaomi CustomTuning (10055) or Xiaomi privacy metadata.
    for blob in (rodata, dynstr):
        low = blob.lower()
        require(b"customtuning" not in low, "vendor mapper unexpectedly declares CustomTuning metadata")
        require(b"xiaomi" not in low and b"miui" not in low, "vendor mapper unexpectedly contains Xiaomi metadata")
        require(b"privacy_mode" not in low and b"miprivacy" not in low, "vendor mapper unexpectedly declares privacy metadata")
    for sec_name in (".rodata", ".data.rel.ro"):
        sec = e.maybe_section(sec_name)
        if sec is not None:
            data = e.section_data(sec)
            require(struct.pack("<I", 10055) not in data and struct.pack("<Q", 10055) not in data,
                    f"vendor mapper {sec_name} unexpectedly references metadata 10055")
    for sym_name in get_priv_syms:
        sym, _off, words = e.func_words(sym_name)
        for w in words:
            mz = decode_movz(w)
            if mz and mz[2] == 10055:
                raise Reject(f"vendor mapper {sym_name} unexpectedly handles metadata 10055")
            ci = decode_cmp_imm(w)
            if ci and ci[2] == 10055:
                raise Reject(f"vendor mapper {sym_name} unexpectedly compares metadata 10055")


# --- Dynamic SF semantic analyzers & parameterized seam builders ---

def _track_adrp_addrs(words, base_va):
    """Return list of dict[reg -> va] snapshots before each instruction index."""
    regs = {}
    snaps = []
    for i, w in enumerate(words):
        pc = base_va + i * 4
        snaps.append(dict(regs))
        ap = decode_adrp(pc, w)
        if ap:
            regs[ap[0]] = ap[1]
            continue
        ad = decode_adr(pc, w)
        if ad:
            regs[ad[0]] = ad[1]
            continue
        ai = decode_add_sub_imm(w)
        if ai and ai[0] and not ai[1] and not ai[2]:
            _, _, _, rd, rn, imm = ai
            if rn in regs:
                regs[rd] = regs[rn] + imm
                continue
        for r in gp_reg_written(w):
            regs.pop(r, None)
    return snaps


def _analyze_sf_pair(elf, gap_start, gap_limit):
    sym, _off, words = elf.func_words(SYM_SF_PAIR)
    base = sym["addr"]
    # 1. Requested ColorMode register: parameter w2 moved to callee-saved reg in prologue,
    #    followed by comparisons against BT2020 (11) / DISPLAY_BT2020 (12).
    req_candidates = set()
    for i in range(min(32, len(words))):
        mv = decode_mov_reg(words[i])
        if mv and not mv[0] and mv[2] == 2 and 19 <= mv[1] <= 28:
            reg = mv[1]
            window = words[i + 1:min(len(words), i + 80)]
            cmps = {c[2] for w in window for c in [decode_cmp_imm(w)] if c and not c[0] and c[1] == reg}
            if 11 in cmps and 12 in cmps:
                req_candidates.add(reg)
    req_reg = one(req_candidates, "ambiguous/missing requested ColorMode register in addColorMode")

    # 2. Hook site: `mov w0, #4` (or already-patched `b <gap>`) immediately before `bl _Znwm`,
    #    followed within 8 insns by `cmp w<INTENT>, #1`, `str w<INTENT>, [...]`, `cmp w<INTENT>, #2`, `cmp w<INTENT>, #3`.
    site_hits = []
    for i in range(len(words) - 6):
        pc = base + i * 4
        bl_tgt = decode_bl(pc + 4, words[i + 1])
        if bl_tgt is None or "_Znwm" not in elf.call_names(bl_tgt):
            continue
        w_site = words[i]
        mz = decode_movz(w_site)
        b_tgt = decode_b(pc, w_site)
        is_stock = bool(mz and not mz[0] and mz[1] == 0 and mz[2] == 4)
        is_patched = bool(b_tgt is not None and gap_start <= b_tgt < gap_limit)
        if not (is_stock or is_patched):
            continue
        post = words[i + 2:min(len(words), i + 16)]
        # Identify intent register from `cmp w<R>, #1`, `#2`, `#3` and `str w<R>, ...`
        by_reg = {}
        stored_regs = set()
        for w in post:
            ci = decode_cmp_imm(w)
            if ci and not ci[0] and ci[2] in (1, 2, 3):
                by_reg.setdefault(ci[1], set()).add(ci[2])
            sp = decode_str_post(w)
            if sp and sp[0] == 4:
                stored_regs.add(sp[1])
            su = decode_ldr_str_uoff(w)
            if su and not su[0] and not su[1] and su[2] == 4:
                stored_regs.add(su[3])
        intent_regs = [r for r, vals in by_reg.items() if vals == {1, 2, 3} and r in stored_regs and 19 <= r <= 28]
        if len(intent_regs) == 1:
            site_hits.append((i, intent_regs[0], is_patched, b_tgt))
    site_idx, intent_reg, already_patched, existing_target = one(
        site_hits, "missing or ambiguous addColorMode render-intent pairing site"
    )

    # 3. Selected ColorMode register: in the hash-lookup preceding site_idx, find
    #    `ldr w<T>, [x<NODE>, #16]; cmp w<T>, w<SEL>; b.eq` where SEL is callee-saved.
    sel_candidates = set()
    scan_lo = max(0, site_idx - 100)
    for j in range(scan_lo, site_idx - 2):
        ld = decode_ldr_str_uoff(words[j])
        cr = decode_cmp_reg(words[j + 1])
        bc = decode_bcond(base + (j + 2) * 4, words[j + 2])
        if ld and ld[0] and not ld[1] and ld[2] == 4 and ld[5] == 16 and cr and not cr[0] and bc and bc[0] == 0:
            if cr[1] == ld[3] and 19 <= cr[2] <= 28:
                sel_candidates.add(cr[2])
            elif cr[2] == ld[3] and 19 <= cr[1] <= 28:
                sel_candidates.add(cr[1])
    sel_reg = one(sel_candidates, "missing or ambiguous selected ColorMode register in addColorMode")
    require(len({req_reg, sel_reg, intent_reg}) == 3, "addColorMode live registers unexpectedly alias")
    return dict(sym=sym, site_rel=site_idx * 4, req_reg=req_reg, sel_reg=sel_reg,
                intent_reg=intent_reg, orig_word=0x52800080, already_patched=already_patched,
                existing_target=existing_target)


def _build_pair_asm(info):
    req, sel, intent = f"w{info['req_reg']}", f"w{info['sel_reg']}", f"w{info['intent_reg']}"
    return (
        ".arch armv8.5-a\n"
        ".section .pair,\"ax\"\n"
        ".global pair_entry\n"
        "pair_entry:\n"
        " bti j\n"
        f" cmp {req},#9\n"
        " b.ne 1f\n"
        f" cmp {sel},#9\n"
        " b.ne 1f\n"
        f" cmp {intent},#301\n"
        " b.eq 2f\n"
        f" cmp {intent},#303\n"
        " b.eq 2f\n"
        f" cmp {intent},#307\n"
        " b.ne 1f\n"
        "2: add " + f"{intent},{intent},#1\n"
        "1: mov w0,#4\n"
        " b original_resume\n"
    )


def _analyze_sf_picker(elf, gap_start, gap_limit):
    sym, _off, words = elf.func_words(SYM_SF_PICKER)
    base = sym["addr"]

    # 1. Prologue: find args_reg (from x1), getBestDataspace call, best_ds_reg, and raw_hdr stack slot.
    args_regs = {
        mv[1] for w in words[:32] for mv in [decode_mov_reg(w)]
        if mv and mv[0] and mv[2] == 1 and 19 <= mv[1] <= 28
    }
    args_reg = one(args_regs, "missing/ambiguous refreshArgs register in pickColorProfile")

    best_calls = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_SF_BEST_DS in elf.call_names(t)
    ]
    best_idx = one(best_calls, "missing/ambiguous getBestDataspace call in pickColorProfile")
    best_ds_regs = {
        mv[1] for w in words[best_idx + 1:best_idx + 6] for mv in [decode_mov_reg(w)]
        if mv and not mv[0] and mv[2] == 0 and 19 <= mv[1] <= 28
    }
    best_ds_reg = one(best_ds_regs, "missing/ambiguous bestDataspace register in pickColorProfile")

    # Find stack address passed as x1 to getBestDataspace (Dataspace* outRawHdrDataspace).
    hdr_slot = None
    for j in range(max(0, best_idx - 8), best_idx):
        ai = decode_add_sub_imm(words[j])
        if ai and ai[0] and not ai[2] and ai[3] == 1 and ai[4] in (29, 31):
            off_val = -ai[5] if ai[1] else ai[5]
            hdr_slot = (ai[4], off_val)  # (base_reg 29=x29 or 31=sp, signed_offset)
    require(hdr_slot is not None, "missing raw HDR dataspace stack slot in pickColorProfile")

    # 2. HDR virtual display flag register: after getHdrVirtualDisplayName + memcmp -> cset w<HDR_VIRT>, eq.
    hdr_virt_calls = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_SF_HDR_VIRT in elf.call_names(t)
    ]
    hdr_virt_idx = one(hdr_virt_calls, "missing/ambiguous getHdrVirtualDisplayName call in pickColorProfile")
    memcmp_calls = [
        i for i in range(hdr_virt_idx + 1, len(words))
        if (t := decode_bl(base + i * 4, words[i])) is not None and "memcmp" in elf.call_names(t)
    ]
    memcmp_idx = one(memcmp_calls, "missing/ambiguous memcmp call in pickColorProfile")
    hdr_virt_regs = {
        cs[1] for w in words[memcmp_idx + 1:memcmp_idx + 6] for cs in [decode_cset(w)]
        if cs and not cs[0] and cs[2] == 0 and 19 <= cs[1] <= 28
    }
    hdr_virt_reg = one(hdr_virt_regs, "missing/ambiguous hdrVirtual register in pickColorProfile")

    # 3. Force site: switch on colorMode ({7, 9, 13}) assigning {0x8810000, 0x88a0000, 0x8860000} to best_ds_reg.
    force_hits = []
    for i in range(memcmp_idx + 1, len(words) - 10):
        pc = base + i * 4
        w_site = words[i]
        ld = decode_ldr_str_uoff(w_site)
        b_tgt = decode_b(pc, w_site)
        is_stock = bool(ld and ld[0] and not ld[1] and ld[2] == 4 and ld[4] == args_reg)
        is_patched = bool(b_tgt is not None and gap_start <= b_tgt < gap_limit)
        if not (is_stock or is_patched):
            continue
        if is_stock:
            mode_tmp_reg, mode_off = ld[3], ld[5]
        else:
            # Recover displaced `ldr w<TMP>, [x<ARGS>, #<MODE_OFF>]` from force_entry + 4.
            gap_off = elf.maybe_offset(b_tgt + 4, 4, executable=True)
            if gap_off is None:
                continue
            disp_ld = decode_ldr_str_uoff(elf.unpack("<I", gap_off)[0])
            if not (disp_ld and disp_ld[0] and not disp_ld[1] and disp_ld[2] == 4 and disp_ld[4] == args_reg):
                continue
            mode_tmp_reg, mode_off = disp_ld[3], disp_ld[5]
        win = words[i + 1:min(len(words), i + 18)]
        cmps = {}
        movs = {}
        exits = []
        for k, w in enumerate(win):
            ci = decode_cmp_imm(w)
            if ci and not ci[0] and ci[1] == mode_tmp_reg and ci[2] in (7, 9, 13):
                cmps[ci[2]] = i + 1 + k
            mz = decode_movz(w)
            if mz and not mz[0] and mz[1] == best_ds_reg and mz[2] in (DATASPACE_SRGB, DATASPACE_P3, DATASPACE_BT2020):
                movs[mz[2]] = i + 1 + k
        if set(cmps) != {7, 9, 13} or set(movs) != {DATASPACE_SRGB, DATASPACE_P3, DATASPACE_BT2020}:
            continue
        last_mov_idx = max(movs.values())
        after_force_idx = last_mov_idx + 1
        after_force_va = base + after_force_idx * 4
        # Confirm branches inside the switch converge to after_force_va.
        for idx in range(i + 1, after_force_idx):
            w_in = words[idx]
            pc_in = base + idx * 4
            bt = decode_b(pc_in, w_in)
            if bt == after_force_va:
                exits.append(idx)
            bc = decode_bcond(pc_in, w_in)
            if bc and bc[1] == after_force_va:
                exits.append(idx)
        if len(exits) >= 2:
            force_hits.append((i, after_force_idx, mode_tmp_reg, mode_off, is_patched, b_tgt))
    force_idx, after_force_idx, mode_tmp_reg, mode_off, force_patched, force_existing_tgt = one(
        force_hits, "missing or ambiguous expert force colorMode switch in pickColorProfile"
    )

    # Confirm raw_hdr_reg loaded right after after_force from hdr_slot!
    raw_hdr_regs = set()
    for w in words[after_force_idx:after_force_idx + 6]:
        if hdr_slot[0] == 29:
            lu = decode_ldur_stur(w)
            if lu and lu[0] and not lu[1] and lu[2] == 4 and lu[4] == 29 and lu[5] == hdr_slot[1] and 19 <= lu[3] <= 28:
                raw_hdr_regs.add(lu[3])
        else:
            lu = decode_ldr_str_uoff(w)
            if lu and lu[0] and not lu[1] and lu[2] == 4 and lu[4] == 31 and lu[5] == hdr_slot[1] and 19 <= lu[3] <= 28:
                raw_hdr_regs.add(lu[3])
    raw_hdr_reg = one(raw_hdr_regs, "missing/ambiguous rawHdrDataspace reload after force switch")

    # 4. Style site: after qtiHasSecureDisplay, loads renderIntent from [args_reg, intent_off],
    #    selects composition dataspace into sel_ds_reg, then `cmp w<INTENT>, #2` + `b.cs`.
    sec_calls = [
        i for i in range(after_force_idx, len(words))
        if (t := decode_bl(base + i * 4, words[i])) is not None and SYM_SF_SECURE_DISP in elf.call_names(t)
    ]
    sec_idx = one(sec_calls, "missing/ambiguous qtiHasSecureDisplay call in pickColorProfile")

    intent_loads = []
    sel_ds_regs = set()
    for j in range(sec_idx + 1, min(len(words), sec_idx + 10)):
        ld = decode_ldr_str_uoff(words[j])
        if ld and ld[0] and not ld[1] and ld[2] == 4 and ld[4] == args_reg:
            intent_loads.append((j, ld[3], ld[5]))
        cs = decode_csel(words[j])
        if cs and not cs[0] and cs[4] == 1 and cs[3] == best_ds_reg and 19 <= cs[1] <= 28:
            # Verify cs[2] just received 0x8810000
            prev_mz = [decode_movz(words[k]) for k in range(max(sec_idx + 1, j - 3), j)]
            if any(m and not m[0] and m[1] == cs[2] and m[2] == DATASPACE_SRGB for m in prev_mz):
                sel_ds_regs.add(cs[1])
    _il_idx, intent_reg, intent_off = one(intent_loads, "missing/ambiguous renderIntent load after qtiHasSecureDisplay")
    sel_ds_reg = one(sel_ds_regs, "missing/ambiguous selected composition dataspace register in pickColorProfile")

    # Cross-check intent_off with prologue early-exit check `ldr w*, [x1, #intent_off]; cmp w*, #1`.
    prologue_ok = any(
        (ld := decode_ldr_str_uoff(words[k])) and ld[0] and not ld[1] and ld[2] == 4 and ld[4] == 1 and ld[5] == intent_off
        for k in range(min(20, len(words)))
    )
    require(prologue_ok, "renderIntent offset in pickColorProfile disagrees with prologue")

    style_hits = []
    for j in range(sec_idx + 2, min(len(words) - 3, sec_idx + 14)):
        pc = base + j * 4
        w_site = words[j]
        ci = decode_cmp_imm(w_site)
        b_tgt = decode_b(pc, w_site)
        is_stock = bool(ci and not ci[0] and ci[1] == intent_reg and ci[2] == 2)
        is_patched = bool(b_tgt is not None and gap_start <= b_tgt < gap_limit)
        if not (is_stock or is_patched):
            continue
        # Confirm b.cs (cond == 2) within next 3 instructions.
        has_bcs = any(
            (bc := decode_bcond(base + (j + k) * 4, words[j + k])) and bc[0] == 2
            for k in (1, 2, 3) if j + k < len(words)
        )
        if has_bcs:
            style_hits.append((j, is_patched, b_tgt))
    style_idx, style_patched, style_existing_tgt = one(
        style_hits, "missing or ambiguous ordinary SDR renderIntent comparison in pickColorProfile"
    )

    # Verify live registers at style_idx weren't clobbered before style_idx.
    for w in words[after_force_idx + 2:style_idx]:
        written = gp_reg_written(w)
        require(raw_hdr_reg not in written, "rawHdrDataspace register overwritten before style hook")
        require(hdr_virt_reg not in written, "hdrVirtual register overwritten before style hook")
    for w in words[sec_idx + 1:style_idx]:
        require(0 not in gp_reg_written(w), "secure display return register w0 overwritten before style hook")

    force_scr1, force_scr2 = pick_scratch_regs(words, force_idx + 1, 2, avoid={mode_tmp_reg, args_reg, best_ds_reg, hdr_virt_reg})
    style_scr = pick_scratch_regs(words, style_idx + 1, 1, avoid={0, intent_reg, sel_ds_reg, raw_hdr_reg, hdr_virt_reg})[0]

    # Encode original instructions for exact write verification.
    force_orig_word = 0xB9400000 | ((mode_off // 4) << 10) | (args_reg << 5) | mode_tmp_reg
    style_orig_word = 0x7100081F | (intent_reg << 5)  # cmp w<intent>, #2

    return dict(
        sym=sym,
        args_reg=args_reg,
        best_ds_reg=best_ds_reg,
        hdr_virt_reg=hdr_virt_reg,
        hdr_slot=hdr_slot,
        raw_hdr_reg=raw_hdr_reg,
        mode_tmp_reg=mode_tmp_reg,
        mode_off=mode_off,
        intent_reg=intent_reg,
        intent_off=intent_off,
        sel_ds_reg=sel_ds_reg,
        force_rel=force_idx * 4,
        after_force_rel=after_force_idx * 4,
        force_orig_word=force_orig_word,
        force_patched=force_patched,
        force_existing_tgt=force_existing_tgt,
        force_scr=(force_scr1, force_scr2),
        style_rel=style_idx * 4,
        style_orig_word=style_orig_word,
        style_patched=style_patched,
        style_existing_tgt=style_existing_tgt,
        style_scr=style_scr,
    )


def _build_style_asm(info):
    intent = f"w{info['intent_reg']}"
    raw_hdr = f"w{info['raw_hdr_reg']}"
    hdr_virt = f"w{info['hdr_virt_reg']}"
    sel_ds = f"w{info['sel_ds_reg']}"
    scr = f"w{info['style_scr']}"
    return (
        ".arch armv8.5-a\n"
        ".section .style,\"ax\"\n"
        ".global style_entry\n"
        "style_entry:\n"
        " bti j\n"
        f" cmp {intent},#301\n"
        " b.eq style\n"
        f" cmp {intent},#303\n"
        " b.eq style\n"
        f" cmp {intent},#307\n"
        " b.ne resume\n"
        "style:\n"
        f" cbnz {raw_hdr},stock_default\n"
        f" cbnz {hdr_virt},stock_default\n"
        " tbnz w0,#0,stock_default\n"
        f" mov {scr},#0x8810000\n"
        f" cmp {sel_ds},{scr}\n"
        " b.eq resume\n"
        f" mov {scr},#0x88a0000\n"
        f" cmp {sel_ds},{scr}\n"
        " b.eq resume\n"
        "stock_default:\n"
        f" mov {intent},#0\n"
        "resume:\n"
        f" cmp {intent},#2\n"
        " b original_resume\n"
    )


def _build_force_asm(info):
    args = f"x{info['args_reg']}"
    tmp = f"w{info['mode_tmp_reg']}"
    scr1, scr2 = f"w{info['force_scr'][0]}", f"w{info['force_scr'][1]}"
    hdr_virt = f"w{info['hdr_virt_reg']}"
    best_ds = f"w{info['best_ds_reg']}"
    slot_base, slot_off = info["hdr_slot"]
    slot_load = (
        f" ldur {scr2},[x29,#{slot_off}]\n"
        if slot_base == 29
        else f" ldr {scr2},[sp,#{slot_off}]\n"
    )
    return (
        ".arch armv8.5-a\n"
        ".section .force,\"ax\"\n"
        ".global force_entry\n"
        "force_entry:\n"
        " bti j\n"
        f" ldr {tmp},[{args},#{info['mode_off']}]\n"
        f" ldr {scr1},[{args},#{info['intent_off']}]\n"
        f" cmp {scr1},#301\n"
        " b.ne normal\n"
        f" cmp {tmp},#7\n"
        " b.eq expert\n"
        f" cmp {tmp},#9\n"
        " b.ne normal\n"
        "expert:\n"
        + slot_load
        + f" cbnz {scr2},skip_force\n"
        f" cbnz {hdr_virt},skip_force\n"
        f" mov {scr1},#0x8810000\n"
        f" cmp {best_ds},{scr1}\n"
        " b.eq normal\n"
        f" mov {scr1},#0x88a0000\n"
        f" cmp {best_ds},{scr1}\n"
        " b.ne skip_force\n"
        "normal:\n"
        " b original_resume\n"
        "skip_force:\n"
        " b after_force\n"
    )


def _validate_sf_privacy_dispatch(elf):
    sym, _off, words = elf.func_words(SYM_SF_PRIVACY_DISPATCH)
    base = sym["addr"]
    calls = set()
    has_indirect = False
    for i, w in enumerate(words):
        t = decode_bl(base + i * 4, w)
        if t is not None:
            calls.update(elf.call_names(t))
        if (w & 0xFFFFFC1F) in (0xD61F0000, 0xD63F0000):  # BR / BLR
            has_indirect = True
    require(has_indirect and ("dlopen" in calls or "dlsym" in calls),
            "setPrivacyMode does not match expected stub dispatcher semantics")
    return sym


def _analyze_sf_privacy(elf):
    sym, _off, words = elf.func_words(SYM_SF_PRIVACY)
    base = sym["addr"]
    bl_hits = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_SF_PRIVACY_DISPATCH in elf.call_names(t)
    ]
    if bl_hits:
        idx = one(bl_hits, "ambiguous setPrivacyMode calls in writeCompositionState")
        return dict(sym=sym, site_rel=idx * 4, orig_word=words[idx], already_patched=False)
    # Idempotency: locate the unique NOP right after virtual-base `ldr xT,[xR]; ldur xT,[xT,#-24]; add x0,xR,xT`
    # between qtiGetVisibleLayerInfo and epilogue.
    vis_hits = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_SF_VISIBLE_LAYER in elf.call_names(t)
    ]
    nop_hits = []
    start_scan = vis_hits[-1] + 1 if vis_hits else 0
    for i in range(max(3, start_scan), len(words) - 1):
        if words[i] != NOP_WORD:
            continue
        # Check preceding `add x0, xR, xT` preceded by `ldur xT, [xT, #-24]` and `ldr xT, [xR]`.
        w_add, w_ldur, w_ldr = words[i - 1], words[i - 2], words[i - 3]
        lu = decode_ldur_stur(w_ldur)
        ld = decode_ldr_str_uoff(w_ldr)
        if (w_add & 0xFFE0FC1F) == 0x8B000000 and lu and lu[0] and not lu[1] and lu[2] == 8 and lu[5] == -24 and ld and ld[0] and not ld[1] and ld[2] == 8 and ld[5] == 0:
            if ld[3] == lu[3] == lu[4] and ((w_add >> 5) & 31) == ld[4] and ((w_add >> 16) & 31) == lu[3]:
                nop_hits.append(i)
    idx = one(nop_hits, "missing or ambiguous setPrivacyMode call site in writeCompositionState")
    return dict(sym=sym, site_rel=idx * 4, orig_word=NOP_WORD, already_patched=True)


def _validate_sf_metadata_reader(elf):
    sym, _off, words = elf.func_words(SYM_SF_METADATA_READER)
    base = sym["addr"]
    has_10055 = any((mz := decode_movz(w)) and not mz[0] and mz[2] == 10055 for w in words)
    has_blr = any((w & 0xFFFFFC1F) == 0xD63F0000 for w in words)
    calls = set()
    for i, w in enumerate(words):
        t = decode_bl(base + i * 4, w)
        if t is not None:
            calls.update(elf.call_names(t))
    require(has_10055 and has_blr and ("dlsym" in calls or "android_load_sphal_library" in calls),
            "CustomTuningMetadataReader::read does not match metadata 10055 mapper reader semantics")
    return sym


def _analyze_sf_metadata(elf):
    sym, _off, words = elf.func_words(SYM_SF_METADATA)
    base = sym["addr"]
    dec_hits = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_SF_METADATA_DECODER in elf.call_names(t)
    ]
    dec_idx = one(dec_hits, "missing/ambiguous CustomTuningMetadataDecoder::decode call in gatherBufferInfo")
    bl_hits = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_SF_METADATA_READER in elf.call_names(t)
    ]
    if bl_hits:
        idx = one(bl_hits, "ambiguous CustomTuningMetadataReader::read calls in gatherBufferInfo")
        require(0 < dec_idx - idx <= 20, "CustomTuningMetadataReader::read is not paired with decoder")
        nxt = words[idx + 1]
        tb = decode_tbz(base + (idx + 1) * 4, nxt)
        cb = decode_cbz(base + (idx + 1) * 4, nxt)
        require((tb and not tb[0] and tb[1] == 0 and tb[2] == 0) or (cb and not cb[0] and not cb[1] and cb[2] == 0),
                "unexpected boolean check after CustomTuningMetadataReader::read")
        return dict(sym=sym, site_rel=idx * 4, orig_word=words[idx], already_patched=False)
    # Idempotency: locate unique `mov w0, wzr` followed by `tbz/cbz w0` right before decoder call.
    patched_hits = []
    for i in range(max(0, dec_idx - 20), dec_idx - 1):
        if words[i] != MOV_W0_WZR_WORD:
            continue
        nxt = words[i + 1]
        tb = decode_tbz(base + (i + 1) * 4, nxt)
        cb = decode_cbz(base + (i + 1) * 4, nxt)
        if (tb and not tb[0] and tb[1] == 0 and tb[2] == 0) or (cb and not cb[0] and not cb[1] and cb[2] == 0):
            patched_hits.append(i)
    idx = one(patched_hits, "missing or ambiguous CustomTuningMetadataReader::read site in gatherBufferInfo")
    return dict(sym=sym, site_rel=idx * 4, orig_word=MOV_W0_WZR_WORD, already_patched=True)


def _analyze_sf_hdr(elf):
    sym, _off, words = elf.func_words(SYM_SF_HDR)
    base = sym["addr"]
    snaps = _track_adrp_addrs(words, base)

    def has_stack_store_and_call(start_i, rd):
        stored = False
        for k in range(start_i + 1, min(len(words), start_i + 14)):
            w = words[k]
            lu = decode_ldur_stur(w)
            ls = decode_ldr_str_uoff(w)
            if lu and not lu[0] and lu[1] and lu[3] == rd and lu[4] in (29, 31):
                stored = True
            elif ls and not ls[0] and ls[1] and ls[3] == rd and ls[4] in (29, 31):
                stored = True
            elif stored and decode_bl(base + k * 4, w) is not None:
                return True
        return False

    stock_hits = []
    for i, w in enumerate(words):
        pc = base + i * 4
        # Case 1: ADRP/ADD + LDR dN/sN, [xR, #imm]
        ls = decode_ldr_str_uoff(w)
        if ls and ls[0] and ls[1] and ls[2] in (4, 8) and ls[4] in snaps[i]:
            va = snaps[i][ls[4]] + ls[5]
            off = elf.maybe_offset(va, ls[2])
            if off is not None:
                val = elf.raw[off:off + ls[2]]
                want = HDR_SENTINEL_F32_PAIR if ls[2] == 8 else HDR_SENTINEL_F32_SINGLE
                if val == want and has_stack_store_and_call(i, ls[3]):
                    stock_hits.append((i, ls[3], w))
                    continue
        # Case 2: PC-relative LDR dN/sN, literal
        lit = decode_ldr_literal(pc, w)
        if lit and lit[0] and lit[1] in (4, 8):
            off = elf.maybe_offset(lit[3], lit[1])
            if off is not None:
                val = elf.raw[off:off + lit[1]]
                want = HDR_SENTINEL_F32_PAIR if lit[1] == 8 else HDR_SENTINEL_F32_SINGLE
                if val == want and has_stack_store_and_call(i, lit[2]):
                    stock_hits.append((i, lit[2], w))
                    continue
        # Case 3: `fmov sN, #-1.0` (`0x1E2E1000 | rd`, imm8=0xF0)
        if (w & 0xFFFFFFE0) == 0x1E2E1000:
            rd = w & 31
            if has_stack_store_and_call(i, rd):
                stock_hits.append((i, rd, w))
    if stock_hits:
        idx, rd, orig_word = one(stock_hits, "ambiguous HDR listener cache sentinel load in addListener")
        return dict(sym=sym, site_rel=idx * 4, rd=rd, orig_word=orig_word,
                    patch_word=MOVI_D_ALLONES_BASE | rd, already_patched=False)
    # Idempotency: locate unique `movi dN, #0xffffffffffffffff` followed by stack store and call.
    patched_hits = []
    for i, w in enumerate(words):
        if (w & 0xFFFFFFE0) == MOVI_D_ALLONES_BASE:
            rd = w & 31
            if has_stack_store_and_call(i, rd):
                patched_hits.append((i, rd, w))
    idx, rd, orig_word = one(patched_hits, "missing or ambiguous HDR listener cache sentinel in addListener")
    return dict(sym=sym, site_rel=idx * 4, rd=rd, orig_word=orig_word,
                patch_word=MOVI_D_ALLONES_BASE | rd, already_patched=True)


def patch_sf(raw, mapper, tools, work):
    mapper_contract(mapper)
    c = Candidate(raw, "sf")
    rx, original_end, start, limit = code_gap(c, 256, min_size=256)
    sub_align = 64 if (limit - start) >= 512 else 16

    pair_info = _analyze_sf_pair(c.elf, start, limit)
    picker_info = _analyze_sf_picker(c.elf, start, limit)
    privacy_dispatch_sym = _validate_sf_privacy_dispatch(c.elf)
    privacy_info = _analyze_sf_privacy(c.elf)
    metadata_reader_sym = _validate_sf_metadata_reader(c.elf)
    metadata_info = _analyze_sf_metadata(c.elf)
    hdr_info = _analyze_sf_hdr(c.elf)

    pair_at = pair_info["sym"]["addr"] + pair_info["site_rel"]
    style_at = picker_info["sym"]["addr"] + picker_info["style_rel"]
    force_at = picker_info["sym"]["addr"] + picker_info["force_rel"]
    after_force = picker_info["sym"]["addr"] + picker_info["after_force_rel"]

    pair, _ = compile_seam_source(tools, "pair", _build_pair_asm(pair_info), ".pair", start,
                                  {"original_resume": pair_at + 4}, work)
    style_start = align(start + len(pair), sub_align)
    style, _ = compile_seam_source(tools, "style", _build_style_asm(picker_info), ".style", style_start,
                                   {"original_resume": style_at + 4}, work)
    force_start = align(style_start + len(style), sub_align)
    force, _ = compile_seam_source(tools, "force", _build_force_asm(picker_info), ".force", force_start,
                                   {"original_resume": force_at + 4, "after_force": after_force}, work)
    end = force_start + len(force)
    require(end <= limit, "SF executable gap too small")

    c.bind("pair", pair_info["sym"], f"semantic match for addColorMode at +{pair_info['site_rel']:#x} (req=w{pair_info['req_reg']}, sel=w{pair_info['sel_reg']}, intent=w{pair_info['intent_reg']})")
    c.bind("picker", picker_info["sym"], f"semantic match for pickColorProfile (force=+{picker_info['force_rel']:#x}, style=+{picker_info['style_rel']:#x})")
    c.bind("privacy", privacy_info["sym"], f"semantic match for writeCompositionState setPrivacyMode call at +{privacy_info['site_rel']:#x}")
    c.bind("metadata", metadata_info["sym"], f"semantic match for gatherBufferInfo CustomTuningMetadataReader::read at +{metadata_info['site_rel']:#x}")
    c.bind("hdr", hdr_info["sym"], f"semantic match for addListener HDR sentinel at +{hdr_info['site_rel']:#x} (d{hdr_info['rd']})")
    c.bind("privacy_dispatch", privacy_dispatch_sym, "setPrivacyMode dispatcher semantics verified")
    c.bind("metadata_reader", metadata_reader_sym, "CustomTuningMetadataReader::read metadata 10055 semantics verified")

    for sym, rel, orig_word, entry, payload, reason in [
        (pair_info["sym"], pair_info["site_rel"], pair_info["orig_word"], start, pair, "P3 advertised intent pair"),
        (picker_info["sym"], picker_info["style_rel"], picker_info["style_orig_word"], style_start, style, "ordinary SDR selector"),
        (picker_info["sym"], picker_info["force_rel"], picker_info["force_orig_word"], force_start, force, "expert force HDR exclusion"),
    ]:
        at = sym["addr"] + rel
        code_off = rx["offset"] + entry - rx["addr"]
        existing = c.raw[code_off:code_off + len(payload)]
        site_off = c.elf.offset(at, 4, True)
        site = c.raw[site_off:site_off + 4]
        br = branch(at, entry)
        require((existing == payload) == (site == br), f"incomplete {reason} seam")
        require(site != br or rx["addr"] + rx["filesz"] >= entry + len(payload), "seam outside RX")
        c.write(site_off, struct.pack("<I", orig_word), br, reason + " branch", sym["name"])
        c.write(code_off, bytes(len(payload)), payload, reason + " assembly")

    # Gap padding and TLS bytes stay untouched; nonzero unexplained gap bytes reject.
    owned = {i for w in c.windows for i in range(w["offset"], w["offset"] + w["length"])}
    check_lo = start if end <= original_end else original_end
    for va in range(check_lo, limit):
        off = rx["offset"] + va - rx["addr"]
        require(off in owned or c.raw[off] == 0, "unreviewed data in SF/TLS gap")

    c.write(c.elf.offset(privacy_info["sym"]["addr"] + privacy_info["site_rel"], 4, True),
            struct.pack("<I", privacy_info["orig_word"]), NOP_BYTES,
            "unsupported privacy call omitted", privacy_info["sym"]["name"])
    c.write(c.elf.offset(metadata_info["sym"]["addr"] + metadata_info["site_rel"], 4, True),
            struct.pack("<I", metadata_info["orig_word"]), MOV_W0_WZR_BYTES,
            "unsupported mapper metadata 10055 read returns zero", metadata_info["sym"]["name"])
    c.write(c.elf.offset(hdr_info["sym"]["addr"] + hdr_info["site_rel"], 4, True),
            struct.pack("<I", hdr_info["orig_word"]), struct.pack("<I", hdr_info["patch_word"]),
            "new listener cache NaN sentinel delivers first actual HDR status", hdr_info["sym"]["name"])
    extend_rx(c, rx, original_end, end, [start + len(pair), style_start + len(style), end])
    c.preconditions.append("current vendor mapper lacks unsupported privacy/10055 metadata")
    return c.finish()


# --- Dynamic MiSF semantic analyzer ---

def _validate_misf_forward(elf):
    sym, _off, words = elf.func_words(SYM_MISF_FORWARD)
    base = sym["addr"]
    has_mode19 = any((mz := decode_movz(w)) and not mz[0] and mz[2] == 19 for w in words)
    has_send = any(
        (t := (decode_bl(base + i * 4, w) or decode_b(base + i * 4, w))) is not None
        and SYM_MISF_SEND_GAME in elf.call_names(t)
        for i, w in enumerate(words)
    )
    require(has_mode19 and has_send, "setDisplayFeatureGameMode does not match mode19 forwarding semantics")
    return sym


def _analyze_misf_game(elf):
    sym, _off, words = elf.func_words(SYM_MISF_GAME)
    base = sym["addr"]
    snaps = _track_adrp_addrs(words, base)
    # Parameter x3 is OutputColorSetting&, saved to a callee-saved register in prologue.
    out_regs = {
        mv[1] for w in words[:24] for mv in [decode_mov_reg(w)]
        if mv and mv[0] and mv[2] == 3 and 19 <= mv[1] <= 28
    }
    out_reg = one(out_regs, "missing/ambiguous OutputColorSetting& register in updateGameColorSetting")
    fwd_hits = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_MISF_FORWARD in elf.call_names(t)
    ]
    rep_hits = [
        i for i, w in enumerate(words)
        if (t := decode_bl(base + i * 4, w)) is not None and SYM_MISF_REPAINT in elf.call_names(t)
    ]
    fwd_idx = one(fwd_hits, "missing/ambiguous setDisplayFeatureGameMode call in updateGameColorSetting")
    rep_idx = one(rep_hits, "missing/ambiguous scheduleRepaint call in updateGameColorSetting")
    require(fwd_idx < rep_idx, "unexpected call ordering in updateGameColorSetting")

    # Verify game CDS lookup table [0, 263, 264, 265, 0] is referenced between fwd_idx and rep_idx.
    table_va = None
    for j in range(fwd_idx + 1, rep_idx):
        pc = base + j * 4
        ad = decode_adr(pc, words[j])
        cand_va = ad[1] if ad else None
        if cand_va is None:
            ai = decode_add_sub_imm(words[j])
            if ai and ai[0] and not ai[1] and not ai[2] and ai[4] in snaps[j]:
                cand_va = snaps[j][ai[4]] + ai[5]
        if cand_va is not None:
            off = elf.maybe_offset(cand_va, len(MISF_CDS_TABLE))
            if off is not None and elf.raw[off:off + len(MISF_CDS_TABLE)] == MISF_CDS_TABLE:
                table_va = cand_va
                break
    require(table_va is not None, "game CDS lookup table [0, 263, 264, 265, 0] not referenced in updateGameColorSetting")

    # Locate `ldr w<V>, [x<P>]; str w<V>, [x<OUT>]` (or `ldr w<V>, [x<P>]; nop` if already patched) before rep_idx.
    site_hits = []
    for j in range(fwd_idx + 1, rep_idx - 1):
        ld = decode_ldr_str_uoff(words[j])
        if not (ld and ld[0] and not ld[1] and ld[2] == 4 and ld[5] == 0):
            continue
        nxt = words[j + 1]
        st = decode_ldr_str_uoff(nxt)
        if st and not st[0] and not st[1] and st[2] == 4 and st[5] == 0 and st[3] == ld[3] and st[4] == out_reg:
            site_hits.append((j + 1, nxt, False))
        elif nxt == NOP_WORD:
            site_hits.append((j + 1, NOP_WORD, True))
    site_idx, orig_word, already_patched = one(
        site_hits, "missing or ambiguous CDS store in updateGameColorSetting"
    )
    return dict(sym=sym, site_rel=site_idx * 4, orig_word=orig_word, table_va=table_va, already_patched=already_patched)


def patch_misf(raw):
    c = Candidate(raw, "misf")
    fwd_sym = _validate_misf_forward(c.elf)
    game_info = _analyze_misf_game(c.elf)
    c.bind("game", game_info["sym"], f"semantic match for updateGameColorSetting CDS store at +{game_info['site_rel']:#x} (table {game_info['table_va']:#x})")
    c.bind("forward", fwd_sym, "setDisplayFeatureGameMode mode19 forwarding semantics verified")
    c.write(c.elf.offset(game_info["sym"]["addr"] + game_info["site_rel"], 4, True),
            struct.pack("<I", game_info["orig_word"]), NOP_BYTES,
            "game entry/exit preserves current CDS choice; mode19 and repaint retained",
            game_info["sym"]["name"])
    return c.finish()


# --- Dynamic SensorService semantic analyzer & parameterized AIDL seam ---

def _extract_replayed_word(elf, gap_va, rx_end, target_tail_va, search_words=32):
    """Find the instruction immediately preceding `b target_tail_va` inside an existing seam function."""
    avail = min(search_words, max(0, (rx_end - gap_va) // 4))
    require(avail >= 2, f"existing sensor seam target {gap_va:#x} is outside RX")
    off = elf.maybe_offset(gap_va, avail * 4, executable=True)
    require(off is not None, f"existing sensor seam target {gap_va:#x} is unmapped")
    seq = struct.unpack_from(f"<{avail}I", elf.raw, off)
    for k in range(1, len(seq)):
        if decode_b(gap_va + k * 4, seq[k]) == target_tail_va:
            return seq[k - 1]
    raise Reject(f"could not locate original replayed prologue instruction in existing seam at {gap_va:#x}")


def _extract_call_original_word(elf, gap_start, rx_end, target_tail_va):
    """Locate the replayed prologue word immediately before `b target_tail_va` inside the mapped RX gap."""
    require(rx_end > gap_start, "sensor RX gap is not extended")
    count = (rx_end - gap_start) // 4
    off = elf.maybe_offset(gap_start, count * 4, executable=True)
    require(off is not None, "sensor RX gap unmapped")
    seq = struct.unpack_from(f"<{count}I", elf.raw, off)
    hits = []
    for k in range(1, count):
        if decode_b(gap_start + k * 4, seq[k]) == target_tail_va:
            hits.append(seq[k - 1])
    return one(hits, f"could not recover original replayed instruction for {target_tail_va:#x} from existing seam")


def _analyze_sensor(elf, gap_start, gap_limit, rx_end):
    log_plt = elf.plt("__android_log_print")
    convert_plt = elf.plt(SYM_SEN_CONVERT)
    wake_plt = elf.plt(SYM_SEN_WAKE)
    status_plt = elf.plt(SYM_SEN_STATUS)
    astatus_del_plt = elf.plt("AStatus_delete")

    # 1. init (SensorService::threadLoop): first `bl __android_log_print` (or `bl <gap>` on re-run) in prologue.
    init_sym, _off, init_words = elf.func_words(SYM_SEN_INIT)
    init_base = init_sym["addr"]
    init_hits = []
    for i in range(min(48, len(init_words))):
        pc = init_base + i * 4
        t = decode_bl(pc, init_words[i])
        if t is None:
            continue
        if t == log_plt:
            init_hits.append((i, False, t))
            break
        if gap_start <= t < gap_limit:
            init_hits.append((i, True, t))
            break
    init_idx, init_patched, _ = one(init_hits, "missing initial __android_log_print call in SensorService::threadLoop")
    init_orig = struct.unpack("<I", branch(init_base + init_idx * 4, log_plt, True))[0]

    # 2. poll (AidlSensorHalWrapper::pollFmq): locate unique `bl convertToSensorEvent` conversion loop.
    poll_sym, _off, poll_words = elf.func_words(SYM_SEN_POLL)
    poll_base = poll_sym["addr"]
    conv_hits = [
        i for i, w in enumerate(poll_words)
        if decode_bl(poll_base + i * 4, w) == convert_plt
    ]
    conv_idx = one(conv_hits, "missing/ambiguous convertToSensorEvent call in pollFmq")
    in_reg = out_reg = None
    loop_start_idx = conv_idx
    for j in range(max(0, conv_idx - 4), conv_idx):
        mv = decode_mov_reg(poll_words[j])
        if mv and mv[0] and mv[1] == 0 and 19 <= mv[2] <= 28:
            in_reg = mv[2]
            loop_start_idx = min(loop_start_idx, j)
        elif mv and mv[0] and mv[1] == 1 and 19 <= mv[2] <= 28:
            out_reg = mv[2]
            loop_start_idx = min(loop_start_idx, j)
    require(in_reg is not None and out_reg is not None and in_reg != out_reg,
            "missing/ambiguous AIDL/native event pointer registers in pollFmq conversion loop")
    loop_start_va = poll_base + loop_start_idx * 4

    # Scan post-call loop body: must contain `subs x<CNT>, x<CNT>, #1`, `add x<OUT>, x<OUT>, #104`,
    # `add x<IN>, x<IN>, #96`, followed by `b.ne <loop_start_va>` (or `b <gap>` if already patched).
    has_subs = has_out_stride = has_in_stride = False
    cnt_reg = None
    poll_site_idx = None
    poll_patched = False
    for j in range(conv_idx + 1, min(len(poll_words) - 1, conv_idx + 8)):
        w = poll_words[j]
        pc = poll_base + j * 4
        ai = decode_add_sub_imm(w)
        if ai and ai[0] and ai[1] and ai[2] and ai[3] == ai[4] and ai[5] == 1:
            has_subs = True
            cnt_reg = ai[3]
            continue
        if ai and ai[0] and not ai[1] and not ai[2] and ai[3] == ai[4] == out_reg and ai[5] == 104:
            has_out_stride = True
            continue
        if ai and ai[0] and not ai[1] and not ai[2] and ai[3] == ai[4] == in_reg and ai[5] == 96:
            has_in_stride = True
            continue
        bc = decode_bcond(pc, w)
        if bc and bc[0] == 1 and bc[1] == loop_start_va:
            poll_site_idx = j
            poll_patched = False
            break
        bt = decode_b(pc, w)
        if bt is not None and gap_start <= bt < gap_limit:
            poll_site_idx = j
            poll_patched = True
            break
    require(has_subs and has_out_stride and has_in_stride and poll_site_idx is not None,
            "pollFmq conversion loop does not match expected 104/96-byte stride contract")
    epilogue_idx = poll_site_idx + 1
    ep_mv = decode_mov_reg(poll_words[epilogue_idx])
    require(ep_mv is not None and ep_mv[0] and ep_mv[1] == 0 and 19 <= ep_mv[2] <= 28,
            "pollFmq epilogue does not return total event count from callee-saved register")
    total_reg = ep_mv[2]
    require(len({in_reg, out_reg, total_reg}) == 3, "pollFmq live registers unexpectedly alias")
    # Also find conversion setup `mov x<CNT>, x<TOTAL>` right before loop_start_idx for BTI harness.
    conv_setup_idx = loop_start_idx - 1
    if conv_setup_idx >= 0:
        cmv = decode_mov_reg(poll_words[conv_setup_idx])
        if not (cmv and cmv[0] and cmv[1] == cnt_reg and cmv[2] == total_reg):
            conv_setup_idx = loop_start_idx
    poll_orig = 0x54000001 | (((((loop_start_va - (poll_base + poll_site_idx * 4)) // 4) & 0x7FFFF) << 5))

    # 3..6: activate, batch, prepare, connect (+4 prologue hooks)
    def inspect_prologue_hook(sym_name, allow_bti_only, required_calls, use_call_original):
        sym, _off, words = elf.func_words(sym_name)
        base = sym["addr"]
        require(len(words) >= 6, f"function too short: {sym_name}")
        entry0 = words[0]
        if allow_bti_only:
            require(entry0 in (BTI_C_WORD, PACIASP_WORD), f"missing BTI/PAC landing at {sym_name}")
        else:
            require(entry0 == PACIASP_WORD, f"missing PACIASP landing at {sym_name}")
        found_calls = set()
        for k, w in enumerate(words):
            t = decode_bl(base + k * 4, w) or decode_b(base + k * 4, w)
            if t is not None:
                found_calls.add(t)
        for req_plt in required_calls:
            require(req_plt in found_calls, f"missing expected call in {sym_name}")
        w4 = words[1]
        bt = decode_b(base + 4, w4)
        if bt is not None and gap_start <= bt < gap_limit:
            if use_call_original:
                orig_word = _extract_call_original_word(elf, gap_start, rx_end, base + 8)
            else:
                orig_word = _extract_replayed_word(elf, bt, rx_end, base + 8)
            already = True
        else:
            orig_word = w4
            already = False
        require(not is_pc_relative(orig_word), f"PC-relative instruction at {sym_name}+4 cannot be safely replayed")
        return dict(sym=sym, site_rel=4, orig_word=orig_word, entry0=entry0, already_patched=already)

    act_info = inspect_prologue_hook(SYM_SEN_ACTIVATE, False, (status_plt, astatus_del_plt), True)
    bat_info = inspect_prologue_hook(SYM_SEN_BATCH, False, (status_plt, astatus_del_plt), True)
    prep_info = inspect_prologue_hook(SYM_SEN_PREPARE, True, (wake_plt,), False)
    conn_info = inspect_prologue_hook(SYM_SEN_CONNECT, False, (), False)
    # Extra semantic check on prepareForReconnect: must contain stlrb (atomic release store).
    _psym, _poff, prep_words = elf.func_words(SYM_SEN_PREPARE)
    require(any((w & 0xFFFFFC00) == 0x089FFC00 for w in prep_words),
            "prepareForReconnect missing atomic release store (stlrb)")

    return dict(
        init=dict(sym=init_sym, site_rel=init_idx * 4, orig_word=init_orig, already_patched=init_patched),
        poll=dict(sym=poll_sym, site_rel=poll_site_idx * 4, orig_word=poll_orig, already_patched=poll_patched,
                  loop_rel=loop_start_idx * 4, setup_rel=conv_setup_idx * 4, epilogue_rel=epilogue_idx * 4,
                  in_reg=in_reg, out_reg=out_reg, total_reg=total_reg),
        activate=act_info,
        batch=bat_info,
        prepare=prep_info,
        connect=conn_info,
    )


def _build_aidl_seam_asm(info):
    in_r = f"x{info['poll']['in_reg']}"
    out_r = f"x{info['poll']['out_reg']}"
    tot_r = f"x{info['poll']['total_reg']}"
    prep_has_pac = info["prepare"]["entry0"] == PACIASP_WORD
    prep_enter = "" if prep_has_pac else " paciasp\n"
    prep_exit = "" if prep_has_pac else " autiasp\n"
    return (
        ".arch armv8.5-a\n"
        ".section .text.seam,\"ax\",%progbits\n"
        ".balign 16\n"
        ".global cwb_init_entry\n"
        "cwb_init_entry:\n"
        " bti c\n"
        " paciasp\n"
        " stp x29,x30,[sp,#-16]!\n"
        " mov x29,sp\n"
        " bl original_log\n"
        " bl cwb_ensure_loaded\n"
        " ldp x29,x30,[sp],#16\n"
        " autiasp\n"
        " ret\n"
        "cwb_ensure_loaded:\n"
        " bti c\n"
        " paciasp\n"
        " stp x29,x30,[sp,#-48]!\n"
        " stp x19,x20,[sp,#16]\n"
        " stp x21,x22,[sp,#32]\n"
        " mov x29,sp\n"
        " adrp x19,cwb_callback_slot\n"
        " add x19,x19,:lo12:cwb_callback_slot\n"
        " add x20,x19,#8\n"
        "0: ldaxr x8,[x20]\n"
        " cbnz x8,3f\n"
        " mov x9,#1\n"
        " stlxr w10,x9,[x20]\n"
        " cbnz w10,0b\n"
        " adr x0,cwb_library_name\n"
        " mov w1,#2\n"
        " bl original_dlopen\n"
        " cbz x0,1f\n"
        " mov x21,x0\n"
        " adr x1,cwb_batch_name\n"
        " bl original_dlsym\n"
        " mov x22,x0\n"
        " cbz x22,1f\n"
        " mov x0,x21\n"
        " adr x1,cwb_control_name\n"
        " bl original_dlsym\n"
        " cbz x0,1f\n"
        " add x8,x19,#16\n"
        " stlr x0,[x8]\n"
        " stlr x22,[x19]\n"
        "1: mov x9,#2\n"
        " stlr x9,[x20]\n"
        " b 4f\n"
        "3: clrex\n"
        " cmp x8,#1\n"
        " b.ne 4f\n"
        " yield\n"
        " ldar x8,[x20]\n"
        " b 3b\n"
        "4: ldp x19,x20,[sp,#16]\n"
        " ldp x21,x22,[sp,#32]\n"
        " ldp x29,x30,[sp],#48\n"
        " autiasp\n"
        " ret\n"
        ".balign 16\n"
        ".global cwb_batch_entry\n"
        "cwb_batch_entry:\n"
        " bti j\n"
        " b.ne original_conversion_loop\n"
        " stp x29,x30,[sp,#-16]!\n"
        " mov x29,sp\n"
        " adrp x8,cwb_callback_slot\n"
        " add x8,x8,:lo12:cwb_callback_slot\n"
        " ldar x8,[x8]\n"
        " cbz x8,5f\n"
        " mov x9,#104\n"
        f" msub x0,{tot_r},x9,{out_r}\n"
        f" mov x1,{tot_r}\n"
        " mov x9,#96\n"
        f" msub x2,{tot_r},x9,{in_r}\n"
        " blr x8\n"
        "5: ldp x29,x30,[sp],#16\n"
        " b original_poll_epilogue\n"
        ".balign 16\n"
        ".global cwb_activate_entry\n"
        "cwb_activate_entry:\n"
        " bti j\n"
        " stp x29,x30,[sp,#-16]!\n"
        " mov x29,sp\n"
        " mov w3,w2\n"
        " mov w2,w1\n"
        " mov w1,#0\n"
        " mov x4,#0\n"
        " bl cwb_dispatch_control\n"
        " ldp x29,x30,[sp],#16\n"
        " autiasp\n"
        " ret\n"
        ".balign 16\n"
        ".global cwb_config_entry\n"
        "cwb_config_entry:\n"
        " bti j\n"
        " stp x29,x30,[sp,#-16]!\n"
        " mov x29,sp\n"
        " mov x4,x3\n"
        " mov x3,x2\n"
        " mov w2,w1\n"
        " mov w1,#1\n"
        " bl cwb_dispatch_control\n"
        " ldp x29,x30,[sp],#16\n"
        " autiasp\n"
        " ret\n"
        ".balign 16\n"
        ".global cwb_connect_entry\n"
        "cwb_connect_entry:\n"
        " bti j\n"
        " stp x29,x30,[sp,#-32]!\n"
        " stp x19,x20,[sp,#16]\n"
        " mov x29,sp\n"
        " mov x19,x0\n"
        " mov x20,x1\n"
        " bl cwb_ensure_loaded\n"
        " mov x0,x19\n"
        " mov w1,#2\n"
        " mov w2,#-1\n"
        " mov x3,#0\n"
        " mov x4,#0\n"
        " bl cwb_dispatch_control\n"
        " mov x0,x19\n"
        " mov x1,x20\n"
        " ldp x19,x20,[sp,#16]\n"
        " ldp x29,x30,[sp],#32\n"
        f" .inst {info['connect']['orig_word']:#010x}\n"
        " b original_connect_body\n"
        ".balign 16\n"
        ".global cwb_reconnect_entry\n"
        "cwb_reconnect_entry:\n"
        " bti j\n"
        + prep_enter
        + " stp x29,x30,[sp,#-32]!\n"
        " str x19,[sp,#16]\n"
        " mov x29,sp\n"
        " mov x19,x0\n"
        " mov w1,#2\n"
        " mov w2,#-1\n"
        " mov x3,#0\n"
        " mov x4,#0\n"
        " bl cwb_dispatch_control\n"
        " mov x0,x19\n"
        " ldr x19,[sp,#16]\n"
        " ldp x29,x30,[sp],#32\n"
        + prep_exit
        + f" .inst {info['prepare']['orig_word']:#010x}\n"
        " b original_prepare_body\n"
        "cwb_dispatch_control:\n"
        " bti c\n"
        " adrp x8,cwb_control_slot\n"
        " add x8,x8,:lo12:cwb_control_slot\n"
        " ldar x16,[x8]\n"
        " cbz x16,6f\n"
        " adr x5,cwb_call_original_activate\n"
        " adr x6,cwb_call_original_batch\n"
        " br x16\n"
        "6: cmp w1,#2\n"
        " b.eq 7f\n"
        " cbnz w1,8f\n"
        " mov w1,w2\n"
        " mov w2,w3\n"
        " b cwb_call_original_activate\n"
        "8: mov w1,w2\n"
        " mov x2,x3\n"
        " mov x3,x4\n"
        " b cwb_call_original_batch\n"
        "7: mov w0,#0\n"
        " ret\n"
        ".balign 16\n"
        ".global cwb_call_original_activate\n"
        "cwb_call_original_activate:\n"
        " bti c\n"
        " paciasp\n"
        f" .inst {info['activate']['orig_word']:#010x}\n"
        " b original_activate_body\n"
        ".balign 16\n"
        ".global cwb_call_original_batch\n"
        "cwb_call_original_batch:\n"
        " bti c\n"
        " paciasp\n"
        f" .inst {info['batch']['orig_word']:#010x}\n"
        " b original_batch_body\n"
        "cwb_library_name: .asciz \"/system/lib64/libop13_cwb_runtime_v2.so\"\n"
        "cwb_batch_name: .asciz \"op13_cwb_runtime_after_aidl_v3\"\n"
        "cwb_control_name: .asciz \"op13_cwb_runtime_control_aidl_v3\"\n"
    )


def patch_sensor(raw, tools, work):
    c = Candidate(raw, "sensor")
    rx, original_end, start, limit = code_gap(c, 16, min_size=512)
    info = _analyze_sensor(c.elf, start, limit, rx["addr"] + rx["filesz"])
    bss = c.elf.section(".bss")
    slot = align(bss["addr"] + bss["size"], 8)
    rw = [s for s in c.elf.segments if s["type"] == 1 and s["flags"] == 6 and s["addr"] <= bss["addr"]
          and s["addr"] + s["memsz"] >= bss["addr"] + bss["size"]]
    require(len(rw) == 1 and bss["type"] == 8, "missing unambiguous writable BSS segment")
    rw = rw[0]
    original_memsz = bss["addr"] + bss["size"] - rw["addr"]
    new_memsz = slot + 24 - rw["addr"]
    require(rw["memsz"] in (original_memsz, new_memsz), "unreviewed sensor BSS extension")
    require(slot >= rw["addr"] + rw["filesz"] and slot + 24 <= align(rw["addr"] + original_memsz, rw["align"]), "callback BSS crosses mapped page")
    require(not any(s["flags"] & 2 and s["size"] and s["addr"] < slot + 24 and s["addr"] + s["size"] > slot
                    for s in c.elf.sections), "callback slots overlap allocated section")
    require(not any(s is not rw and s["type"] == 1 and s["addr"] < slot + 24 and s["addr"] + s["memsz"] > slot
                    for s in c.elf.segments), "callback slots overlap another LOAD")
    definitions = dict(
        original_log=c.elf.plt("__android_log_print"),
        original_dlopen=c.elf.plt("dlopen"),
        original_dlsym=c.elf.plt("dlsym"),
        original_conversion_loop=info["poll"]["sym"]["addr"] + info["poll"]["loop_rel"],
        original_poll_epilogue=info["poll"]["sym"]["addr"] + info["poll"]["epilogue_rel"],
        original_activate_body=info["activate"]["sym"]["addr"] + 8,
        original_batch_body=info["batch"]["sym"]["addr"] + 8,
        original_prepare_body=info["prepare"]["sym"]["addr"] + 8,
        original_connect_body=info["connect"]["sym"]["addr"] + 8,
        cwb_callback_slot=slot,
        cwb_control_slot=slot + 16,
    )
    payload, syms = compile_seam_source(tools, "aidl_seam", _build_aidl_seam_asm(info), ".seam", start, definitions, work)
    end = start + len(payload)
    require(end <= limit, "sensor executable gap too small")
    entries = [
        ("init", "cwb_init_entry", True),
        ("poll", "cwb_batch_entry", False),
        ("activate", "cwb_activate_entry", False),
        ("batch", "cwb_config_entry", False),
        ("prepare", "cwb_reconnect_entry", False),
        ("connect", "cwb_connect_entry", False),
    ]
    states = []
    sites_report = {}
    for label, target, link in entries:
        item = info[label]
        sym = item["sym"]
        rel = item["site_rel"]
        value = branch(sym["addr"] + rel, syms[target], link)
        orig_bytes = struct.pack("<I", item["orig_word"])
        pos = c.elf.offset(sym["addr"] + rel, 4, True)
        states.append(c.raw[pos:pos + 4] == value)
        c.bind(label, sym, f"semantic match for sensor {label} hook at +{rel:#x}")
        c.write(pos, orig_bytes, value, "AIDL " + target, sym["name"])
        sites_report[label] = dict(
            symbol=sym["name"],
            offset=rel,
            original=orig_bytes.hex(),
            patched=value.hex(),
            already_patched=(c.raw[pos:pos + 4] == value),
        )
    off = rx["offset"] + start - rx["addr"]
    existing = c.raw[off:off + len(payload)]
    # Accept the deployed pre-fix dispatch only when the entire remaining seam
    # matches this generated payload, then upgrade its three register fields.
    legacy = bytearray(payload)
    dispatch = syms["cwb_dispatch_control"] - start
    require(struct.unpack_from("<I", payload, dispatch + 28)[0] == 0xD61F0200, "dispatcher must branch through X16")
    for delta, word in [(12, 0xC8DFFD08), (16, None), (28, 0xD61F0100)]:
        if delta == 16:
            word = struct.unpack_from("<I", legacy, dispatch + delta)[0] & ~31 | 8
        struct.pack_into("<I", legacy, dispatch + delta, word)
    if any(states):
        require(all(states) and existing in (payload, bytes(legacy)) and rx["addr"] + rx["filesz"] == end and rw["memsz"] == new_memsz,
                "partial or unknown AIDL seam")
    else:
        require(existing == bytes(len(payload)) and rx["addr"] + rx["filesz"] == original_end and rw["memsz"] == original_memsz,
                "unreviewed existing sensor gap/BSS")
    for va in range(original_end, limit):
        pos = rx["offset"] + va - rx["addr"]
        require(start <= va < end or c.raw[pos] == 0, "unreviewed data in sensor executable gap")
    c.write(off, existing, payload, "complete AIDL connect/poll/activate/batch/reconnect seam; BTI-safe LDAR/CBZ/BR X16")
    extend_rx(c, rx, original_end, end, [end])
    pos = c.elf.phoff + rw["index"] * 56 + 40
    c.write(pos, struct.pack("<Q", rw["memsz"]), struct.pack("<Q", new_memsz), "reserve zero-filled callback/once/lifecycle slots")
    result, report = c.finish()
    report["seam"] = dict(
        address=hex(start),
        size=len(payload),
        symbols={k: hex(v) for k, v in syms.items() if k.startswith("cwb_")},
        callback_bss=hex(slot),
        control_bss=hex(slot + 16),
        dispatch_register="X16",
        companion_library="/system/lib64/libop13_cwb_runtime_v2.so",
        required_exports=["op13_cwb_runtime_after_aidl_v3", "op13_cwb_runtime_control_aidl_v3"],
        poll_setup_offset=info["poll"]["setup_rel"],
        poll_loop_offset=info["poll"]["loop_rel"],
        poll_site_offset=info["poll"]["site_rel"],
        poll_epilogue_offset=info["poll"]["epilogue_rel"],
    )
    report["sites"] = sites_report
    return result, report


TARGETS = {"sf": ["system_ext/lib64/libsurfaceflinger.so", "system/system_ext/lib64/libsurfaceflinger.so"],
           "misf": ["system_ext/lib64/libmisurfaceflinger.so", "system/system_ext/lib64/libmisurfaceflinger.so"],
           "sensor": ["system/system/lib64/libsensorservice.so", "system/lib64/libsensorservice.so"]}


def checked_file(project, relative):
    path = project / relative
    for parent in [path, *list(path.parents)[:len(Path(relative).parts) - 1]]:
        require(not parent.is_symlink(), f"symlink input is not supported: {parent}")
    if not path.exists():
        return None
    require(path.is_file() and path.resolve().is_relative_to(project), f"unsafe input path: {path}")
    return path


def generate(project, output, toolchain=None, cwb_backend="custom"):
    require(cwb_backend in ("custom", "coloros-native"), "unknown CWB backend")
    output_argument = Path(output).absolute()
    require(not any(path.is_symlink() for path in [output_argument, *output_argument.parents]), "symlink output directory rejected")
    project, output = Path(project).resolve(), Path(output).resolve()
    require(project.is_dir() and not output.is_relative_to(project) and not project.is_relative_to(output),
            "output must be isolated from the project tree")
    inputs = {}
    skipped = []
    for kind, choices in TARGETS.items():
        found = [(relative, checked_file(project, relative)) for relative in choices]
        found = [(relative, path) for relative, path in found if path is not None]
        require(len(found) <= 1, f"ambiguous {kind} target in project")
        if not found:
            skipped.append(dict(component=kind, reason="target missing"))
        else:
            relative, path = found[0]
            inputs[kind] = (relative, path, path.read_bytes())
    mapper = None
    if "sf" in inputs:
        path = checked_file(project, "vendor/lib64/hw/mapper.qti.so")
        require(path is not None, "SF requires current vendor/lib64/hw/mapper.qti.so capability guard")
        mapper = path.read_bytes()
    toolset = tool_bin(toolchain) if "sf" in inputs or "sensor" in inputs else None
    results, reports = {}, {}
    with tempfile.TemporaryDirectory(prefix="op13-display-elf-") as directory:
        work = Path(directory)
        for kind, (relative, path, raw) in inputs.items():
            if kind == "sf":
                data, report = patch_sf(raw, mapper, toolset, work)
            elif kind == "sensor":
                if cwb_backend == "coloros-native":
                    import importlib.util
                    spec = importlib.util.spec_from_file_location("display_cwb_migration", HERE.parent / "native_fusion/cwb_migration.py")
                    migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
                    from types import SimpleNamespace
                    data, report = migration.restore_sensor(raw, SimpleNamespace(**globals()), toolset, work)
                else:
                    data, report = patch_sensor(raw, toolset, work)
            else:
                data, report = patch_misf(raw)
            # The source was read once; refuse a concurrently changed input.
            require(path.read_bytes() == raw, f"input changed during generation: {relative}")
            results[relative] = data
            reports[relative] = report
        # All inputs and output paths validate before any candidate is published.
        manifest_path = output / "elf-manifest.json"
        require(not manifest_path.is_symlink() and (not manifest_path.exists() or manifest_path.is_file()),
                "invalid manifest output")
        for relative, data in results.items():
            destination = output / relative
            require(destination.resolve().is_relative_to(output), "candidate path escapes output")
            for ancestor in [destination, *destination.parents]:
                if ancestor == output.parent:
                    break
                require(not ancestor.is_symlink(), "symlink candidate output is not supported")
            require(not destination.exists() or destination.is_file(), "invalid candidate target type")
            if destination.exists():
                require(destination.read_bytes() == data, f"output already contains a different candidate: {relative}")
        for relative, data in results.items():
            destination = output / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                with destination.open("xb") as stream:
                    stream.write(data)
        manifest = dict(format=1, targets={relative: str(output / relative) for relative in sorted(results)},
                        reports=reports, skipped=skipped, project_written=False, device_execution=False)
        output.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--toolchain", type=Path, help="NDK LLVM bin directory; otherwise use PATH")
    parser.add_argument("--cwb-backend", choices=("custom", "coloros-native"), default="custom")
    args = parser.parse_args()
    try:
        report = generate(args.project, args.output, args.toolchain, args.cwb_backend)
    except (Reject, OSError, subprocess.SubprocessError) as error:
        print(f"REJECT: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
