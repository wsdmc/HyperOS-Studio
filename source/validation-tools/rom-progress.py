"""Read current job progress with Windows delete-sharing, without touching IMG.

Job JSON is atomically replaced by the host. Readers must allow replacement
instead of holding a destination handle that could interrupt the writer.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import time

TASK = Path(__file__).resolve().parent.parent


class SharedReader:
    def __init__(self) -> None:
        self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        self.api.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        self.api.CreateFileW.restype = wintypes.HANDLE
        self.api.ReadFile.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
        self.api.ReadFile.restype = wintypes.BOOL
        self.api.CloseHandle.argtypes = (wintypes.HANDLE,)

    def text(self, path: Path, limit: int = 16 * 1024 * 1024) -> str:
        if path.suffix.lower() == '.img':
            raise RuntimeError('IMG content is outside this observer')
        handle = self.api.CreateFileW(str(path.resolve()), 0x80000000, 7, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            chunks = []
            size = 0
            buffer = ctypes.create_string_buffer(64 * 1024)
            count = wintypes.DWORD()
            while True:
                if not self.api.ReadFile(handle, buffer, len(buffer), ctypes.byref(count), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not count.value:
                    break
                size += count.value
                if size > limit:
                    raise RuntimeError('Observer file size exceeded its expected scope')
                chunks.append(buffer.raw[:count.value])
            return b''.join(chunks).decode('utf-8-sig')
        finally:
            self.api.CloseHandle(handle)

    def json(self, path: Path) -> dict:
        return json.loads(self.text(path))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path,
                        default=TASK / 'validation/rom-full-20261115-230656/output')
    parser.add_argument('--save', type=Path)
    args = parser.parse_args()
    reader = SharedReader()
    job = reader.json(args.out / 'job.json')
    space = job.get('last_guest_space') or {}
    result = {'observed_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'job_id': job['job_id'],
              'status': job['status'], 'guest_finished': job.get('guest_finished'),
              'phase': space.get('stage'), 'heartbeat_age_seconds': round(time.time() - space.get('time', 0), 2),
              'imported_bytes': job['imported_bytes'], 'input_requests': job['input_requests'],
              'host_allocated_peak_bytes': job['peak_host_allocated_bytes'],
              'guest_used_current_bytes': space.get('work_disk_used_bytes'),
              'guest_used_peak_bytes': job['peak_guest_work_bytes'], 'cleanup': job.get('cleanup'),
              'acknowledged_images': {p: n for p, n in job['transfers'].items() if p.startswith('out/images/')},
              'reader_share_mode': 'FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE',
              'image_contents_read': False}
    if args.save:
        args.save.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
