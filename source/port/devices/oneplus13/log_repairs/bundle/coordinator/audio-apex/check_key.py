#!/usr/bin/env python3
"""Compare the existing AVB key's public bytes to the current APEX trust key."""
from pathlib import Path
import argparse
import datetime
import json
import os
import subprocess
import struct
import sys
import tempfile
import zipfile

from apex_common import identity, new_output, regular, work_directory


def check(port: Path, source: Path, work: Path, *, allow_project_key_transition=False):
    work = work_directory(work)
    work.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="key.", dir=work))
    record = {"state": "checking", "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "input": str(source), "run": str(run), "private_key_printed": False,
              "hashes_computed": False, "trust_key_replaced": False, "production_written": False}
    report = new_output(run / "key-check.json", root=run)
    code = 1
    try:
        source = regular(source)
        key = regular(port / "features/fix_oplus_lhdc/keys/com.android.bt.avb.pem")
        avbtool = regular(port / "features/fix_oplus_lhdc/tools/avbtool")
        record.update(input=str(source), input_identity=identity(source), key=str(key),
                      key_identity=identity(key), avbtool=str(avbtool))
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or names.count("apex_pubkey") != 1:
                raise ValueError("ambiguous ZIP members or missing apex_pubkey")
            original = archive.read("apex_pubkey")
        if len(original) != 1032 or struct.unpack_from(">I", original)[0] != 4096:
            raise ValueError("current apex_pubkey is not a supported RSA4096 AVB public key")
        public = new_output(run / "existing-key.avbpubkey", root=run)
        avb_prefix = [sys.executable, str(avbtool)] if (os.name == "nt" and not str(avbtool).lower().endswith(".exe")) else [str(avbtool)]
        argv = [*avb_prefix, "extract_public_key", "--key", str(key), "--output", str(public)]
        proc = subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        record["command"] = {"argv": argv, "exit_code": proc.returncode}
        if proc.returncode:
            raise ValueError("existing avbtool could not export public key; exit " + str(proc.returncode))
        derived = regular(public).read_bytes()
        if len(derived) != 1032 or struct.unpack_from(">I", derived)[0] != 4096:
            raise ValueError("existing project key is not RSA4096")
        matches = derived == original
        transition = not matches and allow_project_key_transition
        if identity(source) != record["input_identity"] or identity(key) != record["key_identity"]:
            raise ValueError("input or key identity changed during comparison")
        record.update(state="matched" if matches else ("existing_project_key_transition" if transition else "blocked_key_mismatch"),
                      matches=matches, project_key_transition_planned=transition,
                      existing_repack_policy="payload AVB and apex_pubkey use the already-bundled project key; outer signing materials stay unchanged",
                      input_public_bytes=len(original), derived_public_bytes=len(derived),
                      comparison="direct bytes equality", derived_public_file=str(public))
        if not matches and not transition:
            record["blocker"] = "Current apex_pubkey differs from the only authorized existing AVB key; matching private key is required."
        code = 0 if matches or transition else 2
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        record.update(state="failed_key_check", error=str(error))
    with report.open("x", encoding="utf-8") as output:
        json.dump(record, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(json.dumps(record, ensure_ascii=False), flush=True)
    return code, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--allow-project-key-transition", action="store_true")
    args = parser.parse_args()
    code, _ = check(args.port, args.input, args.work, allow_project_key_transition=args.allow_project_key_transition)
    raise SystemExit(code)
