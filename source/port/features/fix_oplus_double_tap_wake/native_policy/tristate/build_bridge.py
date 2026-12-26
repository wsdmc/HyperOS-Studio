#!/usr/bin/env python3
"""Build the Android action socket server using the port's toolchain resolver."""
from pathlib import Path
import argparse
import json
import os
import subprocess

HERE = Path(__file__).resolve().parent


def build(port, output):
    port, output = Path(port).resolve(strict=True), Path(output).resolve()
    port_arg = port.as_posix() if os.name == 'nt' else str(port)
    result = subprocess.run(['bash', '-c', 'set -euo pipefail; source "$1/tools/toolchain.sh"; toolchain_resolve_ndk; printf "%s\\n" "$PORT_TOOL_NDK"', 'bridge-toolchain', port_arg], text=True, encoding='utf-8', errors='replace', capture_output=True, check=True)
    ndk = Path(result.stdout.strip()).resolve(strict=True)
    host_tag = 'windows-x86_64' if os.name == 'nt' else 'linux-x86_64'
    bin_dir = ndk / 'toolchains/llvm/prebuilt' / host_tag / 'bin'
    candidates = ([bin_dir / 'aarch64-linux-android33-clang.exe', bin_dir / 'aarch64-linux-android33-clang.cmd']
                  if os.name == 'nt' else [bin_dir / 'aarch64-linux-android33-clang'])
    compiler = next((c for c in candidates if c.is_file()), candidates[0])
    if not compiler.is_file(): raise RuntimeError('NDK arm64 Android compiler unavailable: ' + str(compiler))
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [str(compiler), '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-fPIE', '-pie', '-fstack-protector-strong', '-D_FORTIFY_SOURCE=2', '-Wl,-z,relro,-z,now', str(HERE/'src-native/tristate_actions.c'), '-o', str(output)]
    subprocess.run(command, check=True)
    os.chmod(output, 0o755)
    report = {'status':'built', 'target':'aarch64-linux-android33', 'toolchain':'tools/toolchain.sh:toolchain_resolve_ndk', 'command':command, 'bytes':output.stat().st_size, 'idle':'blocking poll on socket/signal pipe; no periodic timer', 'phone_operations':False}
    output.with_suffix(output.suffix+'.build.json').write_text(json.dumps(report, indent=2))
    return output


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    try: print(build(args.port,args.output))
    except (OSError,RuntimeError,subprocess.CalledProcessError) as error: raise SystemExit('动作桥构建失败：'+str(error))
