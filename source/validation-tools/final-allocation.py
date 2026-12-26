"""Measure delivered/cache files through metadata, without reading IMG data."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
import re
import stat

TASK = Path(__file__).resolve().parent.parent


def checked_path(path: Path | str, root: Path, *, existing: bool = False) -> Path:
    path = Path(os.path.abspath(path))
    if ':' in str(path)[len(path.drive):] or '\x00' in str(path):
        raise RuntimeError('Allocation requires a regular filesystem path: ' + str(path))
    if not path.is_relative_to(root):
        raise RuntimeError('Allocation path escaped its isolated boundary: ' + str(path))
    current = path
    while True:
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise RuntimeError('Allocation does not follow links/junctions: ' + str(current))
        if current.parent == current:
            break
        current = current.parent
    if existing and not path.exists():
        raise RuntimeError('Allocation input is missing: ' + str(path))
    return path


class StandardInfo(ctypes.Structure):
    _fields_ = [('allocation_size', ctypes.c_longlong), ('end_of_file', ctypes.c_longlong),
                ('number_of_links', wintypes.DWORD), ('delete_pending', ctypes.c_ubyte),
                ('directory', ctypes.c_ubyte)]


class Metadata:
    def __init__(self):
        self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        self.api.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        self.api.CreateFileW.restype = wintypes.HANDLE
        self.api.GetFileInformationByHandleEx.argtypes = (wintypes.HANDLE, ctypes.c_int,
                                                        ctypes.c_void_p, wintypes.DWORD)
        self.api.GetFileInformationByHandleEx.restype = wintypes.BOOL
        self.api.CloseHandle.argtypes = (wintypes.HANDLE,)

    def file(self, path):
        handle = self.api.CreateFileW(str(Path(path).resolve()), 0x80, 7, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            value = StandardInfo()
            if not self.api.GetFileInformationByHandleEx(handle, 1, ctypes.byref(value), ctypes.sizeof(value)):
                raise ctypes.WinError(ctypes.get_last_error())
            return {'logical_bytes': value.end_of_file, 'allocated_bytes': value.allocation_size}
        finally:
            self.api.CloseHandle(handle)

    def tree(self, path):
        path = Path(os.path.abspath(path))
        checked_path(path, path, existing=True)
        rows = []
        for parent, dirs, files in os.walk(path, followlinks=False):
            for name in sorted(dirs + files):
                item = checked_path(Path(parent) / name, path, existing=True)
                if item.is_file():
                    rows.append({'path': item.relative_to(path).as_posix(), **self.file(item)})
        return {'files': len(rows), 'logical_bytes': sum(row['logical_bytes'] for row in rows),
                'allocated_bytes': sum(row['allocated_bytes'] for row in rows), 'resources': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--portable-result', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--runtime-build-id', help='Optional exact assertion of the successfully tested runtime')
    args = parser.parse_args()
    portable_result = checked_path(args.portable_result, TASK / 'validation', existing=True)
    if (not portable_result.is_file() or portable_result.suffix.lower() != '.json'
            or portable_result.stat().st_size > 16 * 1024 * 1024):
        raise RuntimeError('Allocation requires a bounded portable JSON result')
    report_path = checked_path(args.report, TASK / 'reports')
    if report_path.suffix.lower() != '.json' or (report_path.exists() and
            (not report_path.is_file() or report_path.stat().st_nlink != 1)):
        raise RuntimeError('Allocation output must be an owned JSON report')
    portable = json.loads(portable_result.read_text(encoding='utf-8-sig'))
    runtime = portable.get('runtime_build_id')
    if (portable.get('success') is not True or not isinstance(runtime, str)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', runtime)
            or (args.runtime_build_id is not None and runtime != args.runtime_build_id)):
        raise RuntimeError('Requires a successful actual portable test of the explicitly selected runtime')
    if portable.get('cache_reused_without_resource_rewrites') is not True:
        raise RuntimeError('Portable cache reuse did not preserve resource metadata')
    commands = {row['name']: row for row in portable['commands']}
    if len(commands) != len(portable['commands']):
        raise RuntimeError('Portable commands are ambiguous')
    for name in ('extract-first', 'extract-reuse'):
        row = commands.get(name, {})
        if (row.get('passed') is not True or row.get('exit_code') != 0
                or row.get('expected_exit_code') != 0
                or type(row.get('seconds')) not in (int, float)
                or not math.isfinite(row['seconds']) or row['seconds'] < 0):
            raise RuntimeError('Actual portable extraction did not pass: ' + name)
    fs = Metadata()
    portable_root = portable_result.parent
    cache = checked_path(Path(portable['cache']) / runtime, portable_root, existing=True)
    package = checked_path(portable['portable_executable'], portable_root, existing=True)
    if (not cache.is_dir() or not package.is_file() or package.suffix.lower() != '.exe'
            or type(portable.get('package_bytes')) is not int
            or package.stat().st_size != portable['package_bytes'] or portable['package_bytes'] <= 0):
        raise RuntimeError('Portable package/cache metadata differs from its successful result')
    report = {'runtime_build_id': runtime, 'portable_result': str(portable_result),
              'method': 'Windows FILE_STANDARD_INFO AllocationSize and EndOfFile; metadata access only',
              'package': {'path': str(package), **fs.file(package)}, 'runtime_cache': {'path': str(cache), **fs.tree(cache)},
              'first_extract_seconds': commands['extract-first']['seconds'],
              'cache_reuse_seconds': commands['extract-reuse']['seconds'],
              'resource_metadata_unchanged_on_reuse': portable['cache_reused_without_resource_rewrites'],
              'filesystem_directory_metadata_counted': False, 'files_contents_read': False, 'digests_computed': False,
              'scope': 'One user executable plus its shared versioned runtime cache. Diagnostic outputs and developer duplicate copies excluded.'}
    report['executable_plus_first_cache_allocated_bytes'] = report['package']['allocated_bytes'] + report['runtime_cache']['allocated_bytes']
    if report['runtime_cache']['files'] != portable['resource_count']:
        raise RuntimeError('Runtime cache resource count changed after portable verification')
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in {'runtime_cache'}}, ensure_ascii=True))


if __name__ == '__main__':
    main()
