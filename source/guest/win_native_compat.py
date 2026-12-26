"""Pure Windows Native POSIX compatibility layer for HyperOS Studio guest & port.

Provides:
- NTFS per-directory case sensitivity via NtSetInformationFile(FileCaseSensitiveInformation=71)
- Transparent Cygwin !<symlink> (FILE_ATTRIBUTE_SYSTEM 0x04 + UTF-16LE BOM) creation,
  lstat/stat, islink/is_symlink, readlink, scandir/walk, and realpath/resolve
- Windows fcntl module registration (sys.modules['fcntl'] = fcntl_win)
- POSIX os.* shims: chown/lchown/fchown, statvfs, sched_getaffinity, xattr sidecars,
  O_DIRECTORY/O_NOFOLLOW/O_CLOEXEC, ST_RDONLY, and read-only safe unlink/replace
- MSYS2 (/e/...) and Cygwin (/cygdrive/e/...) path conversion helpers
"""
from __future__ import annotations

import base64
import builtins
from collections import namedtuple
import ctypes
import errno
import hashlib
import io
import json
import ntpath
import os
import pathlib
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

import fcntl_win

CYGWIN_SYMLINK_HEADER = b'!<symlink>\xff\xfe'
FILE_ATTRIBUTE_READONLY = 0x00000001
FILE_ATTRIBUTE_SYSTEM = 0x00000004
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_SPARSE_FILE = 0x00000200
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_ATTRIBUTE_COMPRESSED = 0x00000800

_NON_SYMLINK_SUFFIXES = (
    '.smali', '.class', '.java', '.dex', '.jar', '.apk', '.py', '.sh',
    '.json', '.jsonl', '.log', '.png', '.webp', '.jpg', '.ogg', '.wav',
    '.arsc', '.tsv', '.csv', '.md', '.patch', '.diff', '.cil', '.rule',
    '.prop', '.props', '.properties', '.txt', '.cfg', '.conf', '.ini',
    '.pb', '.prof', '.bprof', '.odex', '.art', '.ko', '.o', '.a', '.img',
    '.otf',
)

_DELETE = 0x00010000
_FILE_DELETE_CHILD = 0x0040
_FILE_READ_ATTRIBUTES = 0x0080
_FILE_WRITE_ATTRIBUTES = 0x0100
_FILE_SHARE_ALL = 0x00000007
_OPEN_EXISTING = 3
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_DISPOSITION_INFORMATION_EX_CLASS = 64
_FILE_DISPOSITION_POSIX_DELETE_FLAGS = 0x00000013
_FILE_CASE_SENSITIVE_INFORMATION_CLASS = 71
_MAX_SYMLINK_HOPS = 40

statvfs_result = namedtuple(
    'statvfs_result',
    ('f_bsize', 'f_frsize', 'f_blocks', 'f_bfree', 'f_bavail',
     'f_files', 'f_ffree', 'f_favail', 'f_flag', 'f_namemax'),
)


class _IO_STATUS_BLOCK(ctypes.Structure):
    _fields_ = [
        ('Status', ctypes.c_long),
        ('Information', ctypes.c_size_t),
    ]


class _FILE_CASE_SENSITIVE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('Flags', ctypes.c_ulong),
    ]


class _FILE_DISPOSITION_INFORMATION_EX(ctypes.Structure):
    _fields_ = [
        ('Flags', ctypes.c_ulong),
    ]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ('dwLength', ctypes.c_ulong),
        ('dwMemoryLoad', ctypes.c_ulong),
        ('ullTotalPhys', ctypes.c_ulonglong),
        ('ullAvailPhys', ctypes.c_ulonglong),
        ('ullTotalPageFile', ctypes.c_ulonglong),
        ('ullAvailPageFile', ctypes.c_ulonglong),
        ('ullTotalVirtual', ctypes.c_ulonglong),
        ('ullAvailVirtual', ctypes.c_ulonglong),
        ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
    ]


if os.name == 'nt':
    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _ntdll = ctypes.WinDLL('ntdll')

    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    _kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
    ]
    _kernel32.CreateFileW.restype = ctypes.c_void_p
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_int

    _kernel32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
    _kernel32.GetFileAttributesW.restype = ctypes.c_ulong
    _kernel32.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong]
    _kernel32.SetFileAttributesW.restype = ctypes.c_int

    _kernel32.CopyFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    _kernel32.CopyFileW.restype = ctypes.c_int

    _kernel32.GetDiskFreeSpaceExW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.POINTER(ctypes.c_ulonglong),
    ]
    _kernel32.GetDiskFreeSpaceExW.restype = ctypes.c_int

    _kernel32.GetCompressedFileSizeW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    _kernel32.GetCompressedFileSizeW.restype = ctypes.c_ulong

    _kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
    _kernel32.GlobalMemoryStatusEx.restype = ctypes.c_int

    _ntdll.NtSetInformationFile.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_IO_STATUS_BLOCK),
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
    ]
    _ntdll.NtSetInformationFile.restype = ctypes.c_long

    _ntdll.NtQueryInformationFile.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_IO_STATUS_BLOCK),
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
    ]
    _ntdll.NtQueryInformationFile.restype = ctypes.c_long

    _ORIG_STAT = os.stat
    _ORIG_LSTAT = os.lstat
    _ORIG_SYMLINK = os.symlink
    _ORIG_READLINK = os.readlink
    _ORIG_SCANDIR = os.scandir
    _ORIG_UNLINK = os.unlink
    _ORIG_REPLACE = os.replace
    _ORIG_UTIME = os.utime
    _ORIG_CHMOD = os.chmod
    _ORIG_NTPATH_ISLINK = ntpath.islink
    _ORIG_NTPATH_EXISTS = ntpath.exists
    _ORIG_NTPATH_LEXISTS = ntpath.lexists
    _ORIG_NTPATH_ISFILE = ntpath.isfile
    _ORIG_NTPATH_ISDIR = ntpath.isdir
    _ORIG_NTPATH_REALPATH = ntpath.realpath
    _ORIG_SHUTIL_WHICH = shutil.which
else:
    _kernel32 = None
    _ntdll = None
    _INVALID_HANDLE_VALUE = -1

_INSTALLED = False
_XATTR_WRITTEN = False
_XATTR_CHECKED_DIR: str | None = None
_XATTR_DIR_NONEMPTY = False
_WHICH_CACHE: dict[tuple, str | bytes | None] = {}


def _win_verbatim(path_str: str) -> str:
    if os.name != 'nt':
        return path_str
    if path_str.startswith('\\\\?\\'):
        return path_str
    norm = ntpath.abspath(path_str).replace('/', '\\')
    if norm.startswith('\\\\?\\'):
        return norm
    if norm.startswith('\\\\'):
        return '\\\\?\\UNC\\' + norm[2:]
    return '\\\\?\\' + norm


def _posix_delete_win(path_str: str, is_dir: bool = False) -> None:
    vpath = _win_verbatim(path_str)
    handle = _kernel32.CreateFileW(
        vpath,
        _DELETE,
        _FILE_SHARE_ALL,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle != _INVALID_HANDLE_VALUE and handle is not None:
        try:
            iosb = _IO_STATUS_BLOCK()
            info = _FILE_DISPOSITION_INFORMATION_EX(_FILE_DISPOSITION_POSIX_DELETE_FLAGS)
            status = _ntdll.NtSetInformationFile(
                ctypes.c_void_p(handle),
                ctypes.byref(iosb),
                ctypes.byref(info),
                ctypes.sizeof(info),
                _FILE_DISPOSITION_INFORMATION_EX_CLASS,
            )
            if status >= 0:
                return
        finally:
            _kernel32.CloseHandle(ctypes.c_void_p(handle))
    else:
        err = ctypes.get_last_error()
        if err in (2, 3):
            return

    attrs = _kernel32.GetFileAttributesW(vpath)
    if attrs != 0xFFFFFFFF and (attrs & (FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_SYSTEM)):
        cleared = attrs & ~(FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_SYSTEM)
        _kernel32.SetFileAttributesW(vpath, cleared if cleared else 0x80)
    deadline = time.monotonic() + 0.4
    while True:
        try:
            if is_dir:
                os.rmdir(vpath)
            else:
                _ORIG_UNLINK(vpath)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if getattr(exc, 'winerror', None) in (5, 32, 33, 145) and time.monotonic() < deadline:
                time.sleep(0.025)
                continue
            raise


def fast_rmtree(path, max_workers: int = 12) -> None:
    if os.name != 'nt':
        shutil.rmtree(path)
        return
    root_str = os.fsdecode(os.fspath(path))
    try:
        root_st = _ORIG_LSTAT(root_str)
    except FileNotFoundError:
        return
    root_attrs = getattr(root_st, 'st_file_attributes', 0)
    if stat.S_ISLNK(root_st.st_mode) or (root_attrs & FILE_ATTRIBUTE_REPARSE_POINT):
        _posix_delete_win(root_str, is_dir=bool(root_attrs & FILE_ATTRIBUTE_DIRECTORY))
        return
    if not (root_attrs & FILE_ATTRIBUTE_DIRECTORY):
        _posix_delete_win(root_str, is_dir=False)
        return

    stack = [root_str]
    dirs: list[str] = []
    files: list[str] = []
    dir_reparse: list[str] = []
    while stack:
        cur = stack.pop()
        dirs.append(cur)
        try:
            it = _ORIG_SCANDIR(cur)
        except FileNotFoundError:
            continue
        with it:
            for entry in it:
                try:
                    st = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                attrs = getattr(st, 'st_file_attributes', 0)
                if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
                    if attrs & FILE_ATTRIBUTE_DIRECTORY:
                        dir_reparse.append(entry.path)
                    else:
                        files.append(entry.path)
                elif attrs & FILE_ATTRIBUTE_DIRECTORY:
                    stack.append(entry.path)
                else:
                    files.append(entry.path)

    total_files = len(files)
    if total_files <= 64 or max_workers <= 1:
        for fpath in files:
            _posix_delete_win(fpath, is_dir=False)
    else:
        import concurrent.futures

        workers = min(max_workers, max(1, total_files // 32))
        chunk_size = (total_files + workers - 1) // workers

        def _delete_batch(batch: list[str]) -> None:
            for fpath in batch:
                _posix_delete_win(fpath, is_dir=False)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_delete_batch, files[i:i + chunk_size])
                for i in range(0, total_files, chunk_size)
            ]
            for fut in futures:
                fut.result()

    for rp in dir_reparse:
        _posix_delete_win(rp, is_dir=True)
    for dpath in reversed(dirs):
        _posix_delete_win(dpath, is_dir=True)


def strip_verbatim_prefix(path) -> str:
    raw = os.fsdecode(os.fspath(path))
    if os.name != 'nt':
        return raw
    if raw.startswith('\\\\?\\UNC\\') or raw.startswith('//?/UNC/'):
        return '\\\\' + raw[8:]
    if raw.startswith('\\\\?\\') or raw.startswith('//?/'):
        return raw[4:]
    return raw


def posix_path_for_msys(path) -> str:
    # Bundled MSYS2 runtime has no /etc/fstab, so drives mount under /cygdrive/<drive>
    # (matching Cygwin mkfs.erofs.exe as well).
    return posix_path_for_cygwin(path)


def posix_path_for_cygwin(path) -> str:
    raw = strip_verbatim_prefix(path)
    if os.name != 'nt':
        return raw
    norm = raw.replace('\\', '/')
    match = re.match(r'^([A-Za-z]):(/.*)?$', norm)
    if match:
        drive = match.group(1).lower()
        rest = match.group(2) or ''
        return f'/cygdrive/{drive}{rest}'
    return norm


def total_physical_memory_mib() -> int:
    if os.name != 'nt':
        try:
            text = Path('/proc/meminfo').read_text(encoding='utf-8')
            match = re.search(r'^MemTotal:\s+(\d+)\s+kB', text, re.M)
            if match:
                return int(match.group(1)) // 1024
        except OSError:
            pass
        return 4096
    mem = _MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if _kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        return int(mem.ullTotalPhys // (1024 * 1024))
    return 4096


def is_case_sensitive_dir(path) -> bool:
    if os.name != 'nt':
        return True
    path_str = os.fsdecode(os.fspath(path))
    handle = _kernel32.CreateFileW(
        path_str,
        _FILE_READ_ATTRIBUTES,
        _FILE_SHARE_ALL,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle == _INVALID_HANDLE_VALUE or handle is None:
        return False
    try:
        iosb = _IO_STATUS_BLOCK()
        info = _FILE_CASE_SENSITIVE_INFORMATION(0)
        status = _ntdll.NtQueryInformationFile(
            ctypes.c_void_p(handle),
            ctypes.byref(iosb),
            ctypes.byref(info),
            ctypes.sizeof(info),
            _FILE_CASE_SENSITIVE_INFORMATION_CLASS,
        )
        return status == 0 and bool(info.Flags & 1)
    finally:
        _kernel32.CloseHandle(ctypes.c_void_p(handle))


def enable_case_sensitive_dir(path) -> bool:
    if os.name != 'nt':
        return True
    path_str = strip_verbatim_prefix(path)
    if is_case_sensitive_dir(path_str):
        return True

    def _try_nt_set() -> bool:
        for access in (
            _FILE_READ_ATTRIBUTES | _FILE_WRITE_ATTRIBUTES | _FILE_DELETE_CHILD,
            _FILE_READ_ATTRIBUTES | _FILE_WRITE_ATTRIBUTES,
        ):
            handle = _kernel32.CreateFileW(
                path_str,
                access,
                _FILE_SHARE_ALL,
                None,
                _OPEN_EXISTING,
                _FILE_FLAG_BACKUP_SEMANTICS,
                None,
            )
            if handle == _INVALID_HANDLE_VALUE or handle is None:
                continue
            try:
                iosb = _IO_STATUS_BLOCK()
                info = _FILE_CASE_SENSITIVE_INFORMATION(1)
                status = _ntdll.NtSetInformationFile(
                    ctypes.c_void_p(handle),
                    ctypes.byref(iosb),
                    ctypes.byref(info),
                    ctypes.sizeof(info),
                    _FILE_CASE_SENSITIVE_INFORMATION_CLASS,
                )
                if status == 0 and is_case_sensitive_dir(path_str):
                    return True
            finally:
                _kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False

    if _try_nt_set():
        return True

    user = os.environ.get('USERNAME', '').strip()
    icacls = r'C:\Windows\System32\icacls.exe'
    if user and _ORIG_NTPATH_ISFILE(icacls):
        import subprocess
        subprocess.run(
            [icacls, path_str, '/grant', f'{user}:(OI)(CI)F', '/Q'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if _try_nt_set():
            return True
    return False


def allocated_bytes(path, stat_info=None) -> int:
    if os.name != 'nt':
        info = stat_info if stat_info is not None else os.lstat(path)
        return int(info.st_blocks) * 512
    info = stat_info if stat_info is not None else _compat_lstat(path)
    if stat.S_ISDIR(info.st_mode):
        return 0
    path_str = os.fsdecode(os.fspath(path))
    high = ctypes.c_ulong(0)
    ctypes.set_last_error(0)
    low = _kernel32.GetCompressedFileSizeW(path_str, ctypes.byref(high))
    if low != 0xFFFFFFFF or ctypes.get_last_error() == 0:
        return int((high.value << 32) | low)
    size = int(info.st_size)
    return ((size + 4095) & ~4095) if size > 0 else 0


def fast_tree_usage(root) -> dict:
    result = {'logical_bytes': 0, 'allocated_bytes': 0, 'inodes': 0}
    root_str = os.fsdecode(os.fspath(root))
    if not _ORIG_NTPATH_EXISTS(root_str):
        return result
    result['inodes'] = 1
    stack = [root_str]
    special_mask = FILE_ATTRIBUTE_SPARSE_FILE | FILE_ATTRIBUTE_COMPRESSED
    while stack:
        cur = stack.pop()
        try:
            it = _ORIG_SCANDIR(cur)
        except OSError:
            continue
        with it:
            for entry in it:
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                result['inodes'] += 1
                if is_dir:
                    stack.append(entry.path)
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                sz = int(st.st_size)
                attrs = getattr(st, 'st_file_attributes', 0)
                if attrs & FILE_ATTRIBUTE_SYSTEM and 16 <= sz <= 65548 and not (sz & 1):
                    target = _read_cygwin_symlink_from_stat(entry.path, st)
                    if target is not None:
                        result['logical_bytes'] += len(target.encode('utf-8', errors='surrogateescape'))
                        result['allocated_bytes'] += (sz + 4095) & ~4095
                        continue
                result['logical_bytes'] += sz
                if attrs & special_mask:
                    result['allocated_bytes'] += allocated_bytes(entry.path, st)
                elif sz > 0:
                    result['allocated_bytes'] += (sz + 4095) & ~4095
    return result


def _read_cygwin_symlink_from_stat(path_str: str, raw_st: os.stat_result, *, require_system: bool = True) -> str | None:
    mode = raw_st.st_mode
    if stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
        return None
    size = raw_st.st_size
    if size < 16 or size > 65548 or (size & 1):
        return None
    attrs = getattr(raw_st, 'st_file_attributes', 0)
    if not (attrs & FILE_ATTRIBUTE_SYSTEM):
        if require_system or size >= 4096 or path_str.endswith(_NON_SYMLINK_SUFFIXES):
            return None
    try:
        with io.FileIO(path_str, 'r') as handle:
            header = handle.read(12)
            if header != CYGWIN_SYMLINK_HEADER:
                return None
            payload = handle.read(65540)
    except OSError:
        return None
    if len(payload) < 2 or len(payload) % 2 != 0:
        return None
    try:
        decoded = payload.decode('utf-16-le')
    except UnicodeDecodeError:
        return None
    if not decoded.endswith('\x00'):
        return None
    target = decoded[:-1]
    if not target or '\x00' in target:
        return None
    return target


def read_cygwin_symlink(path, *, require_system: bool = True) -> str | None:
    if os.name != 'nt':
        return None
    path_str = os.fsdecode(os.fspath(path))
    try:
        raw_st = _ORIG_LSTAT(path_str)
    except OSError:
        return None
    return _read_cygwin_symlink_from_stat(path_str, raw_st, require_system=require_system)


def write_cygwin_symlink(dst, target: str) -> None:
    if not target or '\x00' in target or len(target.encode('utf-16-le')) > 65534:
        raise ValueError('Invalid symlink target')
    dst_str = os.fsdecode(os.fspath(dst))
    data = CYGWIN_SYMLINK_HEADER + target.encode('utf-16-le') + b'\x00\x00'
    with io.FileIO(dst_str, 'x') as handle:
        handle.write(data)
    if not _kernel32.SetFileAttributesW(dst_str, FILE_ATTRIBUTE_SYSTEM):
        err = ctypes.get_last_error()
        try:
            _ORIG_UNLINK(dst_str)
        except OSError:
            pass
        raise OSError(errno.EIO, f'SetFileAttributesW(SYSTEM) failed (WinError {err})', dst_str)


def ensure_cygwin_symlink_attr(path) -> bool:
    if os.name != 'nt':
        return False
    path_str = os.fsdecode(os.fspath(path))
    target = read_cygwin_symlink(path_str, require_system=False)
    if target is None:
        return False
    attrs = _kernel32.GetFileAttributesW(path_str)
    if attrs != 0xFFFFFFFF and not (attrs & FILE_ATTRIBUTE_SYSTEM):
        _kernel32.SetFileAttributesW(path_str, (attrs | FILE_ATTRIBUTE_SYSTEM) & ~FILE_ATTRIBUTE_READONLY)
    return True


def _make_symlink_stat(raw_st: os.stat_result, target: str) -> os.stat_result:
    return os.stat_result(
        (
            stat.S_IFLNK | 0o777,
            raw_st.st_ino,
            raw_st.st_dev,
            raw_st.st_nlink,
            raw_st.st_uid,
            raw_st.st_gid,
            len(target.encode('utf-8', errors='surrogateescape')),
            raw_st.st_atime,
            raw_st.st_mtime,
            raw_st.st_ctime,
        ),
        {
            'st_atime_ns': raw_st.st_atime_ns,
            'st_mtime_ns': raw_st.st_mtime_ns,
            'st_ctime_ns': raw_st.st_ctime_ns,
            'st_file_attributes': getattr(raw_st, 'st_file_attributes', 0),
        },
    )


def _interpret_link_target(base_dir: str, target: str, *, strict_rooted: bool) -> str:
    cyg = re.match(r'^/cygdrive/([A-Za-z])(/.*)?$', target)
    if cyg:
        drive = cyg.group(1).upper()
        rest = (cyg.group(2) or '\\').replace('/', '\\')
        return f'{drive}:{rest}'
    if target.startswith('/') and not target.startswith('//'):
        if strict_rooted:
            raise FileNotFoundError(errno.ENOENT, 'No such file or directory (POSIX rooted symlink)', target)
        drive, _ = ntpath.splitdrive(ntpath.abspath(base_dir))
        anchor = (drive or 'C:') + '\\'
        return ntpath.normpath(anchor + target.lstrip('/').replace('/', '\\'))
    win_target = target.replace('/', '\\')
    if ntpath.isabs(win_target):
        return ntpath.normpath(win_target)
    return ntpath.normpath(ntpath.join(base_dir, win_target))


def _resolve_cygwin_chain(path_str: str, *, follow_leaf: bool, strict_rooted: bool) -> str:
    cur = path_str if ntpath.isabs(path_str) else ntpath.join(os.getcwd(), path_str)
    hops = 0
    while True:
        drive, tail = ntpath.splitdrive(cur)
        parts = [p for p in re.split(r'[\\/]+', tail) if p and p != '.']
        built = (drive + '\\') if drive else '\\'
        restarted = False
        for idx, part in enumerate(parts):
            is_last = idx == len(parts) - 1
            if part == '..':
                built = ntpath.dirname(built.rstrip('\\')) or (drive + '\\')
                continue
            candidate = ntpath.join(built, part)
            if is_last and not follow_leaf:
                built = candidate
                continue
            try:
                raw_st = _ORIG_LSTAT(candidate)
            except OSError:
                built = ntpath.join(candidate, *parts[idx + 1:]) if not is_last else candidate
                break
            link_target = _read_cygwin_symlink_from_stat(candidate, raw_st)
            if link_target is None and stat.S_ISLNK(raw_st.st_mode):
                try:
                    link_target = _ORIG_READLINK(candidate)
                except OSError:
                    link_target = None
            if link_target is not None:
                hops += 1
                if hops > _MAX_SYMLINK_HOPS:
                    raise OSError(errno.ELOOP, 'Too many levels of symbolic links', path_str)
                next_base = _interpret_link_target(ntpath.dirname(candidate), link_target, strict_rooted=strict_rooted)
                remainder = parts[idx + 1:]
                cur = ntpath.join(next_base, *remainder) if remainder else next_base
                restarted = True
                break
            built = candidate
        if not restarted:
            return built


def _compat_lstat(path, *, dir_fd=None):
    if dir_fd is not None or isinstance(path, int):
        return _ORIG_LSTAT(path, dir_fd=dir_fd) if dir_fd is not None else _ORIG_STAT(path)
    path_str = os.fsdecode(os.fspath(path))
    try:
        raw_st = _ORIG_LSTAT(path_str)
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            expanded = _resolve_cygwin_chain(path_str, follow_leaf=False, strict_rooted=True)
            if expanded != path_str:
                raw_st = _ORIG_LSTAT(expanded)
                target = _read_cygwin_symlink_from_stat(expanded, raw_st)
                return _make_symlink_stat(raw_st, target) if target is not None else raw_st
        raise
    target = _read_cygwin_symlink_from_stat(path_str, raw_st)
    if target is not None:
        return _make_symlink_stat(raw_st, target)
    return raw_st


def _compat_stat(path, *, dir_fd=None, follow_symlinks=True):
    if isinstance(path, int) or dir_fd is not None:
        return _ORIG_STAT(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
    if not follow_symlinks:
        return _compat_lstat(path)
    path_str = os.fsdecode(os.fspath(path))
    try:
        raw_st = _ORIG_LSTAT(path_str)
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            resolved = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=True)
            return _ORIG_STAT(resolved, follow_symlinks=True)
        raise
    target = _read_cygwin_symlink_from_stat(path_str, raw_st)
    if target is None:
        if stat.S_ISLNK(raw_st.st_mode):
            return _ORIG_STAT(path_str, follow_symlinks=True)
        return raw_st
    resolved = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=True)
    return _ORIG_STAT(resolved, follow_symlinks=True)


def _compat_symlink(src, dst, target_is_directory=False, *, dir_fd=None):
    del target_is_directory
    if dir_fd is not None:
        return _ORIG_SYMLINK(src, dst, dir_fd=dir_fd)
    src_str = os.fsdecode(os.fspath(src))
    dst_str = os.fsdecode(os.fspath(dst))
    try:
        write_cygwin_symlink(dst_str, src_str)
        return
    except PermissionError:
        try:
            _ORIG_LSTAT(dst_str)
        except OSError:
            pass
        else:
            raise FileExistsError(errno.EEXIST, 'File exists', dst_str) from None
        raise
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267) or exc.errno in (errno.ENOENT, errno.ENOTDIR):
            parent = ntpath.dirname(dst_str)
            need_resolve = False
            if parent:
                try:
                    pst = _ORIG_LSTAT(parent)
                    if not stat.S_ISDIR(pst.st_mode):
                        need_resolve = True
                except OSError:
                    need_resolve = True
            if need_resolve:
                expanded_dst = _resolve_cygwin_chain(dst_str, follow_leaf=False, strict_rooted=True)
                if expanded_dst != dst_str:
                    try:
                        _ORIG_LSTAT(expanded_dst)
                    except FileNotFoundError:
                        pass
                    else:
                        raise FileExistsError(errno.EEXIST, 'File exists', dst_str) from None
                    write_cygwin_symlink(expanded_dst, src_str)
                    return
        raise


def _compat_readlink(path, *, dir_fd=None):
    if dir_fd is not None:
        return _ORIG_READLINK(path, dir_fd=dir_fd)
    raw = os.fspath(path)
    is_bytes = isinstance(raw, bytes)
    path_str = os.fsdecode(raw)
    try:
        raw_st = _ORIG_LSTAT(path_str)
        target_path = path_str
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            expanded = _resolve_cygwin_chain(path_str, follow_leaf=False, strict_rooted=True)
            if expanded != path_str:
                raw_st = _ORIG_LSTAT(expanded)
                target_path = expanded
            else:
                raise
        else:
            raise
    target = _read_cygwin_symlink_from_stat(target_path, raw_st)
    if target is not None:
        return os.fsencode(target) if is_bytes else target
    res = _ORIG_READLINK(target_path)
    if is_bytes and isinstance(res, str):
        return os.fsencode(res)
    return res


def _compat_islink(path) -> bool:
    try:
        return stat.S_ISLNK(_compat_lstat(path).st_mode)
    except (OSError, ValueError):
        return False


def _compat_lexists(path) -> bool:
    try:
        _compat_lstat(path)
        return True
    except (OSError, ValueError):
        return False


def _compat_exists(path) -> bool:
    if isinstance(path, int):
        return _ORIG_NTPATH_EXISTS(path)
    try:
        _compat_stat(path, follow_symlinks=True)
        return True
    except (OSError, ValueError):
        return False


def _compat_isfile(path) -> bool:
    try:
        return stat.S_ISREG(_compat_stat(path, follow_symlinks=True).st_mode)
    except (OSError, ValueError):
        return False


def _compat_isdir(path) -> bool:
    try:
        return stat.S_ISDIR(_compat_stat(path, follow_symlinks=True).st_mode)
    except (OSError, ValueError):
        return False


def _compat_realpath(path, *, strict=False):
    raw = os.fspath(path)
    is_bytes = isinstance(raw, bytes)
    path_str = os.fsdecode(raw)
    if '\x00' in path_str:
        if strict:
            raise OSError(errno.EINVAL, 'embedded null character in path', path_str)
        return raw
    norm = ntpath.normpath(path_str if ntpath.isabs(path_str) else ntpath.join(os.getcwd(), path_str))
    try:
        raw_st = _ORIG_LSTAT(norm)
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            expanded = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=strict)
            res = _ORIG_NTPATH_REALPATH(expanded, strict=strict)
            return os.fsencode(res) if is_bytes else res
        res = _ORIG_NTPATH_REALPATH(path_str, strict=strict)
        return os.fsencode(res) if is_bytes else res
    if _read_cygwin_symlink_from_stat(norm, raw_st) is None and not stat.S_ISLNK(raw_st.st_mode):
        res = _ORIG_NTPATH_REALPATH(path_str, strict=strict)
        return os.fsencode(res) if is_bytes else res
    expanded = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=strict)
    res = _ORIG_NTPATH_REALPATH(expanded, strict=strict)
    return os.fsencode(res) if is_bytes else res


class _CygwinSymlinkDirEntry:
    __slots__ = ('_entry', '_target')

    def __init__(self, entry, target: str):
        self._entry = entry
        self._target = target

    @property
    def name(self):
        return self._entry.name

    @property
    def path(self):
        return self._entry.path

    def inode(self):
        return self._entry.inode()

    def is_symlink(self) -> bool:
        return True

    def is_dir(self, *, follow_symlinks=True) -> bool:
        if not follow_symlinks:
            return False
        return _compat_isdir(self._entry.path)

    def is_file(self, *, follow_symlinks=True) -> bool:
        if not follow_symlinks:
            return False
        return _compat_isfile(self._entry.path)

    def is_junction(self) -> bool:
        return False

    def stat(self, *, follow_symlinks=True):
        if follow_symlinks:
            return _compat_stat(self._entry.path, follow_symlinks=True)
        return _compat_lstat(self._entry.path)

    def __fspath__(self):
        return self._entry.__fspath__()

    def __repr__(self):
        return f'<DirEntry {self.name!r}>'


class _RegularDirEntry:
    __slots__ = ('_entry',)

    def __init__(self, entry):
        self._entry = entry

    @property
    def name(self):
        return self._entry.name

    @property
    def path(self):
        return self._entry.path

    def inode(self):
        return self._entry.inode()

    def is_symlink(self) -> bool:
        return self._entry.is_symlink()

    def is_dir(self, *, follow_symlinks=True) -> bool:
        if follow_symlinks and self._entry.is_symlink():
            return _compat_isdir(self._entry.path)
        return self._entry.is_dir(follow_symlinks=follow_symlinks)

    def is_file(self, *, follow_symlinks=True) -> bool:
        if follow_symlinks and self._entry.is_symlink():
            return _compat_isfile(self._entry.path)
        return self._entry.is_file(follow_symlinks=follow_symlinks)

    def is_junction(self) -> bool:
        return self._entry.is_junction()

    def stat(self, *, follow_symlinks=True):
        if follow_symlinks:
            return _compat_stat(self._entry.path, follow_symlinks=True)
        return _compat_lstat(self._entry.path)

    def __fspath__(self):
        return self._entry.__fspath__()

    def __repr__(self):
        return repr(self._entry)


class _CompatScandirIterator:
    __slots__ = ('_it',)

    def __init__(self, it):
        self._it = it

    def __iter__(self):
        return self

    def __next__(self):
        entry = next(self._it)
        try:
            raw_st = entry.stat(follow_symlinks=False)
            attrs = raw_st.st_file_attributes
            if not (attrs & 0x404):
                return entry
            if (attrs & FILE_ATTRIBUTE_SYSTEM) and not (attrs & FILE_ATTRIBUTE_DIRECTORY):
                sz = raw_st.st_size
                if 16 <= sz <= 65548 and not (sz & 1):
                    target = _read_cygwin_symlink_from_stat(os.fsdecode(entry.path), raw_st)
                    if target is not None:
                        return _CygwinSymlinkDirEntry(entry, target)
        except OSError:
            pass
        return _RegularDirEntry(entry)

    def close(self):
        self._it.close()

    def __enter__(self):
        self._it.__enter__()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return self._it.__exit__(exc_type, exc_val, exc_tb)


def _compat_scandir(path='.'):
    if isinstance(path, int):
        return _CompatScandirIterator(_ORIG_SCANDIR(path))
    raw = os.fspath(path)
    try:
        return _CompatScandirIterator(_ORIG_SCANDIR(raw))
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            path_str = os.fsdecode(raw)
            expanded = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=True)
            if expanded != path_str:
                arg = os.fsencode(expanded) if isinstance(raw, bytes) else expanded
                return _CompatScandirIterator(_ORIG_SCANDIR(arg))
        raise


def _clear_readonly_if_needed(path_str: str) -> None:
    attrs = _kernel32.GetFileAttributesW(path_str)
    if attrs != 0xFFFFFFFF and (attrs & FILE_ATTRIBUTE_READONLY):
        _kernel32.SetFileAttributesW(path_str, attrs & ~FILE_ATTRIBUTE_READONLY)


def _compat_unlink(path, *, dir_fd=None):
    if dir_fd is not None:
        return _ORIG_UNLINK(path, dir_fd=dir_fd)
    path_str = os.fsdecode(os.fspath(path))
    target = path_str
    try:
        _ORIG_UNLINK(target)
    except PermissionError:
        _clear_readonly_if_needed(target)
        _ORIG_UNLINK(target)
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            expanded = _resolve_cygwin_chain(path_str, follow_leaf=False, strict_rooted=True)
            if expanded != path_str:
                target = expanded
                try:
                    _ORIG_UNLINK(target)
                except PermissionError:
                    _clear_readonly_if_needed(target)
                    _ORIG_UNLINK(target)
            else:
                raise
        else:
            raise
    _drop_all_xattrs(target)


def _compat_replace(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
    if src_dir_fd is not None or dst_dir_fd is not None:
        return _ORIG_REPLACE(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
    src_str = os.fsdecode(os.fspath(src))
    dst_str = os.fsdecode(os.fspath(dst))
    try:
        _ORIG_REPLACE(src_str, dst_str)
        return
    except PermissionError:
        _clear_readonly_if_needed(dst_str)
        _ORIG_REPLACE(src_str, dst_str)
        return
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            src_res = _resolve_cygwin_chain(src_str, follow_leaf=False, strict_rooted=True)
            dst_res = _resolve_cygwin_chain(dst_str, follow_leaf=False, strict_rooted=True)
            if src_res != src_str or dst_res != dst_str:
                try:
                    _ORIG_REPLACE(src_res, dst_res)
                except PermissionError:
                    _clear_readonly_if_needed(dst_res)
                    _ORIG_REPLACE(src_res, dst_res)
                return
        raise


def _compat_chown(path, uid: int, gid: int, *, dir_fd=None, follow_symlinks=True):
    del uid, gid
    if isinstance(path, int):
        os.fstat(path)
    elif dir_fd is not None:
        _ORIG_STAT(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
    elif follow_symlinks:
        _compat_stat(path, follow_symlinks=True)
    else:
        _compat_lstat(path)


def _compat_lchown(path, uid: int, gid: int):
    _compat_chown(path, uid, gid, follow_symlinks=False)


def _compat_fchown(fd: int, uid: int, gid: int):
    del uid, gid
    os.fstat(fd)


def _compat_statvfs(path) -> statvfs_result:
    if isinstance(path, int):
        target = os.getcwd()
    else:
        raw = os.fsdecode(os.fspath(path))
        if raw in ('/', '\\'):
            target = os.path.splitdrive(os.getcwd())[0] + '\\'
        else:
            target = ntpath.abspath(raw)
    while target and not _ORIG_NTPATH_ISDIR(target):
        parent = ntpath.dirname(target)
        if parent == target:
            break
        target = parent
    free_avail = ctypes.c_ulonglong(0)
    total_bytes = ctypes.c_ulonglong(0)
    total_free = ctypes.c_ulonglong(0)
    if not _kernel32.GetDiskFreeSpaceExW(
        target,
        ctypes.byref(free_avail),
        ctypes.byref(total_bytes),
        ctypes.byref(total_free),
    ):
        err = ctypes.get_last_error()
        raise OSError(errno.ENOENT, f'GetDiskFreeSpaceExW failed (WinError {err})', target)
    bsize = 4096
    return statvfs_result(
        f_bsize=bsize,
        f_frsize=bsize,
        f_blocks=int(total_bytes.value // bsize),
        f_bfree=int(total_free.value // bsize),
        f_bavail=int(free_avail.value // bsize),
        f_files=0,
        f_ffree=0,
        f_favail=0,
        f_flag=0,
        f_namemax=255,
    )


def _compat_sched_getaffinity(pid: int) -> set[int]:
    del pid
    try:
        count = int(os.environ.get('OP13_CPUS') or os.cpu_count() or 4)
    except ValueError:
        count = os.cpu_count() or 4
    return set(range(max(1, count)))


def _xattr_store_path_no_create() -> Path:
    explicit = os.environ.get('OP13_XATTR_DIR')
    if explicit:
        return Path(explicit)
    if os.environ.get('XDG_STATE_HOME'):
        return Path(os.environ['XDG_STATE_HOME']) / 'op13-xattrs'
    base_tmp = os.environ.get('TMPDIR') or os.environ.get('TEMP') or tempfile.gettempdir()
    return Path(base_tmp) / 'op13-xattrs'


def _xattr_store_dir() -> Path:
    root = _xattr_store_path_no_create()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _xattr_target_key(path, *, follow_symlinks: bool) -> str:
    if isinstance(path, int):
        os.fstat(path)
        return f'fd:{path}'
    if follow_symlinks:
        _compat_stat(path, follow_symlinks=True)
        resolved = _compat_realpath(path, strict=True)
    else:
        _compat_lstat(path)
        path_str = os.fsdecode(os.fspath(path))
        resolved = _resolve_cygwin_chain(path_str, follow_leaf=False, strict_rooted=True)
    return ntpath.normcase(ntpath.abspath(os.fsdecode(resolved)))


def _xattr_shard_path(norm_key: str) -> tuple[Path, Path]:
    store = _xattr_store_dir()
    digest = hashlib.sha256(norm_key.encode('utf-8', errors='surrogateescape')).hexdigest()[:16]
    return store / f'{digest}.json', store / '.xattr.lock'


def _with_xattr_shard(norm_key: str, mutator: bool, callback):
    shard_path, lock_path = _xattr_shard_path(norm_key)
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    try:
        fcntl_win.flock(lock_fd, fcntl_win.LOCK_EX if mutator else fcntl_win.LOCK_SH)
        data = {}
        if _ORIG_NTPATH_ISFILE(str(shard_path)):
            try:
                with io.FileIO(str(shard_path), 'r') as stream:
                    raw = stream.read().decode('utf-8')
                data = json.loads(raw) if raw.strip() else {}
            except (OSError, ValueError):
                data = {}
        result, changed = callback(data)
        if mutator and changed:
            fd, tmp_name = tempfile.mkstemp(prefix='.xattr-', dir=str(shard_path.parent))
            try:
                payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
                with os.fdopen(fd, 'wb') as out:
                    out.write(payload)
                _ORIG_REPLACE(tmp_name, str(shard_path))
            finally:
                if _ORIG_NTPATH_EXISTS(tmp_name):
                    try:
                        _ORIG_UNLINK(tmp_name)
                    except OSError:
                        pass
        return result
    finally:
        try:
            fcntl_win.flock(lock_fd, fcntl_win.LOCK_UN)
        finally:
            os.close(lock_fd)


def _drop_all_xattrs(path_str: str) -> None:
    global _XATTR_CHECKED_DIR, _XATTR_DIR_NONEMPTY
    try:
        store = _xattr_store_path_no_create()
        store_str = str(store)
        if not _XATTR_WRITTEN:
            if _XATTR_CHECKED_DIR != store_str:
                _XATTR_CHECKED_DIR = store_str
                has_shards = False
                if _ORIG_NTPATH_ISDIR(store_str):
                    try:
                        with _ORIG_SCANDIR(store_str) as it:
                            for entry in it:
                                if entry.name.endswith('.json'):
                                    has_shards = True
                                    break
                    except OSError:
                        pass
                _XATTR_DIR_NONEMPTY = has_shards
            if not _XATTR_DIR_NONEMPTY:
                return
        elif not _ORIG_NTPATH_ISDIR(store_str):
            return
        norm_store = ntpath.normcase(ntpath.abspath(store_str))
        norm_key = ntpath.normcase(ntpath.abspath(path_str))
        if norm_key == norm_store or norm_key.startswith(norm_store + '\\'):
            return
        digest = hashlib.sha256(norm_key.encode('utf-8', errors='surrogateescape')).hexdigest()[:16]
        shard = store / f'{digest}.json'
        if not _ORIG_NTPATH_ISFILE(str(shard)):
            return
        def _remove(data: dict):
            if norm_key in data:
                del data[norm_key]
                return None, True
            return None, False
        _with_xattr_shard(norm_key, True, _remove)
    except OSError:
        pass


def _compat_getxattr(path, attribute, *, follow_symlinks=True) -> bytes:
    attr_name = os.fsdecode(attribute)
    norm_key = _xattr_target_key(path, follow_symlinks=follow_symlinks)
    enodata = getattr(errno, 'ENODATA', 61)

    def _read(data: dict):
        bucket = data.get(norm_key, {})
        if attr_name not in bucket:
            raise OSError(enodata, 'No data available', os.fspath(path))
        return base64.b64decode(bucket[attr_name]), False

    return _with_xattr_shard(norm_key, False, _read)


def _compat_setxattr(path, attribute, value: bytes, flags: int = 0, *, follow_symlinks=True) -> None:
    global _XATTR_WRITTEN
    attr_name = os.fsdecode(attribute)
    raw_bytes = bytes(value)
    norm_key = _xattr_target_key(path, follow_symlinks=follow_symlinks)
    enodata = getattr(errno, 'ENODATA', 61)

    def _write(data: dict):
        bucket = data.setdefault(norm_key, {})
        if flags == 1 and attr_name in bucket:  # XATTR_CREATE
            raise FileExistsError(errno.EEXIST, 'Attribute already exists', attr_name)
        if flags == 2 and attr_name not in bucket:  # XATTR_REPLACE
            raise OSError(enodata, 'No data available', attr_name)
        bucket[attr_name] = base64.b64encode(raw_bytes).decode('ascii')
        return None, True

    _with_xattr_shard(norm_key, True, _write)
    _XATTR_WRITTEN = True


def _compat_listxattr(path=None, *, follow_symlinks=True) -> list[str]:
    target = '.' if path is None else path
    norm_key = _xattr_target_key(target, follow_symlinks=follow_symlinks)

    def _list(data: dict):
        return sorted(data.get(norm_key, {}).keys()), False

    return _with_xattr_shard(norm_key, False, _list)


def _compat_removexattr(path, attribute, *, follow_symlinks=True) -> None:
    attr_name = os.fsdecode(attribute)
    norm_key = _xattr_target_key(path, follow_symlinks=follow_symlinks)
    enodata = getattr(errno, 'ENODATA', 61)

    def _delete(data: dict):
        bucket = data.get(norm_key, {})
        if attr_name not in bucket:
            raise OSError(enodata, 'No data available', os.fspath(path))
        del bucket[attr_name]
        if not bucket:
            data.pop(norm_key, None)
        return None, True

    _with_xattr_shard(norm_key, True, _delete)


def _compat_utime(path, times=None, *, ns=None, dir_fd=None, follow_symlinks=True):
    if dir_fd is not None:
        return _ORIG_UTIME(path, times, ns=ns, dir_fd=dir_fd) if ns is not None else _ORIG_UTIME(path, times, dir_fd=dir_fd)
    if isinstance(path, int):
        return _ORIG_UTIME(path, ns=ns) if ns is not None else _ORIG_UTIME(path, times)
    path_str = os.fsdecode(os.fspath(path))
    target = path_str
    try:
        raw_st = _ORIG_LSTAT(path_str)
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            resolved = _resolve_cygwin_chain(path_str, follow_leaf=follow_symlinks, strict_rooted=True)
            if resolved != path_str:
                target = resolved
                raw_st = _ORIG_LSTAT(target)
            else:
                raise
        else:
            raise
    if follow_symlinks:
        if (getattr(raw_st, 'st_file_attributes', 0) & FILE_ATTRIBUTE_SYSTEM) and _read_cygwin_symlink_from_stat(target, raw_st) is not None:
            target = _resolve_cygwin_chain(target, follow_leaf=True, strict_rooted=True)
    else:
        if stat.S_ISLNK(raw_st.st_mode):
            return None
    if ns is not None:
        return _ORIG_UTIME(target, ns=ns)
    return _ORIG_UTIME(target, times)


def _compat_chmod(path, mode, *, dir_fd=None, follow_symlinks=True):
    if dir_fd is not None:
        return _ORIG_CHMOD(path, mode, dir_fd=dir_fd)
    if isinstance(path, int):
        return _ORIG_CHMOD(path, mode)
    path_str = os.fsdecode(os.fspath(path))
    target = path_str
    try:
        raw_st = _ORIG_LSTAT(path_str)
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (3, 267):
            resolved = _resolve_cygwin_chain(path_str, follow_leaf=follow_symlinks, strict_rooted=True)
            if resolved != path_str:
                target = resolved
                raw_st = _ORIG_LSTAT(target)
            else:
                raise
        else:
            raise
    if (getattr(raw_st, 'st_file_attributes', 0) & FILE_ATTRIBUTE_SYSTEM) and _read_cygwin_symlink_from_stat(target, raw_st) is not None:
        if not follow_symlinks:
            return None
        target = _resolve_cygwin_chain(target, follow_leaf=True, strict_rooted=True)
        if read_cygwin_symlink(target) is not None:
            return None
    elif not follow_symlinks and stat.S_ISLNK(raw_st.st_mode):
        return None
    return _ORIG_CHMOD(target, mode)


_ORIG_OPEN = io.open
_ORIG_TEXT_ENCODING = getattr(io, 'text_encoding', None)


def _compat_which(cmd, mode=os.F_OK | os.X_OK, path=None):
    cmd_key = os.fspath(cmd)
    eff_path = os.fspath(path) if path is not None else os.environ.get('PATH', '')
    cacheable = not ntpath.dirname(os.fsdecode(cmd_key))
    cache_key = (cmd_key, mode, eff_path) if cacheable else None
    if cache_key is not None and cache_key in _WHICH_CACHE:
        return _WHICH_CACHE[cache_key]
    found = _ORIG_SHUTIL_WHICH(cmd, mode=mode, path=path)
    result = found
    if found is not None and os.name == 'nt':
        try:
            found_str = os.fsdecode(found)
            if not _compat_islink(found_str):
                real = strip_verbatim_prefix(_ORIG_NTPATH_REALPATH(found_str))
                if real and real.lower() == ntpath.abspath(found_str).lower():
                    result = os.fsencode(real) if isinstance(found, bytes) else real
        except OSError:
            pass
    if cache_key is not None:
        if len(_WHICH_CACHE) >= 1024:
            _WHICH_CACHE.clear()
        _WHICH_CACHE[cache_key] = result
    return result


def _compat_windows_str_normcase(self):
    try:
        return self._str_normcase_cached
    except AttributeError:
        s = str(self)
        if len(s) >= 2 and s[1] == ':' and s[0].isalpha():
            s = s[0].lower() + s[1:]
        self._str_normcase_cached = s
        return s


def _compat_text_encoding(encoding, _stacklevel=2):
    if encoding is None:
        return 'utf-8'
    if _ORIG_TEXT_ENCODING is not None:
        return _ORIG_TEXT_ENCODING(encoding, _stacklevel)
    return encoding


def _compat_open(file, mode='r', buffering=-1, encoding=None, errors=None,
                 newline=None, closefd=True, opener=None):
    if 'b' not in mode:
        if encoding is None:
            encoding = 'utf-8'
        if newline is None and any(ch in mode for ch in ('w', 'a', 'x', '+')):
            newline = '\n'
    if not isinstance(file, int) and opener is None:
        try:
            raw_fspath = os.fspath(file)
        except TypeError:
            raw_fspath = None
        if raw_fspath is not None:
            path_str = os.fsdecode(raw_fspath)
            if path_str.endswith(_NON_SYMLINK_SUFFIXES):
                try:
                    return _ORIG_OPEN(file, mode, buffering, encoding, errors, newline, closefd, opener)
                except OSError as exc:
                    if getattr(exc, 'winerror', None) in (3, 267) or exc.errno in (errno.ENOENT, errno.ENOTDIR):
                        parent = ntpath.dirname(path_str)
                        need_resolve = False
                        if parent:
                            try:
                                pst = _ORIG_LSTAT(parent)
                                if not stat.S_ISDIR(pst.st_mode):
                                    need_resolve = True
                            except OSError:
                                need_resolve = True
                        if need_resolve:
                            resolved = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=True)
                            if resolved != path_str:
                                target = os.fsencode(resolved) if isinstance(raw_fspath, bytes) else resolved
                                return _ORIG_OPEN(target, mode, buffering, encoding, errors, newline, closefd, opener)
                    raise
            try:
                raw_st = _ORIG_LSTAT(path_str)
            except OSError as exc:
                if getattr(exc, 'winerror', None) in (3, 267):
                    resolved = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=True)
                    file = os.fsencode(resolved) if isinstance(raw_fspath, bytes) else resolved
            else:
                if (getattr(raw_st, 'st_file_attributes', 0) & FILE_ATTRIBUTE_SYSTEM) and _read_cygwin_symlink_from_stat(path_str, raw_st) is not None:
                    if 'x' in mode:
                        raise FileExistsError(errno.EEXIST, 'File exists', path_str)
                    resolved = _resolve_cygwin_chain(path_str, follow_leaf=True, strict_rooted=True)
                    file = os.fsencode(resolved) if isinstance(raw_fspath, bytes) else resolved
    return _ORIG_OPEN(file, mode, buffering, encoding, errors, newline, closefd, opener)


def install() -> None:
    global _INSTALLED
    if _INSTALLED or os.name != 'nt':
        return
    _INSTALLED = True

    os.environ.setdefault('PYTHONUTF8', '1')
    os.environ.setdefault('PYTHONIOENCODING', 'utf-8')
    for _stream in (sys.stdout, sys.stderr):
        if _stream is not None and hasattr(_stream, 'reconfigure'):
            try:
                _stream.reconfigure(encoding='utf-8', newline='\n')
            except Exception:
                pass
    builtins.open = _compat_open  # type: ignore[assignment]
    io.open = _compat_open  # type: ignore[assignment]
    if _ORIG_TEXT_ENCODING is not None:
        io.text_encoding = _compat_text_encoding  # type: ignore[assignment]
    pathlib.PureWindowsPath._str_normcase = property(_compat_windows_str_normcase)  # type: ignore[assignment]

    if 'fcntl' not in sys.modules:
        sys.modules['fcntl'] = fcntl_win

    for flag_name in ('O_DIRECTORY', 'O_NOFOLLOW', 'O_CLOEXEC'):
        if not hasattr(os, flag_name):
            setattr(os, flag_name, 0)
    if not hasattr(os, 'ST_RDONLY'):
        os.ST_RDONLY = 1  # type: ignore[attr-defined]
    if not hasattr(os, 'XATTR_CREATE'):
        os.XATTR_CREATE = 1  # type: ignore[attr-defined]
    if not hasattr(os, 'XATTR_REPLACE'):
        os.XATTR_REPLACE = 2  # type: ignore[attr-defined]

    os.stat = _compat_stat  # type: ignore[assignment]
    os.lstat = _compat_lstat  # type: ignore[assignment]
    os.symlink = _compat_symlink  # type: ignore[assignment]
    os.readlink = _compat_readlink  # type: ignore[assignment]
    os.scandir = _compat_scandir  # type: ignore[assignment]
    os.unlink = _compat_unlink  # type: ignore[assignment]
    os.remove = _compat_unlink  # type: ignore[assignment]
    os.replace = _compat_replace  # type: ignore[assignment]
    os.utime = _compat_utime  # type: ignore[assignment]
    os.chmod = _compat_chmod  # type: ignore[assignment]

    ntpath.islink = _compat_islink  # type: ignore[assignment]
    ntpath.lexists = _compat_lexists  # type: ignore[assignment]
    ntpath.exists = _compat_exists  # type: ignore[assignment]
    ntpath.isfile = _compat_isfile  # type: ignore[assignment]
    ntpath.isdir = _compat_isdir  # type: ignore[assignment]
    ntpath.realpath = _compat_realpath  # type: ignore[assignment]
    shutil.which = _compat_which  # type: ignore[assignment]

    os.chown = _compat_chown  # type: ignore[assignment]
    os.lchown = _compat_lchown  # type: ignore[attr-defined]
    os.fchown = _compat_fchown  # type: ignore[attr-defined]
    os.statvfs = _compat_statvfs  # type: ignore[attr-defined]
    os.sched_getaffinity = _compat_sched_getaffinity  # type: ignore[attr-defined]
    os.getxattr = _compat_getxattr  # type: ignore[attr-defined]
    os.setxattr = _compat_setxattr  # type: ignore[attr-defined]
    os.listxattr = _compat_listxattr  # type: ignore[attr-defined]
    os.removexattr = _compat_removexattr  # type: ignore[attr-defined]


if os.name == 'nt':
    install()
