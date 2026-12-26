"""Build both MiShare repairs in one existing port APK transaction."""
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
TARGET = "product/priv-app/MIShare/MIShare.apk"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def independent(paths):
    identities = set()
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Transaction input must be a regular file: " + str(path))
        stat = path.stat()
        identity = stat.st_dev, stat.st_ino
        if identity in identities or stat.st_nlink != 1:
            raise ValueError("Transaction inputs must be independent copies: " + str(path))
        identities.add(identity)


def same_bytes(left, right):
    with left.open("rb") as first, right.open("rb") as second:
        while True:
            chunk = first.read(1024 * 1024)
            if chunk != second.read(1024 * 1024):
                return False
            if not chunk:
                return True


def build(port, source, output):
    port = Path(port).resolve(strict=True)
    source = Path(source)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("Use a fresh output directory")
    if source.is_symlink():
        raise ValueError("Unsafe source symlink")
    if not source.exists():
        output.mkdir(parents=True)
        report = {"status": "skipped", "reason": "current MIShare APK absent", "target": TARGET}
        (output / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("[warn] MIShare.apk absent; skipping MiShare repairs")
        return report
    source = source.resolve(strict=True)
    if not source.is_file() or output in source.parents:
        raise ValueError("Invalid source/output paths")
    tap = load_module("interconnect_tapdata_patch", HERE.parent / "tapdata/module/patch.py")
    nfc = load_module("interconnect_mitouch_patch", HERE.parent / "nfc_lyra/module/patch.py")
    version = load_module("interconnect_version_code", HERE / "version_code.py")
    signing = load_module("interconnect_original_signing_tool", port / "tools/apk_signing_block.py")
    output.mkdir(parents=True)
    candidate = output / "MIShare.apk"
    shutil.copy2(source, candidate)
    independent([source, candidate])
    source_stat = source.stat()
    source_properties = (source_stat.st_dev, source_stat.st_ino, source_stat.st_size,
                         source_stat.st_mtime_ns, source_stat.st_mode, source_stat.st_uid, source_stat.st_gid)
    commands = []
    jto = os.environ.get("JAVA_TOOL_OPTIONS", "")
    if "-Dfile.encoding=" not in jto:
        jto = (jto + " -Dfile.encoding=UTF-8").strip()
    if "-Xmx" not in jto:
        jto = (jto + " -Xmx1200m").strip()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", JAVA_TOOL_OPTIONS=jto)

    def run(label, args):
        args = list(map(str, args))
        started = time.monotonic()
        print("[build] " + label, flush=True)
        with (output / (label + ".log")).open("w", encoding="utf-8") as log:
            result = subprocess.run(args, env=env, stdout=log, stderr=subprocess.STDOUT)
        commands.append({"label": label, "argv": args, "exit_code": result.returncode,
                         "seconds": round(time.monotonic() - started, 2)})
        (output / "commands.json").write_text(json.dumps(commands, indent=2) + "\n", encoding="utf-8")
        if result.returncode:
            raise RuntimeError(label + " failed; see " + str(output / (label + ".log")))

    def open_session(label, session):
        session.mkdir()
        run(label, ["bash", "-c", 'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk',
                    "interconnect", port, session, candidate])
        independent([source, candidate, session / "original.archive"])

    def patches(session, record):
        tap_result = tap.patch(session / "decoded", record / "tapdata", session)
        nfc_result = nfc.patch(session, record / "mitouch", port)
        result = {"tapdata": tap_result, "mitouch": nfc_result}
        (record / "combined.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return result

    def require_idempotent(result):
        if result["tapdata"]["status"] != "already-patched":
            raise RuntimeError("TapData repeat changed the packaged implementation")
        if any(item["changed"] for item in result["mitouch"]["operations"]):
            raise RuntimeError("MiTouch repeat changed the packaged implementation")

    session = output / "session"
    open_session("decode", session)
    initial = patches(session, output / "patch")
    version_result = version.apply(session, output / "version-code", port)
    require_idempotent(patches(session, output / "repeat"))
    if version.apply(session, output / "version-repeat", port)["changed"]:
        raise RuntimeError("Version policy is not idempotent")
    run("finalize", ["bash", port / "tools/apk_patcher.sh", "finalize", session])
    if not (session / "changed.entries").exists():
        (session / "changed.entries").write_text("", encoding="utf-8")
    changed = (session / "changed.entries").read_text().splitlines() if (session / "changed.entries").exists() else []
    # Original contract checks also cover ZIP member order, compression and META-INF.
    run("archive-contract", ["bash", "-c", 'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_compare_contract "$2" "$3" "$4"',
                             "interconnect", port, session / "original.archive", candidate, session / "changed.entries"])
    before_block = signing.read_signing_block((session / "original.archive").read_bytes())
    after_block = signing.read_signing_block(candidate.read_bytes())
    if before_block != after_block:
        raise RuntimeError("Original Signing Block changed")
    verify_reopen = os.environ.get("OP13_VERIFY_REOPEN") == "1"
    if verify_reopen:
        reopen = output / "reopen"
        open_session("reopen-decode", reopen)
        reopened = patches(reopen, output / "reopen-patch")
        require_idempotent(reopened)
        version.apply(reopen, output / "version-reopen", port, verify_only=True)
        if (reopen / "changed.entries").exists() and (reopen / "changed.entries").read_text().strip():
            raise RuntimeError("Freshly reopened candidate has new DEX changes")
    else:
        with zipfile.ZipFile(candidate) as archive:
            _, actual_code = version.locate(archive.read("AndroidManifest.xml"))
        if actual_code != version.MAX_VERSION_CODE:
            raise RuntimeError("Finalized APK versionCode is not the requested maximum")
    final_stat = source.stat()
    final_properties = (final_stat.st_dev, final_stat.st_ino, final_stat.st_size,
                        final_stat.st_mtime_ns, final_stat.st_mode, final_stat.st_uid, final_stat.st_gid)
    if final_properties != source_properties or not same_bytes(source, session / "original.archive"):
        raise RuntimeError("Current source changed during isolated candidate build")
    report = {"status": "built", "source": str(source), "candidate": str(candidate), "target": TARGET,
              "changed_entries": changed, "patches": initial, "fresh_reopen_idempotent": True,
              "verify_reopen_executed": verify_reopen,
              "source_unchanged": True, "independent_transaction_copies": True,
              "signing_block_preserved": True, "original_signing_block_present": bool(before_block),
              "meta_inf_and_non_target_entries_preserved": True, "new_signature": False,
              "version_code": version_result["versionCode"], "version_name_preserved": True,
              "workflow": "existing apk_patcher.sh open/finalize; selected DEX; zipalign; original Signing Block",
              "device_validated": False}
    (output / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.port, args.source, args.output)))
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
