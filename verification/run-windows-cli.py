"""Run the actual Windows GUI-subsystem executable as a CLI and record its exit.

The subprocess API waits for the real Windows child rather than relying on
PowerShell's GUI executable invocation behavior. Output remains in log files.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--record", required=True, type=Path)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = [str(args.exe), *([*args.arguments[1:]] if args.arguments[:1] == ["--"] else args.arguments)]
    if len(command) < 2:
        parser.error("A CLI command is required after --")
    args.record.parent.mkdir(parents=True, exist_ok=True)
    if args.record.exists():
        parser.error("Choose a new result record")
    stdout = args.record.with_suffix(".stdout.log")
    stderr = args.record.with_suffix(".stderr.log")
    started = datetime.now(timezone.utc).isoformat()
    result = {"schema": 1, "status": "running", "command": command, "started_at": started,
              "stdout": str(stdout), "stderr": str(stderr)}
    args.record.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    timer = time.monotonic()
    with stdout.open("xb") as out, stderr.open("xb") as err:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result["pid"] = process.pid
        args.record.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Started Windows CLI PID {process.pid}; record {args.record}", flush=True)
        code = process.wait()
    result.update(status="completed" if code == 0 else "failed", exit_code=code,
        finished_at=datetime.now(timezone.utc).isoformat(), seconds=round(time.monotonic() - timer, 3))
    args.record.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
