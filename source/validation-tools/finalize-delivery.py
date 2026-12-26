"""Finalize delivery only from a completed actual twenty-stage ROM build.

Reads logs/JSON and file metadata. Never opens IMG contents, computes digests,
copies ROM sources, mounts a disk, or schedules shutdown.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import importlib.util
import json
import math
import os
from pathlib import Path
from pathlib import PurePosixPath
import re
import shutil
import stat
import time

def load_report_module(name: str, filename: str):
    path = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError('Cannot load local evidence helper: ' + filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


Metadata = load_report_module('op13_final_allocation', 'final-allocation.py').Metadata
SharedReader = load_report_module('op13_rom_progress', 'rom-progress.py').SharedReader

TASK = Path(__file__).resolve().parent.parent
DELIVERY = Path(os.path.abspath('E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop'))
PHASES = ('base', 'display', 'services', 'runtime', 'tango', 'native', 'voice',
          'display-stack', 'scheduler', 'camera', 'xiaomi-camera', 'dolby', 'wallet',
          'privacy', 'native-runtime', 'health', 'log-repairs', 'usb', 'upstream-policy', 'policy')
PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')
OWNER = 'op13-rust-desktop'
PROVISIONAL_BYTES = 2528293949
SMALL_RECORD_LIMIT = 64 * 1024 * 1024
TIMELINE_LIMIT = 512 * 1024 * 1024
FS = Metadata()
READER = SharedReader()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def checked_path(path: Path | str, root: Path, *, existing: bool = False) -> Path:
    """Check the lexical path before resolving links or creating anything."""
    path = Path(os.path.abspath(path))
    require(':' not in str(path)[len(path.drive):] and '\x00' not in str(path),
            'Path is not a regular filesystem path: ' + str(path))
    require(path.is_relative_to(root), 'Path escaped its task boundary: ' + str(path))
    current = path
    while True:
        if current.exists() or current.is_symlink():
            info = current.lstat()
            require(not stat.S_ISLNK(info.st_mode) and
                    not (getattr(info, 'st_file_attributes', 0) & 0x400),
                    'Symlink/junction/reparse point is outside delivery ownership: ' + str(current))
        if current.parent == current:
            break
        current = current.parent
    if existing:
        require(path.exists(), 'Required evidence is missing: ' + str(path))
    return path


def small_file(path: Path | str, root: Path = TASK, *, limit: int = SMALL_RECORD_LIMIT) -> Path:
    path = checked_path(path, root, existing=True)
    require(path.is_file() and path.suffix.lower() not in {'.img', '.exe', '.dll', '.qcow2', '.squashfs'},
            'Refusing to read/copy a payload as evidence: ' + str(path))
    require(path.stat().st_size <= limit, 'Evidence exceeds its explicit size limit: ' + str(path))
    return path


def json_file(path: Path | str, root: Path = TASK):
    return json.loads(READER.text(small_file(path, root), limit=SMALL_RECORD_LIMIT))


def evidence_text(path: Path) -> str:
    """Read bounded logs with delete-sharing, including PowerShell UTF-16 output."""
    path = small_file(path)
    handle = READER.api.CreateFileW(str(path), 0x80000000, 7, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        chunks = []
        consumed = 0
        buffer = ctypes.create_string_buffer(64 * 1024)
        count = wintypes.DWORD()
        while True:
            if not READER.api.ReadFile(handle, buffer, len(buffer), ctypes.byref(count), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not count.value:
                break
            consumed += count.value
            require(consumed <= SMALL_RECORD_LIMIT, 'Text evidence exceeded its expected size')
            chunks.append(buffer.raw[:count.value])
        value = b''.join(chunks)
        return value.decode('utf-16' if value.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')
    finally:
        READER.api.CloseHandle(handle)


def metadata_identity(path: Path) -> dict:
    info = path.stat()
    return {name: getattr(info, name) for name in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns')}


def planned_write(path: Path) -> Path:
    root = DELIVERY if Path(os.path.abspath(path)).is_relative_to(DELIVERY) else TASK / 'reports'
    path = checked_path(path, root)
    require(path.suffix.lower() not in {'.img', '.exe', '.dll', '.qcow2', '.squashfs'},
            'Generated evidence cannot replace a payload: ' + str(path))
    require(not path.exists() or (path.is_file() and path.stat().st_nlink == 1),
            'Generated output is not a singly owned regular file: ' + str(path))
    return path


def write_json(path: Path, value) -> None:
    path = planned_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def write_text(path: Path, value: str) -> None:
    path = planned_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding='utf-8')


def planned_copy(origin: Path, relative: str, limit: int = SMALL_RECORD_LIMIT) -> tuple:
    origin = small_file(origin, limit=limit)
    destination = checked_path(DELIVERY / relative, DELIVERY)
    require(destination.suffix.lower() not in {'.img', '.exe', '.dll', '.qcow2', '.squashfs'},
            'Evidence cannot replace a payload')
    require(not destination.exists() or (destination.is_file() and destination.stat().st_nlink == 1),
            'Evidence destination is not a singly owned regular file')
    return origin, destination, origin.stat().st_size, limit


def copy_owned(origin: Path, relative: str, limit: int = SMALL_RECORD_LIMIT) -> None:
    origin, destination, expected, _ = planned_copy(origin, relative, limit)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origin, destination)
    require(destination.stat().st_size == expected, 'Selected evidence copy is incomplete')


def regular_files(root: Path):
    root = checked_path(root, root, existing=True)
    for parent, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs + files):
            item = checked_path(Path(parent) / name, root, existing=True)
            if item.is_file():
                yield item


def read_json_lines(path: Path):
    """Stream large timelines while allowing the host's atomic replacement."""
    path = small_file(path, limit=TIMELINE_LIMIT)
    handle = READER.api.CreateFileW(str(path), 0x80000000, 7, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buffer = ctypes.create_string_buffer(64 * 1024)
        count = wintypes.DWORD()
        pending = b''
        consumed = 0
        first = True
        while True:
            if not READER.api.ReadFile(handle, buffer, len(buffer), ctypes.byref(count), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not count.value:
                break
            consumed += count.value
            require(consumed <= TIMELINE_LIMIT, 'Timeline exceeded its expected size')
            pending += buffer.raw[:count.value]
            lines = pending.split(b'\n')
            pending = lines.pop()
            require(len(pending) <= 8 * 1024 * 1024, 'Unexpectedly large JSONL record')
            for line in lines:
                if first:
                    line = line.removeprefix(b'\xef\xbb\xbf')
                    first = False
                if line.strip():
                    yield json.loads(line)
        if pending.strip():
            yield json.loads(pending.removeprefix(b'\xef\xbb\xbf') if first else pending)
    finally:
        READER.api.CloseHandle(handle)


def json_pointer(value, pointer: str):
    require(pointer.startswith('/'), 'Requirement field must be a JSON pointer: ' + pointer)
    for token in pointer[1:].split('/'):
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, list):
            require(token.isdigit() and int(token) < len(value), 'Missing requirement field: ' + pointer)
            value = value[int(token)]
        else:
            require(isinstance(value, dict) and token in value, 'Missing requirement field: ' + pointer)
            value = value[token]
    return value


def exact_fields(value, fields: dict, label: str) -> None:
    require(isinstance(fields, dict) and fields, 'Requirements need exact field values: ' + label)
    for pointer, expected in fields.items():
        actual = json_pointer(value, pointer)
        require(type(actual) is type(expected) and actual == expected,
                'Final requirement differs: ' + label + ' ' + pointer)


def install_state(package: Path, executable: Path, package_report: dict, job_id: str, requirements: dict) -> str:
    executable = checked_path(executable, DELIVERY, existing=True)
    require(executable.is_file() and executable.stat().st_nlink == 1,
            'Delivery EXE is not this task\'s singly owned regular file')
    receipt_path = DELIVERY / 'evidence/reports/final-executable-install.json'
    if executable.stat().st_size == PROVISIONAL_BYTES and not receipt_path.exists():
        return 'replace_known_provisional'
    require(receipt_path.is_file(), 'Refusing to overwrite another old/final EXE; no matching install receipt')
    receipt = json_file(receipt_path, DELIVERY)
    require(receipt.get('schema') == 1 and receipt.get('owner') == OWNER and receipt.get('job_id') == job_id and
            receipt.get('runtime_build_id') == package_report['runtime_build_id'] and
            Path(receipt.get('package', '')) == package and
            Path(receipt.get('host', '')) == Path(package_report['host']) and
            receipt.get('package_bytes') == package_report['package_bytes'] and
            receipt.get('requirements') == requirements and
            receipt.get('executable_identity') == metadata_identity(executable) and
            executable.stat().st_size == package_report['package_bytes'],
            'Existing EXE does not match this exact completed delivery; it will not be replaced')
    return 'already_installed_same_delivery'


def display_gib(value: int) -> str:
    return f'{value / 2 ** 30:.3f} GiB'


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, default=TASK / 'validation/rom-full-20261115-230656')
    parser.add_argument('--package-report', type=Path, required=True)
    parser.add_argument('--portable-result', type=Path, required=True)
    parser.add_argument('--packed-gui-result', type=Path, required=True)
    parser.add_argument('--allocation-report', type=Path, required=True)
    parser.add_argument('--host-test-log', type=Path, required=True)
    parser.add_argument('--host-test-exit', type=Path, required=True)
    parser.add_argument('--host-build-log', type=Path, required=True)
    parser.add_argument('--host-build-exit', type=Path, required=True)
    parser.add_argument('--runtime-build-id', help='Optional explicit assertion in addition to the final requirements')
    parser.add_argument('--rom-requirements', type=Path, required=True,
                        help='Final runtime and exact exported JSON fields, including the required Dolby version')
    parser.add_argument('--check-only', action='store_true', help='Check every gate without writing or copying anything')
    args = parser.parse_args()
    run = checked_path(args.run, TASK / 'validation', existing=True)
    output = checked_path(run / 'output', run, existing=True)
    package_report_path = small_file(args.package_report)
    portable_result_path = small_file(args.portable_result)
    gui_result_path = small_file(args.packed_gui_result)
    allocation_report_path = small_file(args.allocation_report)
    requirements_path = small_file(args.rom_requirements)
    package_report = json_file(package_report_path)
    requirements = json_file(requirements_path)
    require(requirements.get('schema') == 1 and requirements.get('owner') == OWNER,
            'Final requirements need schema 1 and this task owner')
    BUILD = package_report['runtime_build_id']
    require(isinstance(BUILD, str) and requirements.get('runtime_build_id') == BUILD and
            (args.runtime_build_id is None or args.runtime_build_id == BUILD),
            'Package does not contain the explicitly required final runtime')
    require(package_report.get('exit_code') == 0, 'Final package command did not exit zero')
    package = checked_path(package_report['output'], TASK / 'validation', existing=True)
    frozen_host = checked_path(package_report['host'], TASK / 'validation', existing=True)
    require(package.suffix.lower() == '.exe' and package.is_file() and
            frozen_host.suffix.lower() == '.exe' and frozen_host.is_file(), 'Expected frozen host and packed EXE')
    package_bytes = package_report['package_bytes']
    require(type(package_bytes) is int and 0 < package_bytes < 2 ** 32 and
            package_bytes == package.stat().st_size, 'Final package metadata differs from the seal report')
    require(type(package_report['host_bytes']) is int and
            frozen_host.stat().st_size == package_report['host_bytes'] > 0,
            'Frozen host size differs from the package report')
    final_host = requirements.get('host', {})
    require(isinstance(final_host, dict) and final_host.get('bytes') == package_report['host_bytes'] and
            type(final_host.get('bytes')) is int and Path(final_host.get('path', '')) == frozen_host,
            'Frozen host is not the explicitly required final release/size')
    host_match = re.fullmatch(r'host-release-final-(\d+)', frozen_host.parent.name)
    require(host_match is not None, 'Host must be the separately frozen final release')
    host_label = 'final' + host_match[1]
    test_log = small_file(args.host_test_log)
    test_exit = small_file(args.host_test_exit)
    build_log = small_file(args.host_build_log)
    build_exit = small_file(args.host_build_exit)
    require(all(host_label in path.stem for path in (test_log, test_exit, build_log, build_exit)),
            'Build/test evidence filenames must identify the exact frozen host version')
    require(evidence_text(test_exit).strip() == '0' and evidence_text(build_exit).strip() == '0',
            'Host release build/tests did not exit zero')
    test_text = evidence_text(test_log)
    test_counts = re.findall(r'test result: ok\.\s+(\d+) passed;\s+(\d+) failed;\s+(\d+) ignored;'
                             r'\s+(\d+) measured;\s+(\d+) filtered out;', test_text)
    require(test_counts and not re.search(r'test result: FAILED|error: test failed', test_text),
            'No successful final release test summary')
    counts = [tuple(map(int, row)) for row in test_counts]
    require(all(row[1:] == (0, 0, 0, 0) for row in counts) and
            'Finished `release` profile' in test_text and
            'Finished `release` profile' in evidence_text(build_log),
            'Final release validation was incomplete or filtered')
    release_tests = sum(row[0] for row in counts)
    minimum_tests = requirements.get('minimum_release_tests', 26)
    require(type(minimum_tests) is int and minimum_tests >= 26 and release_tests >= minimum_tests,
            'Too few final release tests passed')
    host_validation = {'host': str(frozen_host), 'host_bytes': package_report['host_bytes'],
                       'release_tests_passed': release_tests, 'test_exit_code': 0, 'build_exit_code': 0,
                       'test_log': str(test_log), 'test_exit': str(test_exit),
                       'build_log': str(build_log), 'build_exit': str(build_exit),
                       'optional_video_fixture_may_skip': True,
                       'actual_media_acceptance': 'Separate retained framebuffer/video evidence; release test count alone does not prove a video fixture ran.'}

    gui = json_file(gui_result_path)
    require(gui.get('success') is True and type(gui.get('exit_code')) is int and
            gui['exit_code'] == 0 and Path(gui.get('executable', '')) == package and
            gui.get('empty_path') is True and gui.get('external_runtime') is False,
            'Final packed GUI acceptance does not belong to this package or did not pass')
    gui_root = checked_path(gui_result_path.parent, TASK / 'validation', existing=True)
    gui_frames = gui.get('frames')
    require(isinstance(gui_frames, list) and gui_frames, 'Final packed GUI has no actual framebuffer evidence')
    gui_copy_plan = [planned_copy(gui_result_path, 'evidence/packed-gui/result.json')]
    for index, frame in enumerate(gui_frames):
        png = small_file(checked_path(frame['png'], gui_root, existing=True))
        metadata = small_file(checked_path(frame['metadata'], gui_root, existing=True))
        values = json_file(metadata)
        require(png.suffix == '.png' and png.stat().st_size > 0 and metadata == png.with_suffix('.json') and
                frame.get('glass') is True and values.get('glass') is True and values.get('state') == 'idle' and
                values.get('log_rows_received') == 0 and frame.get('size') == values.get('framebuffer_size') and
                isinstance(frame.get('size'), list) and len(frame['size']) == 2 and
                all(type(value) is int and value > 0 for value in frame['size']) and
                frame.get('renderer') == values.get('renderer') and str(frame['renderer']).startswith('WGPU'),
                'Final packed GUI framebuffer metadata is incomplete or inconsistent')
        gui_copy_plan += [planned_copy(png, f'screenshots/final05-packed-{index + 1}.png'),
                          planned_copy(metadata, f'evidence/packed-gui/frame-{index + 1}.json')]

    portable_path = checked_path(portable_result_path.parent, TASK / 'validation', existing=True)
    portable = json_file(portable_result_path)
    allocation = json_file(allocation_report_path)
    require(portable.get('success') is True and portable.get('runtime_build_id') == BUILD and
            portable.get('package_bytes') == package_bytes, 'Actual portable test belongs to another final package')
    portable_exe = checked_path(portable['portable_executable'], portable_path, existing=True)
    cache = checked_path(Path(portable['cache']) / BUILD, portable_path, existing=True)
    require(portable_exe.is_file() and portable_exe.suffix.lower() == '.exe' and
            portable_exe.stat().st_size == package_bytes and cache.is_dir(), 'Portable package/cache metadata is incomplete')
    require(portable.get('empty_path') is True and portable.get('external_runtime_env') is False and
            portable.get('cache_reused_without_resource_rewrites') is True,
            'Portable empty-PATH/runtime isolation/cache reuse gates did not pass')
    commands = {row['name']: row for row in portable['commands']}
    require(len(commands) == len(portable['commands']), 'Portable command names are ambiguous')
    for name in ('inventory', 'extract-first', 'extract-reuse', 'diagnose-whpx', 'diagnose-tcg', 'cleanup-unowned-refused'):
        expected_exit = 1 if name == 'cleanup-unowned-refused' else 0
        row = commands.get(name, {})
        require(row.get('passed') is True and row.get('exit_code') == row.get('expected_exit_code') == expected_exit and
                type(row.get('seconds')) in (int, float) and math.isfinite(row['seconds']) and row['seconds'] >= 0,
                'Actual portable command did not pass: ' + name)
    for accelerator in ('whpx', 'tcg'):
        diagnostic = portable[accelerator]
        require(diagnostic.get('status') == 'completed' and diagnostic.get('runtime_build_id') == BUILD and
                diagnostic.get('accelerator') == accelerator and diagnostic.get('cleanup', {}).get('status') == 'removed',
                'Portable real guest/cleanup gate failed: ' + accelerator)
        diagnostic_out = checked_path(diagnostic['output'], portable_path, existing=True)
        require(not (diagnostic_out / 'runtime/work.qcow2').exists(), 'Portable diagnostic disk remains')
    inventory_path = small_file(portable_path / 'inventory-stdout.log')
    inventory = json_file(inventory_path)
    require(inventory.get('build_id') == BUILD and tuple(inventory.get('phases', ())) == PHASES,
            'Packed inventory runtime/twenty-stage order differs')
    distribution = inventory.get('distribution_measurement', {})
    root_measurement = inventory.get('root_measurement', {})
    require(isinstance(distribution, dict) and
            type(distribution.get('logical_bytes_without_manifest')) is int and
            distribution['logical_bytes_without_manifest'] > 0 and
            type(distribution.get('files_without_manifest')) is int and distribution['files_without_manifest'] > 0,
            'Packed inventory has no complete distribution measurement')
    require(isinstance(root_measurement, dict) and
            all(type(root_measurement.get(key)) is int and root_measurement[key] > 0
                for key in ('logical_bytes', 'allocated_bytes', 'files')),
            'Packed inventory has no measured root build footprint')
    patch_versions = inventory.get('patch_versions', {})
    require('recipe 11' in patch_versions.get('privacy_security', ''), 'Packed recipe11 is missing')
    expected_versions = requirements.get('patch_versions', {})
    require(isinstance(expected_versions, dict) and 'dolby' in expected_versions and expected_versions['dolby'],
            'Final requirements must name the intended Dolby version; old guest06 is not final by default')
    for name, version in expected_versions.items():
        require(patch_versions.get(name) == version, 'Packed patch version differs from final requirement: ' + name)
    require(allocation.get('runtime_build_id') == BUILD and
            Path(allocation.get('portable_result', '')) == portable_result_path and
            Path(allocation['package']['path']) == portable_exe and
            allocation['package']['logical_bytes'] == package_bytes and
            Path(allocation['runtime_cache']['path']) == cache and
            allocation.get('resource_metadata_unchanged_on_reuse') is True and
            allocation.get('files_contents_read') is False and allocation.get('digests_computed') is False,
            'Allocation report does not describe this exact verified portable package/cache')
    resources = allocation['runtime_cache']['resources']
    require(len(resources) == allocation['runtime_cache']['files'] == portable['resource_count'] and
            len({row['path'].casefold() for row in resources}) == len(resources) and
            all(type(row.get(key)) is int and row[key] >= 0 for row in resources
                for key in ('logical_bytes', 'allocated_bytes')), 'Allocation cache resource count/values differ')
    require(allocation['runtime_cache']['logical_bytes'] == sum(row['logical_bytes'] for row in resources) and
            allocation['runtime_cache']['allocated_bytes'] == sum(row['allocated_bytes'] for row in resources) and
            allocation['package']['allocated_bytes'] == FS.file(portable_exe)['allocated_bytes'] and
            allocation['executable_plus_first_cache_allocated_bytes'] ==
            allocation['package']['allocated_bytes'] + allocation['runtime_cache']['allocated_bytes'],
            'Allocation report byte totals are inconsistent')
    for name, command in (('first_extract_seconds', 'extract-first'), ('cache_reuse_seconds', 'extract-reuse')):
        require(math.isclose(allocation[name], commands[command]['seconds'], rel_tol=0, abs_tol=0.000001),
                'Allocation report timing belongs to another portable run')
    cache_metadata = json_file(portable_path / 'cache-metadata.json')
    require(isinstance(cache_metadata, list) and len(cache_metadata) == len(resources),
            'Actual portable cache metadata does not cover every resource')
    cache_by_path = {}
    for row in cache_metadata:
        path = checked_path(row['path'], cache, existing=True)
        relative = path.relative_to(cache).as_posix()
        require(relative not in cache_by_path and path.is_file(), 'Cache metadata path is missing or ambiguous')
        cache_by_path[relative] = row
    for row in resources:
        relative = PurePosixPath(row['path'])
        require(not relative.is_absolute() and '..' not in relative.parts and '\\' not in row['path'] and
                ':' not in row['path'], 'Cache allocation path is not a safe relative file')
        path = checked_path(cache / str(relative), cache, existing=True)
        require(FS.file(path) == {'logical_bytes': row['logical_bytes'], 'allocated_bytes': row['allocated_bytes']} and
                row['logical_bytes'] == cache_by_path.get(row['path'], {}).get('bytes') and
                path.stat().st_mtime_ns // 100 + 621355968000000000 ==
                cache_by_path.get(row['path'], {}).get('last_write_ticks'),
                'Cache allocation metadata differs from the actual verified resource: ' + row['path'])
    cache_marker = json_file(cache / '.op13-runtime.json')
    packed_files = cache_marker.get('files', [])
    require(cache_marker.get('schema') == 1 and cache_marker.get('owner') == OWNER and
            cache_marker.get('build_id') == BUILD and isinstance(packed_files, list) and packed_files and
            len({row['path'] for row in packed_files}) == len(packed_files),
            'Extracted runtime has no unique matching package ownership index')
    resource_sizes = {row['path']: row['logical_bytes'] for row in resources}
    previous_offset = package_report['host_bytes']
    for row in packed_files:
        require(type(row.get('bytes')) is int and row['bytes'] >= 0 and
                type(row.get('offset')) is int and row['offset'] == previous_offset and
                row['bytes'] == resource_sizes.get(row['path']),
                'Packed runtime index metadata differs from the extracted cache')
        previous_offset += row['bytes']
    require(set(resource_sizes) == {row['path'] for row in packed_files} | {'.extract.lock', '.op13-runtime.json'} and
            resource_sizes.get('.extract.lock') == 0 and previous_offset < package_bytes and
            resource_sizes.get('manifest.json') == package_report.get('inventory_manifest_bytes') and
            json_file(cache / 'manifest.json') == inventory and
            len(packed_files) == distribution['files_without_manifest'] + 1 and
            sum(row['bytes'] for row in packed_files if row['path'] != 'manifest.json') ==
            distribution['logical_bytes_without_manifest'],
            'Packed distribution logical size/resource count differs from its extracted cache')

    job_path = small_file(output / 'job.json')
    job_identity = metadata_identity(job_path)
    job = json_file(job_path)
    require(job['status'] == 'completed' and job.get('guest_finished') == 'completed',
            'Actual complete ROM has not finished; delivery EXE remains provisional')
    require(job['runtime_build_id'] == BUILD and job['owner'] == OWNER and job.get('action') == 'build',
            'Unexpected final job identity/action')
    require(job['cleanup']['status'] == 'removed' and
            not (output / 'runtime/work.qcow2').exists() and not (output / 'runtime/.op13-owned.json').exists(),
            'Owned successful work disk cleanup is incomplete')
    require(job['input_requests'] == 1 and job['imported_complete'] is True and job['imported_bytes'] > 0,
            'Input import was not single and complete')

    supervisors = []
    for path in sorted(run.glob('*-result.json')):
        result = json_file(path)
        if 'success' in result:
            supervisors.append({'file': path.name, **result})
    actual_runs = [row for row in supervisors if row.get('job_id') == job['job_id'] and
                   Path(row.get('run', '')) == run and re.fullmatch(r'(?:build|resume-\d{8}-\d{6})-result\.json', row['file'])]
    actual_runs.sort(key=lambda row: row['file'])
    require(actual_runs, 'No actual host supervisor result exists for this job')
    final_run = actual_runs[-1]
    require(final_run.get('success') is True and type(final_run.get('exit_code')) is int and final_run['exit_code'] == 0 and
            final_run.get('status') == 'completed' and final_run.get('runtime_build_id') == BUILD and
            final_run.get('cleanup', {}).get('status') == 'removed',
            'Latest actual supervisor-recorded host exit-zero completion is unavailable')
    require(Path(final_run['executable']) == frozen_host, 'Actual final host differs from the exact tested and sealed host')
    processes = sorted(path for path in run.glob('*-process.json')
                       if re.fullmatch(r'(?:build|resume-\d{8}-\d{6})-process\.json', path.name))
    require(processes and processes[-1].name.replace('-process.json', '-result.json') == final_run['file'],
            'A later actual build/resume still has no completed supervisor result')
    process = json_file(processes[-1])
    require(Path(process['exe']) == frozen_host and Path(process['output']) == output and
            process.get('action') == final_run['file'].removesuffix('-result.json'),
            'Latest actual process and completion evidence differ')

    latest = {}
    for row in read_json_lines(output / 'export-paths.jsonl'):
        latest[row['original_path']] = row

    def record(original: str) -> Path:
        require(original in latest, 'Final record was not exported: ' + original)
        item = latest[original]
        require(item.get('status') == 'completed' and type(item.get('bytes')) is int and item['bytes'] >= 0,
                'Latest record export was incomplete: ' + original)
        relative = PurePosixPath(item['stored_path'])
        require(not relative.is_absolute() and '..' not in relative.parts and '\\' not in item['stored_path'] and
                ':' not in item['stored_path'], 'Export path is not a safe relative record path')
        path = small_file(output / str(relative), output / 'records/files', limit=TIMELINE_LIMIT)
        require(path.stat().st_size == item['bytes'], 'Record size differs from export ACK: ' + original)
        require(job['transfers'].get(item['stored_path']) == item['bytes'], 'Record host ACK is missing')
        return path

    def data(original: str) -> dict:
        return json_file(record(original))

    state = data('records/guest-state.json')
    built = data('records/guest-build-result.json')
    imported = data('records/import.json')
    assembly = data('records/assembly.json')
    require(state.get('schema') == 2 and state.get('job_id') == job['job_id'] and state.get('action') == 'build' and
            state['status'] == 'completed' and state.get('temporary_data_released') is True,
            'Final guest state belongs to another job or is incomplete')
    require(tuple(state['phase_order']) == PHASES and tuple(built['phases']) == PHASES, 'Twenty-stage order changed')
    require(built['status'] == 'all_current_phases_and_five_images_completed' and
            built.get('all_patch_modules_preserved') is True and built.get('full_tree_copy_performed') is False and
            built.get('kernel_release') == job['config']['kernel_release'], 'Guest build is incomplete or differs from this job')
    require(imported['logical_bytes'] == job['imported_bytes'] == state['input_logical_bytes'] and
            imported.get('inputs_transferred_once') is True and imported['entries'] == state['import_entries'] > 0,
            'Import evidence differs or was not transferred once')
    require(assembly.get('full_tree_copy_performed') is False, 'Full duplicate project tree was created')
    for name in ('import-inputs', 'assemble', 'bootstrap', 'cleanup'):
        require(state['stages'].get(name, {}).get('status') == 'succeeded', 'Required guest stage is incomplete: ' + name)
    phase_completions = data('records/entry/guest-phase-completions.json')
    phases = []
    for phase in PHASES:
        row = state['stages']['patch:' + phase]
        completion = phase_completions.get(phase, {})
        require(row['status'] == completion.get('status') == 'succeeded' and
                completion.get('attempt') == row.get('attempt'), 'Final patch phase/completion ledger differs: ' + phase)
        phases.append({'phase': phase, **row})

    expected_dolby = requirements.get('dolby', {})
    require(isinstance(expected_dolby, dict) and expected_dolby.get('code_version') == '1.0.7' and
            all(isinstance(expected_dolby.get(key), str) and
                re.fullmatch(r'[0-9a-f]{40}', expected_dolby[key]) for key in ('commit', 'payload_commit')) and
            isinstance(expected_dolby.get('runtime_build_id'), str) and
            expected_dolby['runtime_build_id'] in ('op13-rust-runtime-20261116-zstd-guest-07',
                                                  'op13-rust-runtime-20261116-zstd-guest-08'),
            'Final requirements must identify Dolby 1.0.7 code, fixed payload commits and execution runtime')
    dolby_execution_build = expected_dolby['runtime_build_id']
    dolby_stage = state['stages']['patch:dolby']
    dolby_attempt = dolby_stage.get('attempt')
    require(type(dolby_attempt) is int and dolby_attempt >= 1,
            'Final Dolby stage has no exact successful attempt')
    dolby_original = f'records/entry/phases/dolby/attempt-{dolby_attempt}/runtime/dolby-native/result.json'
    require(dolby_stage.get('code_version') == expected_dolby['code_version'] and
            dolby_stage.get('revision') == expected_dolby['commit'] and
            dolby_stage.get('payload_commit') == expected_dolby['payload_commit'] and
            dolby_stage.get('runtime_build_id') == dolby_execution_build and
            dolby_stage.get('report') == dolby_original and
            type(dolby_stage.get('changed_count')) is int and dolby_stage['changed_count'] >= 0,
            'Final Dolby stage is not the required code/payload/runtime attempt')
    dolby_marker = state.get('dolby_migration')
    require(isinstance(dolby_marker, dict) and type(dolby_marker.get('schema')) is int and
            dolby_marker['schema'] == 1 and dolby_marker.get('id') == 'dolby-1.0.7-guest06-to-guest07' and
            dolby_marker.get('from') == 'op13-rust-runtime-20261116-zstd-guest-06' and
            dolby_marker.get('to') == 'op13-rust-runtime-20261116-zstd-guest-07' and
            dolby_marker.get('status') == 'completed' and
            all(dolby_marker.get(key) == dolby_stage.get(key) and
                type(dolby_marker.get(key)) is type(dolby_stage.get(key))
                for key in ('attempt', 'revision', 'code_version', 'payload_commit',
                            'runtime_build_id', 'report', 'changed_count')),
            'Final Dolby migration marker does not match the actual successful execution attempt')
    dolby_report = data(dolby_original)
    require(dolby_report.get('mode') == 'applied' and isinstance(dolby_report.get('project'), str) and
            dolby_report.get('upstream_commit') == expected_dolby['commit'] and
            dolby_report.get('sources', {}).get('commit') == expected_dolby['commit'] and
            dolby_report.get('sources', {}).get('payload_commit') == expected_dolby['payload_commit'] and
            dolby_report.get('changed_count') == dolby_stage['changed_count'],
            'Final installed Dolby report is old, check-only, or belongs to another attempt/project')

    export_summary = data('records/export-summary.json')
    require(export_summary.get('status') == 'completed' and export_summary.get('errors') == [],
            'Guest record export did not complete without errors')
    record_requirements = requirements.get('records')
    require(isinstance(record_requirements, list) and record_requirements and
            sum(row.get('name') == 'dolby' for row in record_requirements) == 1 and
            len({row.get('name') for row in record_requirements}) == len(record_requirements),
            'Final requirements need an explicit exported installed-Dolby record')
    requirements_verified = []
    for item in record_requirements:
        original = item['original_path']
        if item['name'] == 'dolby':
            require(item.get('phase') == 'dolby' and isinstance(original, str),
                    'Installed Dolby requirement must bind the final phase attempt')
            original = original.replace('{attempt}', str(dolby_attempt))
            require(original == dolby_original, 'Dolby requirement points to another phase/attempt report')
        require(isinstance(original, str) and original.startswith('records/') and
                PurePosixPath(original).suffix == '.json', 'Requirement must name an exported JSON record')
        exact_fields(data(original), item['equals'], original)
        requirements_verified.append({'name': item['name'], 'original_path': original, 'equals': item['equals'],
                                      'stored_path': latest[original]['stored_path'], 'bytes': latest[original]['bytes']})

    policy_original = 'records/entry/policy/policy-installed.json'
    policy = data(policy_original)
    require(policy.get('compiled') is True and policy.get('project_written') is True and
            policy.get('metadata_synchronized') is True, 'Final policy was not installed')
    require(dolby_report['project'] == policy.get('project') and
            isinstance(policy.get('compiler'), str) and isinstance(policy.get('merge'), str) and
            isinstance(policy.get('vendor_dontaudit_removed'), list),
            'Final Dolby/policy records differ in project or lack actual compiler/merge/removal evidence')
    require(len(policy['final']) == 2 and {row['variant'] for row in policy['final']} == {'normal', 'debug'} and
            all(type(row.get('exit')) is int and row['exit'] == 0 and row.get('inputs') for row in policy['final']),
            'Both final policy variants must compile')
    require(policy.get('stages') and all(row.get('exit') == 0 for row in policy['stages']), 'Policy merge stages failed')
    require(policy.get('policy_identity_kind') == 'local_stat_v1; freshness only, no digest' and
            policy.get('policy_input_identity'), 'Final policy has no recorded pack freshness identity')
    for variant in ('normal', 'debug'):
        record('records/entry/policy/final-' + variant + '.log')
    current_compiler = data('records/entry/policy/current-xiaomi-compiler.json')
    compiler_files = ('bin/secilc', 'bin/bootstrap/linker64', 'lib64/bootstrap/libc.so',
                      'lib64/bootstrap/libdl.so', 'lib64/bootstrap/libm.so')
    require(isinstance(current_compiler, list) and len(current_compiler) == len(compiler_files) and
            all(row.get('runtime') == 'system/' + relative and isinstance(row.get('source'), str) and
                row['source'].endswith('/system/system/' + relative)
                for row, relative in zip(current_compiler, compiler_files)),
            'Compiler record does not describe the five original current Xiaomi/Bionic files')
    partition_build = data('out/partition_build.json')
    require(partition_build['status'] == 'partition_images_built' and
            partition_build.get('project') == policy.get('project') and
            partition_build.get('policy_record') == policy['project'].rsplit('/', 1)[0] +
            '/records/entry/policy/policy-installed.json',
            'Actual EROFS build did not use this installed policy/project')
    require(set(partition_build['partitions']) == set(PARTS), 'Partition build must contain exactly five current partitions')
    images = []
    supervisor_images = {row['partition']: row for row in final_run['images']}
    require(len(supervisor_images) == len(final_run['images']) == 5 and set(supervisor_images) == set(PARTS),
            'Actual supervisor did not confirm the five expected images')
    for part in PARTS:
        relative = 'out/images/' + part + '.img'
        path = checked_path(output / relative, output / 'out/images', existing=True)
        require(path.is_file() and path.stat().st_nlink == 1, 'Image metadata path is not a singly owned regular output')
        info = FS.file(path)  # FILE_READ_ATTRIBUTES only; no image payload read.
        host_ack = job['transfers'].get(relative)
        guest_ack = state['transfers'][relative]
        row = partition_build['partitions'][part]
        supervised = supervisor_images[part]
        require(info['logical_bytes'] > 0 and info['logical_bytes'] == host_ack == guest_ack['bytes'] == row['bytes'] ==
                supervised['bytes'] == supervised['acknowledged_bytes'] == built['images'][relative]['bytes'],
                'Image metadata and both complete-transfer ACKs differ: ' + part)
        require(Path(supervised['path']) == path and guest_ack['host_status'] == 200 and
                guest_ack.get('guest_released') is True and built['images'][relative].get('host_status') == 200 and
                built['images'][relative].get('guest_released') is True, 'Guest IMG was not released after ACK')
        require(row['status'] == 'built' and row['exit_code'] == 0, 'EROFS pack command failed: ' + part)
        require(row.get('command') and Path(row['command'][0]).name == 'mkfs.erofs' and
                '--mount-point=/' + part in row['command'] and '--engineering' not in row['command'],
                'Partition command evidence is not the actual normal EROFS pack')
        require(state['stages']['pack:' + part]['status'] == 'succeeded', 'Guest pack phase failed: ' + part)
        images.append({'partition': part, 'path': str(path), **info, 'host_acknowledged_bytes': host_ack,
                       'guest_acknowledged_bytes': guest_ack['bytes'], 'guest_released_after_ack': True,
                       'command': row['command'], 'exit_code': row['exit_code'], 'build_seconds': row['build_seconds']})
    guest_cleanup = data('records/cleanup.json')
    require(guest_cleanup['status'] == 'completed' and guest_cleanup.get('inputs_and_final_images_on_host_preserved') is True,
            'Guest cleanup failed or did not preserve host inputs/images')

    per_stage = {}
    host_sample_count = guest_sample_count = category_sample_count = 0
    host_peak = guest_peak = None
    ready_events = []
    finished_events = []
    historical_event_errors = []
    category_peaks = {}
    for row in read_json_lines(output / 'space-host.jsonl'):
        host_sample_count += 1
        require(row.get('sparse_capacity_is_usage') is False and
                all(type(row.get(key)) is int and row[key] >= 0 for key in
                    ('host_allocated_bytes', 'host_logical_bytes', 'work_qcow_allocated_bytes')),
                'Host space sample is not actual allocation metadata')
        if host_peak is None or row['host_allocated_bytes'] > host_peak['host_allocated_bytes']:
            host_peak = row
        phase = row['phase']
        target = per_stage.setdefault(phase, {'host_samples': 0, 'guest_samples': 0,
                                             'host_allocated_peak_bytes': 0, 'host_logical_peak_bytes': 0,
                                             'qcow_allocated_peak_bytes': 0, 'guest_used_peak_bytes': 0})
        target['host_samples'] += 1
        for key, source in [('host_allocated_peak_bytes', 'host_allocated_bytes'),
                            ('host_logical_peak_bytes', 'host_logical_bytes'),
                            ('qcow_allocated_peak_bytes', 'work_qcow_allocated_bytes')]:
            target[key] = max(target[key], row[source])
    for row in read_json_lines(output / 'events.jsonl'):
        if row.get('job_id') is not None:
            require(row['job_id'] == job['job_id'], 'Guest event belongs to another job')
        kind = row.get('kind')
        if kind == 'ready':
            ready_events.append(row)
        elif kind == 'finished':
            finished_events.append(row)
        elif kind == 'error':
            historical_event_errors.append(row)
        if kind != 'space':
            continue
        guest_sample_count += 1
        require(row.get('sparse_capacity_is_usage') is False and
                type(row.get('work_disk_used_bytes')) is int and row['work_disk_used_bytes'] >= 0,
                'Guest space sample is not measured actual filesystem usage')
        if guest_peak is None or row['work_disk_used_bytes'] > guest_peak['work_disk_used_bytes']:
            guest_peak = row
        phase = row['stage']
        target = per_stage.setdefault(phase, {'host_samples': 0, 'guest_samples': 0,
                                             'host_allocated_peak_bytes': 0, 'host_logical_peak_bytes': 0,
                                             'qcow_allocated_peak_bytes': 0, 'guest_used_peak_bytes': 0})
        target['guest_samples'] += 1
        target['guest_used_peak_bytes'] = max(target['guest_used_peak_bytes'], row['work_disk_used_bytes'])
        if row.get('categories'):
            category_sample_count += 1
        for name, value in row.get('categories', {}).items():
            target = category_peaks.setdefault(name, {'allocated_peak_bytes': 0, 'logical_peak_bytes': 0})
            target['allocated_peak_bytes'] = max(target['allocated_peak_bytes'], value['allocated_bytes'])
            target['logical_peak_bytes'] = max(target['logical_peak_bytes'], value['logical_bytes'])
    require(host_peak and guest_peak and category_sample_count, 'No real full-flow space/category samples were retained')
    require(host_peak['host_allocated_bytes'] == job['peak_host_allocated_bytes'] and
            guest_peak['work_disk_used_bytes'] == job['peak_guest_work_bytes'] == state['peak_work_disk_used_bytes'],
            'Retained sample peaks differ from the final host/guest peak records')
    require(ready_events and tuple(ready_events[-1].get('phases', ())) == PHASES and
            finished_events and finished_events[-1].get('status') == 'completed',
            'Latest actual guest ready/finished events do not confirm the full successful pipeline')
    sample_comparison = json_file(TASK / 'reports/guest-space-benchmark.json')['comparison']
    require(all(type(sample_comparison.get(key)) in (int, float) and math.isfinite(sample_comparison[key])
                for key in ('job_disk_peak_reduction_percent', 'job_plus_host_image_peak_reduction_percent')),
            'Historical sample benchmark has no recorded finite comparison values')
    exe_cache_bytes = allocation['executable_plus_first_cache_allocated_bytes']
    output_usage = {'files': 0, 'logical_bytes': 0, 'allocated_bytes': 0, 'resources': []}
    for item in regular_files(output):
        info = FS.file(item)
        output_usage['resources'].append({'path': item.relative_to(output).as_posix(), **info})
        output_usage['files'] += 1
        output_usage['logical_bytes'] += info['logical_bytes']
        output_usage['allocated_bytes'] += info['allocated_bytes']
    space = {'completed_full_rom': True, 'job_id': job['job_id'], 'host_samples': host_sample_count,
             'guest_samples': guest_sample_count, 'guest_category_boundary_samples': category_sample_count,
             'host_job_plus_images_peak': host_peak, 'guest_work_disk_peak': guest_peak,
             'host_peak_from_job_bytes': job['peak_host_allocated_bytes'],
             'guest_peak_from_job_bytes': job['peak_guest_work_bytes'],
             'executable_plus_shared_cache_allocated_bytes': exe_cache_bytes,
             'job_peak_plus_one_exe_cache_budget_bytes': host_peak['host_allocated_bytes'] + exe_cache_bytes,
             'job_plus_exe_cache_measured_simultaneously': False,
             'output_after_cleanup': output_usage, 'images': images,
             'input_requests': job['input_requests'], 'imported_bytes': job['imported_bytes'],
             'imported_entries': imported['entries'], 'single_project_lower': assembly,
             'stage_peaks': per_stage, 'guest_category_individual_peaks': category_peaks,
             'category_peak_sum_is_simultaneous_peak': False,
             'initial_input_estimate': job['estimate'], 'runtime_package_allocation': allocation,
             'uncompressed_runtime_stage': root_measurement,
             'sample_comparison': sample_comparison,
             'old_implementation_comparison': 'Historical work disk exceeded 80 GB and used a 120 GiB free-space gate; no matched rerun of the old implementation on these same inputs.',
             'scope': 'All retained attempts of one real ROM job; output tree includes work.qcow2, already-exported IMG and logs. Original input directories, developer toolchains, reference downloads, duplicate package copies and research runs excluded.',
             'method': 'Host FILE_STANDARD_INFO AllocationSize, guest statvfs and category st_blocks; metadata and logs only.',
             'image_content_read': False, 'digests_computed': False, 'virtual_sparse_capacity_counted_as_usage': False}
    final = {'success': True, 'recorded_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
             'job_id': job['job_id'], 'runtime_build_id': BUILD, 'host': final_run['executable'],
             'host_exit_code': final_run['exit_code'], 'base': job['config']['base'], 'donor': job['config']['donor'],
             'kernel_release': job['config']['kernel_release'], 'phases': phases,
             'phase_order': PHASES, 'partition_baseline': partition_build.get('baseline'),
             'policy': {'compiler': policy['compiler'], 'merge': policy['merge'], 'final': policy['final'],
                        'compiled': True, 'project_written': True, 'metadata_synchronized': True,
                        'vendor_dontaudit_removed_count': len(policy['vendor_dontaudit_removed']),
                        'current_xiaomi_compiler': current_compiler,
                        'policy_input_identity': policy['policy_input_identity']},
             'images': images, 'host_cleanup': job['cleanup'], 'guest_cleanup': guest_cleanup,
             'input_requests': job['input_requests'], 'imported_bytes': job['imported_bytes'],
             'imported_entries': imported['entries'], 'host_job_plus_images_peak_bytes': host_peak['host_allocated_bytes'],
             'guest_work_disk_peak_bytes': guest_peak['work_disk_used_bytes'],
             'retained_attempts': supervisors, 'guest_ready_events': ready_events,
             'guest_finished_events': finished_events, 'historical_event_errors': historical_event_errors,
             'package_report': package_report, 'host_validation': host_validation,
             'final_requirements': requirements, 'required_exported_records': requirements_verified,
             'installed_dolby': {'stage': dolby_stage, 'original_path': dolby_original,
                                 'runtime_build_id': dolby_execution_build,
                                 'delivery_runtime_build_id': BUILD, 'migration': dolby_marker,
                                 'code_version': expected_dolby['code_version'],
                                 'commit': expected_dolby['commit'], 'payload_commit': expected_dolby['payload_commit']},
             'historical_errors': job['errors'], 'device_boot_verified': False, 'image_readback_performed': False,
             'source_roms_written': False, 'shared_port_written': False, 'digests_computed': False,
             'shutdown_requested': True, 'shutdown_scheduled': False,
             'shutdown_owner': 'root', 'shutdown_delay_seconds': 60,
             'shutdown_policy': 'Latest user request: root schedules shutdown after all work, final review and delivery are complete.'}

    # Preflight every selected file before writing a success report or replacing the EXE.
    copy_plan = list(gui_copy_plan)
    for name in ('job.json', 'terminal.log', 'events.jsonl', 'space-host.jsonl', 'export-paths.jsonl'):
        copy_plan.append(planned_copy(output / name, 'evidence/rom/' + name, TIMELINE_LIMIT))
    chosen = ('records/guest-state.json', 'records/guest-build-result.json', 'records/cleanup.json',
              'records/import.json', 'records/input-layout.json', 'records/assembly.json', 'records/space.jsonl',
              'records/guest-events.jsonl', 'records/export-summary.json', 'records/decode-cleanup.jsonl',
              'records/trim.jsonl', 'records/entry/guest-phase-completions.json', policy_original,
              'records/entry/policy/current-xiaomi-compiler.json', 'records/entry/policy/final-normal.log',
              'records/entry/policy/final-debug.log', 'out/partition_build.json')
    chosen += tuple(row['original_path'] for row in requirements_verified if row['original_path'] not in chosen)
    selected_map = []
    for original in chosen:
        if original not in latest:
            continue
        destination = 'evidence/rom/selected/' + original
        copy_plan.append(planned_copy(record(original), destination, TIMELINE_LIMIT if original.endswith('.jsonl') else SMALL_RECORD_LIMIT))
        selected_map.append({'original_path': original, 'source_stored_path': latest[original]['stored_path'],
                             'delivery_path': destination, 'bytes': latest[original]['bytes']})
    for phase in PHASES:
        original = 'records/commands/patch-' + phase + '.log'
        if original in latest:
            destination = 'evidence/rom/selected/' + original
            copy_plan.append(planned_copy(record(original), destination))
            selected_map.append({'original_path': original, 'delivery_path': destination,
                                 'source_stored_path': latest[original]['stored_path'], 'bytes': latest[original]['bytes']})
    for path, relative in (
            (package_report_path, 'evidence/reports/' + package_report_path.name),
            (allocation_report_path, 'evidence/reports/' + allocation_report_path.name),
            (requirements_path, 'evidence/reports/final-rom-requirements.json'),
            (test_log, 'evidence/reports/' + test_log.name),
            (test_exit, 'evidence/reports/' + test_exit.name),
            (build_log, 'evidence/reports/' + build_log.name),
            (build_exit, 'evidence/reports/' + build_exit.name),
            (run / final_run['file'], 'evidence/rom/' + final_run['file']),
            (processes[-1], 'evidence/rom/' + processes[-1].name),
            (TASK / 'reports/host-stdio-RESULTS.md', 'evidence/reports/host-stdio-RESULTS.md'),
            (TASK / 'reports/guest-space-benchmark.json', 'evidence/reports/guest-space-benchmark.json')):
        copy_plan.append(planned_copy(path, relative))
    for name in ('result.json', 'commands.json', 'inventory-stdout.log', 'cache-metadata.json'):
        copy_plan.append(planned_copy(portable_path / name, 'evidence/portable/' + name))
    for name in ('final-allocation.py', 'rom-progress.py', 'finalize-delivery.py'):
        copy_plan.append(planned_copy(TASK / 'reports' / name, 'source/validation-tools/' + name))
    source_inventory = []
    source_root = checked_path(DELIVERY / 'source', DELIVERY, existing=True)
    for item in regular_files(source_root):
        source_inventory.append({'path': item.relative_to(source_root).as_posix(), 'bytes': item.stat().st_size})
    generated_report_names = ('rom-full-result.json', 'rom-full-space.json', 'rom-full-RESULTS.md', 'rom-space-RESULTS.md')
    generated_paths = [TASK / 'reports' / name for name in generated_report_names]
    generated_paths += [DELIVERY / 'evidence/reports' / name for name in generated_report_names]
    generated_paths += [DELIVERY / 'evidence/rom/selected-paths.json',
                        DELIVERY / 'evidence/reports/final-executable-install.json',
                        DELIVERY / 'evidence/reports/delivery-source-final-inventory.json',
                        DELIVERY / 'DELIVERY.json', DELIVERY / 'RESULTS.md',
                        TASK / 'reports/final-delivery-result.json']
    for path in generated_paths:
        planned_write(path)
    destinations = [row[1] for row in copy_plan] + generated_paths
    require(len(set(destinations)) == len(destinations), 'Two selected evidence outputs would overwrite one another')
    executable = DELIVERY / 'HyperOS Studio.exe'
    installation = install_state(package, executable, package_report, job['job_id'], requirements)
    package_identity = metadata_identity(package)
    host_identity = metadata_identity(frozen_host)
    require(metadata_identity(job_path) == job_identity, 'Completed job changed during final evidence validation')
    if args.check_only:
        print(json.dumps({'all_final_gates_passed': True, 'writes_performed': False,
                          'host': str(frozen_host), 'runtime_build_id': BUILD,
                          'job_id': job['job_id'], 'package_bytes': package_bytes,
                          'release_tests_passed': release_tests, 'exe_state': installation,
                          'shutdown_requested': True, 'shutdown_scheduled': False,
                          'shutdown_owner': 'root', 'shutdown_delay_seconds': 60}, ensure_ascii=True))
        return
    write_json(TASK / 'reports/rom-full-space.json', space)
    write_json(TASK / 'reports/rom-full-result.json', final)
    for origin, destination, expected, limit in copy_plan:
        require(origin.stat().st_size == expected, 'Evidence size changed after preflight: ' + str(origin))
        copy_owned(origin, destination.relative_to(DELIVERY).as_posix(), limit)
    write_json(DELIVERY / 'evidence/rom/selected-paths.json', selected_map)

    image_lines = '\n'.join(f'| {row["partition"]}.img | {row["logical_bytes"]:,} | {row["build_seconds"]:.1f} | 0 / HTTP 200 |'
                            for row in images)
    phase_lines = '\n'.join(f'| {row["phase"]} | {row.get("attempt", 1)} | 成功 |' for row in phases)
    rom_md = f'''# 完整真实 ROM 构建结果

本次完整二十阶段、最终策略、五个 EROFS IMG、宿主完整传输 ACK 和成功清理已实际完成。最终宿主退出 0；job 与 guest 均 completed。

输入为 `{job['config']['base']}` 和 `{job['config']['donor']}`。当前 product 基线 `{partition_build.get('baseline')}`；实际手机内核参数 `{job['config']['kernel_release']}`。输入仅导入一次，共 {job['imported_bytes']:,} 字节 / {imported['entries']:,} entries。原输入和共享生产 port 未写入。

宿主为 `{host_label}`（`{frozen_host}`，{package_report['host_bytes']:,} B），运行时 `{BUILD}`。封包清单 privacy 为 `{patch_versions['privacy_security']}`，杜比为 `{patch_versions['dolby']}`；杜比由 `{dolby_execution_build}` 的 attempt {dolby_attempt} 实际执行，stage、迁移 marker 和对应 applied report 的精确字段已通过要求门禁，并保留原始执行来源。二十阶段没有裁减，APK/JAR 继续原 patch/finalize、META-INF 和 Signing Block 流程。

| 阶段 | 实际尝试次数 | 最终结果 |
| --- | ---: | --- |
{phase_lines}

策略编译器记录为 `{policy['compiler']}`；合并记录为 `{policy['merge']}`。normal/debug 均退出 0并写回、同步 metadata；保留当前小米编译器来源记录和打包前 freshness identity。不宣称记录未证明的 neverallow 验证。vendor dontaudit 移除 {len(policy['vendor_dontaudit_removed']):,} 条，完整清单保留在已导出的 policy-installed.json。

| IMG | 实际字节 | 打包秒数 | 命令退出 / 完整 ACK |
| --- | ---: | ---: | --- |
{image_lines}

五个文件留在 `{output / 'out/images'}`。这里只读取文件 metadata 和 ACK，不读回、解码、挂载或计算摘要。guest 每个 IMG 收到 HTTP200 才删除在途文件；最终删除归属明确的工作盘，原输入、五 IMG 和日志保留。

完整作业的 host 输出范围峰值 {host_peak['host_allocated_bytes']:,} B（{display_gib(host_peak['host_allocated_bytes'])}），guest 工作盘峰值 {guest_peak['work_disk_used_bytes']:,} B（{display_gib(guest_peak['work_disk_used_bytes'])}）。host 已含导出的 IMG；guest 用量描述同一工作盘，不能重复相加。用作业峰值加一个 EXE 和共享缓存计算空间预算为 {display_gib(host_peak['host_allocated_bytes'] + exe_cache_bytes)}；三者并非同一时刻测量。详细边界与阶段类别见 `rom-full-space.json`。

早期缺 rg/e2fsck/resize2fs/openssl、recipe11 迁移、静态 float 默认值验证与 QEMU stdin 空转的修复过程保留。上轮后续 AccessDenied 根因尚未确认，不能把 NUL 修复当作全部停滞的解释。最终成功结论来自本轮实际结果，历史错误没有删除或冒充成功。

本轮证明离线构建、传输与清理。真机启动、硬件功能和手机 SELinux 运行状态未验证；本任务不操作手机，不生成 super、刷写脚本或回滚镜像。
'''
    write_text(TASK / 'reports/rom-full-RESULTS.md', rom_md)
    space_lines = '\n'.join(f'| {phase} | {display_gib(row["host_allocated_peak_bytes"])} | {display_gib(row["guest_used_peak_bytes"])} |'
                            for phase, row in per_stage.items())
    space_md = f'''# 实际空间统计

统计来自同一真实 ROM 作业的所有保留尝试，共 {host_sample_count:,} host、{guest_sample_count:,} guest 样本及 {category_sample_count} 个类别边界样本。Windows 使用 FILE_STANDARD_INFO.AllocationSize；guest 使用 statvfs 与 st_blocks，未把 qcow2 的虚拟容量当成占用。

| 范围 | 实际分配 / 用量 |
| --- | ---: |
| 最终单 EXE | {display_gib(allocation['package']['allocated_bytes'])} |
| 首次展开共享缓存 | {display_gib(allocation['runtime_cache']['allocated_bytes'])} |
| 一个 EXE + 缓存 | {display_gib(exe_cache_bytes)} |
| 作业输出树峰值（工作盘 + 已导出 IMG + 日志） | {display_gib(host_peak['host_allocated_bytes'])} |
| guest 工作盘峰值（不能与 host 重复相加） | {display_gib(guest_peak['work_disk_used_bytes'])} |
| 作业峰值 + 一个 EXE/缓存的空间预算 | {display_gib(host_peak['host_allocated_bytes'] + exe_cache_bytes)} |
| 成功清理后输出 | {display_gib(space['output_after_cleanup']['allocated_bytes'])} |

输入导入 {job['imported_bytes']:,} B，只有一次输入请求。lower 挪入当前来源而非复制第二份项目；overlay metacopy 保存修改和 metadata。逐个 IMG ACK 后回收在途文件。类别单独峰值不发生在同一时刻，不能相加冒充瞬时峰值；类别明细、逻辑长度和原始样本在 `rom-full-space.json`。

| 阶段 | host 输出峰值 | guest 工作盘峰值 |
| --- | ---: | ---: |
{space_lines}

原 ROM 输入目录、开发工具链、参考下载、重复封包候选和研究运行不计入本次用户作业峰值。缓存首次展开 {allocation['first_extract_seconds']:.3f}s、复用 {allocation['cache_reuse_seconds']:.3f}s，资源mtime/length不变。便携测试 WHPX {commands['diagnose-whpx']['seconds']:.3f}s、TCG {commands['diagnose-tcg']['seconds']:.3f}s。EXE/缓存与作业峰值分别测量，相加仅用于空间预算。

历史旧实现曾超过80GB工作盘且采用120GiB门槛；没有用本次相同输入重跑旧实现，不能给出严格的旧版全ROM百分比对照。独立真实EROFS样本显示工作盘下降 {sample_comparison['job_disk_peak_reduction_percent']:.2f}%、工作盘+host IMG下降 {sample_comparison['job_plus_host_image_peak_reduction_percent']:.2f}%，样本比例不当作本轮全ROM比例。40GB是参考目标，最终占用以上述实测为准，输入空间建议仍有余量。
'''
    write_text(TASK / 'reports/rom-space-RESULTS.md', space_md)

    for name in generated_report_names:
        copy_owned(TASK / 'reports' / name, 'evidence/reports/' + name)

    # Replace only this task's one known provisional EXE; a matching receipt only permits skipping.
    require(metadata_identity(package) == package_identity and metadata_identity(frozen_host) == host_identity and
            metadata_identity(job_path) == job_identity, 'Package/host/job changed after final validation')
    require(install_state(package, executable, package_report, job['job_id'], requirements) == installation,
            'Delivery executable changed after preflight')
    if installation == 'replace_known_provisional':
        shutil.copy2(package, executable)
        require(FS.file(executable)['logical_bytes'] == package_bytes, 'Final EXE copy did not complete')
        write_json(DELIVERY / 'evidence/reports/final-executable-install.json',
                   {'schema': 1, 'owner': OWNER, 'job_id': job['job_id'], 'host': str(frozen_host),
                    'runtime_build_id': BUILD, 'package': str(package), 'package_bytes': package_bytes,
                    'replaced_provisional_bytes': PROVISIONAL_BYTES, 'requirements': requirements,
                    'executable_identity': metadata_identity(executable), 'digests_computed': False})

    source_inventory = [{'path': item.relative_to(source_root).as_posix(), 'bytes': item.stat().st_size}
                        for item in regular_files(source_root)]
    write_json(DELIVERY / 'evidence/reports/delivery-source-final-inventory.json',
               {'files': len(source_inventory), 'logical_bytes': sum(row['bytes'] for row in source_inventory),
                'records': source_inventory, 'digests_computed': False})
    manifest = {'schema': 1, 'owner': 'op13-rust-desktop', 'status': 'completed',
                'recorded_at': final['recorded_at'], 'application': 'HyperOS Studio',
                'executable': {'path': str(executable), **FS.file(executable), 'host': host_label,
                               'frozen_host': str(frozen_host)},
                'runtime_build_id': BUILD,
                'runtime_resource_bytes_without_manifest': distribution['logical_bytes_without_manifest'],
                'first_extract_seconds': allocation['first_extract_seconds'],
                'cache_reuse_seconds': allocation['cache_reuse_seconds'],
                'cache_resources_unchanged': True, 'portable_test_passed': True,
                'native_gui_acceptance': 'Retained full native framebuffer/media acceptance: Windows display scale 125%, application zoom 100/125/150%, compact layout and Glow. Independent image/video evidence; optional release video fixture may return early.',
                'final_packed_gui': {'evidence': 'evidence/packed-gui/result.json', 'result': gui},
                'host_validation': host_validation, 'package_report': package_report,
                'patch_versions': patch_versions, 'final_requirements': requirements,
                'rom': final, 'space_report': 'evidence/reports/rom-full-space.json',
                'source_files': len(source_inventory), 'source_logical_bytes': sum(row['bytes'] for row in source_inventory),
                'limitations': ['Device boot/hardware/SELinux runtime not tested',
                                'MPKG supports plain image/video only; scene/web/application/scripts unsupported',
                                'Video codecs depend on Windows; glass/highlight is analytic GGX/Fresnel approximation',
                                'Some historical firmware/MSYS2 corresponding-source/build records remain unavailable',
                                'Fresh-machine source rebuild requires toolchain, Cargo downloads and adjustment of historical paths'],
                'images_copied_again': False, 'image_contents_read': False, 'digests_computed': False,
                'shutdown_requested': True, 'shutdown_scheduled': False,
                'shutdown_owner': 'root', 'shutdown_delay_seconds': 60,
                'shutdown_policy': 'Latest user request: root schedules shutdown after all work, final review and delivery are complete.',
                'embedded_manifest_rom_status': 'Pending at packaging time; authoritative final ROM result is external.'}
    write_json(DELIVERY / 'DELIVERY.json', manifest)
    image_links = '\n'.join(f'- [{row["partition"]}.img]({Path(row["path"]).as_posix()}) — {row["logical_bytes"]:,} B'
                            for row in images)
    results = f'''# HyperOS Studio 交付结果

`HyperOS Studio.exe` 为最终已测试版本：Rust原生 GUI/CLI、离线单EXE，{package_bytes:,} B，宿主 `{host_label}`、运行时 `{BUILD}`。运行不需预装WSL、Python、Java或联网补工具。{release_tests}/{release_tests} release tests通过，release build退出0；空PATH、中文/空格/emoji、缓存复用、WHPX/TCG、成功清理与无归属目录保护已实际通过。杜比最终版本 `{patch_versions['dolby']}` 由 `{dolby_execution_build}` 的 attempt {dolby_attempt} 实际执行，其 stage、迁移 marker 和 applied report 通过精确门禁，保留原始执行来源。

明亮液态玻璃、高斯背景、平滑全景、中性GGX/Fresnel鼠标光、浅/深/系统主题、独立PNG/JPG图片与视频壁纸、预览裁切与缩放、用户27帧logo均有独立实际界面/媒体证据。GIF仅用于内置logo atlas。验收在Windows125%显示缩放下完成应用缩放100/125/150%、紧凑窗口及OpenGL降级；没有实际切换三个系统DPI。release测试中的可选真实视频fixture可能早返回，媒体实际验收引用保留的独立运行证据。MPKG支持普通图片/视频，不支持scene/web/application或脚本；视频编码依Windows。

完整真实ROM二十阶段、最终normal/debug策略、五EROFS IMG、完整传输ACK及清理已完成，最终宿主退出0。输入仅导入一次 {job['imported_bytes']:,} B / {imported['entries']:,} entries。五文件原位保留，避免再复制镜像占用空间：

{image_links}

作业输出峰值 {display_gib(host_peak['host_allocated_bytes'])}；另加一个EXE与共享缓存的空间预算 {display_gib(host_peak['host_allocated_bytes'] + exe_cache_bytes)}。guest峰值 {display_gib(guest_peak['work_disk_used_bytes'])}，它描述同一host工作盘内的文件系统用量，不能重复相加。完整数据见 [空间记录](evidence/reports/rom-space-RESULTS.md)，阶段与策略结果见 [真实ROM验收](evidence/reports/rom-full-RESULTS.md)。

使用见 [README.md](README.md)，源码限制与重建见 [source/REBUILD.md](source/REBUILD.md)，许可和对应源码缺口见 [THIRD_PARTY.md](THIRD_PARTY.md)。截图在 `screenshots/`；全部最终路径和机器可读结果在 [DELIVERY.json](DELIVERY.json)。

真机启动、硬件功能和手机SELinux运行状态未验证。本次没有操作手机、修改原输入、覆盖用户旧IMG、生成super/刷写脚本、读取交付IMG或计算摘要。按用户最新要求，全部工作、最终审查与交付保存完成后，由主代理安排60秒延时关机；此交付脚本本身不执行关机。
'''
    write_text(DELIVERY / 'RESULTS.md', results)
    write_json(TASK / 'reports/final-delivery-result.json',
               {'success': True, 'delivery': str(DELIVERY), 'executable': str(executable),
                'job_id': job['job_id'], 'runtime_build_id': BUILD, 'host': host_label,
                'package_bytes': package_bytes, 'release_tests_passed': release_tests,
                'images': images, 'full_rom_complete': True, 'shutdown_requested': True,
                'shutdown_scheduled': False, 'shutdown_owner': 'root', 'shutdown_delay_seconds': 60,
                'shutdown_policy': 'Root schedules shutdown only after final review and completed delivery.'})
    print(json.dumps({'success': True, 'delivery': str(DELIVERY), 'job_id': job['job_id'],
                      'full_rom_complete': True, 'host_peak_bytes': host_peak['host_allocated_bytes'],
                      'image_total_bytes': sum(row['logical_bytes'] for row in images),
                      'final_executable_bytes': package_bytes, 'shutdown_requested': True,
                      'shutdown_scheduled': False, 'shutdown_owner': 'root', 'shutdown_delay_seconds': 60}, ensure_ascii=True))


if __name__ == '__main__':
    main()
