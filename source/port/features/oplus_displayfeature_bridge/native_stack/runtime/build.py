#!/usr/bin/env python3
"""Build the tested display runtime from source and the current ROM dependencies.

No project file is modified. A successful manifest is emitted only after all
three Android libraries, ELF checks and requested host regressions succeed.
"""
import argparse
import concurrent.futures
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.elf.elffile import ELFFile

sys.dont_write_bytecode = True
from generate_inputs import LUT_INPUTS, generate_luts, generate_profile, read_json, require

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
NAME = "op13-coloros17-v06"


def safe_file(root, relative):
    path = root / relative
    require(path.is_file() and not path.is_symlink(), f"missing/unsafe input: {path}")
    require(path.resolve().is_relative_to(root.resolve()), f"input escapes root: {path}")
    return path


def check_elf(path):
    data = path.read_bytes()
    require(len(data) >= 64 and data[:6] == b"\x7fELF\x02\x01" and
            struct.unpack_from("<HH", data, 16) == (3, 183), f"expected arm64 little-endian shared ELF: {path}")
    return data


def virtual_bytes(data, address, length):
    offset = struct.unpack_from("<Q", data, 32)[0]
    stride, count = struct.unpack_from("<HH", data, 54)
    require(stride == 56 and offset + stride * count <= len(data), "invalid ELF program table")
    for index in range(count):
        kind, flags, fileoff, va, _, filesz, _, _ = struct.unpack_from("<IIQQQQQQ", data, offset + stride * index)
        if kind == 1 and flags & 1 and va <= address and address + length <= va + filesz:
            begin = fileoff + address - va
            require(begin + length <= len(data), "truncated ELF segment")
            return data[begin:begin + length]
    raise ValueError(f"missing executable ABI range: {address:#x}")


def _norm_gp32(name):
    if name in ("wzr", "xzr"):
        return "zr"
    if len(name) >= 2 and name[0] in ("w", "x") and name[1:].isdigit():
        return "r" + name[1:]
    return name


def _resolve_plt_imports(elf, md):
    got_to_sym = {}
    for sec in elf.iter_sections():
        if sec["sh_type"] == "SHT_RELA":
            symtab = elf.get_section(sec["sh_link"])
            for rel in sec.iter_relocations():
                if (rel["r_info"] & 0xFFFFFFFF) == 1026 and rel["r_info_sym"]:
                    got_to_sym[rel["r_offset"]] = symtab.get_symbol(rel["r_info_sym"]).name
    plt_sec = elf.get_section_by_name(".plt")
    plt_map = {}
    if plt_sec is not None:
        insns = list(md.disasm(plt_sec.data(), plt_sec["sh_addr"]))
        for idx, a in enumerate(insns[:-3]):
            b, c, d = insns[idx + 1:idx + 4]
            if (a.mnemonic, b.mnemonic, c.mnemonic, d.mnemonic) != ("adrp", "ldr", "add", "br"):
                continue
            if a.reg_name(a.operands[0].reg) == "x16" and b.operands[1].type == ARM64_OP_MEM:
                got = a.operands[1].imm + b.operands[1].mem.disp
                sym_name = got_to_sym.get(got)
                if sym_name:
                    plt_map[a.address] = sym_name
                    if idx > 0 and insns[idx - 1].mnemonic == "bti":
                        plt_map[insns[idx - 1].address] = sym_name
    return plt_map


def _disasm_exported_method(data, parsed_elf, md, plt_map, sym_name):
    dynsym = parsed_elf.get_section_by_name(".dynsym")
    require(dynsym is not None, "missing .dynsym section")
    hits = [
        s for s in dynsym.iter_symbols()
        if s.name == sym_name and s["st_shndx"] != "SHN_UNDEF"
        and s["st_info"]["type"] == "STT_FUNC" and s["st_size"] > 0
    ]
    require(len(hits) == 1, f"missing or ambiguous exported symbol: {sym_name}")
    sym = hits[0]
    va, size = int(sym["st_value"]), int(sym["st_size"])
    code = virtual_bytes(data, va, size)
    insns = list(md.disasm(code, va))
    require(bool(insns) and sum(len(i.bytes) for i in insns) == size,
            f"incomplete instruction decode for {sym_name}")
    branch_targets = set()
    for ins in insns:
        if ins.mnemonic.startswith(("b", "cbz", "cbnz", "tbz", "tbnz")) and ins.mnemonic not in ("bl", "blr", "br", "bti"):
            for op in ins.operands:
                if op.type == ARM64_OP_IMM:
                    branch_targets.add(op.imm)
    consts = {}
    calls = []
    mult_consts = set()
    for ins in insns:
        if ins.address in branch_targets:
            consts = {}
        ops = ins.operands
        mn = ins.mnemonic
        if mn in ("mov", "movz") and len(ops) == 2 and ops[0].type == ARM64_OP_REG:
            dst = _norm_gp32(ins.reg_name(ops[0].reg))
            if ops[1].type == ARM64_OP_IMM:
                shift = ops[1].shift.value if ops[1].shift.type else 0
                val = (ops[1].imm << shift) if mn == "movz" else ops[1].imm
                consts[dst] = val & 0xFFFFFFFF
            elif ops[1].type == ARM64_OP_REG:
                src = _norm_gp32(ins.reg_name(ops[1].reg))
                if src == "zr":
                    consts[dst] = 0
                elif src in consts:
                    consts[dst] = consts[src]
                else:
                    consts.pop(dst, None)
        elif mn == "movk" and len(ops) == 2 and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_IMM:
            dst = _norm_gp32(ins.reg_name(ops[0].reg))
            shift = ops[1].shift.value if ops[1].shift.type else 0
            if dst in consts:
                consts[dst] = ((consts[dst] & ~(0xFFFF << shift)) | ((ops[1].imm & 0xFFFF) << shift)) & 0xFFFFFFFF
        elif mn in ("mul", "madd", "smull") and len(ops) >= 3:
            for op in ops[1:]:
                if op.type == ARM64_OP_REG:
                    reg = _norm_gp32(ins.reg_name(op.reg))
                    if reg in consts:
                        mult_consts.add(consts[reg])
            consts.pop(_norm_gp32(ins.reg_name(ops[0].reg)), None)
        elif mn == "bl" and len(ops) == 1 and ops[0].type == ARM64_OP_IMM:
            callee = plt_map.get(ops[0].imm)
            if callee:
                calls.append((callee, dict(consts)))
            for idx in range(19):
                consts.pop(f"r{idx}", None)
        else:
            _reads, writes = ins.regs_access()
            for wreg in writes:
                consts.pop(_norm_gp32(ins.reg_name(wreg)), None)
    return va, size, calls, mult_consts


def check_vendor(project, coloros):
    contract = read_json(ROOT / "vendor_abi_contract.json")
    guards = contract["guards"]
    checked = []
    cache = {}
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    for row in guards:
        guard_kind = row["kind"]
        for root, kind in ((project, "project"), (coloros, "coloros")):
            path = safe_file(root, row["path"])
            if path not in cache:
                raw = check_elf(path)
                parsed = ELFFile(io.BytesIO(raw))
                cache[path] = (raw, parsed, _resolve_plt_imports(parsed, md))
            raw, parsed, plt_map = cache[path]
            if guard_kind == "clock_boottime":
                sym_name = row["symbol"]
                va, size, calls, mult_consts = _disasm_exported_method(raw, parsed, md, plt_map, sym_name)
                callee_calls = [regs for callee, regs in calls if callee == row["callee_plt"]]
                require(
                    len(callee_calls) == 1 and callee_calls[0].get("r0") == row["clock_id"]
                    and row["ns_per_sec"] in mult_consts,
                    f"unsupported {kind} vendor ABI: {row['path']}: {row['purpose']}",
                )
                checked.append({"root": kind, "path": row["path"], "symbol": sym_name,
                                "bytes": size, "purpose": row["purpose"]})
            elif guard_kind == "binder_transact":
                verified_methods = []
                for mspec in row["methods"]:
                    sym_name = mspec["symbol"]
                    _va, _sz, calls, _mult = _disasm_exported_method(raw, parsed, md, plt_map, sym_name)
                    tx_calls = [regs for callee, regs in calls if callee == "AIBinder_transact"]
                    require(
                        len(tx_calls) == 1
                        and tx_calls[0].get("r1") == mspec["transact_code"]
                        and tx_calls[0].get("r4") == mspec["transact_flags"],
                        f"unsupported {kind} vendor ABI: {row['path']}: {row['purpose']} ({sym_name})",
                    )
                    verified_methods.append({"symbol": sym_name, "transact_code": mspec["transact_code"]})
                checked.append({"root": kind, "path": row["path"], "checked_methods": verified_methods,
                                "purpose": row["purpose"]})
            else:
                raise ValueError(f"unknown vendor ABI guard kind: {guard_kind}")
    fusion_path = ROOT.parent / "native_fusion"
    if str(fusion_path) not in sys.path:
        sys.path.insert(0, str(fusion_path))
    import hardware_inputs

    input_contract = read_json(hardware_inputs.CONTRACT)
    for root, kind in ((project, "project"), (coloros, "coloros")):
        path = safe_file(root, contract["qsh_path"])
        result = hardware_inputs.verify_method_contracts(
            path, "qsh", input_contract["qsh"]["strict_memory_methods"], contract=input_contract)
        checked.append({"root": kind, "path": contract["qsh_path"], "status": result["status"],
                        "checked_methods": result["checked_methods"]})
    return checked


def check_stc(project, contract):
    path = safe_file(project, "vendor/etc/snapdragon_color_libs_config.xml")
    tree = ET.fromstring(path.read_bytes())
    entries = [(entry.findtext("Name"), entry.findtext("ProcessingOrder")) for entry in tree.findall("Library")]
    original = list(zip(contract["stc_libraries"], map(str, range(1, 5))))
    require(entries in (original, original + [("libop13_stc_candidate.so", "5")]),
            "unsupported STC library order; preserve the four factory entries and add only ProcessingOrder 5")
    for name in contract["stc_libraries"]:
        found = [part + "/lib64/" + name for part in ("vendor", "odm") if (project / part / "lib64" / name).exists()]
        # The stock ColorOS configuration names this optional library even
        # though the current stock image does not contain it. Preserve that
        # factory configuration; never invent a replacement library.
        require(found or name == "libdisplaycolorfeature.so", f"missing factory STC library: {name}")
        for relative in found:
            check_elf(safe_file(project, relative))
    return "vendor/etc/snapdragon_color_libs_config.xml"


def check_hal(project):
    path = project / "odm/lib64/hw/displayfeature.default.so"
    if not path.exists() and not path.is_symlink():
        return False
    data = check_elf(safe_file(project, "odm/lib64/hw/displayfeature.default.so"))
    # Parse the ELF and the public hardware module export; strings alone can
    # also occur in an unrelated or truncated vendor library.
    elf_patch = ROOT.parent / "elf/patch.py"
    import importlib.util
    spec = importlib.util.spec_from_file_location("display_hal_elf_contract", elf_patch)
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    try:
        image = parser.ELF(data)
        dynsym = image.section(".dynsym")
        exports = [item for item in image.symbol_tables[dynsym["index"]] if item["name"] == "HMI"]
        require(len(exports) == 1, "missing or ambiguous HMI export")
        hmi = exports[0]
        require(hmi["section"] not in (0, 0xfff1, 0xfff2) and hmi["section"] < len(image.sections)
                and hmi["info"] & 15 == 1 and hmi["info"] >> 4 == 1 and hmi["size"] == 248,
                "invalid HMI hardware module ABI")
        module_offset = image.offset(hmi["addr"], hmi["size"])
        require(data[module_offset:module_offset + 8] == struct.pack("<IHH", 0x48574d54, 1, 0),
                "unknown HMI tag or module API")
        require(len([seg for seg in image.segments if seg["type"] == 1 and seg["flags"] & 2
                     and seg["addr"] <= hmi["addr"] and hmi["addr"] + hmi["size"] <= seg["addr"] + seg["filesz"]]) == 1,
                "HMI export is outside writable data")
        pointers = {}
        for section in image.sections:
            if section["type"] != 4:
                continue
            require(section["entsize"] == 24 and section["size"] % 24 == 0,
                    "invalid bridge relocation entries")
            table = image.symbol_tables.get(section["link"])
            require(table is not None, "missing bridge relocation symbol table")
            for off in range(section["offset"], section["offset"] + section["size"], 24):
                address, info, addend = image.unpack("<QQq", off)
                kind, index = info & 0xffffffff, info >> 32
                if kind == 1027 and index == 0:
                    value = addend
                elif kind in (257, 1025) and index < len(table) and table[index]["section"]:
                    value = table[index]["addr"] + addend
                else:
                    continue
                require(address not in pointers, "ambiguous bridge pointer relocation")
                pointers[address] = value

        def module_pointer(address):
            require(address in pointers, "missing HMI/method pointer relocation")
            return pointers[address]

        def pointed_string(address):
            off = image.offset(address)
            segment = next(seg for seg in image.segments if seg["type"] == 1 and
                           seg["addr"] <= address < seg["addr"] + seg["filesz"])
            end = data.find(b"\0", off, min(off + 256, segment["offset"] + segment["filesz"]))
            require(end >= 0, "unterminated HMI identity string")
            return data[off:end]

        for relative, expected in ((8, b"displayfeature"), (16, b"displayfeature-color"),
                                   (24, b"DNA HyperOS DisplayFeature bridge")):
            require(pointed_string(module_pointer(hmi["addr"] + relative)) == expected,
                    "HMI does not reference the owned bridge identity")
        methods = module_pointer(hmi["addr"] + 32)
        image.offset(methods, 8)
        image.offset(module_pointer(methods), 4, executable=True)
        imports = {item["name"] for item in image.symbol_tables[dynsym["index"]] if item["section"] == 0}
        require({"AServiceManager_checkService", "disp_api_init"} <= imports, "missing bridge backend imports")
        dynamic = image.section(".dynamic")
        require(dynamic["entsize"] == 16 and dynamic["size"] % 16 == 0
                and dynamic["link"] < len(image.sections), "invalid bridge dynamic table")
        dynstrings = image.section_data(image.sections[dynamic["link"]])
        sonames = []
        for off in range(dynamic["offset"], dynamic["offset"] + dynamic["size"], 16):
            tag, value = image.unpack("<qQ", off)
            if tag == 14: sonames.append(image.string(dynstrings, value))
        require(sonames == ["displayfeature.default.so"], "unknown bridge SONAME")
        markers = (b"DNA HyperOS DisplayFeature bridge", b"DisplayFeatureBridge",
                   b"display.qservice", b"vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature/default")
        allocated = [image.section_data(section) for section in image.sections
                     if section["type"] != 8 and section["flags"] & 2 and not section["flags"] & 1]
        require(all(any(marker + b"\0" in section for section in allocated) for marker in markers),
                "missing bridge identity in allocated data")
    except (ValueError, OSError, struct.error) as error:
        raise ValueError("refusing to replace an unknown displayfeature HAL: " + str(error)) from error
    return True


class Builder:
    def __init__(self, args, output):
        self.args, self.output = args, output
        self.records = []
        self._lock = threading.Lock()
        self.env = dict(os.environ, TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1", LC_ALL="C")

    def run(self, command, timeout=180):
        command = list(map(str, command))
        result = subprocess.run(command, cwd=self.output, env=self.env, capture_output=True,
                                text=True, errors="replace", timeout=timeout)
        row = {"command": command, "exit": result.returncode,
               "stdout": result.stdout, "stderr": result.stderr}
        with self._lock:
            self.records.append(row)
            (self.output / "commands.json").write_text(json.dumps(self.records, indent=2) + "\n", encoding="utf-8")
        require(result.returncode == 0, "command failed: " + command[0] + "\n" + (result.stderr or result.stdout)[-6000:])
        return result.stdout


def sources():
    color, toolbox, seed = SRC / "color", SRC / "toolbox", SRC / "seed"
    protocol, plugin, hal = toolbox / "native-protocol", toolbox / "native-plugin", toolbox / "native-hal"
    base = [color / "stc_assets.cpp", color / "stc_control.cpp"]
    wire = [protocol / x for x in ("color_validate_v2.cpp", "color_socket_v2.cpp")]
    hal_sources = [hal / "displayfeature_bridge.cpp", color / "expert_color.cpp", *base,
                   color / "stc_wire.cpp", color / "stc_socket.cpp", *wire, hal / "color_relay_v2.cpp"]
    stc_sources = [*base, protocol / "color_receiver_v2.cpp", *wire, plugin / "stc_plugin.cpp",
                   *[seed / x for x in ("stc_observer.cpp", "seed_stock_dispatcher.cpp", "seed_integrated_worker.cpp")],
                   toolbox / "toolbox_control.cpp", toolbox / "toolbox_assets.cpp", toolbox / "video-lut/video_lut.cpp"]
    v2, v3 = SRC / "cwb-v2", SRC / "cwb-v3"
    def core(name):
        path = v3 / "core" / name
        return path if path.is_file() else v2 / "core" / name
    cwb_base = [core(x + ".cpp") for x in ("cwb_core", "cwb_screenoff", "cwb_cct", "cwb_lux_filter",
                "cwb_raw_event", "cwb_region_queue", "cwb_event_pipeline", "cwb_batch", "cwb_hidl_batch", "cwb_hook_api")]
    cwb_base += [v3 / "core/cwb_aidl_batch.cpp", v3 / "diagnostics.cpp"]
    worker = [core("cwb_worker.cpp"), core("cwb_worker_api.cpp")]
    ownership = v3 / "hook/aidl_ownership.cpp"
    cwb_sources = [*cwb_base, *worker, v3 / "runtime.cpp", v3 / "runtime_jni.cpp", ownership,
                   v2 / "profile_identity.cpp", v2 / "service_observer.cpp",
                   *[core(x + ".cpp") for x in ("cwb_aidl", "cwb_binder_death", "cwb_sensor_aidl", "cwb_sensor_protocol")]]
    return hal_sources, stc_sources, cwb_sources, cwb_base, worker, ownership


def host_tests(builder, color_inc, cwb_inc, stc, cwb_base, worker, ownership, custom_cwb=True):
    require(shutil.which("g++") and shutil.which("gcc"), "--test requires host gcc and g++")
    common = ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-Wno-invalid offsetof".replace(" ", "-"),
              "-Wno-misleading-indentation", "-g", "-pthread", "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-no-pie"]
    testout = builder.output / "tests"
    testout.mkdir()
    def run(name, inputs, flags):
        exe = testout / name
        builder.run([*common, *flags, *inputs, ROOT / "tests" / (name + ".cpp"), "-o", exe])
        builder.run([exe], timeout=45)
    run("test_pulse_request", [], ["-I" + str(SRC / "flicker")])
    run("test_plugin", stc, [*color_inc, "-DOP13_SEED_CONTROLLED_PANEL", "-DOP13_TOOLBOX_TEST_HOOKS"])
    run("test_seed_regression", stc, [*color_inc, "-DOP13_SEED_CONTROLLED_PANEL"])
    if not custom_cwb:
        return
    run("test_aidl_batch", [p for p in cwb_base if p.name != "cwb_hook_api.cpp"], cwb_inc)
    run("test_aidl_runtime", [*cwb_base, SRC / "cwb-v3/runtime.cpp", ownership], [*cwb_inc, "-DOP13_CWB_FAKE_CLOCK"])
    run("test_integration", [*cwb_base, *worker, SRC / "cwb-v3/runtime.cpp"], cwb_inc)
    cjson = testout / "cjson.o"
    builder.run(["gcc", "-std=c99", "-O2", "-c", SRC / "cwb-v2/core/third_party/cjson/cJSON.c", "-o", cjson])
    run("test_positive_worker", [*cwb_base, *worker, SRC / "cwb-v3/runtime.cpp", ownership,
                                 SRC / "cwb-v2/core/cwb_sensor_protocol.cpp", cjson], cwb_inc)


def build(args):
    cwb_backend = getattr(args, "cwb_backend", "custom")
    require(cwb_backend in ("custom", "coloros-native"), "unknown CWB backend")
    custom_cwb = cwb_backend == "custom"
    require(sys.platform.startswith("linux") or sys.platform == "win32",
            "run this builder under Linux or Windows with the Android NDK")
    project, coloros, ndk = args.project.resolve(), args.coloros.resolve(), args.ndk.resolve()
    require(project.is_dir() and coloros.is_dir() and ndk.is_dir(), "project, ColorOS and NDK roots must exist")
    profile = args.profile.resolve()
    require(profile.is_file(), "missing explicit capability profile")
    fields = {}
    for line in profile.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        require("=" in line, "invalid capability profile assignment")
        key, value = line.split("=", 1)
        require(key not in fields, f"duplicate capability property: {key}")
        fields[key] = value
    require(fields.get("DISPLAYFEATURE_CAPABILITY_PROFILE") == NAME, "unsupported/missing display capability profile")
    output = args.output.absolute()
    require(not output.is_symlink() and (not output.exists() or (output.is_dir() and not any(output.iterdir()))),
            "output must be a new or empty directory")
    resolved = output.resolve()
    require(all(not resolved.is_relative_to(path) and not path.is_relative_to(resolved)
                for path in (project, coloros, ndk, ROOT)), "output must be separate from inputs and source")
    contract = read_json(ROOT / "capability_contract.json")
    model = safe_file(coloros, "my_product/etc/fusionlight_profile/fusionlight_Main_1_3.json")
    lutdir = coloros / "odm/etc/PanelChaplin"
    for _, filename, _ in LUT_INPUTS:
        safe_file(coloros, "odm/etc/PanelChaplin/" + filename)
    generated = generate_profile(model, contract) if custom_cwb else {}
    generated["factory_luts.inc"] = generate_luts(lutdir)
    if custom_cwb:
        generated["cwb_source_binding.inc"] = ("// Audited current source; observer must still verify live board/panel identity.\n"
                                           "static constexpr int kCwbExactProfile=-1;\n"
                                           "static constexpr int kCwbRawSourceBoottime=1;\n")
    vendor_checks = check_vendor(project, coloros)
    stc_config = check_stc(project, contract)
    hal_present = check_hal(project)
    systems = [p for p in ("system/system", "system") if (project / p / "lib64/libbinder_ndk.so").is_file()]
    require(len(systems) == 1, "ambiguous or missing system libbinder_ndk layout")
    system = systems[0]
    links = ["vendor/lib64/" + x for x in ("libc++.so", "libbinder.so", "libutils.so", "libsdm-disp-vndapis.so")]
    links.append(system + "/lib64/libbinder_ndk.so")
    for relative in links:
        check_elf(safe_file(project, relative))
    host_tag = "windows-x86_64" if os.name == "nt" else "linux-x86_64"
    toolbin = ndk / "toolchains/llvm/prebuilt" / host_tag / "bin"
    def _ndk_tool(name: str) -> Path:
        for sfx in ((".exe", ".cmd", "") if os.name == "nt" else ("",)):
            cand = toolbin / (name + sfx)
            if cand.is_file():
                return cand
        return toolbin / (name + (".exe" if os.name == "nt" else ""))
    clangxx_bin = _ndk_tool("aarch64-linux-android33-clang++")
    clang_bin = _ndk_tool("aarch64-linux-android33-clang")
    readelf_bin = _ndk_tool("llvm-readelf")
    nm_bin = _ndk_tool("llvm-nm")
    for label, resolved_tool in (("aarch64-linux-android33-clang++", clangxx_bin),
                                 ("aarch64-linux-android33-clang", clang_bin),
                                 ("llvm-readelf", readelf_bin),
                                 ("llvm-nm", nm_bin)):
        require(resolved_tool.is_file(), f"NDK tool missing: {label}")
    require("Pkg.Revision = 25.2.9519653" in safe_file(ndk, "source.properties").read_text(),
            "this tested runtime requires NDK r25c; revalidate ABI before changing toolchains")
    output.mkdir(parents=True, exist_ok=True)
    for folder in ("tmp", "generated", "artifacts"):
        (output / folder).mkdir()
    for filename, data in generated.items():
        (output / "generated" / filename).write_text(data, encoding="utf-8")
    builder = Builder(args, output)
    include = lambda values: ["-I" + str(path) for path in values]
    color_inc = include([SRC / "toolbox/native-hal", SRC / "toolbox/native-plugin", SRC / "toolbox/native-protocol",
                         SRC / "toolbox", SRC / "toolbox/video-lut", SRC / "color", SRC / "seed", SRC / "flicker", output / "generated"])
    cwb_inc = include([SRC / "cwb-v3", SRC / "cwb-v3/core", SRC / "cwb-v2", SRC / "cwb-v2/core", output / "generated"])
    hal, stc, cwb, cwb_base, worker, ownership = sources()
    shared = [str(clangxx_bin), "-std=c++17", "-Wall", "-Wextra", "-Werror",
              "-mbranch-protection=standard", "-fPIC", "-fvisibility=hidden", "-fno-exceptions", "-fno-rtti",
              "-shared", "-Wl,--no-undefined", "-Wl,--build-id=none", "-Wl,-z,max-page-size=16384",
              "-ffile-prefix-map=" + str(ROOT) + "=display-runtime", "-ffile-prefix-map=" + str(output) + "=build"]
    color_flags = ["-Wno-invalid offsetof".replace(" ", "-"), "-Wno-misleading-indentation",
                   "-D_LIBCPP_ABI_NAMESPACE=__1", "-nostdlib++", *color_inc]
    halout = output / "artifacts/displayfeature.toolbox-v04.so"
    stcout = output / "artifacts/libop13_stc_toolbox_v04.so"
    cwbout = output / "artifacts/libop13_cwb_runtime_v3.so"
    def _build_hal():
        builder.run([*shared, *color_flags, "-Os", "-DOP13_STC_CANDIDATE", "-ffunction-sections", "-fdata-sections",
                     "-Wl,--gc-sections", "-Wl,-soname,displayfeature.default.so", *hal,
                     project / links[0], project / links[4], *[project / rel for rel in links[1:4]],
                     "-llog", "-ldl", "-lm", "-o", halout])
    def _build_stc():
        builder.run([*shared, *color_flags, "-O1", "-g", "-pthread", "-flto", "-fsanitize=cfi", "-fsanitize-cfi-cross-dso",
                     "-Wl,-soname,libop13_stc_candidate.so", *stc, SRC / "seed/seed_panel_ndk.cpp",
                     project / links[0], project / links[4], "-ldl", "-lm", "-o", stcout])
    def _build_cwb():
        cjson = output / "generated/cjson.o"
        builder.run([clang_bin, "-std=c99", "-O2", "-fPIC", "-fvisibility=hidden",
                     "-mbranch-protection=standard", "-c", SRC / "cwb-v2/core/third_party/cjson/cJSON.c", "-o", cjson])
        builder.run([*shared, "-O2", "-static-libstdc++", *cwb_inc, *cwb, cjson, project / links[4],
                     "-llog", "-lm", "-o", cwbout])
    jobs = [_build_hal, _build_stc] + ([_build_cwb] if custom_cwb else [])
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        for fut in [pool.submit(fn) for fn in jobs]:
            fut.result()
    artifacts = {}
    required_exports = {halout: ["HMI"], stcout: ["GetScPostBlendInterface", "__cfi_check"]}
    if custom_cwb:
        required_exports[cwbout] = ["Java_research_cwb_CwbSystemObserver_nativeInit", "op13_cwb_runtime_after_aidl_v3"]
    for path, exports in required_exports.items():
        check_elf(path)
        details = builder.run([readelf_bin, "-h", "-l", "-d", "-n", path])
        symbols = builder.run([nm_bin, "-D", "--defined-only", path])
        require(all(re.search(r"\b" + re.escape(symbol) + r"$", symbols, re.M) for symbol in exports), f"missing exported ABI in {path.name}")
        require("0x4000" in details, f"missing 16 KiB alignment: {path.name}")
        if path != cwbout:
            require("aarch64 feature: BTI, PAC" in details, f"missing branch protection: {path.name}")
        artifacts[path.name] = {"bytes": path.stat().st_size, "needed": re.findall(r"Shared library: \[(.*?)\]", details),
                                "required_exports": exports}
    if args.test:
        host_tests(builder, color_inc, cwb_inc, stc, cwb_base, worker, ownership, custom_cwb)
    manifest = {"schema": 1, "capability_profile": NAME,
                "files": {"odm/lib64/hw/displayfeature.default.so": halout.relative_to(output).as_posix(),
                          "vendor/lib64/libop13_stc_candidate.so": stcout.relative_to(output).as_posix(),
                          **({system + "/lib64/libop13_cwb_runtime_v2.so": cwbout.relative_to(output).as_posix()} if custom_cwb else {})},
                "artifacts": artifacts, "commands": builder.records,
                "dependencies": {"project": links + [stc_config] + sorted({row["path"] for row in vendor_checks}),
                                 "coloros": [model.relative_to(coloros).as_posix()] + ["odm/etc/PanelChaplin/" + x[1] for x in LUT_INPUTS],
                                 "source": "source_provenance.json", "ndk": "r25c (25.2.9519653)"},
                "vendor_abi_checks": vendor_checks, "sensor_abi": contract["sensor_abi"] if custom_cwb else None,
                "cwb_backend": cwb_backend,
                "stc_config": {"path": stc_config, "preserve": contract["stc_libraries"],
                               "append": {"Name": "libop13_stc_candidate.so", "ProcessingOrder": 5},
                               "stock_optional_library": "libdisplaycolorfeature.so is named by stock XML but absent from the tested stock image"},
                "requires_sensorservice_patch": ("current input AIDL stride 96 / converted stride 104 and BTI-safe X16 control dispatch"
                                                 if custom_cwb else "new native FusionLight bootstrap owns sensor patch; custom seam retired"),
                "calibration": ("36 positive W_VIEW values read live from SensorFeature tx2; never embedded"
                                if custom_cwb else "Official Fusion owns live SensorFeature calibration; no custom W_VIEW compensation"),
                "runtime_identity": contract["runtime_identity"], "host_tests": bool(args.test),
                "cct_implemented": False, "project_written": False,
                "hal_action": "replace-known-bridge" if hal_present else "add-self-developed-bridge"}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(str(output / "manifest.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("project", "output", "ndk", "coloros", "profile"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--test", action="store_true", help="run host sanitizer regressions after the Android build")
    parser.add_argument("--cwb-backend", choices=("custom", "coloros-native"), default="custom")
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(f"display runtime: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
