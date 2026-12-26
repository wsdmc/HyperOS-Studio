#!/usr/bin/env python3
"""Check exact account modifications, original authentication code and repeatability."""
from pathlib import Path
import argparse
import importlib.util
import json
import re
import sys
import tempfile
import patch


def verify(build, port):
    build, port = Path(build), Path(port)
    sys.path.insert(0, str(port / "tools"))
    from native_smali import METHOD
    semantics = patch.parser(port)
    rules = json.loads((Path(__file__).parent / "rules.json").read_text())["rules"]
    decoded = build / "roundtrip"
    prepared = build / "session/decoded"
    if not decoded.is_dir():
        raise ValueError("Decode candidate into build/roundtrip first")
    # Verify roundtrip and stock control flow in all unmodified methods.
    for rule in rules:
        path = decoded / rule["source_path"]
        source = prepared / rule["source_path"]
        got = {m.group().splitlines()[0].split()[-1]: m.group()
               for m in METHOD.finditer(path.read_text())}
        if semantics.method_code(got[rule["method"]]) != semantics.method_code(rule["after"]):
            raise ValueError("Candidate lacks exact account fallback")
        original_file = source.read_text()
        # Patch files contain the exact original method; all other methods are
        # checked between prepared DEX and actual assembled/disassembled output.
        for m in METHOD.finditer(original_file):
            signature = m.group().splitlines()[0].split()[-1]
            if semantics.method_code(got[signature]) != semantics.method_code(m.group()):
                raise ValueError("Unrelated method changed during account build")

    with tempfile.TemporaryDirectory(prefix="account-patch-check-") as directory:
        session = Path(directory) / "session"
        root = session / "decoded"
        for rule in rules:
            source = decoded / rule["source_path"]
            target = root / rule["source_path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source.read_text())
        first = patch.patch(session, Path(directory) / "repeat", port)
        if first["changed_classes"] or (session / "changed.entries").exists():
            raise ValueError("Repeat account patch changes candidate")
        # A changed fallback must stop before any writes to the other two classes.
        rule = rules[0]
        target = root / rule["source_path"]
        pristine = target.read_text()
        target.write_text(pristine.replace("getOplusOSVERSION()I", "changedVendorMethod()I"))
        before = {p: p.read_bytes() for p in root.glob("smali*/**/*.smali")}
        try:
            patch.patch(session, Path(directory) / "drift", port)
        except (RuntimeError, ValueError):
            pass
        else:
            raise ValueError("Account semantic drift was accepted")
        if before != {p: p.read_bytes() for p in before}:
            raise ValueError("Failed preflight wrote account classes")
        target.write_text(pristine)
        duplicate = target.with_name("Duplicate.smali")
        duplicate.write_text(pristine)
        try:
            patch.patch(session, Path(directory) / "duplicate", port)
        except ValueError as error:
            if "Duplicate account class" not in str(error):
                raise
        else:
            raise ValueError("Duplicate account class accepted")
    result = {"repeat_changed_classes": 0, "semantic_drift_rejected": True,
              "failed_preflight_writes": False, "duplicate_class_rejected": True}
    (build / "patch-validation.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--port", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.build, args.port), indent=2))
