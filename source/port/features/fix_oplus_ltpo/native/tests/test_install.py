#!/usr/bin/env python3
"""Run the installer on temporary trees for both supported metadata profiles."""
import argparse
import json
import importlib.util
import sys
import os
from pathlib import Path
import stat
import subprocess
import tempfile

sys.dont_write_bytecode = True
MODULE = Path(__file__).resolve().parents[1]
PROFILES = {"DNA_config": ("system_contexts.txt", "system_fsconfig.txt"),
            "config": ("system_file_contexts", "system_fs_config")}


def run_case(profiles, missing_metadata=False):
    with tempfile.TemporaryDirectory(prefix="op13-install-test-") as tmp:
        root = Path(tmp)
        system = root / "system/system"
        contexts = system / "etc/selinux/plat_file_contexts"
        contexts.parent.mkdir(parents=True)
        contexts.write_text("# runtime fixture\n/system(/.*)? u:object_r:system_file:s0\n")
        for profile in profiles:
            directory = root / profile
            directory.mkdir()
            fc, fs = PROFILES[profile]
            (directory / fc).write_text("# pack fixture\n/system/system/etc/init/op13_fixko.rc u:object_r:old:s0\n/system/system/etc/init/op13_fixko\\.rc u:object_r:old:s0\n")
            (directory / fs).write_text("# fs fixture\nsystem/system/fixko 1 1 0700\nsystem/system/fixko 2 2 0777\n")
            (directory / fc).chmod(0o640)
            (directory / fs).chmod(0o640)
        selected = "DNA_config" if "DNA_config" in profiles else "config"
        fc, fs = [root / selected / n for n in PROFILES[selected]]
        if missing_metadata:
            fc.unlink()
        env = dict(os.environ, OP13_FIXKO_RECORD_DIR=str(root / "record"), PYTHONDONTWRITEBYTECODE="1")
        command = ["bash", str(MODULE / "apply_native.sh"), tmp]
        first = subprocess.run(command, text=True, capture_output=True, env=env, timeout=30)
        if missing_metadata:
            assert first.returncode != 0, first.stdout
            assert not (system / "fixko").exists(), "Wrote files before metadata validation"
            return {"profiles": profiles, "missing_metadata": True, "exit_codes": [first.returncode]}
        assert first.returncode == 0, (first.stdout, first.stderr)
        for relative in ["fixko/load.sh", "fixko/op13_fod_bridge.ko", "fixko/op13_ltpo_restore.ko", "etc/init/op13_fixko.rc"]:
            assert (system / relative).read_bytes() == (MODULE / "prebuilt/system/system" / relative).read_bytes()
        assert fc.read_text().count("/system/system/etc/init/op13_fixko") == 1
        assert fs.read_text().count("system/system/fixko ") == 1
        assert "system/system/fixko 0 0 0755" in fs.read_text()
        assert contexts.read_text().count("/system/fixko(/.*)?") == 1
        if os.name != "nt":
            assert stat.S_IMODE(fc.stat().st_mode) == 0o640
            assert stat.S_IMODE(fs.stat().st_mode) == 0o640

        # Reproduce the final policy merge appending a broad system rule.
        # Use the actual libselinux consumer rather than textual membership.
        spec = importlib.util.spec_from_file_location(
            "op13_pack_test", MODULE.parents[2] / "devices/oneplus13/pack_partitions.py")
        pack = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pack)
        for context_file, prefix in [(fc, "/system/system"), (contexts, "/system")]:
            broad = prefix + "(/.*)? u:object_r:system_file:s0"
            rows = [line for line in context_file.read_text().splitlines() if line != broad]
            context_file.write_text("\n".join(rows + [broad]) + "\n")
            lookup = pack.ContextLookup(context_file)
            try:
                for name, mode in [("fixko", stat.S_IFDIR),
                                   ("fixko/load.sh", stat.S_IFREG),
                                   ("fixko/op13_fod_bridge.ko", stat.S_IFREG),
                                   ("fixko/op13_ltpo_restore.ko", stat.S_IFREG)]:
                    assert lookup.lookup(prefix + "/" + name, mode) == "u:object_r:op13_fixko_file:s0"
            finally:
                lookup.close()
        tracked = [p for p in root.rglob("*") if p.is_file()]
        before = {str(p.relative_to(root)): p.read_bytes() for p in tracked}
        second = subprocess.run(command, text=True, capture_output=True, env=env, timeout=30)
        assert second.returncode == 0, (second.stdout, second.stderr)
        after = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        assert before == after, "Repeat install changed output"
        if len(profiles) > 1:
            assert "old:s0" in (root / "config" / PROFILES["config"][0]).read_text()
        return {"profiles": profiles, "selected": selected,
                "exit_codes": [first.returncode, second.returncode],
                "idempotent": True, "mode_preserved": True,
                "output": first.stdout + first.stderr}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    cases = [run_case(["DNA_config"]), run_case(["config"]),
             run_case(["DNA_config", "config"]), run_case(["config"], True)]
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps({"passed": len(cases), "cases": cases}, indent=2) + "\n")
    print(json.dumps({"passed": len(cases), "record": str(args.record)}))


if __name__ == "__main__":
    main()
