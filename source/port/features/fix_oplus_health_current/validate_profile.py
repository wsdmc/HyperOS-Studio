"""Validate the explicit current-unit contract before modifying Health."""
from pathlib import Path
import argparse
import sys

EXPECTED = {"HEALTH_CURRENT_PROFILE": "oplus-ma-discharge-positive-v1",
            "HEALTH_CURRENT_INPUT_UNIT": "mA",
            "HEALTH_CURRENT_INPUT_SIGN": "discharge-positive"}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--port", type=Path, required=True)
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    if not args.profile.is_file() or args.profile.is_symlink():
        raise ValueError("Current-unit profile must be a regular file")
    values = {}
    for raw in args.profile.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or key in values or key not in EXPECTED:
            raise ValueError("Invalid or duplicate current-unit profile entry")
        values[key] = value
    if values != EXPECTED:
        raise ValueError("Health current fix requires mA with discharge-positive sign")
    if args.record is not None:
        resolved = args.record.resolve()
        for tree in (args.project.resolve(), args.port.resolve()):
            if resolved == tree or resolved.is_relative_to(tree):
                raise ValueError("Health records must remain outside project and port")
        if any(path.is_symlink() for path in (args.record, *args.record.parents)):
            raise ValueError("Health record path contains a symbolic link")
        if args.record.exists() and not args.record.is_dir():
            raise ValueError("Health record path must be a directory")
    print("Health current contract: mA/discharge-positive -> uA/charge-positive")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print("Health profile rejected: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
