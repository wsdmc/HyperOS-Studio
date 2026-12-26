#!/usr/bin/env python3
"""Run the bundled cache suites only on generated fixtures in the guest work disk."""
from __future__ import annotations

import argparse
import codecs
import ctypes
import json
import math
import os
from pathlib import Path
import platform
import queue
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time

if os.name == 'nt':
    import win_native_compat
    win_native_compat.install()

import dolby_migration


HERE = Path(__file__).resolve().parent
PORT = Path(os.environ.get('OP13_PORT') or (
    HERE.parent / 'port' if (HERE.parent / 'port').is_dir() else '/root/oneplus13-hyperos4-work/port'))
HELPERS = PORT / 'devices/oneplus13/log_repairs'
SUITE = HERE / 'cache-tests' if (HERE / 'cache-tests').is_dir() else Path('/opt/op13/cache-tests')
PYTHON = sys.executable if os.name == 'nt' else '/usr/bin/python3'
RUNTIME_BUILD_ID_PATH = (HERE / 'runtime-build-id'
                         if os.path.lexists(HERE / 'runtime-build-id') else Path('/opt/op13/runtime-build-id'))
SUITE_FILES = ('test_cache_batch.py', 'make_patch.py', 'smoke_integration.py',
               'benchmark_cache_batch.py', 'original_boot_cache.py')
REPORT_NAME = 'cache-batch-diagnostic.json'


def directory(path):
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Diagnostic directory must be an absolute contained path')
    for component in reversed((path, *path.parents)):
        info = component.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError('Diagnostic directory is missing or contains a link: ' + str(component))
    return path


def regular(path):
    path = Path(path)
    directory(path.parent)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Diagnostic input/output must be an independent regular file: ' + str(path))
    return path


def filesystem(path):
    if sys.platform == 'win32':
        anchor = Path(path).anchor or (os.path.splitdrive(str(path))[0] + '\\')
        fs_buf = ctypes.create_unicode_buffer(64)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            anchor, None, 0, None, None, None, fs_buf, len(fs_buf))
        if not ok:
            raise RuntimeError('Unable to identify the diagnostic work filesystem')
        return {'mount': anchor, 'filesystem': fs_buf.value or 'NTFS'}
    matches = []
    for line in Path('/proc/self/mountinfo').read_text(encoding='utf-8').splitlines():
        before, separator, after = line.partition(' - ')
        fields = before.split()
        if separator and len(fields) >= 6 and after.split():
            mount = fields[4]
            if str(path) == mount or str(path).startswith(mount.rstrip('/') + '/'):
                matches.append((len(mount), mount, after.split()[0]))
    if not matches:
        raise RuntimeError('Unable to identify the diagnostic work filesystem')
    _, mount, kind = max(matches)
    return {'mount': mount, 'filesystem': kind}


def runtime_build_id():
    """Validate the actual read-only appliance marker without a legacy fallback."""
    marker = regular(RUNTIME_BUILD_ID_PATH).read_bytes()
    if not marker.endswith(b'\n') or marker.count(b'\n') != 1:
        raise RuntimeError('Cache diagnostic runtime build marker is invalid')
    try:
        identity = marker[:-1].decode('utf-8')
    except UnicodeDecodeError as error:
        raise RuntimeError('Cache diagnostic runtime build marker is invalid') from error
    return dolby_migration.validate_runtime_build_id(identity)


def environment(work):
    if sys.platform == 'win32' or os.environ.get('OP13_BACKEND') == 'windows-native':
        work = Path(work)
        directory(work)
        directory(work / 'tmp')
        directory(work / 'records')
        mount = filesystem(work)
        identity = runtime_build_id()
        return {'sys_platform': sys.platform, 'python': platform.python_version(),
                'python_full': sys.version, 'kernel_release': platform.release(),
                'execution_environment': 'Windows native host runtime',
                'filesystem': mount['filesystem'], 'work_mount': mount['mount'],
                'runtime_build_id': identity, 'runtime_root_read_only': True, 'wsl': False}
    if sys.platform != 'linux' or 'microsoft' in platform.release().lower():
        raise RuntimeError('This diagnostic requires the bundled Linux appliance')
    if work != Path('/work'):
        raise ValueError('Diagnostic work must be the dedicated /work disk')
    directory(work)
    directory(work / 'tmp')
    directory(work / 'records')
    mount = filesystem(work)
    if mount != {'mount': '/work', 'filesystem': 'ext4'}:
        raise RuntimeError('The diagnostic requires the dedicated ext4 /work mount')
    if not os.statvfs('/').f_flag & os.ST_RDONLY:
        raise RuntimeError('The bundled runtime root must remain read-only')
    identity = runtime_build_id()
    return {'sys_platform': sys.platform, 'python': platform.python_version(),
            'python_full': sys.version, 'kernel_release': platform.release(),
            'execution_environment': 'Windows QEMU Linux appliance',
            'filesystem': mount['filesystem'], 'work_mount': mount['mount'],
            'runtime_build_id': identity, 'runtime_root_read_only': True, 'wsl': False}


def progress(event, **fields):
    print(json.dumps({'event': event, **fields}), flush=True)


def suite_command(label, arguments, scratch):
    """Keep the guest command alive with progress without printing argv or tokens."""
    progress('cache_diagnostic_phase_started', phase=label)
    started = last_progress = time.monotonic()
    child_env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1')
    existing_pp = child_env.get('PYTHONPATH', '')
    child_env['PYTHONPATH'] = str(HERE) + (os.pathsep + existing_pp if existing_pp else '')
    process = subprocess.Popen(arguments, cwd=scratch, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env=child_env, bufsize=0)
    decoder = codecs.getincrementaldecoder('utf-8')('replace')
    buffered = ''

    def emit(line):
        try:
            value = json.loads(line)
        except ValueError:
            if line:
                print(label + ': ' + line, flush=True)
        else:
            # The benchmark's historical final platform label is corrected from
            # this actual guest below. Forward its live events, not that label.
            if isinstance(value, dict) and isinstance(value.get('event'), str):
                progress(value['event'], phase=label,
                         **{key: value[key] for key in ('count', 'retained_per_file', 'rows', 'seconds')
                            if key in value})

    chunks: queue.Queue[bytes | None] = queue.Queue()

    def _reader(pipe):
        try:
            fd = pipe.fileno()
            while True:
                data = os.read(fd, 65536)
                if not data:
                    break
                chunks.put(data)
        except OSError:
            pass
        finally:
            chunks.put(None)

    assert process.stdout is not None
    reader_thread = threading.Thread(target=_reader, args=(process.stdout,), daemon=True)
    reader_thread.start()
    eof = False
    try:
        while not eof or process.poll() is None:
            try:
                chunk = chunks.get(timeout=1.0)
            except queue.Empty:
                pass
            else:
                if chunk is None:
                    eof = True
                    buffered += decoder.decode(b'', final=True)
                else:
                    buffered += decoder.decode(chunk)
                while '\n' in buffered:
                    line, buffered = buffered.split('\n', 1)
                    emit(line.rstrip('\r'))
            if time.monotonic() - last_progress >= 20:
                progress('cache_diagnostic_phase_running', phase=label,
                         elapsed_seconds=round(time.monotonic() - started, 3))
                last_progress = time.monotonic()
        reader_thread.join(timeout=2)
        if buffered:
            emit(buffered.rstrip('\r\n'))
        code = process.wait()
    except BaseException:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise
    finally:
        if process.stdout:
            process.stdout.close()
    if code != 0:
        raise RuntimeError(label + ' failed with exit ' + str(code))
    seconds = round(time.monotonic() - started, 6)
    progress('cache_diagnostic_phase_completed', phase=label, exit_code=code, seconds=seconds)
    return {'exit_code': code, 'elapsed_seconds': seconds}


def read_report(path):
    value = json.loads(regular(path).read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('status') != 'passed' or value.get('fixtures_cleaned') is not True:
        raise RuntimeError('Cache suite did not report a completed, cleaned result: ' + path.name)
    return value


def validate_checks(report, count, label):
    checks = report.get('checks')
    if (not isinstance(checks, list) or len(checks) != count or
            any(not isinstance(check, str) for check in checks) or len(set(checks)) != count):
        raise RuntimeError(label + ' check list differs from the bundled suite')


def write_report(path, result):
    directory(path.parent)
    if os.path.lexists(path):
        regular(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.cache-batch-diagnostic-', suffix='.tmp',
                                         delete=False) as output:
            temporary = Path(output.name)
            json.dump(result, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def diagnose(work, benchmark_requested=False):
    measured_environment = environment(work)
    target = work / 'records' / REPORT_NAME
    # A resumed failed diagnose must not expose a previous invocation's success.
    if os.path.lexists(target):
        regular(target).unlink()
    started = time.monotonic()
    metadata = regular(PORT / 'tools/partition_metadata.py')
    candidate = regular(HELPERS / 'cache_batch_metadata.py')
    regular(HELPERS / 'boot_cache.py')
    regular(PORT / 'tools/tools.sh')
    executions = {}
    benchmark = None
    with tempfile.TemporaryDirectory(prefix='cache-batch-diagnostic-', dir=work / 'tmp') as temporary:
        scratch = directory(Path(temporary))
        for name in SUITE_FILES:
            shutil.copyfile(regular(SUITE / name), scratch / name)
        shutil.copyfile(candidate, scratch / 'cache_batch_metadata.py')
        baseline = scratch / 'baseline-port'
        baseline_helper = baseline / 'devices/oneplus13/log_repairs/boot_cache.py'
        baseline_helper.parent.mkdir(parents=True)
        shutil.copyfile(scratch / 'original_boot_cache.py', baseline_helper)

        executions['tests'] = suite_command('tests', [PYTHON, '-B', str(scratch / 'test_cache_batch.py'),
            '--metadata', str(metadata), '--candidate', str(candidate),
            '--result', str(scratch / 'tests-result.json')], scratch)
        tests = read_report(scratch / 'tests-result.json')
        validate_checks(tests, 15, 'Cache tests')
        if (tests.get('check_groups') != 15 or tests.get('metadata_reference') != str(metadata) or
                tests.get('candidate_source') != str(candidate) or tests.get('ROM_IMG_or_APK_read') is not False):
            raise RuntimeError('Cache tests did not use the actual bundled candidate and metadata')

        executions['smoke'] = suite_command('smoke', [PYTHON, '-B', str(scratch / 'smoke_integration.py'),
            '--port', str(baseline), '--installed-port', str(PORT),
            '--result', str(scratch / 'smoke-result.json')], scratch)
        smoke = read_report(scratch / 'smoke-result.json')
        validate_checks(smoke, 5, 'Cache integration')
        if (smoke.get('installed_port_tested') != str(PORT) or smoke.get('candidate_source') != str(candidate) or
                smoke.get('source_port_read_only') != str(baseline) or smoke.get('real_ROM_or_IMG_read') is not False):
            raise RuntimeError('Cache integration did not use the actual bundled port')

        if benchmark_requested:
            benchmark = run_benchmark(scratch, metadata, measured_environment, executions)
    if scratch.exists():
        raise RuntimeError('Synthetic diagnostic scratch was not removed')
    result = {'schema': 2, 'status': 'passed', 'success': True,
              'runtime_build_id': measured_environment['runtime_build_id'],
              'platform': measured_environment, 'elapsed_seconds': round(time.monotonic() - started, 6),
              'check_groups': 15, 'cache_test_groups': 15, 'integration_checks': 5,
              'full_synthetic_integration_checks': 5, 'tests': tests, 'smoke': smoke,
              'benchmark': benchmark, 'benchmark_requested': benchmark_requested,
              'executions': executions, 'fixtures_cleaned': True,
              'cleanup': {'status': 'removed', 'scratch_location': str(scratch)},
              'source_port_read_only': str(PORT), 'runtime_root_read_only': True,
              'ROM_IMG_or_APK_read': False, 'full_rom_build_rerun': False,
              'device_boot_verified': False, 'hashes_calculated': False}
    write_report(target, result)
    progress('cache_batch_diagnostic_passed', runtime_build_id=measured_environment['runtime_build_id'], test_groups=15,
             integration_checks=5, benchmark_requested=benchmark_requested, fixtures_cleaned=True)
    return 0


def run_benchmark(scratch, metadata, measured_environment, executions):
        executions['benchmark'] = suite_command('benchmark', [PYTHON, '-B',
            str(scratch / 'benchmark_cache_batch.py'), '--metadata', str(metadata),
            '--count', '1699', '--retained', '3000'], scratch)
        benchmark = read_report(scratch / 'benchmark-result.json')
        synthetic = benchmark.get('synthetic', {})
        if (benchmark.get('metadata_reference') != str(metadata) or
                synthetic.get('removals') != 1699 or synthetic.get('retained_rows_per_file') != 3000 or
                synthetic.get('source_ROM_read') is not False or
                benchmark.get('equivalent_final_metadata_bytes') is not True):
            raise RuntimeError('Cache benchmark scope or byte equivalence differs')
        for section, keys in (('preflight_filter', ('original_seconds', 'batch_seconds')),
                              ('metadata_read_filter_write', ('original_repeated_seconds', 'batch_seconds'))):
            for key in keys:
                value = benchmark.get(section, {}).get(key)
                if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                    raise RuntimeError('Cache benchmark timing is missing or invalid')
        benchmark['platform'] = dict(measured_environment, scratch_location=str(scratch))
        benchmark['scope_limit'] = ('1699 synthetic single-partition metadata removals measured once in the '
                                    'Windows QEMU appliance; original baseline measured during this invocation; '
                                    'no whole ROM pipeline, phone operation or image readback')
        benchmark['original_baseline_reused_for_identical_fixture_bytes'] = False
        benchmark['benchmark_runs'] = 1
        return benchmark


def main():
    global PORT, HELPERS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--port', type=Path)
    parser.add_argument('--benchmark', action='store_true', help='Explicitly measure the slow original 1699-record baseline')
    args = parser.parse_args()
    if args.port is not None:
        PORT = args.port.resolve(strict=True)
        HELPERS = PORT / 'devices/oneplus13/log_repairs'
    try:
        return diagnose(args.work, benchmark_requested=args.benchmark)
    except Exception as error:
        print('Cache batch diagnostic failed: ' + str(error), file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
