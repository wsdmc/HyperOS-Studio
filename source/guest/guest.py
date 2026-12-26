"""Private Linux worker for the Rust OnePlus13 desktop/CLI host.

All writes belong to a marked work disk. Inputs arrive once, become a physical
overlay lower tree, and remain available through read-only input bind mounts.
No shipped patch module, source ROM, existing IMG or physical phone is edited.
"""
from __future__ import annotations

import argparse
import ast
import codecs
import concurrent.futures
import ctypes
import errno
import gzip
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import queue
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request

if os.name == 'nt':
    import win_native_compat
    win_native_compat.install()

import dolby_migration

GUEST_DIR = Path(__file__).resolve().parent

IMAGE_PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')
REQUIRED_INPUTS = {
    'base': ('system', 'system_ext', 'product', 'vendor', 'odm', 'my_product'),
    'donor': ('system', 'system_ext', 'product', 'vendor', 'odm', 'mi_ext', 'mi_product'),
}
OPTIONAL_INPUTS = {'base': ('my_stock', 'vendor_dlkm', 'system_dlkm'), 'donor': ()}
PROJECT_MAP = {
    'vendor': ('base', 'vendor'), 'odm': ('base', 'odm'),
    'system': ('donor', 'system'), 'system_ext': ('donor', 'system_ext'),
    'product': ('donor', 'product'), 'my_product': ('base', 'my_product'),
    'mi_ext': ('donor', 'mi_ext'), 'mi_product': ('donor', 'mi_product'),
    'mi_vendor': ('donor', 'vendor'), 'mi_odm': ('donor', 'odm'),
}
TEXT_SUFFIXES = {'.log', '.json', '.jsonl', '.txt', '.md', '.patch', '.diff',
                 '.cil', '.rule', '.prop', '.props', '.properties', '.tsv',
                 '.csv', '.xml', '.conf', '.rc', '.sh', '.entries', '.path'}
INTERMEDIATE_NAMES = {'decoded', 'res', 'resources', 'assets', 'classes',
                      '__pycache__', 'META-INF', 'original', 'snapshot', 'build'}
SAFE_ID = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}\Z')


class Cancelled(RuntimeError):
    pass


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.op13-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def tree_usage(root: Path) -> dict:
    """Count actual allocated blocks and logical bytes without reading contents."""
    if os.name == 'nt':
        return win_native_compat.fast_tree_usage(root)
    result = {'logical_bytes': 0, 'allocated_bytes': 0, 'inodes': 0}
    seen = set()
    if not root.exists():
        return result
    for directory, dirs, files in os.walk(root, followlinks=False):
        nodes = [Path(directory)] + [Path(directory) / name for name in files]
        for name in list(dirs):
            path = Path(directory) / name
            if path.is_symlink():
                nodes.append(path)
                dirs.remove(name)
        for path in nodes:
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            identity = ((info.st_dev, info.st_ino)
                        if (info.st_dev or info.st_ino) else str(path))
            if identity in seen:
                continue
            seen.add(identity)
            result['inodes'] += 1
            if os.name == 'nt':
                result['allocated_bytes'] += win_native_compat.allocated_bytes(path, info)
            else:
                result['allocated_bytes'] += info.st_blocks * 512
            if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                result['logical_bytes'] += info.st_size
    return result


class Transport:
    def __init__(self, server: str, token: str):
        parsed = urllib.parse.urlsplit(server)
        if (parsed.scheme != 'http' or parsed.hostname not in ('10.0.2.2', '127.0.0.1', 'localhost')
                or parsed.port is None or parsed.path not in ('', '/')
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not re.fullmatch(r'[a-f0-9]{1,128}', token)):
            raise ValueError('Invalid private host endpoint or session token')
        self.server = server.rstrip('/')
        self.token = token
        self.host = parsed.hostname
        self.port = parsed.port
        # Bypass inherited proxy settings only for the private local endpoint.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._conn_lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None

    def _get_conn(self, timeout: float = 6) -> http.client.HTTPConnection:
        if self._conn is None:
            self._conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        else:
            self._conn.timeout = timeout
            if self._conn.sock is not None:
                self._conn.sock.settimeout(timeout)
        return self._conn

    def _reset_conn(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def close(self) -> None:
        with self._conn_lock:
            self._reset_conn()

    def _http_call(self, method: str, relative: str, body: bytes | None = None,
                   *, timeout: float = 6, max_bytes: int = 2 * 1024 ** 2 + 1) -> tuple[int, bytes]:
        path = '/' + self.token + '/' + relative
        headers = {'Connection': 'keep-alive'}
        if body is not None:
            headers['Content-Type'] = 'application/json; charset=utf-8'
            headers['Content-Length'] = str(len(body))
        with self._conn_lock:
            last_err: Exception | None = None
            for attempt in range(2):
                conn = self._get_conn(timeout=timeout)
                try:
                    conn.request(method, path, body=body, headers=headers)
                    response = conn.getresponse()
                    data = response.read(max_bytes)
                    status = response.status
                    if response.will_close or not response.isclosed():
                        self._reset_conn()
                    return status, data
                except (http.client.HTTPException, OSError) as err:
                    last_err = err
                    self._reset_conn()
                    if attempt == 1:
                        raise
            assert last_err is not None
            raise last_err

    def request(self, relative: str, data=None, timeout=6):
        req = urllib.request.Request(self.server + '/' + self.token + '/' + relative, data=data)
        if data is not None:
            req.add_header('Content-Type', 'application/json; charset=utf-8')
        return self.opener.open(req, timeout=timeout)

    def job(self) -> dict:
        status, data = self._http_call('GET', 'job', timeout=6, max_bytes=2 * 1024 ** 2 + 1)
        if status != 200:
            raise RuntimeError('Host rejected job request with HTTP ' + str(status))
        if len(data) > 2 * 1024 ** 2:
            raise ValueError('Job descriptor exceeds size limit')
        return json.loads(data)

    def send_event(self, value: dict, strict=False) -> None:
        try:
            payload = json.dumps(value, ensure_ascii=False).encode('utf-8')
            status, _ = self._http_call('POST', 'event', body=payload, timeout=6, max_bytes=1024)
            if status != 200:
                raise RuntimeError('Host did not acknowledge event')
        except Exception as error:
            if strict:
                raise
            print('Event delivery deferred: ' + str(error), flush=True)

    def control(self) -> bool:
        status, data = self._http_call('GET', 'control', timeout=2, max_bytes=65537)
        if status != 200:
            raise RuntimeError('Host rejected control request with HTTP ' + str(status))
        value = json.loads(data)
        if not isinstance(value, dict) or type(value.get('cancel', False)) is not bool:
            raise ValueError('Invalid private host control response')
        return value.get('cancel', False)

    def upload(self, path: Path, relative: str, check_cancel, progress=None) -> int:
        rel = PurePosixPath(relative)
        if (rel.is_absolute() or '..' in rel.parts or not rel.parts
                or rel.as_posix() != relative or '\\' in relative or '\x00' in relative):
            raise ValueError('Unsafe output relative path')
        size = path.stat().st_size
        conn = http.client.HTTPConnection(self.host, self.port, timeout=30)
        try:
            check_cancel()
            conn.putrequest('PUT', '/' + self.token + '/output/' + urllib.parse.quote(relative, safe='/'))
            conn.putheader('Content-Length', str(size))
            conn.putheader('Content-Type', 'application/octet-stream')
            conn.endheaders()
            sent = 0
            reported = time.monotonic()
            with path.open('rb') as source:
                while chunk := source.read(1024 * 1024):
                    check_cancel()
                    conn.send(chunk)
                    sent += len(chunk)
                    if progress and time.monotonic() - reported > 1:
                        progress(sent, size)
                        reported = time.monotonic()
            check_cancel()
            response = conn.getresponse()
            response.read(4096)
            if response.status != 200 or sent != size:
                raise RuntimeError('Host rejected output transfer: ' + relative)
            return size
        finally:
            conn.close()


class ControlPoller:
    def __init__(self, transport: Transport):
        self.transport = transport
        self.cancelled = threading.Event()
        self.stopping = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self.poll, name='op13-control', daemon=True)

    def poll(self):
        while not self.stopping.is_set() and not self.cancelled.is_set():
            try:
                if self.transport.control():
                    self.cancelled.set()
                self.error = None
            except Exception as error:
                self.error = str(error)
            self.stopping.wait(0.4)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.thread.join(timeout=3)


def validate_security_patch_date(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ValueError('Invalid job security_patch_date: expected YYYY-MM-DD')
    import datetime as _dt
    try:
        return _dt.date.fromisoformat(value).isoformat()
    except ValueError as err:
        raise ValueError('Invalid job security_patch_date: ' + value) from err


def validate_execution_runtime(job):
    actual = dolby_migration.runtime_build_id()
    requested = job.get('runtime_build_id')
    if requested is not None and requested != actual:
        raise ValueError('Host runtime manifest does not match the executing worker: ' + actual)
    return actual


def framework_phase_order(port):
    entry = port / 'devices/oneplus13/entry.py'
    orders = [ast.literal_eval(node.value) for node in ast.parse(entry.read_text(encoding='utf-8')).body
              if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                                                     and target.id == 'PHASE_ORDER' for target in node.targets)]
    if (len(orders) != 1 or not isinstance(orders[0], (list, tuple))
            or any(not isinstance(name, str) or not name for name in orders[0])
            or len(orders[0]) != len(set(orders[0]))
            or 'tango' not in orders[0] or 'usb' not in orders[0] or orders[0][-1] != 'policy'):
        raise RuntimeError('Bundled framework phase order is incomplete')
    return tuple(orders[0])


def validate_resume_constraints(job, state, phase_order):
    constraints = job.get('resume_constraints')
    if constraints is None:
        return
    if (not isinstance(constraints, dict) or type(constraints.get('schema')) is not int
            or constraints['schema'] != 1 or job.get('resume') is not True
            or job.get('action') not in ('build', 'diagnose') or state.get('action') != job.get('action')
            or state.get('schema') != 2 or state.get('job_id') != job.get('job_id')):
        raise ValueError('Invalid runtime upgrade recovery constraints')
    original = constraints.get('from_build_id')
    target = constraints.get('to_build_id')
    if (not isinstance(original, str) or not original or not isinstance(target, str)
            or not target or target == original or target != job.get('runtime_build_id')):
        raise ValueError('Runtime upgrade identity does not match the requested worker')
    if job['action'] == 'diagnose':
        if state.get('status') not in ('failed', 'cancelled'):
            raise ValueError('Runtime upgrade requires a stopped diagnostic worker')
        return
    if (constraints.get('phase_order') != list(phase_order)
            or state.get('phase_order') != list(phase_order)):
        raise ValueError('Runtime upgrade requires the unchanged complete framework phase order')
    stages = state.get('stages')
    if not isinstance(stages, dict) or state.get('status') not in ('failed', 'cancelled'):
        raise ValueError('Runtime upgrade requires a stopped, recoverable worker')
    patch_stages = ['patch:' + name for name in phase_order]
    for name, row in stages.items():
        if (not isinstance(name, str) or not isinstance(row, dict)
                or row.get('status') == 'running'
                or name.startswith('patch:') and name not in patch_stages):
            raise ValueError('Runtime upgrade found an active or unknown stage')
    unstarted = constraints.get('unstarted_stages', [])
    unfinished = constraints.get('unfinished_stages', [])
    for names in (unstarted, unfinished):
        if (not isinstance(names, list) or any(not isinstance(name, str) or name not in patch_stages for name in names)
                or len(names) != len(set(names))):
            raise ValueError('Runtime upgrade names an unsupported checkpoint')
    for name in unstarted:
        if name in stages:
            raise ValueError('Runtime upgrade requires an unstarted stage: ' + name)
    if unfinished:
        earliest = min(patch_stages.index(name) for name in unfinished)
        for name in unfinished:
            if name in stages and stages[name].get('status') not in ('failed', 'cancelled', 'interrupted'):
                raise ValueError('Runtime upgrade cannot reuse a completed checkpoint: ' + name)
        if (any(name in stages for name in patch_stages[earliest + 1:])
                or any(name.startswith('pack:') for name in stages)
                or 'cleanup' in stages or state.get('temporary_data_released')
                or state.get('packed') or state.get('transfers')
                or any(name.startswith('out/images/') for name in job.get('transfers', {}))):
            raise ValueError('Runtime upgrade cannot reuse later phases or image exports')


if os.name == 'nt':
    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('PerProcessUserTimeLimit', ctypes.c_longlong),
            ('PerJobUserTimeLimit', ctypes.c_longlong),
            ('LimitFlags', ctypes.c_ulong),
            ('MinimumWorkingSetSize', ctypes.c_size_t),
            ('MaximumWorkingSetSize', ctypes.c_size_t),
            ('ActiveProcessLimit', ctypes.c_ulong),
            ('Affinity', ctypes.c_size_t),
            ('PriorityClass', ctypes.c_ulong),
            ('SchedulingClass', ctypes.c_ulong),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ('ReadOperationCount', ctypes.c_ulonglong),
            ('WriteOperationCount', ctypes.c_ulonglong),
            ('OtherOperationCount', ctypes.c_ulonglong),
            ('ReadTransferCount', ctypes.c_ulonglong),
            ('WriteTransferCount', ctypes.c_ulonglong),
            ('OtherTransferCount', ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('BasicLimitInformation', _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ('IoInfo', _IO_COUNTERS),
            ('ProcessMemoryLimit', ctypes.c_size_t),
            ('JobMemoryLimit', ctypes.c_size_t),
            ('PeakProcessMemoryUsed', ctypes.c_size_t),
            ('PeakJobMemoryUsed', ctypes.c_size_t),
        ]

    _win_k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _win_k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    _win_k32.CreateJobObjectW.restype = ctypes.c_void_p
    _win_k32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong,
    ]
    _win_k32.SetInformationJobObject.restype = ctypes.c_int
    _win_k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _win_k32.AssignProcessToJobObject.restype = ctypes.c_int
    _win_k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _win_k32.TerminateJobObject.restype = ctypes.c_int
    _win_k32.CloseHandle.argtypes = [ctypes.c_void_p]
    _win_k32.CloseHandle.restype = ctypes.c_int

    def _create_kill_on_close_job() -> int | None:
        hjob = _win_k32.CreateJobObjectW(None, None)
        if not hjob:
            return None
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _win_k32.SetInformationJobObject(
            ctypes.c_void_p(hjob), 9, ctypes.byref(info), ctypes.sizeof(info)
        ):
            _win_k32.CloseHandle(ctypes.c_void_p(hjob))
            return None
        return int(hjob)


class Worker:
    def __init__(self, transport: Transport, work: Path, port: Path, *,
                 backend: str | None = None, base: Path | None = None,
                 donor: Path | None = None, host_out: Path | None = None):
        self.transport = transport
        self.work = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(work)))
        self.port = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(port)))
        self.adapter = Path(__file__).with_name('pipeline_adapter.py')
        self.backend = backend
        self.base = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(base))) if base is not None else None
        self.donor = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(donor))) if donor is not None else None
        self.host_out = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(host_out))) if host_out is not None else None
        self._last_work_used = 0
        self.state = {}
        self.job = {}
        self.dolby_migration = None
        self.actual_runtime_build_id = None
        self.phase_order = ()
        self.active_stage = 'runtime'
        self.controls = ControlPoller(transport)
        self.mounts = []
        self.peak_used = 0
        self.events_path = self.work / 'records/guest-events.jsonl'
        self._events_fp = None
        self._events_lock = threading.Lock()
        self._dex_daemon_proc = None
        self._dex_daemon_job = None
        self._dex_daemon_log_fp = None
        self._dex_daemon_port = 0
        self._dex_daemon_token = ''

    def _flush_events_fp(self) -> None:
        with self._events_lock:
            if self._events_fp is not None:
                try:
                    self._events_fp.flush()
                except OSError:
                    pass

    def close_events(self) -> None:
        with self._events_lock:
            if self._events_fp is not None:
                try:
                    self._events_fp.flush()
                except OSError:
                    pass
                try:
                    self._events_fp.close()
                except OSError:
                    pass
                self._events_fp = None

    def __del__(self):
        try:
            self._stop_dex_daemon()
        except Exception:
            pass
        try:
            self.close_events()
        except Exception:
            pass

    def _start_dex_daemon(self) -> None:
        if self._dex_daemon_proc is not None and self._dex_daemon_proc.poll() is None:
            return
        if self.backend != 'windows-native':
            return
        apktool_jar = self.port / 'host_tools/apktool_3.0.3.jar'
        worker_jar = self.port / 'host_tools/dex_worker.jar'
        if not apktool_jar.is_file() or not worker_jar.is_file():
            return
        java_bin = shutil.which('java')
        if not java_bin and os.environ.get('OP13_RUNTIME_ROOT'):
            cand = Path(os.environ['OP13_RUNTIME_ROOT']) / (
                'tools/jdk/bin/java.exe' if os.name == 'nt' else 'tools/jdk/bin/java'
            )
            if cand.is_file():
                java_bin = str(cand)
        if not java_bin:
            return

        daemon_dir = self.owned(self.work / 'state/dex-daemon')
        if daemon_dir.exists():
            self.delete(daemon_dir)
        daemon_tmp = daemon_dir / 'tmp'
        daemon_tmp.mkdir(parents=True, exist_ok=True)
        port_file = daemon_dir / 'port'
        log_file = daemon_dir / 'daemon.log'
        token = secrets.token_hex(24)

        cpus = max(2, min(12, int(self.job.get('cpus') or os.environ.get('OP13_CPUS') or os.cpu_count() or 8)))
        cp = str(worker_jar) + os.pathsep + str(apktool_jar)
        cmd = [
            java_bin,
            '-Dfile.encoding=UTF-8',
            '-Djava.io.tmpdir=' + daemon_tmp.as_posix(),
            '-XX:-UsePerfData',
            '-Xms512m',
            '-Xmx2048m',
            '-XX:+UseParallelGC',
            '-cp', cp,
            'DexWorker',
            '--daemon',
            '--port-file', str(port_file),
            '--token', token,
            '--threads', str(cpus),
            '--max-concurrent-jobs', '2',
        ]
        env = dict(os.environ)
        jto_tokens = [
            tok for tok in env.get('JAVA_TOOL_OPTIONS', '').split()
            if not tok.startswith(('-Xms', '-Xmx', '-XX:TieredStopAtLevel', '-XX:+Use', '-Djava.io.tmpdir='))
        ]
        if jto_tokens:
            env['JAVA_TOOL_OPTIONS'] = ' '.join(jto_tokens)
        else:
            env.pop('JAVA_TOOL_OPTIONS', None)

        log_fp = log_file.open('w', encoding='utf-8')
        hjob = _create_kill_on_close_job() if os.name == 'nt' else None
        try:
            creation = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
            proc = subprocess.Popen(
                cmd,
                env=env,
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                creationflags=creation,
            )
            if os.name == 'nt' and hjob is not None:
                if not _win_k32.AssignProcessToJobObject(ctypes.c_void_p(hjob), ctypes.c_void_p(int(proc._handle))):
                    _win_k32.CloseHandle(ctypes.c_void_p(hjob))
                    hjob = None
        except Exception:
            if os.name == 'nt' and hjob is not None:
                _win_k32.CloseHandle(ctypes.c_void_p(hjob))
            log_fp.close()
            return

        self._dex_daemon_proc = proc
        self._dex_daemon_job = hjob
        self._dex_daemon_log_fp = log_fp
        self._dex_daemon_token = token

        deadline = time.monotonic() + 10.0
        bound_port = 0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            if port_file.is_file():
                try:
                    raw = port_file.read_text(encoding='utf-8').strip()
                    if raw.isdigit() and 1 <= int(raw) <= 65535:
                        bound_port = int(raw)
                        break
                except OSError:
                    pass
            time.sleep(0.02)

        if bound_port <= 0:
            self._stop_dex_daemon()
            return

        self._dex_daemon_port = bound_port
        os.environ['OP13_DEX_DAEMON_PORT'] = str(bound_port)
        os.environ['OP13_DEX_DAEMON_TOKEN'] = token

    def _stop_dex_daemon(self) -> None:
        port = getattr(self, '_dex_daemon_port', 0)
        token = getattr(self, '_dex_daemon_token', '')
        os.environ.pop('OP13_DEX_DAEMON_PORT', None)
        os.environ.pop('OP13_DEX_DAEMON_TOKEN', None)
        self._dex_daemon_port = 0
        self._dex_daemon_token = ''

        proc = getattr(self, '_dex_daemon_proc', None)
        self._dex_daemon_proc = None
        hjob = getattr(self, '_dex_daemon_job', None)
        self._dex_daemon_job = None
        log_fp = getattr(self, '_dex_daemon_log_fp', None)
        self._dex_daemon_log_fp = None

        if proc is not None and proc.poll() is None and port and token:
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=1.5) as sock:
                    sock.sendall((json.dumps({'token': token, 'cmd': 'shutdown', 'args': []}) + '\n').encode('utf-8'))
                    sock.recv(1024)
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass

        if os.name == 'nt' and hjob is not None:
            _win_k32.TerminateJobObject(ctypes.c_void_p(hjob), 0)
            _win_k32.CloseHandle(ctypes.c_void_p(hjob))
        if proc is not None:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        if log_fp is not None:
            try:
                log_fp.close()
            except OSError:
                pass

    def owned(self, value: Path, *, root_allowed=False, leaf_symlink=False) -> Path:
        path = Path(os.path.abspath(value))
        if '..' in Path(value).parts or not path.is_relative_to(self.work):
            raise ValueError('Path escapes the private job disk: ' + str(value))
        if path == self.work and not root_allowed:
            raise ValueError('Operation cannot target the whole work disk')
        for node in (path, *path.parents):
            if node == path and leaf_symlink:
                continue
            if node.is_relative_to(self.work) and node.is_symlink():
                raise ValueError('Private work path traverses a symlink: ' + str(node))
        resolved = path.parent.resolve() if leaf_symlink and path.is_symlink() else path.resolve()
        if self.work.is_symlink() or not resolved.is_relative_to(self.work.resolve()):
            raise ValueError('Redirected private work path')
        return path

    def delete(self, path: Path) -> None:
        path = self.owned(path, leaf_symlink=True)
        if not (path.exists() or path.is_symlink()):
            return
        for mounted in self.mounted_paths():
            if mounted == path or mounted.is_relative_to(path):
                raise ValueError('Cannot delete a mounted work path: ' + str(mounted))
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            if os.name == 'nt':
                win_native_compat.fast_rmtree(path)
            else:
                shutil.rmtree(path)
        else:
            if os.name == 'nt':
                _win_k32.SetFileAttributesW(str(path), 0x80)
            path.unlink()

    def mounted_paths(self) -> set:
        if os.name == 'nt' or (self is not None and getattr(self, 'backend', None) == 'windows-native'):
            return set()
        result = set()
        def unescape(value):
            return re.sub(r'\\([0-7]{3})', lambda found: chr(int(found.group(1), 8)), value)
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            fields = line.split()
            if len(fields) >= 5:
                result.add(Path(unescape(fields[4])))
        return result

    def event(self, kind: str, strict=False, **values) -> None:
        item = {'kind': kind, 'time': time.time(), 'job_id': self.job.get('job_id'), **values}
        line = json.dumps(item, ensure_ascii=False)
        durable = kind not in ('log', 'log-batch', 'space', 'transfer', 'command-started')
        with self._events_lock:
            if self._events_fp is None:
                self.events_path.parent.mkdir(parents=True, exist_ok=True)
                self._events_fp = self.events_path.open('a', encoding='utf-8')
            self._events_fp.write(line + '\n')
            if durable:
                self._events_fp.flush()
        self.transport.send_event(item, strict=strict)
        if kind not in ('log', 'log-batch', 'space', 'transfer'):
            print(line, flush=True)

    def save_state(self) -> None:
        self.state['updated_at'] = time.time()
        self.state['peak_work_disk_used_bytes'] = max(self.peak_used, self.state.get('peak_work_disk_used_bytes', 0))
        atomic_json(self.owned(self.work / 'guest-state.json'), self.state)

    def check_cancel(self) -> None:
        if self.controls.cancelled.is_set():
            raise Cancelled('构建已取消；已完成阶段和最小恢复现场已保存。')

    def initialize(self, job: dict) -> None:
        if not isinstance(job, dict) or job.get('action') not in ('build', 'diagnose'):
            raise ValueError('Invalid private appliance job')
        identifier = str(job.get('job_id') or '')
        if not SAFE_ID.fullmatch(identifier):
            raise ValueError('A stable ASCII job_id is required')
        for flag in ('resume', 'retain_work'):
            if flag in job and type(job[flag]) is not bool:
                raise ValueError('Invalid job boolean: ' + flag)
        if not isinstance(job.get('transfers', {}), dict):
            raise ValueError('Invalid host transfer ledger')
        custom_patch_date = validate_security_patch_date(job.get('security_patch_date'))
        self.actual_runtime_build_id = validate_execution_runtime(job)
        resolved_backend = (job.get('backend') or self.backend or os.environ.get('OP13_BACKEND')
                            or ('windows-native' if os.name == 'nt' else 'appliance'))
        if resolved_backend not in ('appliance', 'linux-native', 'windows-native'):
            raise ValueError('Unsupported execution backend: ' + str(resolved_backend))
        self.backend = resolved_backend
        if job.get('base'):
            self.base = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(job['base'])))
        if job.get('donor'):
            self.donor = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(job['donor'])))
        if job.get('host_out'):
            self.host_out = Path(os.path.abspath(win_native_compat.strip_verbatim_prefix(job['host_out'])))
        self.work.mkdir(parents=True, exist_ok=True)
        if self.backend == 'windows-native' and os.name == 'nt':
            win_native_compat.enable_case_sensitive_dir(self.work)
            if not win_native_compat.is_case_sensitive_dir(self.work):
                raise RuntimeError(
                    'Windows NTFS case-sensitivity could not be enabled on work directory: '
                    + str(self.work) + ' (required to avoid APK/smali case collisions)'
                )
        self.owned(self.work, root_allowed=True)
        marker = self.work / '.op13-guest-owned.json'
        if marker.is_file():
            binding = json.loads(marker.read_text())
            if binding.get('schema') != 1 or binding.get('job_id') != identifier:
                raise ValueError('Work disk belongs to another job')
            if not job.get('resume'):
                raise ValueError('Populated work disk requires resume=true')
        else:
            if any(path.name != 'lost+found' for path in self.work.iterdir()):
                raise ValueError('New job requires an empty, dedicated work disk')
            atomic_json(marker, {'schema': 1, 'job_id': identifier, 'created_at': time.time()})
        self.job = dict(job, job_id=identifier, security_patch_date=custom_patch_date)
        subdirs = ('records', 'out', 'tmp', 'cache', 'state', 'locks')
        if self.backend == 'windows-native':
            subdirs += ('project',)
        for name in subdirs:
            sub = self.owned(self.work / name)
            sub.mkdir(exist_ok=True)
            if self.backend == 'windows-native' and os.name == 'nt':
                win_native_compat.enable_case_sensitive_dir(sub)
        state_path = self.owned(self.work / 'guest-state.json')
        if state_path.is_file():
            self.state = json.loads(state_path.read_text())
            if self.state.get('schema') != 2 or self.state.get('job_id') != identifier:
                raise ValueError('Invalid private job recovery state')
            if self.state.get('security_patch_date') != custom_patch_date:
                raise ValueError('Resume security_patch_date differs from the preserved job')
        else:
            disk = os.statvfs(self.work)
            initial_used = 0 if self.backend == 'windows-native' else (disk.f_blocks - disk.f_bfree) * disk.f_frsize
            self.state = {'schema': 2, 'job_id': identifier, 'action': job['action'],
                          'security_patch_date': custom_patch_date,
                          'stages': {}, 'transfers': {}, 'status': 'running',
                          'initial_work_disk_used_bytes': initial_used,
                          'input_logical_bytes': 0, 'import_entries': 0,
                          'hashes_calculated': False, 'image_readback_performed': False,
                          'device_boot_verified': False}
        if self.state['action'] != job['action']:
            raise ValueError('Resume action differs from the preserved job')
        if job.get('resume_constraints') is not None:
            self.phase_order = framework_phase_order(self.port)
        validate_resume_constraints(job, self.state, self.phase_order)
        self.resume_constraints_validated = True
        for value in self.state['stages'].values():
            if value.get('status') == 'running':
                value.update(status='interrupted', interrupted_at=time.time())
        self.peak_used = self.state.get('peak_work_disk_used_bytes', 0)
        os.environ.pop('OP13_DEX_DAEMON_PORT', None)
        os.environ.pop('OP13_DEX_DAEMON_TOKEN', None)
        os.environ.update(PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(self.work / 'tmp'),
                          XDG_CACHE_HOME=str(self.work / 'cache'),
                          XDG_DATA_HOME=str(self.work / 'cache/data'),
                          XDG_STATE_HOME=str(self.work / 'state'),
                          XDG_RUNTIME_DIR=str(self.work / 'locks'),
                          PRIVACY_PATCH_RECORD=str(self.work / 'records/privacy'),
                          OP13_REPAIR_BUILD_LOCK=str(self.work / 'locks/repair-build.lock'))
        existing_pp = os.environ.get('PYTHONPATH', '')
        guest_pp = str(GUEST_DIR)
        if guest_pp not in existing_pp.split(os.pathsep):
            os.environ['PYTHONPATH'] = guest_pp + (os.pathsep + existing_pp if existing_pp else '')
        if self.backend == 'windows-native':
            os.environ['OP13_BACKEND'] = 'windows-native'
            os.environ['TEMP'] = str(self.work / 'tmp')
            os.environ['TMP'] = str(self.work / 'tmp')
            os.environ['OP13_XATTR_DIR'] = str(self.work / 'state/xattrs')
            if os.name == 'nt':
                msys_tokens = os.environ.get('MSYS', '').split()
                for token in ('winsymlinks:sys', 'disable_pcon'):
                    if token not in msys_tokens:
                        msys_tokens.append(token)
                os.environ['MSYS'] = ' '.join(msys_tokens)
                os.environ['LANG'] = 'C.UTF-8'
                os.environ['LC_ALL'] = 'C.UTF-8'
            rt_root = os.environ.get('OP13_RUNTIME_ROOT')
            if rt_root and Path(rt_root).is_dir():
                rt = Path(rt_root)
                extra_bins = [str(rt / rel) for rel in (
                    'tools/python', 'tools/jdk/bin', 'tools/bin', 'tools/erofs', 'tools/e2fs', 'usr/bin'
                ) if (rt / rel).is_dir()]
                cur_path = os.environ.get('PATH', '')
                cur_entries = {os.path.normcase(p) for p in cur_path.split(os.pathsep) if p}
                prepend = [p for p in extra_bins if os.path.normcase(p) not in cur_entries]
                if prepend:
                    os.environ['PATH'] = os.pathsep.join(prepend + ([cur_path] if cur_path else []))
        java_home = self.work / 'cache/java-home'
        java_home.mkdir(exist_ok=True)
        flags = '-Dfile.encoding=UTF-8 -Duser.home=' + java_home.as_posix() + ' -Djava.io.tmpdir=' + (self.work / 'tmp').as_posix()
        os.environ['JAVA_TOOL_OPTIONS'] = (os.environ.get('JAVA_TOOL_OPTIONS', '') + ' ' + flags).strip()
        if os.name != 'nt':
            camera_tools = str(self.port / 'devices/oneplus13/camera_c17/tools')
            os.environ['PATH'] = camera_tools + os.pathsep + os.environ.get('PATH', '')
        if not os.environ.get('OP13_POLICY_HEAP'):
            if os.name == 'nt':
                total_mib = win_native_compat.total_physical_memory_mib()
                heap = max(768, min(4096, total_mib // 2 // 256 * 256))
            else:
                try:
                    match = re.search(r'^MemTotal:\s+(\d+)\s+kB', Path('/proc/meminfo').read_text(), re.M)
                    heap = max(768, min(4096, int(match.group(1)) // 1024 // 2 // 256 * 256))
                except (OSError, AttributeError):
                    heap = 2048
            os.environ['OP13_POLICY_HEAP'] = str(heap) + 'm'
        if job['action'] == 'build':
            self.phase_order = framework_phase_order(self.port)
            saved_order = self.state.get('phase_order')
            if saved_order is not None and saved_order != list(self.phase_order):
                raise RuntimeError('Preserved job belongs to a different framework phase order')
            self.state['phase_order'] = list(self.phase_order)
            self.dolby_migration = dolby_migration.for_worker(self)
            if self.dolby_migration is not None:
                self.dolby_migration.prepare()
        atomic_json(self.work / 'records/job.json', self.job)
        self.save_state()

    def space(self, full=False) -> dict:
        disk = os.statvfs(self.work)
        categories = None
        if full:
            if self.backend == 'windows-native':
                roots = ('project', 'records', 'tmp', 'out', 'cache', 'state')
            else:
                roots = ('lower', 'upper', 'records', 'tmp', 'out', 'cache', 'state')
                if not (self.work / 'lower').exists():
                    roots += ('inputs',)
            categories = {name: tree_usage(self.work / name) for name in roots}
        if self.backend == 'windows-native':
            if categories is not None:
                used = sum(row['allocated_bytes'] for row in categories.values())
                self._last_work_used = used
            else:
                used = self._last_work_used
            initial = 0
        else:
            used = (disk.f_blocks - disk.f_bfree) * disk.f_frsize
            initial = self.state.get('initial_work_disk_used_bytes', used)
        self.peak_used = max(self.peak_used, used)
        value = {'stage': self.active_stage, 'work_disk_used_bytes': used,
                 'work_disk_capacity_bytes': disk.f_blocks * disk.f_frsize,
                 'work_disk_free_bytes': disk.f_bavail * disk.f_frsize,
                 'job_allocated_bytes': max(0, used - initial),
                 'peak_work_disk_used_bytes': self.peak_used,
                 'input_logical_bytes': self.state.get('input_logical_bytes', 0),
                 'sparse_capacity_is_usage': False}
        if categories is not None:
            value['categories'] = categories
            value['reclaimable_bytes'] = sum(categories[name]['allocated_bytes']
                                             for name in ('tmp', 'out', 'cache'))
            value['unique_tree_logical_bytes'] = sum(row['logical_bytes'] for row in categories.values())
            value['unique_tree_allocated_bytes'] = sum(row['allocated_bytes'] for row in categories.values())
        self.event('space', **value)
        if full:
            with (self.work / 'records/space.jsonl').open('a', encoding='utf-8') as output:
                output.write(json.dumps(dict(time=time.time(), **value)) + '\n')
            self.save_state()
        return value

    def begin_stage(self, name: str) -> int:
        self.check_cancel()
        self.active_stage = name
        prior = self.state['stages'].get(name, {})
        attempt = prior.get('attempt', 0) + 1
        self.state['stages'][name] = {'status': 'running', 'attempt': attempt,
                                      'started_at': time.time(), 'previous_status': prior.get('status')}
        self.save_state()
        self.event('phase', label=name, status='running', attempt=attempt)
        self.space(full=False)
        return attempt

    def end_stage(self, name: str, **values) -> None:
        self.state['stages'][name].update(status='succeeded', finished_at=time.time(), **values)
        self.save_state()
        self.event('phase', label=name, status='completed', **values)
        self.space(full=True)

    def completed(self, name: str) -> bool:
        if name == dolby_migration.STAGE and self.dolby_migration is not None:
            return self.dolby_migration.completed()
        return self.state['stages'].get(name, {}).get('status') == 'succeeded'

    def command(self, arguments, label: str, *, accepted=(0,), required=None) -> int:
        log = self.owned(self.work / 'records/commands' / (label.replace(':', '-') + '.log'))
        log.parent.mkdir(parents=True, exist_ok=True)
        command = list(map(str, arguments))
        if os.name == 'nt' and command:
            exe = command[0]
            if exe == 'python3' and not shutil.which('python3'):
                command[0] = sys.executable
            else:
                resolved_exe = shutil.which(exe)
                if resolved_exe:
                    command[0] = resolved_exe
        started = time.monotonic()
        found = required is None
        self.event('command-started', label=label, command=command)
        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        buffered = ''
        last_space = time.monotonic()
        if os.name == 'nt':
            hjob = _create_kill_on_close_job()
            try:
                proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, bufsize=0)
            except BaseException:
                if hjob is not None:
                    _win_k32.CloseHandle(ctypes.c_void_p(hjob))
                raise
            proc._op13_job_handle = hjob
            if hjob is not None:
                if not _win_k32.AssignProcessToJobObject(ctypes.c_void_p(hjob), ctypes.c_void_p(int(proc._handle))):
                    _win_k32.CloseHandle(ctypes.c_void_p(hjob))
                    proc._op13_job_handle = None
        else:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    start_new_session=True, bufsize=0)
        chunk_queue: queue.Queue[bytes | None] = queue.Queue()

        def _pipe_reader(pipe) -> None:
            try:
                while True:
                    data = pipe.read(65536)
                    if not data:
                        break
                    chunk_queue.put(data)
            except (OSError, ValueError):
                pass
            finally:
                chunk_queue.put(None)

        reader = threading.Thread(target=_pipe_reader, args=(proc.stdout,), name='op13-cmd-out', daemon=True)
        reader.start()
        eof = False
        log_batch: list[str] = []
        last_batch_flush = time.monotonic()

        def _flush_log_batch() -> None:
            nonlocal last_batch_flush
            if log_batch:
                self.event('log-batch', label=label, lines=list(log_batch))
                log_batch.clear()
            last_batch_flush = time.monotonic()

        try:
            with log.open('a', encoding='utf-8') as output:
                output.write('\n--- attempt at ' + str(time.time()) + ' ---\n')
                while not eof:
                    self.check_cancel()
                    chunks = []
                    try:
                        first = chunk_queue.get(timeout=0.05 if log_batch else 0.25)
                        chunks.append(first)
                        while first is not None:
                            chunks.append(chunk_queue.get_nowait())
                            if chunks[-1] is None:
                                break
                    except queue.Empty:
                        pass
                    wrote_text = False
                    for chunk in chunks:
                        if chunk is None:
                            eof = True
                            buffered += decoder.decode(b'', final=True)
                            break
                        text = decoder.decode(chunk)
                        if required and required in buffered + text:
                            found = True
                        output.write(text)
                        wrote_text = True
                        print(text, end='', flush=True)
                        buffered += text
                        while '\n' in buffered or len(buffered) > 65536:
                            if '\n' in buffered:
                                line, buffered = buffered.split('\n', 1)
                            else:
                                line, buffered = buffered[:65536], buffered[65536:]
                            log_batch.append(line.rstrip('\r'))
                            if len(log_batch) >= 64:
                                _flush_log_batch()
                    if wrote_text:
                        output.flush()
                    if log_batch and (eof or time.monotonic() - last_batch_flush >= 0.05):
                        _flush_log_batch()
                    if time.monotonic() - last_space > 5:
                        self.space()
                        self.save_state()
                        last_space = time.monotonic()
                if buffered:
                    log_batch.append(buffered.rstrip('\r\n'))
                _flush_log_batch()
                while proc.poll() is None:
                    self.check_cancel()
                    time.sleep(0.1)
                code = proc.wait()
        except BaseException:
            self.terminate_process_group(proc)
            raise
        finally:
            if proc.stdout:
                proc.stdout.close()
            reader.join(timeout=2)
            if os.name == 'nt':
                hjob = getattr(proc, '_op13_job_handle', None)
                if hjob is not None:
                    _win_k32.CloseHandle(ctypes.c_void_p(hjob))
                    proc._op13_job_handle = None
        self.event('command', label=label, exit_code=code,
                   seconds=round(time.monotonic() - started, 3))
        if code not in accepted or not found:
            raise RuntimeError(label + ' failed with exit ' + str(code) + '; see ' + str(log.relative_to(self.work)))
        return code

    @staticmethod
    def terminate_process_group(proc) -> None:
        if os.name == 'nt':
            hjob = getattr(proc, '_op13_job_handle', None)
            if hjob is not None:
                _win_k32.TerminateJobObject(ctypes.c_void_p(hjob), 1)
                _win_k32.CloseHandle(ctypes.c_void_p(hjob))
                proc._op13_job_handle = None
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            proc.poll()
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        # The group leader can exit on TERM while one child ignores it. Kill
        # the preserved group even when proc.wait would already succeed.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=3)

    def source_profile(self, root: Path):
        dna = root / 'DNA_config'
        normal = root / 'config'
        if dna.is_dir() and not dna.is_symlink():
            return dna, {'file_contexts': '{part}_contexts.txt', 'fs_config': '{part}_fsconfig.txt',
                         'fs_options': '{part}_fs_options'}
        if normal.is_dir() and not normal.is_symlink():
            return normal, {key: '{part}_' + key for key in ('file_contexts', 'fs_config', 'fs_options')}
        raise ValueError('Input has no current DNA_config or config metadata profile')

    def _receive_inputs_windows_direct(self, attempt: int) -> None:
        if not self.base or not self.donor or not self.base.is_dir() or not self.donor.is_dir():
            raise ValueError('windows-native build requires existing --base and --donor directories')
        for label, source in (('base', self.base), ('donor', self.donor)):
            if source.is_relative_to(self.work) or self.work.is_relative_to(source):
                raise ValueError('Read-only input directory cannot overlap private work directory: ' + str(source))
            profile, templates = self.source_profile(source)
            for part in REQUIRED_INPUTS[label]:
                tree = source / part
                if not tree.is_dir():
                    raise ValueError('Missing unpacked input partition: ' + label + '/' + part)
                for kind in ('file_contexts', 'fs_config'):
                    path = profile / templates[kind].format(part=part)
                    if not path.is_file():
                        raise ValueError('Missing input metadata: ' + str(path))
            for part in (('vendor', 'odm') if label == 'base' else ('system', 'system_ext', 'product')):
                path = profile / templates['fs_options'].format(part=part)
                if not path.is_file():
                    raise ValueError('Final IMG requires original filesystem options/UUID: ' + str(path))
        count = total = 0
        scanned_roots = []
        seen_pairs = set()
        for label, part in PROJECT_MAP.values():
            if (label, part) in seen_pairs:
                continue
            seen_pairs.add((label, part))
            scanned_roots.append((self.base if label == 'base' else self.donor) / part)
        if os.name == 'nt':
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(scanned_roots)))) as pool:
                futures = [pool.submit(win_native_compat.fast_tree_usage, tree) for tree in scanned_roots]
                for fut in futures:
                    self.check_cancel()
                    usage = fut.result()
                    count += usage['inodes']
                    total += usage['logical_bytes']
                    self.state.update(input_logical_bytes=total, import_entries=count)
                    self.space()
        else:
            for tree in scanned_roots:
                self.check_cancel()
                usage = tree_usage(tree)
                count += usage['inodes']
                total += usage['logical_bytes']
                self.state.update(input_logical_bytes=total, import_entries=count)
                self.space()
        self.state.update(input_logical_bytes=total, import_entries=count)
        atomic_json(self.work / 'records/import.json', {
            'attempt': attempt, 'entries': count, 'logical_bytes': total,
            'links_restored': 0, 'inputs_transferred_once': True,
            'mode': 'windows-native-direct', 'base': str(self.base), 'donor': str(self.donor),
        })
        self.end_stage('import-inputs', entries=count, logical_bytes=total)

    def receive_inputs(self) -> None:
        attempt = self.begin_stage('import-inputs')
        if self.backend == 'windows-native' and (self.base is not None or self.donor is not None):
            self._receive_inputs_windows_direct(attempt)
            return
        root = self.owned(self.work / 'inputs')
        if root.exists():
            self.delete(root)
        root.mkdir()
        count = total = 0
        seen = set()
        with self.transport.request('inputs.tar', timeout=30) as stream, tarfile.open(fileobj=stream, mode='r|') as archive:
            for member in archive:
                self.check_cancel()
                rel = PurePosixPath(member.name)
                allowed = rel.parts and rel.parts[0] in REQUIRED_INPUTS
                if len(rel.parts) > 1 and allowed:
                    allowed = rel.parts[1] in REQUIRED_INPUTS[rel.parts[0]] + OPTIONAL_INPUTS[rel.parts[0]] + ('config', 'DNA_config')
                if (not allowed or rel.is_absolute() or '..' in rel.parts or '\\' in member.name
                        or '\x00' in member.name or rel.as_posix() != member.name.rstrip('/')
                        or rel.as_posix() in seen):
                    raise ValueError('Unsafe or duplicate input archive path: ' + member.name)
                seen.add(rel.as_posix())
                target = self.owned(root.joinpath(*rel.parts))
                target.parent.mkdir(parents=True, exist_ok=True)
                if member.isdir():
                    target.mkdir(exist_ok=True)
                elif member.issym():
                    if not member.linkname or '\x00' in member.linkname or len(member.linkname) > 65535:
                        raise ValueError('Invalid input symlink target')
                    # Defer link restoration until every archive member is safe.
                    with target.open('xb') as output:
                        output.write(b'!<symlink>' + member.linkname.encode('utf-16') + b'\0\0')
                elif member.isfile():
                    if member.size > os.statvfs(self.work).f_bavail * os.statvfs(self.work).f_frsize:
                        raise RuntimeError('Input file cannot fit on the private work disk')
                    source = archive.extractfile(member)
                    if source is None:
                        raise ValueError('Input archive file has no contents')
                    with target.open('xb') as output:
                        remaining = member.size
                        while remaining:
                            self.check_cancel()
                            chunk = source.read(min(1024 * 1024, remaining))
                            if not chunk:
                                raise ValueError('Truncated input archive file: ' + member.name)
                            output.write(chunk)
                            remaining -= len(chunk)
                    target.chmod(member.mode & 0o777)
                    os.utime(target, (member.mtime, member.mtime), follow_symlinks=False)
                    total += member.size
                else:
                    raise ValueError('Input must contain regular files, directories or symlinks; hard links and devices are rejected')
                count += 1
                if count % 256 == 0:
                    self.state.update(input_logical_bytes=total, import_entries=count)
                    self.space()
        for label, required in REQUIRED_INPUTS.items():
            source = self.owned(root / label)
            profile, templates = self.source_profile(source)
            for part in required:
                tree = self.owned(source / part)
                if not tree.is_dir():
                    raise ValueError('Missing unpacked input partition: ' + label + '/' + part)
                for kind in ('file_contexts', 'fs_config'):
                    path = self.owned(profile / templates[kind].format(part=part))
                    if not path.is_file():
                        raise ValueError('Missing input metadata: ' + str(path))
            for part in (('vendor', 'odm') if label == 'base' else ('system', 'system_ext', 'product')):
                path = self.owned(profile / templates['fs_options'].format(part=part))
                if not path.is_file():
                    raise ValueError('Final IMG requires original filesystem options/UUID: ' + str(path))
        links = self.restore_markers(root)
        self.state.update(input_logical_bytes=total, import_entries=count)
        atomic_json(self.work / 'records/import.json', {'attempt': attempt, 'entries': count,
                    'logical_bytes': total, 'links_restored': links, 'inputs_transferred_once': True})
        self.end_stage('import-inputs', entries=count, logical_bytes=total)

    def restore_markers(self, root: Path) -> int:
        conversions = 0
        with (self.work / 'records/symlink-restoration.jsonl').open('a', encoding='utf-8') as listing:
            for directory, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = [name for name in dirs if not (Path(directory) / name).is_symlink()]
                for name in files:
                    path = Path(directory) / name
                    if path.is_symlink():
                        continue
                    with path.open('rb') as source:
                        header = source.read(10)
                        if header != b'!<symlink>':
                            continue
                        raw = source.read(65538)
                    if len(raw) > 65536 or not raw.startswith(b'\xff\xfe'):
                        raise ValueError('Unsupported input symlink marker: ' + str(path))
                    target = raw[2:].decode('utf-16-le').rstrip('\x00')
                    if not target or '\x00' in target:
                        raise ValueError('Malformed input symlink marker')
                    path.unlink()
                    path.symlink_to(target)
                    listing.write(json.dumps({'path': str(path.relative_to(root)), 'target': target}, ensure_ascii=False) + '\n')
                    conversions += 1
        return conversions

    def layout_path(self) -> Path:
        return self.work / 'records/input-layout.json'

    def create_layout(self) -> dict:
        lower = self.owned(self.work / 'lower')
        lower.mkdir(exist_ok=True)
        path = self.layout_path()
        if path.is_file():
            return json.loads(path.read_text())
        selected = {(label, part): target for target, (label, part) in PROJECT_MAP.items()}
        rows = []
        for label, parts in REQUIRED_INPUTS.items():
            for part in parts + OPTIONAL_INPUTS[label]:
                source = self.work / 'inputs' / label / part
                if not source.is_dir():
                    continue
                target = selected.get((label, part), '.input-sources/' + label + '/' + part)
                rows.append({'input': label + '/' + part, 'lower': target, 'moved': False,
                             'source_partition': part, 'project_partition': selected.get((label, part))})
        result = {'schema': 1, 'job_id': self.job['job_id'], 'rows': rows,
                  'single_physical_input_copy': True, 'config_initialized': False}
        atomic_json(path, result)
        return result

    def apply_input_permissions(self, tree: Path, metadata: Path, part: str) -> int:
        count = 0
        is_nt = os.name == 'nt'
        for line in metadata.read_text(encoding='utf-8').splitlines():
            fields = line.split()
            if len(fields) < 4 or fields[0].startswith('#'):
                continue
            key = fields[0].rstrip('/')
            if key in ('', '/', part):
                relative = ''
            elif key.startswith(part + '/'):
                relative = key[len(part) + 1:]
            else:
                continue
            rel = PurePosixPath(relative)
            if rel.is_absolute() or '..' in rel.parts:
                raise ValueError('Unsafe source fsconfig path')
            uid, gid, mode = int(fields[1]), int(fields[2]), int(fields[3], 8)
            if is_nt:
                count += 1
                continue
            path = tree.joinpath(*rel.parts)
            if any(node.is_symlink() for node in path.parents if node.is_relative_to(tree)):
                raise ValueError('Source metadata traverses a symlink: ' + str(path))
            if not path.exists() and not path.is_symlink():
                continue
            info = path.lstat()
            if (info.st_uid, info.st_gid) != (uid, gid):
                os.chown(path, uid, gid, follow_symlinks=False)
            if not path.is_symlink() and stat.S_IMODE(info.st_mode) != mode:
                os.chmod(path, mode)
            count += 1
        return count

    def _assemble_windows_native(self) -> None:
        base_root = self.base if self.base is not None else self.owned(self.work / 'inputs/base')
        donor_root = self.donor if self.donor is not None else self.owned(self.work / 'inputs/donor')
        if not base_root.is_dir() or not donor_root.is_dir():
            raise ValueError('Missing base or donor source root for windows-native assembly')
        project = self.owned(self.work / 'project')
        project.mkdir(exist_ok=True)
        if os.name == 'nt':
            win_native_compat.enable_case_sensitive_dir(project)
        path = self.layout_path()
        if path.is_file():
            layout = json.loads(path.read_text(encoding='utf-8'))
            if layout.get('job_id') != self.job['job_id'] or layout.get('mode') != 'windows-native':
                raise ValueError('Incompatible preserved input layout')
        else:
            layout = {'schema': 1, 'mode': 'windows-native', 'job_id': self.job['job_id'],
                      'staged': {}, 'config_initialized': False}
            atomic_json(path, layout)
        cpus = max(1, min(12, int(self.job.get('cpus') or os.environ.get('OP13_CPUS') or os.cpu_count() or 8)))

        is_nt = os.name == 'nt'
        raw_scandir = win_native_compat._ORIG_SCANDIR if is_nt else os.scandir
        copy_file_w = win_native_compat._kernel32.CopyFileW if is_nt else None
        set_attrs_w = win_native_compat._kernel32.SetFileAttributesW if is_nt else None
        to_verbatim = win_native_compat._win_verbatim if is_nt else str

        def _stage_batch(batch: list[tuple[str, str, int, int, str | None]]) -> None:
            for src_item, dst_item, sz, attrs, preset_target in batch:
                self.check_cancel()
                if preset_target is not None:
                    if is_nt:
                        win_native_compat.write_cygwin_symlink(dst_item, preset_target)
                    else:
                        os.symlink(preset_target, dst_item)
                    continue
                if is_nt:
                    # Detect Cygwin symlinks via FILE_ATTRIBUTE_SYSTEM (0x04) or <4096 even-size header (exFAT-safe)
                    sym_target = None
                    if 16 <= sz <= 65548 and not (sz & 1) and ((attrs & 0x04) or (sz < 4096 and not src_item.endswith(win_native_compat._NON_SYMLINK_SUFFIXES))):
                        try:
                            with win_native_compat.io.FileIO(src_item, 'r') as fh:
                                hdr = fh.read(12)
                                if hdr == win_native_compat.CYGWIN_SYMLINK_HEADER:
                                    payload = fh.read(65540)
                                    if len(payload) >= 2 and (len(payload) & 1) == 0:
                                        decoded = payload.decode('utf-16-le')
                                        if decoded.endswith('\x00') and len(decoded) > 1 and '\x00' not in decoded[:-1]:
                                            sym_target = decoded[:-1]
                        except (OSError, UnicodeDecodeError):
                            sym_target = None
                    if sym_target is not None:
                        win_native_compat.write_cygwin_symlink(dst_item, sym_target)
                        continue
                    vsrc = to_verbatim(src_item)
                    vdst = to_verbatim(dst_item)
                    if not copy_file_w(vsrc, vdst, 0):
                        err = ctypes.get_last_error()
                        raise OSError(err, f'CopyFileW failed (WinError {err}): {src_item} -> {dst_item}')
                    if attrs & 0x01:
                        cleared = attrs & ~0x01
                        set_attrs_w(vdst, cleared if cleared else 0x80)
                else:
                    shutil.copyfile(src_item, dst_item)
                    st = os.lstat(src_item)
                    os.utime(dst_item, (st.st_atime, st.st_mtime))

        for target, (label, part) in PROJECT_MAP.items():
            self.check_cancel()
            src_tree = (base_root if label == 'base' else donor_root) / part
            if not src_tree.is_dir():
                raise ValueError('Missing source partition for ' + target + ': ' + str(src_tree))
            dst_tree = self.owned(project / target)
            if layout['staged'].get(target) and dst_tree.is_dir():
                continue
            if dst_tree.exists() or dst_tree.is_symlink():
                self.delete(dst_tree)
            dst_tree.mkdir(parents=True, exist_ok=True)
            if is_nt:
                win_native_compat.enable_case_sensitive_dir(dst_tree)
            cs_inherited: bool | None = None
            work_items: list[tuple[str, str, int, int, str | None]] = []
            dir_stack: list[tuple[str, str]] = [(str(src_tree), str(dst_tree))]
            while dir_stack:
                self.check_cancel()
                cur_src, cur_dst = dir_stack.pop()
                with raw_scandir(cur_src) as it:
                    for entry in it:
                        name = entry.name
                        s_path = entry.path
                        d_path = os.path.join(cur_dst, name)
                        st = entry.stat(follow_symlinks=False)
                        attrs = getattr(st, 'st_file_attributes', 0) if is_nt else 0
                        if (is_nt and (attrs & 0x400)) or stat.S_ISLNK(st.st_mode):
                            link_target = win_native_compat._ORIG_READLINK(s_path) if is_nt else os.readlink(s_path)
                            work_items.append((s_path, d_path, 0, attrs, link_target))
                        elif (is_nt and (attrs & 0x10)) or stat.S_ISDIR(st.st_mode):
                            try:
                                os.mkdir(d_path)
                            except FileExistsError:
                                pass
                            if is_nt:
                                if cs_inherited is None:
                                    cs_inherited = win_native_compat.is_case_sensitive_dir(d_path)
                                    if not cs_inherited:
                                        win_native_compat.enable_case_sensitive_dir(d_path)
                                elif not cs_inherited:
                                    win_native_compat.enable_case_sensitive_dir(d_path)
                            dir_stack.append((s_path, d_path))
                        else:
                            work_items.append((s_path, d_path, int(st.st_size), attrs, None))
            if work_items:
                batch_size = 256
                batches = [work_items[i:i + batch_size] for i in range(0, len(work_items), batch_size)]
                with concurrent.futures.ThreadPoolExecutor(max_workers=cpus) as pool:
                    futures = [pool.submit(_stage_batch, batch) for batch in batches]
                    for fut in futures:
                        self.check_cancel()
                        fut.result()
            layout['staged'][target] = True
            atomic_json(path, layout)
            self.space()

        if not layout.get('config_initialized'):
            config = self.owned(project / 'config')
            config.mkdir(exist_ok=True)
            if os.name == 'nt':
                win_native_compat.enable_case_sensitive_dir(config)
            metadata_rows = []
            for target, (label, part) in PROJECT_MAP.items():
                src_root = base_root if label == 'base' else donor_root
                profile, templates = self.source_profile(src_root)
                for kind in ('fs_config', 'file_contexts', 'fs_options'):
                    source = profile / templates[kind].format(part=part)
                    if not source.is_file():
                        if kind == 'fs_options':
                            continue
                        raise ValueError('Missing source metadata for ' + target)
                    contents = source.read_text(encoding='utf-8')
                    if target != part and kind != 'fs_options':
                        prefix = '/' if kind == 'file_contexts' else ''
                        old = prefix + part
                        lines = []
                        for line in contents.splitlines():
                            if line.startswith((old + '/', old + '\\/', old + ' ')):
                                line = prefix + target + line[len(old):]
                            lines.append(line)
                        contents = '\n'.join(lines) + '\n'
                    (config / (target + '_' + kind)).write_text(contents, encoding='utf-8', newline='\n')
                applied = self.apply_input_permissions(project / target, config / (target + '_fs_config'), target)
                metadata_rows.append({'partition': target, 'entries_applied': applied})
            atomic_json(config / 'parts_info', {part: 'erofs' for part in IMAGE_PARTS})
            atomic_json(project / '.port-sources.json', {
                'schema': 1, 'base': str(base_root), 'donor': str(donor_root)})
            (project / '.baseline_assembled').write_text(
                'ColorOS vendor/odm + current Xiaomi system/system_ext/product; windows-native staged project\n',
                encoding='utf-8', newline='\n')
            atomic_json(self.work / 'records/assembly.json', {
                'partitions': metadata_rows, 'project_source_mapping': PROJECT_MAP,
                'full_tree_copy_performed': True, 'mode': 'windows-native'})
            layout['config_initialized'] = True
            atomic_json(path, layout)
        self.mount_project()
        self.end_stage('assemble', method='windows-native direct staging')

    def assemble(self) -> None:
        self.begin_stage('assemble')
        if self.backend == 'windows-native':
            self._assemble_windows_native()
            return
        layout = self.create_layout()
        for row in layout['rows']:
            self.check_cancel()
            source = self.owned(self.work / 'inputs' / row['input'])
            target = self.owned(self.work / 'lower' / row['lower'])
            if not row['moved']:
                if target.exists():
                    if source.exists() and any(source.iterdir()):
                        raise ValueError('Both input and lower contain a populated partition')
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(source, target)
                row['moved'] = True
                atomic_json(self.layout_path(), layout)
            source.mkdir(parents=True, exist_ok=True)
        if not layout['config_initialized']:
            config = self.work / 'lower/config'
            config.mkdir(exist_ok=True)
            metadata_rows = []
            for target, (label, part) in PROJECT_MAP.items():
                profile, templates = self.source_profile(self.work / 'inputs' / label)
                for kind in ('fs_config', 'file_contexts', 'fs_options'):
                    source = self.owned(profile / templates[kind].format(part=part))
                    if not source.is_file():
                        if kind == 'fs_options':
                            continue
                        raise ValueError('Missing source metadata for ' + target)
                    contents = source.read_text(encoding='utf-8')
                    if target != part and kind != 'fs_options':
                        prefix = '/' if kind == 'file_contexts' else ''
                        old = prefix + part
                        lines = []
                        for line in contents.splitlines():
                            if line.startswith((old + '/', old + '\\/', old + ' ')):
                                line = prefix + target + line[len(old):]
                            lines.append(line)
                        contents = '\n'.join(lines) + '\n'
                    (config / (target + '_' + kind)).write_text(contents, encoding='utf-8', newline='\n')
                applied = self.apply_input_permissions(self.work / 'lower' / target,
                                                       config / (target + '_fs_config'), target)
                metadata_rows.append({'partition': target, 'entries_applied': applied})
            atomic_json(config / 'parts_info', {part: 'erofs' for part in IMAGE_PARTS})
            atomic_json(self.work / 'lower/.port-sources.json', {
                'schema': 1, 'base': str(self.work / 'inputs/base'), 'donor': str(self.work / 'inputs/donor')})
            (self.work / 'lower/.baseline_assembled').write_text('ColorOS vendor/odm + current Xiaomi system/system_ext/product; single lower copy\n')
            atomic_json(self.work / 'records/assembly.json', {'partitions': metadata_rows,
                        'project_source_mapping': PROJECT_MAP, 'full_tree_copy_performed': False})
            layout['config_initialized'] = True
            atomic_json(self.layout_path(), layout)
        self.mount_project()
        self.end_stage('assemble', method='single physical lower + overlay metacopy')

    def bind_readonly(self, source: Path, target: Path) -> None:
        if target in self.mounted_paths():
            raise ValueError('Input alias is unexpectedly mounted: ' + str(target))
        self.command(['mount', '--bind', source, target], 'bind-' + target.relative_to(self.work).as_posix().replace('/', '-'))
        self.mounts.append(target)
        self.command(['mount', '-o', 'remount,bind,ro,noatime', target],
                     'readonly-' + target.relative_to(self.work).as_posix().replace('/', '-'))

    def mount_project(self) -> None:
        project = self.owned(self.work / 'project')
        if self.backend == 'windows-native':
            if not (project / '.baseline_assembled').is_file():
                raise ValueError('Incomplete windows-native assembled project')
            return
        if project in self.mounted_paths():
            return
        layout = json.loads(self.layout_path().read_text())
        if layout.get('job_id') != self.job['job_id'] or not layout.get('config_initialized'):
            raise ValueError('Incomplete or differently owned input layout')
        for row in layout['rows']:
            if not row.get('moved'):
                raise ValueError('Incomplete input partition relocation')
            source = self.owned(self.work / 'lower' / row['lower'])
            target = self.owned(self.work / 'inputs' / row['input'])
            if not source.is_dir() or not target.is_dir():
                raise ValueError('Preserved input layout is incomplete')
            self.bind_readonly(source, target)
        for label in REQUIRED_INPUTS:
            profile, _ = self.source_profile(self.work / 'inputs' / label)
            self.bind_readonly(profile, profile)
        lower = self.owned(self.work / 'lower')
        self.bind_readonly(lower, lower)
        upper = self.owned(self.work / 'upper')
        workdir = self.owned(self.work / 'overlay-work')
        for path in (upper, workdir, project):
            path.mkdir(exist_ok=True)
        # Extra ColorOS source partitions must remain visible through their
        # input aliases, without becoming extra APK search roots in project.
        hidden_sources = upper / '.input-sources'
        if not hidden_sources.exists():
            os.mknod(hidden_sources, stat.S_IFCHR | 0o600, os.makedev(0, 0))
        elif not stat.S_ISCHR(hidden_sources.lstat().st_mode) or hidden_sources.lstat().st_rdev != 0:
            raise ValueError('Private source-only tree is not hidden by an owned overlay whiteout')
        options = ('lowerdir=' + str(lower) + ',upperdir=' + str(upper)
                   + ',workdir=' + str(workdir) + ',metacopy=on,index=off,redirect_dir=on,xino=on')
        self.command(['mount', '-t', 'overlay', 'op13-project', '-o', options, project], 'mount-project-overlay')
        self.mounts.append(project)
        probe = self.work / 'upper/.port-sources.json'
        # Force metadata-only copy-up on an owned, tiny generated file, and
        # verify the feature instead of silently falling back to a full copy.
        os.chmod(project / '.port-sources.json', 0o644)
        if not probe.is_file():
            raise RuntimeError('Overlay metacopy probe did not copy metadata')
        try:
            os.getxattr(probe, 'trusted.overlay.metacopy')
        except OSError as error:
            raise RuntimeError('Kernel/runtime must support overlay metacopy=on') from error
        self.state['overlay'] = {'metacopy': True, 'redirect_dir': 'on', 'xino': True,
                                 'project': str(project), 'lower': str(lower)}
        self.save_state()

    def unmount_all(self) -> None:
        if os.name == 'nt' or self.backend == 'windows-native':
            self.mounts.clear()
            return
        candidates = list(self.mounts)
        if not candidates and self.layout_path().is_file():
            layout = json.loads(self.layout_path().read_text())
            candidates = [self.work / 'inputs' / row['input'] for row in layout['rows']]
            for label in REQUIRED_INPUTS:
                try:
                    candidates.append(self.source_profile(self.work / 'inputs' / label)[0])
                except ValueError:
                    pass
            candidates += [self.work / 'lower', self.work / 'project']
        errors = []
        for path in reversed(candidates):
            if path not in self.mounted_paths():
                continue
            result = subprocess.run(['umount', str(path)], capture_output=True, text=True)
            if result.returncode:
                errors.append(str(path) + ': ' + result.stderr.strip())
        self.mounts.clear()
        if errors:
            raise RuntimeError('Private job mounts are still busy: ' + '; '.join(errors))

    def adapter_command(self, action: str, **values):
        command = [sys.executable, '-u', '-B', self.adapter, action,
                   '--port', self.port, '--work', self.work]
        for name, value in values.items():
            command += ['--' + name.replace('_', '-'), str(value)]
        return command

    def trim(self) -> None:
        if os.name == 'nt' or self.backend == 'windows-native':
            row = {'time': time.time(), 'exit_code': None, 'output': '', 'error': '',
                   'dedicated_job_mount': False, 'skipped': 'windows-native directory mode'}
            with (self.work / 'records/trim.jsonl').open('a', encoding='utf-8') as output:
                output.write(json.dumps(row) + '\n')
            self.event('reclaim', method='fstrim', **row)
            return
        # fstrim accepts ordinary directories but would trim their entire
        # backing filesystem. Only the dedicated, marked job mount is ours.
        dedicated = self.work in self.mounted_paths() and (self.work / '.op13-guest-owned.json').is_file()
        if dedicated:
            result = subprocess.run(['fstrim', '-v', str(self.work)], capture_output=True, text=True)
            row = {'time': time.time(), 'exit_code': result.returncode,
                   'output': result.stdout.strip(), 'error': result.stderr.strip(),
                   'dedicated_job_mount': True}
        else:
            row = {'time': time.time(), 'exit_code': None, 'output': '', 'error': '',
                   'dedicated_job_mount': False, 'skipped': 'work directory is not a dedicated job mount'}
        with (self.work / 'records/trim.jsonl').open('a', encoding='utf-8') as output:
            output.write(json.dumps(row) + '\n')
        self.event('reclaim', method='fstrim', **row)

    def _file_allocated_bytes(self, fpath: Path) -> int:
        try:
            info = fpath.lstat()
        except FileNotFoundError:
            return 0
        if os.name == 'nt':
            return win_native_compat.allocated_bytes(fpath, info)
        return info.st_blocks * 512

    def _prune_phase_record_tree(self, target_root: Path, removed: list[str]) -> int:
        if not target_root.is_dir() or target_root.is_symlink():
            return 0
        prune_dirs = {'decoded', 'snapshot', 'resources', 'res', 'assets', 'classes',
                      '__pycache__', 'META-INF', 'original'}
        prune_files = {'original.archive', 'rebuilt.archive', 'patched.archive', 'aligned.archive'}
        prune_suffixes = {'.apk', '.jar', '.dex', '.arsc', '.class', '.vdex', '.odex', '.oat', '.art'}
        released = 0
        for directory, dirs, files in os.walk(target_root, followlinks=False):
            dir_path = Path(directory)
            keep_dirs = []
            for dname in dirs:
                dpath = dir_path / dname
                if dpath.is_symlink():
                    continue
                if dname in prune_dirs or dname == 'smali' or dname.startswith('smali_'):
                    if dname == 'decoded':
                        sidecars = dir_path / 'decoded-state-evidence'
                        for sidecar in dpath.glob('.*.json'):
                            if sidecar.is_file() and not sidecar.is_symlink():
                                sidecars.mkdir(exist_ok=True)
                                os.replace(sidecar, sidecars / sidecar.name)
                    released += tree_usage(dpath)['allocated_bytes']
                    self.delete(dpath)
                    removed.append(str(dpath.relative_to(self.work)))
                else:
                    keep_dirs.append(dname)
            dirs[:] = keep_dirs
            for fname in files:
                fpath = dir_path / fname
                if fpath.is_symlink():
                    continue
                if fname in prune_files or fpath.suffix.lower() in prune_suffixes:
                    released += self._file_allocated_bytes(fpath)
                    self.delete(fpath)
                    removed.append(str(fpath.relative_to(self.work)))
        return released

    def release_successful_phase(self, name: str) -> None:
        removed: list[str] = []
        released_bytes = 0
        if name == 'native':
            root = self.work / 'records/entry/native/carriers'
            if root.is_dir():
                carriers_before = tree_usage(root)['allocated_bytes']
                evidence = self.work / 'records/entry/native/carrier-inputs'
                for path in root.glob('*/input.json'):
                    target = evidence / path.parent.name / 'input.json'
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(path, target)
                session_names = {'archive.path', 'archive.kind', 'changed.entries',
                                 'runtime-target.entries', 'signing.before', 'ready', 'finalized'}
                for session in root.glob('*/session'):
                    for path in session.iterdir():
                        if path.name not in session_names or path.is_symlink() or not path.is_file():
                            continue
                        target = evidence / session.parent.name / 'session' / path.name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(path, target)
                self.delete(root)
                carriers_after = tree_usage(evidence)['allocated_bytes'] if evidence.exists() else 0
                released_bytes += max(0, carriers_before - carriers_after)
                removed.append(str(root.relative_to(self.work)))
            released_bytes += self._prune_phase_record_tree(self.work / 'records/entry/native', removed)
        elif name == 'privacy':
            latest = self.work / 'records/privacy/latest.json'
            if latest.is_file():
                manifest = json.loads(latest.read_text())
                if manifest.get('status') == 'project-apk-replacements-completed':
                    items = list(manifest.get('registry', {}).values()) or manifest.get('items', [])
                    for item in items:
                        patch = self.owned(Path(item['patch_result']))
                        if not patch.is_file():
                            continue
                        evidence = json.loads(patch.read_text())
                        verification = self.owned(Path(item['class_verification']))
                        if (not evidence.get('method_evidence') or not verification.is_file()
                                or json.loads(verification.read_text()).get('status') != 'all-classes-and-current-evidence-passed'):
                            continue
                        session = patch.parent / 'session'
                        decoded = session / 'decoded'
                        if decoded.is_dir():
                            sidecars = patch.parent / 'decoded-state-evidence'
                            for sidecar in decoded.glob('.*.json'):
                                if sidecar.is_file() and not sidecar.is_symlink():
                                    sidecars.mkdir(exist_ok=True)
                                    os.replace(sidecar, sidecars / sidecar.name)
                            released_bytes += tree_usage(decoded)['allocated_bytes']
                            self.delete(decoded)
                            removed.append(str(decoded.relative_to(self.work)))
                        for filename in ('original.archive', 'rebuilt.archive', 'patched.archive', 'aligned.archive'):
                            path = session / filename
                            if path.is_file():
                                released_bytes += self._file_allocated_bytes(path)
                                self.delete(path)
                                removed.append(str(path.relative_to(self.work)))
        released_bytes += self._prune_phase_record_tree(self.work / 'records/entry/phases' / name, removed)
        # TMPDIR is private and each patch command/process group has exited;
        # shared Settings finalize occurs inside the original group runner.
        for path in list((self.work / 'tmp').iterdir()):
            self.delete(path)
        if removed:
            with (self.work / 'records/decode-cleanup.jsonl').open('a', encoding='utf-8') as output:
                output.write(json.dumps({'phase': name, 'removed': removed,
                             'allocated_bytes_released': max(0, released_bytes),
                             'method_json_signing_material_and_privacy_candidates_retained': True}) + '\n')
            self.trim()

    def upload_image(self, part: str) -> int:
        image = self.owned(self.work / 'out/images' / (part + '.img'))
        if not image.is_file():
            raise RuntimeError('Successful partition pack did not produce an IMG: ' + part)
        relative = 'out/images/' + part + '.img'
        size = image.stat().st_size
        self.event('artifact', path=relative, bytes=size, status='transferring')
        if self.host_out is not None:
            dest = self.host_out / 'out/images' / (part + '.img')
            dest.parent.mkdir(parents=True, exist_ok=True)
            receiving = dest.parent / (dest.name + '.receiving')
            receiving.unlink(missing_ok=True)
            moved = False
            try:
                os.replace(image, dest)
                moved = True
            except OSError as exc:
                if exc.errno != errno.EXDEV and getattr(exc, 'winerror', None) != 17:
                    raise
            if not moved:
                sent = 0
                reported = time.monotonic()
                try:
                    with image.open('rb') as src_f, receiving.open('wb') as dst_f:
                        while True:
                            self.check_cancel()
                            chunk = src_f.read(4 * 1024 * 1024)
                            if not chunk:
                                break
                            dst_f.write(chunk)
                            sent += len(chunk)
                            now_t = time.monotonic()
                            if now_t - reported >= 1.0:
                                self.event('transfer', path=relative, sent_bytes=sent, total_bytes=size)
                                reported = now_t
                        dst_f.flush()
                        os.fsync(dst_f.fileno())
                    self.event('transfer', path=relative, sent_bytes=sent, total_bytes=size)
                    os.replace(receiving, dest)
                finally:
                    receiving.unlink(missing_ok=True)
                self.delete(image)
            else:
                self.event('transfer', path=relative, sent_bytes=size, total_bytes=size)
            if not dest.is_file() or dest.stat().st_size != size:
                raise RuntimeError('Direct artifact verification failed for ' + part)
            self.event('direct-artifact', strict=True, path=relative, bytes=size)
        else:
            size = self.transport.upload(image, relative, self.check_cancel,
                                         lambda sent, total: self.event('transfer', path=relative,
                                                                       sent_bytes=sent, total_bytes=total))
            self.delete(image)
        self.state['transfers'][relative] = {'bytes': size, 'acknowledged_at': time.time(),
                                            'host_status': 200, 'guest_released': True}
        self.save_state()
        self.event('artifact', path=relative, bytes=size, status='completed', host_status=200)
        self.trim()
        return size

    def confirmed_transfer(self, part: str) -> bool:
        relative = 'out/images/' + part + '.img'
        guest = self.state['transfers'].get(relative)
        if not guest or guest.get('host_status') != 200:
            return False
        if 'transfers' not in self.job:
            return False
        host = self.job['transfers'].get(relative)
        if isinstance(host, dict):
            host = host.get('bytes')
        return type(host) is int and host == guest.get('bytes')


    def send_security_patch(self) -> None:
        report = self.owned(self.work / 'records/entry/security-patch.json')
        if not report.is_file() or report.stat().st_size > 16384:
            raise ValueError('Missing or oversized current security patch report')
        state = json.loads(report.read_bytes())
        if (not isinstance(state, dict) or state.get('schema') != 1
                or state.get('status') != 'applied'
                or state.get('project') != str(self.work / 'project')):
            raise ValueError('Unapplied or foreign security patch report')
        self.event('security-patch', strict=True, report=state)

    def execute_build(self) -> None:
        if self.state.get('temporary_data_released'):
            if all(self.confirmed_transfer(part) for part in IMAGE_PARTS):
                return
            raise RuntimeError('Completed job temporary inputs were cleaned; missing host IMG requires a new build')
        if not self.completed('import-inputs'):
            self.receive_inputs()
        if not self.completed('assemble'):
            self.assemble()
        else:
            self.mount_project()
        if not self.completed('bootstrap'):
            self.begin_stage('bootstrap')
            self.command(self.adapter_command('bootstrap', job=self.work / 'records/job.json'), 'bootstrap')
            self.end_stage('bootstrap')
        self.send_security_patch()
        if any(not self.completed('patch:' + name) for name in self.phase_order):
            self._start_dex_daemon()
        try:
            for name in self.phase_order:
                stage = 'patch:' + name
                if self.completed(stage):
                    self.event('phase', label=stage, status='completed', resumed=True)
                    continue
                attempt = self.begin_stage(stage)
                self.command(self.adapter_command('phase', name=name, attempt=attempt), stage)
                revision = (self.dolby_migration.finish(attempt)
                            if name == 'dolby' and self.dolby_migration is not None else {})
                self.release_successful_phase(name)
                self.end_stage(stage, **revision)
        finally:
            self._stop_dex_daemon()
        for part in IMAGE_PARTS:
            stage = 'pack:' + part
            if self.confirmed_transfer(part):
                if not self.completed(stage):
                    self.state['stages'][stage] = {'status': 'succeeded', 'recovered_from_host_ack': True}
                    self.save_state()
                image = self.work / 'out/images' / (part + '.img')
                if image.is_file():
                    self.delete(image)
                self.event('phase', label=stage, status='completed', resumed=True)
                continue
            attempt = self.begin_stage(stage)
            partial = self.work / 'out/images' / (part + '.img.building')
            if partial.exists():
                self.delete(partial)
                self.event('log', label=stage, text='移除本作业上次未完成的单分区 IMG，使用已完成补丁的工程重试。')
            image = self.work / 'out/images' / (part + '.img')
            row = self.state['stages'][stage]
            previous = self.state.get('packed', {}).get(part)
            if not image.is_file() or not previous or previous.get('exit_code') != 0:
                self.command(self.adapter_command('pack', name=part), stage)
                self.state.setdefault('packed', {})[part] = {'exit_code': 0,
                                        'bytes': image.stat().st_size, 'attempt': attempt}
                self.save_state()
            size = self.upload_image(part)
            row['bytes'] = size
            self.end_stage(stage, bytes=size)
        if not all(self.confirmed_transfer(part) or self.state['transfers'].get('out/images/' + part + '.img', {}).get('host_status') == 200
                   for part in IMAGE_PARTS):
            raise RuntimeError('Five IMG host acknowledgements are required')
        atomic_json(self.work / 'records/guest-build-result.json', {
            'status': 'all_current_phases_and_five_images_completed', 'phases': list(self.phase_order),
            'images': self.state['transfers'], 'input_selection': REQUIRED_INPUTS,
            'kernel_release': self.job.get('kernel_release'), 'full_tree_copy_performed': False,
            'all_patch_modules_preserved': True, 'device_boot_verified': False,
            'image_readback_performed': False, 'hashes_calculated': False})

    def _diagnose_windows_native(self) -> None:
        tool_checks = (
            ((sys.executable, '--version'), (0,)),
            (('java', '-version'), (0,)),
            (('javac', '-version'), (0,)),
            (('bash', '--version'), (0,)),
            (('mkfs.erofs', '--version'), (0,)),
            (('secilc', '-h'), (0, 1)),
            (('policytool',), (0, 1, 2)),
            (('patchelf', '--version'), (0,)),
            (('rg', '--version'), (0,)),
            (('readelf', '--version'), (0,)),
            (('debugfs', '-V'), (0,)),
            (('e2fsck', '-V'), (0,)),
            (('resize2fs', '-V'), (0, 1)),
            (('aapt2', 'version'), (0,)),
            (('zipalign',), (0, 1, 2)),
            (('openssl', 'version'), (0,)),
            (('flock', '--version'), (0,)),
            (('zip', '-v'), (0,)),
        )
        self.begin_stage('diagnose')
        for number, (cmd, accepted) in enumerate(tool_checks):
            exe = cmd[0]
            if exe != sys.executable and not shutil.which(exe):
                raise RuntimeError('Missing required windows-native tool on PATH: ' + exe)
            self.command(cmd, 'diagnostic-' + str(number), accepted=accepted)
        selabel_dll = shutil.which('selabel_lookup.dll')
        if not selabel_dll and os.environ.get('OP13_RUNTIME_ROOT'):
            candidate = Path(os.environ['OP13_RUNTIME_ROOT']) / 'tools/bin/selabel_lookup.dll'
            if candidate.is_file():
                selabel_dll = str(candidate)
        if not selabel_dll:
            raise RuntimeError('Missing required selabel_lookup.dll in windows-native runtime')
        self.command([sys.executable, '-B', '-c',
                      'import PIL, Crypto, elftools, capstone, numpy, lz4, fcntl; from Crypto.Cipher import AES; '
                      'assert len(AES.new(bytes(16), AES.MODE_ECB).encrypt(bytes(16))) == 16; '
                      'print("Python runtime dependencies OK")'], 'diagnostic-python-packages')
        self.command(self.adapter_command('inventory'), 'diagnostic-framework-inventory')
        self.command([sys.executable, '-B', str(GUEST_DIR / 'cache_batch_diagnose.py'),
                      '--work', self.work, '--port', self.port], 'diagnostic-cache-batch')
        self.command(['bash', '-c',
                      'test "$(cat <(printf process-substitution))" = process-substitution '
                      '&& printf "Bash descriptor paths OK\\n"'], 'diagnostic-shell')
        probe = self.owned(self.work / 'tmp/metadata-probe')
        if probe.exists():
            self.delete(probe)
        probe.mkdir(parents=True, exist_ok=True)
        cs_enabled = win_native_compat.enable_case_sensitive_dir(probe) if os.name == 'nt' else True
        fscfg_lines = ['/ 0 0 0755', 'diagnostic 0 0 0755', 'diagnostic/file 0 0 0644', 'diagnostic/link 0 0 0777']
        if cs_enabled:
            lower_smali = probe / 'a.smali'
            upper_smali = probe / 'A.smali'
            lower_smali.write_text('lower\n', encoding='utf-8')
            upper_smali.write_text('upper\n', encoding='utf-8')
            if lower_smali.read_text(encoding='utf-8') != 'lower\n' or upper_smali.read_text(encoding='utf-8') != 'upper\n':
                raise RuntimeError('NTFS per-directory case-sensitivity probe failed')
            fscfg_lines += ['diagnostic/a.smali 0 0 0644', 'diagnostic/A.smali 0 0 0644']
        file = probe / 'file'
        file.write_text('metadata', encoding='utf-8')
        os.setxattr(file, 'user.op13', b'roundtrip')
        link = probe / 'link'
        link.symlink_to('/system/bin/sh')
        link_lstat = os.lstat(link)
        if (not link.is_symlink() or os.readlink(link) != '/system/bin/sh'
                or os.getxattr(file, 'user.op13') != b'roundtrip'
                or (os.name == 'nt' and not (getattr(link_lstat, 'st_file_attributes', 0) & 0x04))):
            raise RuntimeError('Windows-native symlink/xattr metadata probe failed')
        fscfg = self.owned(self.work / 'tmp/diagnostic_fs_config')
        fctx = self.owned(self.work / 'tmp/diagnostic_file_contexts')
        fscfg.write_text('\n'.join(fscfg_lines) + '\n', encoding='utf-8', newline='\n')
        fctx.write_text('/diagnostic(/.*)? u:object_r:system_file:s0\n', encoding='utf-8', newline='\n')
        diag_erofs = self.owned(self.work / 'out/diagnostic.erofs')
        diag_erofs.parent.mkdir(parents=True, exist_ok=True)
        cyg = win_native_compat.posix_path_for_cygwin if os.name == 'nt' else str
        self.command([
            'mkfs.erofs', '-T', '0', '--mount-point=/diagnostic',
            '--fs-config-file=' + cyg(fscfg),
            '--file-contexts=' + cyg(fctx),
            cyg(diag_erofs), cyg(probe),
        ], 'diagnostic-erofs')
        if not diag_erofs.is_file() or diag_erofs.stat().st_size <= 0:
            raise RuntimeError('mkfs.erofs did not produce diagnostic.erofs')
        self.end_stage('diagnose')

    def diagnose(self) -> None:
        if self.backend == 'windows-native':
            self._diagnose_windows_native()
            return
        checks = (('python3', '--version'), ('java', '-version'), ('javac', '-version'),
                  ('bash', '--version'), ('mkfs.erofs', '--version'),
                  ('qemu-aarch64', '--version'), ('patchelf', '--version'),
                  ('rsync', '--version'), ('debugfs', '-V'))
        self.begin_stage('diagnose')
        for number, command in enumerate(checks):
            self.command(command, 'diagnostic-' + str(number))
        self.command(['python3', '-B', '-c',
                      'import PIL, Crypto, elftools, capstone, numpy, lz4; from Crypto.Cipher import AES; '
                      'assert len(AES.new(bytes(16), AES.MODE_ECB).encrypt(bytes(16))) == 16; '
                      'print("Python runtime dependencies OK")'], 'diagnostic-python-packages')
        self.command(self.adapter_command('inventory'), 'diagnostic-framework-inventory')
        self.command(['python3', '-B', '/opt/op13/cache_batch_diagnose.py', '--work', self.work], 'diagnostic-cache-batch')
        self.command(['bash', '-c',
                      'test "$(cat <(printf process-substitution))" = process-substitution '
                      '&& test -e /dev/stdin && test -e /dev/stdout && test -e /dev/stderr '
                      '&& printf "Bash descriptor paths OK\\n"'], 'diagnostic-shell')
        probe = self.work / 'tmp/metadata-probe'
        probe.mkdir(exist_ok=True)
        file = probe / 'file'
        file.write_text('metadata')
        os.chown(file, 1000, 2000)
        file.chmod(0o640)
        os.setxattr(file, 'user.op13', b'roundtrip')
        link = probe / 'link'
        link.symlink_to('file')
        info = file.stat()
        if (info.st_uid, info.st_gid, info.st_mode & 0o777,
                os.readlink(link), os.getxattr(file, 'user.op13')) != (1000, 2000, 0o640, 'file', b'roundtrip'):
            raise RuntimeError('Private Linux inode metadata probe failed')
        self.command(['mkfs.erofs', '-T', '0', self.work / 'out/diagnostic.erofs', probe], 'diagnostic-erofs')
        self.end_stage('diagnose')

    def export_records(self, allow_cancel=False) -> None:
        self._flush_events_fp()
        index = self.work / 'records/export-index.jsonl.gz'
        summary = {'schema': 1, 'exported_files': 0, 'exported_bytes': 0, 'skipped_files': 0, 'errors': []}
        exported_cache = self.state.setdefault('exported_records', {})
        always_upload = {
            'records/guest-state.json', 'records/export-summary.json',
            'records/space.jsonl', 'records/guest-events.jsonl', 'records/cleanup.json',
        }
        with gzip.open(index, 'wt', encoding='utf-8') as listing:
            for root, prefix in ((self.work / 'records', 'records'), (self.work / 'out', 'out')):
                for directory, dirs, files in os.walk(root, followlinks=False):
                    dirs[:] = sorted(name for name in dirs if not (Path(directory) / name).is_symlink()
                                      and name not in INTERMEDIATE_NAMES and not name.startswith('smali'))
                    for name in sorted(files):
                        path = Path(directory) / name
                        if path == index or path.is_symlink() or not path.is_file():
                            continue
                        relative = prefix + '/' + path.relative_to(root).as_posix()
                        if relative in {'out/images/' + part + '.img' for part in IMAGE_PARTS}:
                            continue
                        selected = (path.suffix.lower() in TEXT_SUFFIXES or relative == 'out/diagnostic.erofs'
                                    or name.endswith(('_contexts', '_fs_config', '_fs_options'))
                                    or name in ('parts_info', 'file_contexts', 'property_contexts', 'service_contexts',
                                                'hwservice_contexts', 'signing.before'))
                        st = path.stat()
                        row = {'path': relative, 'bytes': st.st_size}
                        if not selected:
                            summary['skipped_files'] += 1
                            row['status'] = 'intermediate-not-exported'
                        else:
                            sig = [st.st_size, st.st_mtime_ns]
                            if relative not in always_upload and exported_cache.get(relative) == sig:
                                summary['exported_files'] += 1
                                summary['exported_bytes'] += st.st_size
                                row['status'] = 'already-exported'
                            else:
                                try:
                                    size = self.transport.upload(self.owned(path), relative,
                                                                 (lambda: None) if allow_cancel else self.check_cancel)
                                    exported_cache[relative] = sig
                                    summary['exported_files'] += 1
                                    summary['exported_bytes'] += size
                                    row['status'] = 'exported'
                                except Exception as error:
                                    row.update(status='failed', error=str(error))
                                    summary['errors'].append(row)
                        listing.write(json.dumps(row, ensure_ascii=False) + '\n')
        summary['status'] = 'failed' if summary['errors'] else 'completed'
        self.save_state()
        path = self.work / 'records/export-summary.json'
        atomic_json(path, summary)
        for item in (index, path):
            self.transport.upload(item, 'records/' + item.name,
                                  (lambda: None) if allow_cancel else self.check_cancel)
        if summary['errors']:
            raise RuntimeError(str(len(summary['errors'])) + ' diagnostic export failures; recovery work disk retained')

    def cleanup_success(self) -> None:
        if self.job.get('retain_work'):
            self.event('phase', label='cleanup', status='completed', retained=True)
            return
        self.begin_stage('cleanup')
        before = self.space(full=True)
        self.unmount_all()
        removed = []
        for name in ('inputs', 'lower', 'upper', 'overlay-work', 'project', 'tmp', 'cache', 'state', 'out'):
            path = self.work / name
            if path.exists():
                self.delete(path)
                removed.append(name)
        self.state['temporary_data_released'] = True
        self.trim()
        after = self.space(full=True)
        result = {'status': 'completed', 'owned_work_root': str(self.work), 'removed': removed,
                  'work_disk_used_before': before['work_disk_used_bytes'],
                  'work_disk_used_after': after['work_disk_used_bytes'],
                  'inputs_and_final_images_on_host_preserved': True}
        atomic_json(self.work / 'records/cleanup.json', result)
        self.end_stage('cleanup', released_bytes=max(0, before['work_disk_used_bytes'] - after['work_disk_used_bytes']))
        self.transport.upload(self.work / 'records/cleanup.json', 'records/cleanup.json', self.check_cancel)

    def run_job(self, job: dict) -> int:
        self.initialize(job)
        self.controls.start()
        status = 'failed'
        try:
            try:
                runtime_label = ('windows-native host runtime' if self.backend == 'windows-native'
                                 else 'linux-native host runtime' if self.backend == 'linux-native'
                                 else 'bundled minimal Linux appliance')
                self.event('ready', runtime=runtime_label, wsl=False,
                           resume=bool(job.get('resume')), phases=list(self.phase_order),
                           runtime_build_id=self.actual_runtime_build_id,
                           resume_constraints_validated=self.resume_constraints_validated)
                if job['action'] == 'build':
                    self.execute_build()
                elif not self.completed('diagnose'):
                    self.diagnose()
                self.export_records()
                if not self.state.get('temporary_data_released'):
                    self.cleanup_success()
                status = 'completed'
            except Cancelled as error:
                status = 'cancelled'
                self.state['stages'].setdefault(self.active_stage, {}).update(status='cancelled', error=str(error))
                self.event('cancelled', label=self.active_stage, message=str(error), resumable=True)
            except Exception as error:
                self.state['stages'].setdefault(self.active_stage, {}).update(status='failed', error=str(error))
                failure = self.work / 'records/failure.txt'
                failure.write_text(traceback.format_exc(), encoding='utf-8')
                self.event('error', label=self.active_stage, message=str(error), resumable=True)
            finally:
                self._stop_dex_daemon()
                self.controls.stop()
                try:
                    self.unmount_all()
                except Exception as error:
                    status = 'failed'
                    self.event('error', message=str(error), resumable=True)
            if status != 'completed':
                try:
                    self.export_records(allow_cancel=True)
                except Exception as error:
                    self.event('error', message='Diagnostic export: ' + str(error), resumable=True)
            self.state.update(status=status, resumable=status != 'completed', finished_at=time.time())
            self.save_state()
            final_space = self.space(full=True)
            self._flush_events_fp()
            for relative in ('guest-state.json', 'records/space.jsonl', 'records/guest-events.jsonl'):
                path = self.work / relative
                if path.is_file():
                    try:
                        self.transport.upload(path, 'records/' + path.name, lambda: None)
                    except Exception:
                        if status == 'completed':
                            status = 'failed'
            self.event('finished', strict=True, status=status, resumable=status != 'completed',
                       device_boot_verified=False, peak_work_disk_used_bytes=final_space['peak_work_disk_used_bytes'])
            return 0 if status == 'completed' else 130 if status == 'cancelled' else 1
        finally:
            self.close_events()
            self.transport.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=('appliance', 'linux-native', 'windows-native'))
    parser.add_argument('--server')
    parser.add_argument('--token')
    parser.add_argument('--work', type=Path, default=Path('/work'))
    parser.add_argument('--port', type=Path,
                        default=Path(os.environ.get('OP13_PORT', '/root/oneplus13-hyperos4-work/port')))
    parser.add_argument('--host-out', type=Path)
    parser.add_argument('--base', type=Path)
    parser.add_argument('--donor', type=Path)
    args = parser.parse_args()
    if bool(args.server) != bool(args.token):
        parser.error('--server and --token must be supplied together')
    if args.server:
        server, token = args.server, args.token
    elif os.name == 'nt' or args.backend in ('windows-native', 'linux-native'):
        parser.error('--server and --token are required on native host backends')
    else:
        cmdline = Path('/proc/cmdline').read_text()
        found_port = re.search(r'(?:^|\s)op13.port=(\d+)(?:\s|$)', cmdline)
        found_token = re.search(r'(?:^|\s)op13.token=([a-f0-9]+)(?:\s|$)', cmdline)
        if not found_port or not found_token:
            raise ValueError('Private appliance host session missing from kernel command line')
        server = 'http://10.0.2.2:' + found_port.group(1)
        token = found_token.group(1)
        interfaces = [path.name for path in Path('/sys/class/net').iterdir() if path.name != 'lo']
        if not interfaces:
            raise RuntimeError('Appliance network interface missing')
        subprocess.run(['ip', 'link', 'set', interfaces[0], 'up'], check=True)
        subprocess.run(['ip', 'addr', 'replace', '10.0.2.15/24', 'dev', interfaces[0]], check=True)
        subprocess.run(['ip', 'route', 'replace', 'default', 'via', '10.0.2.2'], check=True)
    transport = Transport(server, token)
    worker = Worker(transport, args.work, args.port, backend=args.backend,
                    base=args.base, donor=args.donor, host_out=args.host_out)
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda _number, _frame: worker.controls.cancelled.set())
    return worker.run_job(transport.job())


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
