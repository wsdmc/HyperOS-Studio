#!/usr/bin/env python3
"""Read-only metadata/cache preflight using current repository metadata functions."""
from pathlib import Path
import importlib.util
import sys

from build_archive import safe_path, independent_regular, within


def prepare_record(project, port, temporary, record, *, create=True):
    """Claim the runner's fresh persistent output after all input preflights."""
    project, port, temporary, record = map(safe_path, (project, port, temporary, record))
    if not project.is_dir() or not port.is_dir() or not temporary.is_dir():
        raise ValueError("Project/port/temporary directories must already exist")
    for protected in (project, port):
        if within(temporary, protected) or within(protected, temporary):
            raise ValueError("Temporary directory overlaps project/port")
    if record.exists() or not record.parent.is_dir():
        raise ValueError("Record output must be new with an existing parent")
    for protected in (project, port, temporary):
        if within(record, protected) or within(protected, record):
            raise ValueError("Record output overlaps project/port/temporary directory")
    if create:
        record.mkdir(mode=0o700, parents=False, exist_ok=False)
    return record


def check(project, port, contexts, fsconfig, paths):
    project, port = safe_path(project), safe_path(port)
    for path in (contexts, fsconfig, *paths):
        safe_path(path)
        if not within(path, project):
            raise ValueError("Metadata/cache outside project: " + str(path))
        if path.exists():
            if path.is_file():
                independent_regular(path)
            elif path.is_dir():
                for child in path.rglob("*"):
                    safe_path(child)
                    if child.is_file():
                        independent_regular(child)
                    elif not child.is_dir():
                        raise ValueError("Unsupported cache member: " + str(child))
            else:
                raise ValueError("Unsupported cache path: " + str(path))
    independent_regular(contexts)
    independent_regular(fsconfig)
    spec = importlib.util.spec_from_file_location("ui_metadata", port / "tools/partition_metadata.py")
    metadata = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(metadata)
    for source, kind in ((contexts, "contexts"), (fsconfig, "fsconfig")):
        lines = metadata.read_lines(source)
        for path in paths:
            prefix = ("/" if kind == "contexts" else "") + path.relative_to(project).as_posix()
            metadata.validate_prefix(kind, prefix)
            lines = metadata.remove_prefix(lines, kind, prefix)
            metadata.normalize_lines_for_write(source, lines, kind)


if __name__ == "__main__":
    try:
        check(*map(Path, sys.argv[1:5]), list(map(Path, sys.argv[5:])))
    except (OSError, ValueError) as error:
        print("UI metadata preflight: " + str(error), file=sys.stderr)
        raise SystemExit(1)
