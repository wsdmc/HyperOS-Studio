#!/usr/bin/env python3
"""Exercise the real two-APK review and wrong-content refusal in private Linux scratch."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def need(ok, why):
    if not ok:
        raise ValueError(why)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", required=True, type=Path)
    p.add_argument("--project", required=True, type=Path, help="Pristine original OEM-signed donor")
    p.add_argument("--features-root", type=Path, default=HERE.parent)
    p.add_argument("--tmp-parent", type=Path, default=Path("/var/tmp"))
    a = p.parse_args()
    fixed = [sys.executable,"-B",str(HERE/"stage.py"),"--project",str(a.project),
             "--port",str(a.port),"--features-root",str(a.features_root)]
    with tempfile.TemporaryDirectory(dir=a.tmp_parent, prefix="rom-ui-check-") as td:
        scratch = Path(td)
        r = subprocess.run(fixed+["--work",str(scratch/"batch"),"--require-ready"])
        state = json.loads((scratch/"batch/report.json").read_text())
        need(r.returncode == 3 and state["status"] == "review_only" and state["operations"] is None
             and not (scratch/"batch/ready").exists() and state["real_project_written"] is False,
             "Unsigned candidates must never create a commit-ready tree")
        need(state["sidecar_metadata_preflight"] and "external_members" not in state,
             "Unexpected external resources or missing metadata preflight")
        need(set(state["targets"]) == {"aod","systemui"}, "Incomplete default targets")
        for t,row in state["targets"].items():
            need(row["reference_signature"]["valid"] and row["reference_signature"]["v3"]
                 and not row["candidate_signature"]["valid"] and not row["ready_for_preinstall"]
                 and row["content_layout_verified"] and not row["candidate_to_signed_complete_zip_verified"]
                 and row["original_version"]["versionName"]==row["stage_version"]["versionName"]
                 and row["stage_version"]["versionCode"]==2147483647, f"Invalid stage invariants: {t}")
        r = subprocess.run(fixed+["--work",str(scratch/"wrong"),"--signed-dir",str(a.project),
                                  "--target","systemui"])
        failure = json.loads((scratch/"wrong/report.json").read_text())
        need(r.returncode != 0 and failure["status"] == "failed" and not (scratch/"wrong/ready").exists(),
             "Real signed OEM original with wrong feature bytes was incorrectly accepted")
        print(json.dumps({"double_review":state["status"],"require_ready_exit":3,
                          "wrong_payload":failure["status"],"wrong_payload_diagnostic":failure["error"],
                          "phone_or_image_test":False,"project_writes":False},indent=2))


if __name__ == "__main__":
    main()
