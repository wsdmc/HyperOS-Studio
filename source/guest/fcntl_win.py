"""Windows advisory file-locking shim compatible with POSIX fcntl.flock/lockf.

Locks 1 byte at high file offset 0x7FFFFFFF_FFFF0000 via Win32 LockFileEx so
ordinary reads, writes, and truncations on bytes 0..size never trigger mandatory
Win32 byte-range lock conflicts on the locked file.
"""
from __future__ import annotations

import ctypes
import errno
import msvcrt
import os
import threading

LOCK_SH = 1
LOCK_EX = 2
LOCK_NB = 4
LOCK_UN = 8

F_RDLCK = 1
F_WRLCK = 2
F_UNLCK = 8

_LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
_LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
_ERROR_LOCK_VIOLATION = 33
_ERROR_IO_PENDING = 997
_ERROR_NOT_LOCKED = 158
_ERROR_INVALID_HANDLE = 6

_LOCK_OFFSET_LOW = 0xFFFF0000
_LOCK_OFFSET_HIGH = 0x7FFFFFFF


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ('Internal', ctypes.c_size_t),
        ('InternalHigh', ctypes.c_size_t),
        ('Offset', ctypes.c_ulong),
        ('OffsetHigh', ctypes.c_ulong),
        ('hEvent', ctypes.c_void_p),
    ]


if os.name == 'nt':
    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel32.LockFileEx.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.LockFileEx.restype = ctypes.c_int
    _kernel32.UnlockFileEx.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.UnlockFileEx.restype = ctypes.c_int
else:
    _kernel32 = None

_LOCK_MUTEX = threading.Lock()
_HELD_LOCKS: dict[int, int] = {}


def _resolve_handle(fd) -> int:
    fd_num = fd.fileno() if hasattr(fd, 'fileno') else int(fd)
    if fd_num < 0:
        raise OSError(errno.EBADF, 'Bad file descriptor')
    handle = msvcrt.get_osfhandle(fd_num)
    if handle in (-1, 0):
        raise OSError(errno.EBADF, 'Bad file descriptor')
    return int(handle)


def _overlapped() -> _OVERLAPPED:
    ov = _OVERLAPPED()
    ov.Offset = _LOCK_OFFSET_LOW
    ov.OffsetHigh = _LOCK_OFFSET_HIGH
    return ov


def flock(fd, operation: int) -> None:
    if os.name != 'nt':
        import fcntl as _posix_fcntl  # type: ignore[import-not-found]
        return _posix_fcntl.flock(fd, operation)

    handle = _resolve_handle(fd)
    nonblocking = bool(operation & LOCK_NB)
    mode = operation & ~LOCK_NB
    if mode not in (LOCK_SH, LOCK_EX, LOCK_UN):
        raise ValueError(f'Unsupported flock operation: {operation}')

    ov = _overlapped()
    with _LOCK_MUTEX:
        current = _HELD_LOCKS.get(handle)
        if mode == LOCK_UN:
            ok = _kernel32.UnlockFileEx(ctypes.c_void_p(handle), 0, 1, 0, ctypes.byref(ov))
            _HELD_LOCKS.pop(handle, None)
            if not ok:
                err = ctypes.get_last_error()
                if err == _ERROR_NOT_LOCKED:
                    return
                if err == _ERROR_INVALID_HANDLE:
                    raise OSError(errno.EBADF, 'Bad file descriptor')
                raise OSError(errno.EIO, f'UnlockFileEx failed (WinError {err})')
            return

        if current == mode:
            return
        if current is not None:
            _kernel32.UnlockFileEx(ctypes.c_void_p(handle), 0, 1, 0, ctypes.byref(ov))
            _HELD_LOCKS.pop(handle, None)

    flags = 0
    if mode == LOCK_EX:
        flags |= _LOCKFILE_EXCLUSIVE_LOCK
    if nonblocking:
        flags |= _LOCKFILE_FAIL_IMMEDIATELY

    ok = _kernel32.LockFileEx(ctypes.c_void_p(handle), flags, 0, 1, 0, ctypes.byref(ov))
    if not ok:
        err = ctypes.get_last_error()
        if err in (_ERROR_LOCK_VIOLATION, _ERROR_IO_PENDING):
            raise BlockingIOError(errno.EACCES, 'Resource temporarily unavailable')
        if err == _ERROR_INVALID_HANDLE:
            raise OSError(errno.EBADF, 'Bad file descriptor')
        raise OSError(errno.EIO, f'LockFileEx failed (WinError {err})')

    with _LOCK_MUTEX:
        _HELD_LOCKS[handle] = mode


def lockf(fd, cmd: int, length: int = 0, start: int = 0, whence: int = 0) -> None:
    del length, start, whence
    flock(fd, cmd)
