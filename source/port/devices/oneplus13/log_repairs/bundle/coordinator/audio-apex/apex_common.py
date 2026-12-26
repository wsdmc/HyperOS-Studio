"""Path isolation and current-input checks for the independent audio APEX build."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import stat
import sys

LINUX_ROOT = Path("/root/op13-log-repairs-20261108/coordinator/audio-apex")


def no_links(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    for parent in reversed((path, *path.parents)):
        try:
            mode = parent.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise ValueError("symlink path component rejected: " + str(parent))
        if parent != path and not stat.S_ISDIR(mode):
            raise ValueError("parent component is not a directory: " + str(parent))
    return path


def regular(path: Path) -> Path:
    path = no_links(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected regular input: " + str(path))
    if info.st_nlink != 1:
        raise ValueError("hardlinked input rejected: " + str(path))
    return path


def new_output(path: Path, root: Path = LINUX_ROOT) -> Path:
    path, root = no_links(path), no_links(root)
    if not path.is_relative_to(root) or path == root:
        raise ValueError("output leaves assigned workspace: " + str(path))
    if path.exists() or path.is_symlink():
        raise ValueError("existing output rejected: " + str(path))
    return path


def identity(path: Path):
    info = regular(path).stat()
    return {"device": info.st_dev, "inode": info.st_ino, "links": info.st_nlink,
            "bytes": info.st_size, "mtime_ns": info.st_mtime_ns,
            "ctime_ns": info.st_ctime_ns, "mode": stat.S_IMODE(info.st_mode),
            "uid": info.st_uid, "gid": info.st_gid}


def attributes(path: Path):
    path = regular(path)
    info = path.stat()
    return {"mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid, "gid": info.st_gid,
            "xattrs": {name: os.getxattr(path, name, follow_symlinks=False).hex()
                       for name in sorted(os.listxattr(path, follow_symlinks=False))}}


def msys_path(path: Path) -> str:
    if os.name != "nt":
        return str(path)
    try:
        import win_native_compat
        return win_native_compat.posix_path_for_cygwin(path)
    except ImportError:
        pass
    raw = str(path)
    if raw.startswith("\\\\?\\UNC\\") or raw.startswith("//?/UNC/"):
        raw = "\\\\" + raw[8:]
    elif raw.startswith("\\\\?\\") or raw.startswith("//?/"):
        raw = raw[4:]
    norm = raw.replace("\\", "/")
    m = re.match(r"^([A-Za-z]):(/.*)?$", norm)
    return f"/cygdrive/{m.group(1).lower()}{m.group(2) or ''}" if m else norm


def work_directory(path: Path) -> Path:
    path = no_links(path)
    if os.name not in ("posix", "nt") or path == Path(path.anchor):
        raise ValueError("APEX work requires a dedicated directory")
    # The current storage helper interpolates these paths into debugfs commands.
    if any(char.isspace() or char in '\\"' for char in msys_path(path)):
        raise ValueError("current debugfs workflow requires a work path without whitespace, quotes or backslashes")
    if path.exists() and not path.is_dir():
        raise ValueError("APEX work path is not a directory: " + str(path))
    return path


def load_storage(port: Path):
    source = regular(port / "features/fix_oplus_lhdc/repack_bt_apex.py")
    spec = importlib.util.spec_from_file_location("coordinator_audio_apex_storage", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
