"""Measure NTFS actual file allocation using FILE_STANDARD_INFO, no file reads."""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent


class StandardInfo(ctypes.Structure):
    _fields_ = [('allocation_size', ctypes.c_longlong), ('end_of_file', ctypes.c_longlong),
                ('number_of_links', wintypes.DWORD), ('delete_pending', ctypes.c_ubyte),
                ('directory', ctypes.c_ubyte)]


class Filesystem:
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
        handle = self.api.CreateFileW(str(path.resolve()), 0x80, 7, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            info = StandardInfo()
            if not self.api.GetFileInformationByHandleEx(handle, 1, ctypes.byref(info), ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
            return {'logical_bytes': info.end_of_file, 'allocated_bytes': info.allocation_size}
        finally:
            self.api.CloseHandle(handle)


def main():
    fs = Filesystem()
    measured = []
    for path in (TASK / 'runtime').rglob('*'):
        if path.is_file() and path.name != 'manifest.json':
            measured.append({'path': path.relative_to(TASK / 'runtime').as_posix(), **fs.file(path)})
    report = {'schema': 1, 'method': 'Windows FILE_STANDARD_INFO AllocationSize and EndOfFile',
              'scope': 'runtime tree files without manifest; filesystem metadata overhead not included',
              'files': len(measured), 'logical_bytes': sum(row['logical_bytes'] for row in measured),
              'allocated_bytes': sum(row['allocated_bytes'] for row in measured),
              'formal_diagnostic_qcow2': fs.file(TASK / 'runtime-build/boot-guest-tcg/work.qcow2'),
              'hashes_calculated': False, 'file_contents_read': False}
    (TASK / 'reports/runtime-windows-allocation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
