#!/usr/bin/env python3
"""Prepare C17 Account Center once; ROM integrations copy the finished APK."""
from pathlib import Path
import argparse
import json
import os
import re
import shutil
import subprocess
import time
import patch
from prepare_manifest import patch_manifest


def build(port, source, output):
    port, source = Path(port).resolve(strict=True), Path(source).resolve(strict=True)
    output = Path(output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a fresh account build directory")
    output.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        aapt_str = shutil.which("aapt2")
        if not aapt_str and os.environ.get("OP13_RUNTIME_ROOT"):
            cand = Path(os.environ["OP13_RUNTIME_ROOT"]) / "tools/bin/aapt2.exe"
            if cand.is_file():
                aapt_str = str(cand)
        if not aapt_str:
            raise ValueError("Missing Windows aapt2 executable")
        aapt = Path(aapt_str)
    else:
        aapt = port / "devices/oneplus13/camera_c17/tools/aapt2"
    badging = subprocess.run([str(aapt), "dump", "badging", str(source)],
                             check=True, capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout
    version = re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", badging, re.M)
    if not version or (version[1], int(version[2]), version[3]) != ("com.oplus.account", 1000114, "CN_10.00.114_74460cb"):
        raise ValueError("This preparation is for C17 Account Center 1000114")
    candidate = output / "AccountCenter.apk"
    shutil.copyfile(source, candidate)
    session = output / "session"
    session.mkdir()
    commands = []
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
               JAVA_TOOL_OPTIONS="-Xmx1536m -XX:ActiveProcessorCount=3")

    def run(label, command):
        start = time.monotonic()
        command = list(map(str, command))
        with (output / (label + ".log")).open("w") as log:
            result = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT)
        commands.append({"label": label, "command": command, "exit_code": result.returncode,
                         "seconds": round(time.monotonic() - start, 2)})
        (output / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
        if result.returncode:
            raise RuntimeError("Account " + label + " failed; see " + str(output / (label + ".log")))

    run("decode", ["bash", "-c",
                  'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk',
                  "account", port, session, candidate])
    # apk_patcher_open deliberately keeps resources binary. The one manifest addition
    # requires a full decode of this same current source using its configured Apktool.
    run("resources", ["java", "-jar", port / "host_tools/apktool_3.0.3.jar",
                      "d", "-f", "-o", session / "decoded", candidate])
    changes = patch.patch(session, output / "patch", port)
    permission = patch_manifest(session, output / "patch")
    run("finalize", ["bash", port / "tools/apk_patcher.sh", "finalize", session])
    report = {"source": str(source), "artifact": str(candidate), "package": version[1],
              "version_code": int(version[2]), "version_name": version[3],
              "changes": changes, "permission": permission,
              "toolchain": "tools/apk_patcher.sh; original META-INF and Signing Block retained",
              "new_signature": False, "runtime_verified": False}
    (output / "manifest.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("port", "source", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.port, args.source, args.output), indent=2))
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, str(error) + "\n")
