"""Recheck one previously inventoried compiler file immediately before removal."""
import json
import stat
import sys
from pathlib import Path


def check(project, inventory, relative):
    project = Path(project).resolve(strict=True)
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts or path.as_posix() != relative:
        raise ValueError('Unsafe compiler companion path')
    current = project
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('Compiler companion path became a symlink: ' + relative)
    saved = json.loads(Path(inventory).read_text(encoding='utf-8'))
    value = current.stat()
    actual = [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns,
              value.st_ctime_ns, value.st_mode, value.st_uid, value.st_gid]
    if not stat.S_ISREG(value.st_mode) or saved.get(relative) != actual:
        raise ValueError('Compiler companion changed before removal: ' + relative)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 4:
            raise ValueError('Expected PROJECT INVENTORY RELATIVE')
        check(*sys.argv[1:])
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))
