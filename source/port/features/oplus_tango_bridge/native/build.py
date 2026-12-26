#!/usr/bin/env python3
"""Compile the fixed ARM64 Tango helper from source using an Android NDK."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def find_toolchain(explicit_ndk=None):
    candidates = [Path(explicit_ndk).resolve()] if explicit_ndk else []
    if not explicit_ndk:
        for key in ("NDK_HOME", "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT"):
            if os.environ.get(key):
                candidates.append(Path(os.environ[key]))
    sdk_roots = [Path(os.environ[key]) for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT") if os.environ.get(key)]
    if os.name == "nt":
        sdk_roots.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk")
    else:
        sdk_roots.extend([Path.home() / "Android" / "Sdk", Path("/opt/android-sdk"), Path("/opt/android")])
    for sdk in (() if explicit_ndk else sdk_roots):
        if (sdk / "ndk").is_dir():
            candidates.extend(sorted((sdk / "ndk").iterdir(), key=lambda p: tuple(int(x) if x.isdigit() else 0 for x in p.name.split(".")), reverse=True))
        candidates.append(sdk / "ndk-bundle")
    # WSL may use the installed Windows NDK without downloading another copy.
    if os.name != "nt" and not explicit_ndk:
        users = Path("/mnt/c/Users")
        if users.is_dir():
            for user in sorted(users.iterdir()):
                ndks = user / "AppData/Local/Android/Sdk/ndk"
                if ndks.is_dir():
                    candidates.extend(sorted(ndks.iterdir(), reverse=True))
    hosts = ["windows-x86_64"] if os.name == "nt" else ["linux-x86_64", "darwin-x86_64", "windows-x86_64"]
    for ndk in candidates:
        for host in hosts:
            toolchain = ndk / "toolchains/llvm/prebuilt" / host
            suffix = ".exe" if host == "windows-x86_64" else ""
            clang = toolchain / "bin" / ("clang++" + suffix)
            if clang.is_file():
                return ndk, toolchain, clang, suffix
    if explicit_ndk:
        raise RuntimeError("The explicitly selected Android NDK has no supported LLVM toolchain: " + str(explicit_ndk))
    raise RuntimeError("Android NDK with an ARM64 LLVM toolchain was not found; set ANDROID_NDK_HOME")


def compile_helper(output, extra_sources=(), definitions=(), ndk=None):
    source = Path(__file__).resolve().parent
    ndk, toolchain, clang, suffix = find_toolchain(ndk)
    api_dirs = toolchain / "sysroot/usr/lib/aarch64-linux-android"
    levels = [int(p.name) for p in api_dirs.iterdir() if p.is_dir() and p.name.isdigit()]
    if not levels or max(levels) < 26:
        raise RuntimeError("Selected NDK cannot build the required ARM64 API 26 property callback")
    api = min(35, max(levels))
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tango-build-", dir=output.parent) as temp:
        candidate = Path(temp) / output.name
        args = [str(clang), "--target=aarch64-linux-android" + str(api), "--sysroot=" + str(toolchain / "sysroot"),
                "-std=c++17", "-Oz", "-static", "-fPIE", "-fvisibility=hidden", "-fno-exceptions", "-fno-rtti",
                "-ffunction-sections", "-fdata-sections", "-Wall", "-Wextra", "-Werror", "-Wno-zero-length-array",
                "-Wl,--gc-sections", "-Wl,-z,max-page-size=16384", "-Wl,-z,common-page-size=16384",
                "-Wl,-z,noexecstack", "-Wl,--build-id=none", "-Wl,-s", "-I" + str(source / "include")]
        args += ["-D" + item for item in definitions]
        args += [str(source / "tango_postfs.cpp"), str(source / "property_info_parser.cpp")]
        args += [str(Path(p).resolve()) for p in extra_sources]
        args += ["-o", str(candidate)]
        subprocess.run(args, check=True)
        readelf = toolchain / "bin" / ("llvm-readelf" + suffix)
        elf = subprocess.run([str(readelf), "-h", "-l", "-d", str(candidate)], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        if "AArch64" not in elf or " INTERP " in elf or "NEEDED" in elf:
            raise RuntimeError("Output is not a self-contained static ARM64 ELF")
        load_lines = [line for line in elf.splitlines() if line.strip().startswith("LOAD ")]
        if not load_lines or any(not line.rstrip().endswith("0x4000") for line in load_lines):
            raise RuntimeError("Output LOAD segments are not aligned to 16 KiB")
        os.replace(candidate, output)
    if os.name != "nt":
        output.chmod(0o755)
    print(json.dumps({"output": str(output), "bytes": output.stat().st_size, "ndk": str(ndk),
                      "architecture": "aarch64", "static": True, "api": api, "load_alignment": 16384}, ensure_ascii=False))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--ndk", type=Path, help="Use exactly this NDK; invalid selection fails without fallback")
    args = parser.parse_args()
    compile_helper(args.output, ndk=args.ndk)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
        print("Tango native build failed: " + str(exc), file=sys.stderr)
        sys.exit(1)
