"""Execute the formal Linux guest under Windows QEMU with a real local host.

Development test harness only. The delivered host is implemented in Rust.
No ROM inputs, production images, or other work disks are accessed here.
"""
from __future__ import annotations

import argparse
import ctypes
import http.server
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import subprocess
import threading
import time
import urllib.parse

TASK = Path(__file__).resolve().parent.parent
RUNTIME = TASK / 'runtime'


def allocated_bytes(path: Path) -> int:
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    function = kernel.GetCompressedFileSizeW
    function.argtypes = (ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32))
    function.restype = ctypes.c_uint32
    high = ctypes.c_uint32()
    ctypes.set_last_error(0)
    low = function(str(path), ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return high.value * 2**32 + low


class Host(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, run: Path):
        self.run = run
        self.output = run / 'uploads'
        self.output.mkdir()
        self.token = secrets.token_hex(16)
        self.job = {'action': 'diagnose', 'job_id': run.name,
                    'resume': False, 'retain_work': False, 'transfers': {}}
        self.events = []
        self.transfers = {}
        self.requests = {}
        self.errors = []
        self.lock = threading.Lock()
        super().__init__(('127.0.0.1', 0), Handler)

    def count(self, method: str, path: str):
        key = method + ' ' + path
        with self.lock:
            self.requests[key] = self.requests.get(key, 0) + 1


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):
        pass

    def response(self, code, value=b''):
        self.send_response(code)
        self.send_header('Content-Length', str(len(value)))
        self.send_header('Connection', 'close')
        self.end_headers()
        if value:
            self.wfile.write(value)

    def relative(self):
        prefix = '/' + self.server.token + '/'
        if not self.path.startswith(prefix):
            return None
        return self.path[len(prefix):]

    def do_GET(self):
        relative = self.relative()
        self.server.count('GET', relative or 'unauthorized')
        if relative == 'job':
            self.response(200, json.dumps(self.server.job).encode())
        elif relative == 'control':
            self.response(200, b'{"cancel":false}')
        else:
            self.response(404)

    def do_POST(self):
        relative = self.relative()
        self.server.count('POST', relative or 'unauthorized')
        if relative != 'event':
            self.response(404)
            return
        length = int(self.headers.get('Content-Length', '-1'))
        if not 0 <= length <= 2 * 1024**2:
            self.response(413)
            return
        value = json.loads(self.rfile.read(length))
        if value.get('job_id') != self.server.job['job_id']:
            self.response(400)
            return
        with self.server.lock:
            self.server.events.append(value)
            with (self.server.run / 'events.jsonl').open('a', encoding='utf-8') as output:
                output.write(json.dumps(value, ensure_ascii=False) + '\n')
        if value.get('kind') in ('ready', 'phase', 'command-started', 'command', 'error', 'finished'):
            print('EVENT ' + json.dumps(value, ensure_ascii=False), flush=True)
        self.response(200)

    def do_PUT(self):
        relative = self.relative()
        self.server.count('PUT', relative or 'unauthorized')
        if relative is None or not relative.startswith('output/'):
            self.response(404)
            return
        name = urllib.parse.unquote(relative[len('output/'):])
        parsed = PurePosixPath(name)
        if (parsed.is_absolute() or '..' in parsed.parts or not parsed.parts
                or parsed.parts[0] not in ('records', 'out')
                or parsed.as_posix() != name or any(c in name for c in ('\\', ':', '\0'))):
            self.response(400)
            return
        length = int(self.headers.get('Content-Length', '-1'))
        if not 0 <= length <= 128 * 1024**2:
            self.response(413)
            return
        path = (self.server.output / name).resolve()
        if not path.is_relative_to(self.server.output.resolve()):
            self.response(400)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.part')
        try:
            with temporary.open('wb') as output:
                remaining = length
                while remaining:
                    chunk = self.rfile.read(min(1024**2, remaining))
                    if not chunk:
                        raise ConnectionError('Short guest upload: ' + name)
                    output.write(chunk)
                    remaining -= len(chunk)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
            with self.server.lock:
                self.server.transfers[name] = length
            self.response(200)
        except Exception as error:
            with self.server.lock:
                self.server.errors.append(str(error))
            self.close_connection = True


def evaluate(host, run, exit_code, timed_out):
    checks = []

    def check(name, ok, result=None):
        row = {'name': name, 'ok': bool(ok)}
        if result is not None:
            row['result'] = result
        checks.append(row)

    events = host.events
    serial = (run / 'serial.log').read_text(encoding='utf-8', errors='replace')
    check('Windows QEMU normal poweroff', exit_code == 0 and not timed_out
          and 'OP13_GUEST_EXIT=0' in serial, {'exit_code': exit_code, 'timeout': timed_out})
    check('Formal guest received a job without WSL', any(item.get('kind') == 'ready'
          and item.get('wsl') is False for item in events), host.requests.get('GET job', 0))
    check('Host control polling', host.requests.get('GET control', 0) > 0)
    for label in ('diagnose', 'cleanup'):
        check(label + ' phase completed', any(item.get('kind') == 'phase'
              and item.get('label') == label and item.get('status') == 'completed' for item in events))
    check('Finished event acknowledged', any(item.get('kind') == 'finished'
          and item.get('status') == 'completed' and item.get('resumable') is False for item in events))
    expected = {'diagnostic-' + str(number) for number in range(9)} | {
        'diagnostic-python-packages', 'diagnostic-framework-inventory',
        'diagnostic-shell', 'diagnostic-erofs'}
    completed = {item.get('label') for item in events if item.get('kind') == 'command'
                 and item.get('exit_code') == 0}
    check('All formal diagnostic commands executed', expected <= completed,
          {'expected': sorted(expected), 'completed': sorted(completed)})
    image = host.output / 'out/diagnostic.erofs'
    check('Real EROFS output streamed and acknowledged', image.is_file()
          and host.transfers.get('out/diagnostic.erofs', 0) > 0,
          host.transfers.get('out/diagnostic.erofs'))
    inventory = host.output / 'records/commands/diagnostic-framework-inventory.log'
    inventory_text = inventory.read_text(encoding='utf-8') if inventory.is_file() else ''
    check('Current complete framework loaded', 'tango' in inventory_text and 'usb' in inventory_text
          and 'policy' in inventory_text)
    for filename, expected_status in (('export-summary.json', 'completed'), ('guest-state.json', 'completed'),
                                      ('cleanup.json', 'completed')):
        path = host.output / 'records' / filename
        value = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        ok = value.get('status') == expected_status
        if filename == 'guest-state.json':
            ok = ok and value.get('temporary_data_released') is True
        if filename == 'cleanup.json':
            ok = ok and value.get('inputs_and_final_images_on_host_preserved') is True
        check(filename + ' exported', ok, value)
    check('All streamed outputs persisted with declared size', bool(host.transfers)
          and all((host.output / name).stat().st_size == size for name, size in host.transfers.items())
          and not host.errors, {'files': len(host.transfers), 'bytes': sum(host.transfers.values()),
                               'host_errors': host.errors})
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-name', default='boot-guest-tcg')
    parser.add_argument('--root-image', default='rootfs-guest.squashfs')
    parser.add_argument('--timeout', type=int, default=300)
    args = parser.parse_args()
    if not args.run_name or Path(args.run_name).name != args.run_name:
        raise ValueError('Diagnostic run name must be a basename')
    if Path(args.root_image).name != args.root_image or not args.root_image.endswith('.squashfs'):
        raise ValueError('Root image must be an owned SquashFS basename')
    run = TASK / 'runtime-build' / args.run_name
    run.mkdir()
    host = Host(run)
    thread = threading.Thread(target=host.serve_forever, daemon=True)
    thread.start()
    qemu = RUNTIME / 'qemu/qemu-system-x86_64.exe'
    qemu_img = RUNTIME / 'qemu/qemu-img.exe'
    disk = run / 'work.qcow2'
    command = [str(qemu), '-machine', 'q35', '-accel', 'tcg,thread=multi', '-cpu', 'max',
               '-m', '3072', '-smp', '4', '-display', 'none', '-monitor', 'none',
               '-serial', 'stdio', '-no-reboot', '-kernel', str(RUNTIME / 'vmlinuz'),
               '-initrd', str(RUNTIME / 'initrd.gz'), '-append',
               f'console=ttyS0 panic=5 quiet op13.port={host.server_port} op13.token={host.token}',
               '-drive', f'file={RUNTIME / args.root_image},format=raw,if=virtio,readonly=on',
               '-drive', f'file={disk},format=qcow2,if=virtio,discard=unmap,detect-zeroes=unmap',
               '-netdev', 'user,id=n0', '-device', 'virtio-net-pci,netdev=n0']
    (run / 'qemu-arguments.json').write_text(json.dumps(command, indent=2) + '\n', encoding='utf-8')
    (run / 'job.json').write_text(json.dumps(host.job, indent=2) + '\n', encoding='utf-8')
    started = time.monotonic()
    timed_out = False
    try:
        subprocess.run([str(qemu_img), 'create', '-f', 'qcow2', str(disk), '2G'], check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        with (run / 'serial.log').open('wb') as console:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=console,
                                       stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            print(f'RUN {run.name} Windows QEMU TCG host_port={host.server_port}', flush=True)
            while process.poll() is None:
                if time.monotonic() - started > args.timeout:
                    timed_out = True
                    process.terminate()
                    process.wait(timeout=15)
                    break
                time.sleep(0.25)
        checks = evaluate(host, run, process.returncode, timed_out)
        result = {'schema': 1, 'root_image': args.root_image, 'formal_guest': True,
                  'accelerator': 'tcg', 'cpus': 4, 'memory_mb': 3072,
                  'seconds': round(time.monotonic() - started, 3), 'checks': checks,
                  'ok': all(item['ok'] for item in checks), 'qemu_exit_code': process.returncode,
                  'work_disk_virtual_bytes': 2 * 1024**3,
                  'work_disk_file_bytes': disk.stat().st_size,
                  'work_disk_file_allocated_bytes': allocated_bytes(disk),
                  'run_directory': str(run), 'input_rom_build_executed': False,
                  'hashes_calculated': False, 'production_image_readback': False}
        (run / 'host-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (TASK / 'reports/runtime-guest-boot-validation.json').write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print('RESULT ' + json.dumps(result, ensure_ascii=False), flush=True)
        return 0 if result['ok'] else 1
    finally:
        host.shutdown()
        host.server_close()
        thread.join(timeout=3)


if __name__ == '__main__':
    raise SystemExit(main())
