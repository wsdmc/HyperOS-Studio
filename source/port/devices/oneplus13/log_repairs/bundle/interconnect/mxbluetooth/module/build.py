"""Independent current-input build through port/tools/apk_patcher.sh."""
from pathlib import Path
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

HERE = Path(__file__).resolve().parent
VERSION_CODE_MODULE = HERE.parents[1] / "module/version_code.py"


def build(port, source, output):
    port = Path(port).resolve(strict=True)
    source = Path(source)
    if source.is_symlink() or not source.is_file():
        raise ValueError("Source must be a regular current APK")
    source = source.resolve(strict=True)
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise ValueError("Use a fresh output directory")
    output = output.resolve()
    output.mkdir(parents=True)
    candidate = output / "MiLinkOS4Cn.apk"
    source_stat = source.stat()
    shutil.copy2(source, candidate)
    if candidate.is_symlink() or candidate.stat().st_nlink != 1 or os.path.samefile(source, candidate):
        raise ValueError("Candidate must be an independent copy")
    session = output / "session"
    session.mkdir()
    commands = []
    jto = os.environ.get("JAVA_TOOL_OPTIONS", "")
    if "-Dfile.encoding=" not in jto:
        jto = (jto + " -Dfile.encoding=UTF-8").strip()
    if "-Xmx" not in jto:
        jto = (jto + " -Xmx1200m").strip()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", JAVA_TOOL_OPTIONS=jto)
    env["MXBLUETOOTH_BUILD_ACTIVE"] = "1"

    def run(label, command):
        command = [str(x) for x in command]
        started = time.monotonic()
        with (output / (label + ".log")).open("w", encoding="utf-8") as log:
            result = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT)
        commands.append({"label": label, "argv": command, "exit_code": result.returncode,
                         "seconds": round(time.monotonic() - started, 2)})
        (output / "commands.json").write_text(json.dumps(commands, indent=2), encoding="utf-8")
        if result.returncode:
            raise RuntimeError(label + " failed; see " + str(output / (label + ".log")))

    opener = 'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk'
    run("decode", ["bash", "-c", opener, "mxbluetooth", port, session, candidate])
    original = session / "original.archive"
    if original.is_symlink() or original.stat().st_nlink != 1 or os.path.samefile(source, original) or os.path.samefile(candidate, original):
        raise ValueError("original.archive must be an independent regular copy")
    run("patch", [sys.executable, "-B", HERE / "patch.py", "--session", session, "--record", output / "patch", "--port", port])
    run("idempotence", [sys.executable, "-B", HERE / "patch.py", "--session", session, "--record", output / "idempotence", "--port", port])
    run("version-code", [sys.executable, "-B", VERSION_CODE_MODULE, "--session", session, "--record", output / "version-code", "--port", port])
    run("version-code-idempotence", [sys.executable, "-B", VERSION_CODE_MODULE, "--session", session, "--record", output / "version-code-idempotence", "--port", port])
    version_repeat = json.loads((output / "version-code-idempotence/version-code.json").read_text())
    if version_repeat["changed"]:
        raise RuntimeError("Repeated versionCode policy changed the current input")
    run("finalize", ["bash", port / "tools/apk_patcher.sh", "finalize", session])
    # An already-patched current input has no changed.entries. The archive
    # contract consumes an explicit empty exclusion list in that case.
    if not (session / "changed.entries").exists():
        (session / "changed.entries").write_text("", encoding="utf-8")
    in_session_repeat = json.loads((output / "idempotence/patch-result.json").read_text(encoding="utf-8"))
    if in_session_repeat["status"] != "already_patched":
        raise RuntimeError("In-session repeat patch changed the decoded APK")
    verify_reopen = os.environ.get("OP13_VERIFY_REOPEN") == "1"
    if verify_reopen:
        reopen = output / "fresh-session"
        reopen.mkdir()
        run("fresh-decode", ["bash", "-c", opener, "mxbluetooth", port, reopen, candidate])
        run("fresh-idempotence", [sys.executable, "-B", HERE / "patch.py", "--session", reopen, "--record", output / "fresh-idempotence", "--port", port])
        run("fresh-version-code", [sys.executable, "-B", VERSION_CODE_MODULE, "--session", reopen, "--record", output / "fresh-version-code", "--port", port, "--verify-only"])
        version = json.loads((output / "fresh-version-code/version-code.json").read_text())
        if version["versionCode"] != 2147483647 or version["changed"]:
            raise RuntimeError("Fresh APK does not retain the requested max versionCode")
        fresh_report = json.loads((output / "fresh-idempotence/patch-result.json").read_text())
        if fresh_report["status"] != "already_patched" or (reopen / "changed.entries").exists():
            raise RuntimeError("Fresh open changed the finalized APK")
    else:
        vspec = importlib.util.spec_from_file_location("mx_version_code", VERSION_CODE_MODULE)
        vmod = importlib.util.module_from_spec(vspec)
        vspec.loader.exec_module(vmod)
        with zipfile.ZipFile(candidate) as archive:
            _, actual_code = vmod.locate(archive.read("AndroidManifest.xml"))
        if actual_code != 2147483647 or version_repeat["versionCode"] != 2147483647:
            raise RuntimeError("Finalized APK does not retain the requested max versionCode")
        version = version_repeat
    after_stat = source.stat()
    if (source_stat.st_dev, source_stat.st_ino, source_stat.st_size, source_stat.st_mtime_ns, source_stat.st_mode, source_stat.st_uid, source_stat.st_gid, source_stat.st_nlink) != (after_stat.st_dev, after_stat.st_ino, after_stat.st_size, after_stat.st_mtime_ns, after_stat.st_mode, after_stat.st_uid, after_stat.st_gid, after_stat.st_nlink):
        raise RuntimeError("Source identity/attributes changed during build")
    with source.open("rb") as a, original.open("rb") as b:
        while True:
            left, right = a.read(1024 * 1024), b.read(1024 * 1024)
            if left != right:
                raise RuntimeError("Source bytes changed during build")
            if not left:
                break
    spec = importlib.util.spec_from_file_location("mx_original_signing_tool", port / "tools/apk_signing_block.py")
    signing = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(signing)
    original_block = signing.read_signing_block(source.read_bytes())
    if original_block != signing.read_signing_block(candidate.read_bytes()):
        raise RuntimeError("Original signing material changed")
    run("archive-contract", ["bash", "-c", 'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_compare_contract "$2" "$3" "$4"', "mxbluetooth", port, original, candidate, session / "changed.entries"])
    report = {"status": "built", "source": str(source), "candidate": str(candidate), "target": "product/app/MiLinkOS4Cn/MiLinkOS4Cn.apk",
              "changed_entries": (session / "changed.entries").read_text().splitlines() if (session / "changed.entries").exists() else [],
              "source_unchanged": True, "independent_copy2": True, "original_archive_independent": True,
              "new_signature": False, "signing_block_preserved": True, "original_signing_block_present": bool(original_block), "fresh_open_idempotent": True,
              "verify_reopen_executed": verify_reopen,
              "archive_contract_preserved": True, "source_stat_uid_gid_preserved": True,
              "versionCode": version["versionCode"], "versionName_preserved": version["versionName_preserved"], "other_manifest_content_preserved": version["other_manifest_content_preserved"],
              "workflow": "port/tools/apk_patcher.sh open/finalize; selected current DEX; zipalign; original Signing Block",
              "device_validated": False}
    (output / "manifest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.port, args.source, args.output)))
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
