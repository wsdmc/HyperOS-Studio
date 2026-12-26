#!/usr/bin/env python3
"""Live ROM builder and installer for OnePlus 13 HyperOS 4 AON attention & gesture.

1. Dynamically extracts private Android Binder transaction codes from the current
   ROM's system/system/framework/framework.jar DEX Proxy classes so future Xiaomi
   OTAs never break FrameworkGuard due to AIDL method table shifts.
2. Compiles mio_aon_bridge live from C++ source against the current project's
   libbinder_ndk.so, libsensor.so, and libutils.so using the bundled NDK.
3. Live-patches system/system/lib64/libandroidfw.so (via dynamic ARM64 instruction
   & stack-frame analysis) to expose the Settings AON screen-off gate when
   ro.miui.support.aon.faceaoc=1.
4. Installs system_ext daemon, init RC, explicit-result protocol marker,
   ro.miui.support.aon.faceaoc=1 property, and SELinux/partition metadata.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[2]
if str(PORT / "tools") not in sys.path:
    sys.path.insert(0, str(PORT / "tools"))

from partition_metadata import (  # noqa: E402
    merge_metadata,
    read_lines,
    remove_prefix,
    write_lines,
)
from gate.patch_libandroidfw import patch_library  # noqa: E402

MARKER_BYTES = b"mio-aon-explicit-result-v1\n"
SERVICE_NAME = "vendor.xiaomi.hardware.aidlaonservice.IAONService/default"
SERVICE_CTX_LINE = f"{SERVICE_NAME} u:object_r:mio_aon_bridge_service:s0"
PROP_NAME = "ro.miui.support.aon.faceaoc"
PROP_CTX_LINE = f"{PROP_NAME} u:object_r:mio_aon_faceaoc_prop:s0 exact int"
RUNTIME_FILE_CTX_LINE = "/(system_ext|system/system_ext)/bin/mio_aon_bridge u:object_r:mio_aon_bridge_exec:s0"

PROXY_TARGETS = {
    ("Landroid/os/IPowerManager$Stub$Proxy;", "isInteractive", "()Z"): "MIO_TX_POWER_INTERACTIVE",
    ("Landroid/hardware/ISensorPrivacyManager$Stub$Proxy;", "isSensorPrivacyEnabled", "()Z"): "MIO_TX_PRIVACY_GLOBAL",
    ("Landroid/hardware/ISensorPrivacyManager$Stub$Proxy;", "isToggleSensorPrivacyEnabled", "(II)Z"): "MIO_TX_PRIVACY_TOGGLE",
    ("Landroid/hardware/ISensorPrivacyManager$Stub$Proxy;", "isCameraPrivacyEnabled", "(Ljava/lang/String;)Z"): "MIO_TX_PRIVACY_CAMERA",
    ("Lcom/android/internal/app/IAppOpsService$Stub$Proxy;", "checkOperation", "(IILjava/lang/String;)I"): "MIO_TX_APPOPS_CHECK",
}

# Dalvik instruction widths in 16-bit code units by opcode
_DEX_INSN_UNITS = {
    0x00: 1, 0x01: 1, 0x02: 2, 0x03: 3, 0x04: 1, 0x05: 2, 0x06: 3, 0x07: 1, 0x08: 2, 0x09: 3,
    0x0A: 1, 0x0B: 1, 0x0C: 1, 0x0D: 1, 0x0E: 1, 0x0F: 1, 0x10: 1, 0x11: 1, 0x12: 1, 0x13: 2,
    0x14: 3, 0x15: 2, 0x16: 2, 0x17: 3, 0x18: 5, 0x19: 2, 0x1A: 2, 0x1B: 3, 0x1C: 2, 0x1D: 1,
    0x1E: 1, 0x1F: 2, 0x20: 2, 0x21: 1, 0x22: 2, 0x23: 2, 0x24: 3, 0x25: 3, 0x26: 3, 0x27: 1,
    0x28: 1, 0x29: 2, 0x2A: 3, 0x2B: 3, 0x2C: 3, 0x2D: 2, 0x2E: 2, 0x2F: 2, 0x30: 2, 0x31: 2,
    0x32: 2, 0x33: 2, 0x34: 2, 0x35: 2, 0x36: 2, 0x37: 2, 0x38: 2, 0x39: 2, 0x3A: 2, 0x3B: 2,
    0x3C: 2, 0x3D: 2,
    **{op: 2 for op in range(0x44, 0x6E)},
    **{op: 3 for op in range(0x6E, 0x73)},
    **{op: 3 for op in range(0x74, 0x79)},
    **{op: 1 for op in range(0x7B, 0x90)},
    **{op: 2 for op in range(0x90, 0xB0)},
    **{op: 1 for op in range(0xB0, 0xD0)},
    **{op: 2 for op in range(0xD0, 0xE3)},
}


def must(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError("AON ROM install: " + message)


def _read_uleb128(raw: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = raw[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return result, pos
        shift += 7


def _extract_dex_proxy_codes(raw: bytes, targets: dict[tuple[str, str, str], str]) -> dict[str, int]:
    if len(raw) < 0x70 or raw[:4] != b"dex\n":
        return {}
    str_size, str_off = struct.unpack_from("<II", raw, 56)
    type_size, type_off = struct.unpack_from("<II", raw, 64)
    proto_size, proto_off = struct.unpack_from("<II", raw, 72)
    meth_size, meth_off = struct.unpack_from("<II", raw, 88)
    cls_size, cls_off = struct.unpack_from("<II", raw, 96)

    def get_str(idx: int) -> str:
        off = struct.unpack_from("<I", raw, str_off + 4 * idx)[0]
        _, pos = _read_uleb128(raw, off)
        end = raw.find(b"\x00", pos)
        return raw[pos:end].decode("utf-8", errors="replace")

    def get_type(idx: int) -> str:
        return get_str(struct.unpack_from("<I", raw, type_off + 4 * idx)[0])

    def get_proto(idx: int) -> str:
        _, ret_idx, params_off = struct.unpack_from("<III", raw, proto_off + 12 * idx)
        params = ""
        if params_off:
            cnt = struct.unpack_from("<I", raw, params_off)[0]
            t_indices = struct.unpack_from(f"<{cnt}H", raw, params_off + 4)
            params = "".join(get_type(t) for t in t_indices)
        return f"({params}){get_type(ret_idx)}"

    def get_method(idx: int) -> tuple[str, str, str]:
        c_idx, p_idx, n_idx = struct.unpack_from("<HHI", raw, meth_off + 8 * idx)
        return get_type(c_idx), get_str(n_idx), get_proto(p_idx)

    wanted_classes = {k[0] for k in targets}
    found: dict[str, int] = {}
    for i in range(cls_size):
        c_idx, _, _, _, _, _, data_off, _ = struct.unpack_from("<IIIIIIII", raw, cls_off + 32 * i)
        if data_off == 0:
            continue
        cname = get_type(c_idx)
        if cname not in wanted_classes:
            continue
        sf_cnt, pos = _read_uleb128(raw, data_off)
        if_cnt, pos = _read_uleb128(raw, pos)
        dm_cnt, pos = _read_uleb128(raw, pos)
        vm_cnt, pos = _read_uleb128(raw, pos)
        for _ in range(sf_cnt + if_cnt):
            _, pos = _read_uleb128(raw, pos)
            _, pos = _read_uleb128(raw, pos)
        for count in (dm_cnt, vm_cnt):
            m_idx = 0
            for _ in range(count):
                diff, pos = _read_uleb128(raw, pos)
                _, pos = _read_uleb128(raw, pos)
                code_off, pos = _read_uleb128(raw, pos)
                m_idx += diff
                if code_off == 0:
                    continue
                _, m_name, m_proto = get_method(m_idx)
                macro = targets.get((cname, m_name, m_proto))
                if not macro:
                    continue
                insns_size = struct.unpack_from("<I", raw, code_off + 12)[0]
                units = struct.unpack_from(f"<{insns_size}H", raw, code_off + 16)
                consts: dict[int, int] = {}
                pc = 0
                tx_code = None
                while pc < insns_size:
                    w0 = units[pc]
                    op = w0 & 0xFF
                    if op == 0x00 and w0 >= 0x0100:
                        # packed-switch / sparse-switch / fill-array-data payload
                        ident = w0 >> 8
                        if ident == 1:
                            pc += units[pc + 1] * 2 + 4
                        elif ident == 2:
                            pc += units[pc + 1] * 4 + 2
                        elif ident == 3:
                            elem_w = units[pc + 1]
                            sz = units[pc + 2] | (units[pc + 3] << 16)
                            pc += (sz * elem_w + 1) // 2 + 4
                        else:
                            pc += 1
                        continue
                    width = _DEX_INSN_UNITS.get(op)
                    if width is None:
                        break
                    if op == 0x12:  # const/4 vA, #+B
                        reg = (w0 >> 8) & 0xF
                        nib = (w0 >> 12) & 0xF
                        consts[reg] = nib - 16 if nib >= 8 else nib
                    elif op == 0x13:  # const/16 vAA, #+BBBB
                        reg = (w0 >> 8) & 0xFF
                        val = units[pc + 1]
                        consts[reg] = val - 0x10000 if val >= 0x8000 else val
                    elif op == 0x14:  # const vAA, #+BBBBBBBB
                        reg = (w0 >> 8) & 0xFF
                        val = units[pc + 1] | (units[pc + 2] << 16)
                        consts[reg] = val - 0x100000000 if val >= 0x80000000 else val
                    elif op in (0x72, 0x78):  # invoke-interface / invoke-interface/range
                        called = get_method(units[pc + 1])
                        if called == ("Landroid/os/IBinder;", "transact", "(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z"):
                            code_reg = ((units[pc + 2] >> 4) & 0xF) if op == 0x72 else (units[pc + 2] + 1)
                            if code_reg in consts and consts[code_reg] > 0:
                                tx_code = consts[code_reg]
                                break
                    pc += width
                must(tx_code is not None, f"Could not decode IBinder.transact code in {cname}->{m_name}{m_proto}")
                found[macro] = tx_code
    return found


def resolve_framework_binder_codes(framework_jar: Path) -> dict[str, int]:
    must(framework_jar.is_file() and not framework_jar.is_symlink(), f"Missing framework.jar: {framework_jar}")
    resolved: dict[str, int] = {}
    remaining = dict(PROXY_TARGETS)
    with zipfile.ZipFile(framework_jar) as zf:
        dex_names = sorted(n for n in zf.namelist() if re.fullmatch(r"classes\d*\.dex", n))
        for name in dex_names:
            if not remaining:
                break
            hits = _extract_dex_proxy_codes(zf.read(name), remaining)
            for macro, code in hits.items():
                resolved[macro] = code
                remaining = {k: v for k, v in remaining.items() if v != macro}
    must(not remaining, f"Unresolved AIDL Proxy methods in framework.jar: {list(remaining.values())}")
    resolved["MIO_OP_CAMERA"] = 26
    return resolved


def resolve_port_paths(port: Path, project: Path) -> dict[str, Path]:
    script = (
        'set -euo pipefail\n'
        'source "$1/tools/tools.sh"\n'
        'init_port_env "$2" >/dev/null\n'
        'toolchain_resolve_ndk\n'
        'printf "%s\\n" "$PORT_TOOL_NDK"\n'
        'get_part_contexts_path system\n'
        'get_part_fsconfig_path system\n'
        'get_part_contexts_path system_ext\n'
        'get_part_fsconfig_path system_ext\n'
    )
    port_arg = port.as_posix() if os.name == "nt" else str(port)
    proj_arg = project.as_posix() if os.name == "nt" else str(project)
    out = subprocess.check_output(
        ["bash", "-c", script, "aon-paths", port_arg, proj_arg],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    must(len(lines) == 5, f"Unexpected path resolution output: {lines}")
    return {
        "ndk": Path(lines[0]),
        "system_contexts": Path(lines[1]),
        "system_fsconfig": Path(lines[2]),
        "system_ext_contexts": Path(lines[3]),
        "system_ext_fsconfig": Path(lines[4]),
    }


def verify_bridge_elf(image: bytes) -> None:
    must(
        image[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<H", image, 18)[0] == 183,
        "mio_aon_bridge is not a little-endian ARM64 ELF",
    )
    offset = struct.unpack_from("<Q", image, 32)[0]
    stride, count = struct.unpack_from("<HH", image, 54)
    entries = [struct.unpack_from("<IIQQQQQQ", image, offset + i * stride) for i in range(count)]
    must(
        all(p[7] >= 16384 and (p[2] - p[3]) % 16384 == 0 for p in entries if p[0] == 1),
        "mio_aon_bridge PT_LOAD segments are not 16 KiB aligned",
    )
    must(
        b"AIBinder_forceDowngradeToSystemStability\0" in image
        and b"u:r:mio_aon_bridge:s0\0" in image
        and b"libsensor.so\0" in image
        and b"libandroid.so\0" not in image,
        "mio_aon_bridge lacks expected symbols or linked libraries",
    )


def _find_ndk_tool(llvm_bin: Path, stem: str) -> Path:
    suffixes = (".exe", ".cmd", "") if os.name == "nt" else ("",)
    for sfx in suffixes:
        cand = llvm_bin / (stem + sfx)
        if cand.is_file():
            return cand
    return llvm_bin / (stem + suffixes[0])


def build_bridge_daemon(ndk: Path, lib64_dir: Path, framework_jar: Path, out_bin: Path) -> dict:
    host_tag = "windows-x86_64" if os.name == "nt" else "linux-x86_64"
    llvm_bin = ndk / "toolchains/llvm/prebuilt" / host_tag / "bin"
    clangxx = _find_ndk_tool(llvm_bin, "aarch64-linux-android33-clang++")
    must(clangxx.is_file(), f"Missing NDK clang++: {clangxx}")

    for lib in ("libbinder_ndk.so", "libsensor.so", "libutils.so"):
        must((lib64_dir / lib).is_file() and not (lib64_dir / lib).is_symlink(), f"Missing ROM library: {lib64_dir / lib}")

    tx_codes = resolve_framework_binder_codes(framework_jar)
    tx_defines = [f"-D{k}={v}" for k, v in sorted(tx_codes.items())]

    bridge_root = HERE / "bridge"
    cpp_files = sorted((bridge_root / "include_gen/oplus/cpp").rglob("*.cpp")) + sorted(
        (bridge_root / "include_gen/xiaomi/cpp").rglob("*.cpp")
    )
    must(len(cpp_files) == 11, f"Expected 11 generated AIDL C++ files, found {len(cpp_files)}")

    out_bin.parent.mkdir(parents=True, exist_ok=True)
    building = out_bin.with_suffix(".building")
    compile_flags = [
        "-std=c++20",
        "-O2",
        "-Wall",
        "-Wextra",
        "-D__ANDROID_API_V__=35",
        "-DBINDER_STABILITY_SUPPORT",
        "-D_FORTIFY_SOURCE=2",
        *tx_defines,
        "-fstack-protector-strong",
        f"-I{bridge_root / 'include_gen/aosp'}",
        f"-I{bridge_root / 'include_gen/oplus/include'}",
        f"-I{bridge_root / 'include_gen/xiaomi/include'}",
    ]
    env = os.environ.copy()
    ndk_lib64 = llvm_bin.parent / "lib64"
    if ndk_lib64.is_dir():
        cur = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{ndk_lib64}:{cur}" if cur else str(ndk_lib64)

    all_cpp = [bridge_root / "src/main.cpp", *cpp_files]
    with tempfile.TemporaryDirectory(prefix=".aon-objs-", dir=str(out_bin.parent)) as tmp_obj:
        obj_dir = Path(tmp_obj)

        def _compile_one(item: tuple[int, Path]) -> Path:
            idx, src = item
            obj = obj_dir / f"{idx:02d}_{src.stem}.o"
            subprocess.run(
                [str(clangxx), *compile_flags, "-c", str(src), "-o", str(obj)],
                check=True,
                env=env,
            )
            return obj

        workers = min(len(all_cpp), max(2, os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            obj_files = list(pool.map(_compile_one, enumerate(all_cpp)))

        link_cmd = [
            str(clangxx),
            "-O2",
            "-fstack-protector-strong",
            "-static-libstdc++",
            "-Wl,-z,max-page-size=16384",
            "-Wl,--no-undefined",
            *map(str, obj_files),
            str(lib64_dir / "libbinder_ndk.so"),
            str(lib64_dir / "libsensor.so"),
            str(lib64_dir / "libutils.so"),
            "-llog",
            "-o",
            str(building),
        ]
        subprocess.run(link_cmd, check=True, env=env)
    raw = building.read_bytes()
    verify_bridge_elf(raw)
    os.replace(building, out_bin)
    out_bin.chmod(0o755)
    return {"binary": str(out_bin), "bytes": len(raw), "compiler": str(clangxx), "binder_transactions": tx_codes}


def write_atomic(dest: Path, data: bytes, uid: int, gid: int, mode: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.aon.tmp"
    try:
        tmp.write_bytes(data)
        os.chmod(tmp, mode)
        os.chown(tmp, uid, gid)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def append_context_entry_idempotent(path: Path, key: str, line: str) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    lines = path.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    out = []
    found = False
    for existing in lines:
        stripped = existing.strip()
        if stripped and not stripped.startswith("#") and stripped.split()[0] == key:
            if not found:
                out.append(line)
                found = True
            continue
        out.append(existing)
    if not found:
        out.append(line)
    rendered = "\n".join(out) + "\n"
    if path.read_text(encoding="utf-8", errors="surrogateescape") == rendered:
        return False
    st = path.stat()
    write_atomic(path, rendered.encode("utf-8", errors="surrogateescape"), st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode))
    return True


def configure_aon_properties(project: Path) -> list[str]:
    touched = []
    prop_candidates = (
        "system/system/build.prop",
        "system_ext/etc/build.prop",
        "product/etc/build.prop",
        "vendor/build.prop",
        "odm/etc/build.prop",
        "odm/build.prop",
    )
    for rel in prop_candidates:
        p = project / rel
        if not p.is_file() or p.is_symlink():
            continue
        lines = p.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
        new_lines = []
        changed = False
        has_faceaoc = False
        for line in lines:
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                k = k.strip()
                if k == "ro.miui.support.aon.facev2" and v.strip() not in ("0", "false", ""):
                    new_lines.append("ro.miui.support.aon.facev2=0")
                    changed = True
                    continue
                if rel == "system_ext/etc/build.prop" and k == PROP_NAME:
                    if not has_faceaoc:
                        new_lines.append(f"{PROP_NAME}=1")
                        has_faceaoc = True
                        if line != f"{PROP_NAME}=1":
                            changed = True
                    else:
                        changed = True
                    continue
            new_lines.append(line)
        if rel == "system_ext/etc/build.prop" and not has_faceaoc:
            new_lines.append(f"{PROP_NAME}=1")
            changed = True
        if changed:
            st = p.stat()
            write_atomic(
                p,
                ("\n".join(new_lines) + "\n").encode("utf-8", errors="surrogateescape"),
                st.st_uid,
                st.st_gid,
                stat.S_IMODE(st.st_mode),
            )
            touched.append(rel)
    must((project / "system_ext/etc/build.prop").is_file(), "Missing system_ext/etc/build.prop")
    return touched


def stage(port: Path, project: Path, record_dir: Path, paths: dict[str, Path] | None = None) -> dict:
    port = port.resolve(strict=True)
    project = project.resolve(strict=True)
    record_dir = record_dir.resolve()
    record_dir.mkdir(parents=True, exist_ok=True)

    paths = paths or resolve_port_paths(port, project)
    ndk = paths["ndk"]
    host_tag = "windows-x86_64" if os.name == "nt" else "linux-x86_64"
    clang = _find_ndk_tool(ndk / "toolchains/llvm/prebuilt" / host_tag / "bin", "clang")
    must(clang.is_file(), f"Missing NDK clang: {clang}")

    lib64_dir = project / "system/system/lib64"
    framework_jar = project / "system/system/framework/framework.jar"
    input_fw = lib64_dir / "libandroidfw.so"
    android_rt = lib64_dir / "libandroid_runtime.so"
    product_props = project / "product/etc/build.prop"
    fw_ext_candidates = [
        project / "system_ext/framework/framework-ext-res/framework-ext-res.apk",
        project / "system_ext/framework/framework-ext-res.apk",
    ]
    fw_ext_res = next((p for p in fw_ext_candidates if p.is_file()), None)
    must(fw_ext_res is not None, "Missing framework-ext-res.apk in system_ext/framework")

    fw_stat = input_fw.stat()
    built_bridge = record_dir / "mio_aon_bridge"
    staged_fw = record_dir / "libandroidfw.so"

    # 1. Build mio_aon_bridge live from C++ source with dynamically extracted Binder transaction codes
    bridge_report = build_bridge_daemon(ndk, lib64_dir, framework_jar, built_bridge)

    # 2. Live-patch libandroidfw.so
    gate_report = patch_library(
        input_lib=input_fw,
        android_runtime=android_rt,
        framework_res=fw_ext_res,
        product_props=product_props,
        clang=clang,
        output_lib=staged_fw,
        record_json=record_dir / "libandroidfw-gate.json",
        apktool_jar=port / "host_tools/apktool_3.0.3.jar",
        require_aoc_property=True,
    )

    stage_data = {
        "bridge_report": bridge_report,
        "gate_report": gate_report,
        "input_fw_size": fw_stat.st_size,
        "input_fw_mtime_ns": fw_stat.st_mtime_ns,
    }
    (record_dir / "aon-stage.json").write_text(json.dumps(stage_data, indent=2) + "\n", encoding="utf-8")
    return stage_data


def install(port: Path, project: Path, record_dir: Path, *, use_staged: bool = False) -> dict:
    port = port.resolve(strict=True)
    project = project.resolve(strict=True)
    record_dir = record_dir.resolve()
    record_dir.mkdir(parents=True, exist_ok=True)

    paths = resolve_port_paths(port, project)
    lib64_dir = project / "system/system/lib64"
    input_fw = lib64_dir / "libandroidfw.so"
    built_bridge = record_dir / "mio_aon_bridge"
    staged_fw = record_dir / "libandroidfw.so"
    stage_meta_path = record_dir / "aon-stage.json"

    stage_data = None
    if use_staged and stage_meta_path.is_file() and built_bridge.is_file() and staged_fw.is_file():
        loaded = json.loads(stage_meta_path.read_text(encoding="utf-8"))
        cur_stat = input_fw.stat()
        if (
            cur_stat.st_size == loaded.get("input_fw_size")
            and cur_stat.st_mtime_ns == loaded.get("input_fw_mtime_ns")
        ):
            stage_data = loaded
    if stage_data is None:
        stage_data = stage(port, project, record_dir, paths=paths)
    bridge_report = stage_data["bridge_report"]
    gate_report = stage_data["gate_report"]

    fw_stat = input_fw.stat()
    write_atomic(input_fw, staged_fw.read_bytes(), fw_stat.st_uid, fw_stat.st_gid, stat.S_IMODE(fw_stat.st_mode))
    deleted = []
    fsv = lib64_dir / "libandroidfw.so.fsv_meta"
    if fsv.exists() or fsv.is_symlink():
        fsv.unlink()
        deleted.append("system/system/lib64/libandroidfw.so.fsv_meta")
        write_lines(
            paths["system_contexts"],
            remove_prefix(read_lines(paths["system_contexts"]), "contexts", "/system/system/lib64/libandroidfw.so.fsv_meta"),
            "contexts",
            preserve_from=paths["system_contexts"],
        )
        write_lines(
            paths["system_fsconfig"],
            remove_prefix(read_lines(paths["system_fsconfig"]), "fsconfig", "system/system/lib64/libandroidfw.so.fsv_meta"),
            "fsconfig",
            preserve_from=paths["system_fsconfig"],
        )

    # 3. Install system_ext files
    rc_src = (HERE / "config/mio_aon_bridge.rc").read_bytes()
    write_atomic(project / "system_ext/bin/mio_aon_bridge", built_bridge.read_bytes(), 0, 2000, 0o755)
    write_atomic(project / "system_ext/etc/init/mio_aon_bridge.rc", rc_src, 0, 0, 0o644)
    write_atomic(project / "system_ext/etc/mio_aon_explicit_result_v1", MARKER_BYTES, 0, 0, 0o644)

    installed = [
        "system/system/lib64/libandroidfw.so",
        "system_ext/bin/mio_aon_bridge",
        "system_ext/etc/init/mio_aon_bridge.rc",
        "system_ext/etc/mio_aon_explicit_result_v1",
    ]

    # 4. Properties & SELinux context files
    touched_props = configure_aon_properties(project)

    fsconfig_patch = [
        "system_ext/bin/mio_aon_bridge 0 2000 0755",
        "system_ext/etc/init/mio_aon_bridge.rc 0 0 0644",
        "system_ext/etc/mio_aon_explicit_result_v1 0 0 0644",
    ]
    contexts_patch = [
        "/system_ext/bin/mio_aon_bridge u:object_r:mio_aon_bridge_exec:s0",
        r"/system_ext/etc/init/mio_aon_bridge\.rc u:object_r:system_file:s0",
        "/system_ext/etc/mio_aon_explicit_result_v1 u:object_r:system_file:s0",
    ]
    write_lines(
        paths["system_ext_fsconfig"],
        merge_metadata(fsconfig_patch, read_lines(paths["system_ext_fsconfig"]), "fsconfig"),
        "fsconfig",
        preserve_from=paths["system_ext_fsconfig"],
    )
    write_lines(
        paths["system_ext_contexts"],
        merge_metadata(contexts_patch, read_lines(paths["system_ext_contexts"]), "contexts"),
        "contexts",
        preserve_from=paths["system_ext_contexts"],
    )

    runtime_ctx_targets = [project / "system_ext/etc/selinux/system_ext_file_contexts"]
    service_ctx_targets = [project / "system_ext/etc/selinux/system_ext_service_contexts"]
    prop_ctx_targets = [project / "system_ext/etc/selinux/system_ext_property_contexts"]
    for part in ("system/system", "system_ext", "product", "vendor", "odm"):
        sel = project / part / "etc/selinux"
        runtime_ctx_targets.append(sel / "precompiled_file_contexts")
        service_ctx_targets.append(sel / "precompiled_service_contexts")
        prop_ctx_targets.append(sel / "precompiled_property_contexts")

    for target in runtime_ctx_targets:
        append_context_entry_idempotent(target, "/(system_ext|system/system_ext)/bin/mio_aon_bridge", RUNTIME_FILE_CTX_LINE)
    for target in service_ctx_targets:
        append_context_entry_idempotent(target, SERVICE_NAME, SERVICE_CTX_LINE)
    for target in prop_ctx_targets:
        append_context_entry_idempotent(target, PROP_NAME, PROP_CTX_LINE)

    cil_path = HERE / "config/mio_aon_bridge.cil"
    must(cil_path.is_file(), f"Missing CIL fragment: {cil_path}")

    summary = {
        "status": "installed",
        "installed": installed,
        "deleted": deleted,
        "touched_properties": touched_props,
        "bridge_build": bridge_report,
        "libandroidfw_status": gate_report["status"],
        "policy_fragment": cil_path.relative_to(port).as_posix(),
    }
    (record_dir / "aon-install.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=Path, default=PORT)
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--record", type=Path, required=True)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--stage-only", action="store_true", help="Compile bridge and patch libandroidfw into record dir without modifying project")
    mode.add_argument("--install-staged", action="store_true", help="Install previously staged bridge and libandroidfw from record dir")
    args = p.parse_args()
    if args.stage_only:
        staged = stage(args.port, args.project, args.record)
        print(f"AON staged: {staged['gate_report']['status']}, bridge={staged['bridge_report']['bytes']} bytes")
        return
    summary = install(args.port, args.project, args.record, use_staged=args.install_staged)
    print(f"AON installed: {summary['libandroidfw_status']}, bridge={summary['bridge_build']['bytes']} bytes")


if __name__ == "__main__":
    main()
