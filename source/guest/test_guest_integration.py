"""Independent guest correctness/space integration tests; never shared ROM writes."""
from __future__ import annotations

import argparse
import ast
import contextlib
import http.server
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse

HERE = Path(__file__).resolve().parent
TEST_ROOT = Path(os.environ.get('OP13_TEST_ROOT',
                 str(Path(tempfile.gettempdir()) / 'op13-rust-guest-test') if os.name == 'nt' else '/root/op13-rust-guest-test'))
FRAMEWORK = Path(os.environ.get('OP13_PORT',
                 str(HERE.parent / 'port') if (HERE.parent / 'port').is_dir() else '/root/oneplus13-hyperos4-work/port'))


def import_guest():
    spec = importlib.util.spec_from_file_location('op13_sample_guest', HERE / 'guest.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


guest = import_guest()


class LocalHost(http.server.ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, root, job, archive):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.job = job
        self.archive = archive
        self.events = []
        self.cancel = False
        self.fail_images = set()
        self.transfers = {}
        self.image_peaks = []
        self.work = None
        super().__init__(('127.0.0.1', 0), Handler)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *args):
        pass
    def response(self, code, data=b''):
        self.send_response(code)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Connection', 'close')
        self.end_headers()
        if data:
            self.wfile.write(data)
    def do_GET(self):
        if self.path == '/abcd/job':
            self.response(200, json.dumps(self.server.job).encode())
        elif self.path == '/abcd/control':
            self.response(200, json.dumps({'cancel': self.server.cancel}).encode())
        elif self.path == '/abcd/inputs.tar':
            self.response(200, self.server.archive)
        else:
            self.response(404)
    def do_POST(self):
        data = self.rfile.read(int(self.headers['Content-Length']))
        self.server.events.append(json.loads(data))
        self.response(200)
    def do_PUT(self):
        relative = urllib.parse.unquote(self.path[len('/abcd/output/'):])
        path = self.server.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        size = int(self.headers['Content-Length'])
        if relative.startswith('out/images/') and self.server.work:
            usage = guest.tree_usage(self.server.work / 'out/images')
            self.server.image_peaks.append({'path': relative, 'guest_images': usage,
                'host_images': guest.tree_usage(self.server.root / 'out/images')})
        try:
            with path.with_suffix(path.suffix + '.part').open('wb') as output:
                remaining = size
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ConnectionError('Short local test upload')
                    output.write(chunk)
                    remaining -= len(chunk)
            if relative in self.server.fail_images:
                self.server.fail_images.remove(relative)
                self.response(503)
                return
            os.replace(path.with_suffix(path.suffix + '.part'), path)
            self.server.transfers[relative] = size
            self.response(200)
        except (ConnectionError, BrokenPipeError):
            self.close_connection = True


@contextlib.contextmanager
def host_server(root, job, archive):
    host = LocalHost(root, job, archive)
    thread = threading.Thread(target=host.serve_forever, daemon=True)
    thread.start()
    try:
        yield host
    finally:
        host.shutdown()
        host.server_close()
        thread.join(timeout=3)


def archive_tree(root):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w', format=tarfile.PAX_FORMAT) as archive:
        for label in ('base', 'donor'):
            archive.add(root / label, arcname=label, recursive=True)
    return output.getvalue()


def create_fixture(root, payload_megabytes=8):
    root.mkdir(parents=True, exist_ok=True)
    cs_root = False
    if os.name == 'nt':
        import win_native_compat
        cs_root = win_native_compat.enable_case_sensitive_dir(root)
    for label, parts in guest.REQUIRED_INPUTS.items():
        if os.name == 'nt':
            (root / label).mkdir(parents=True, exist_ok=True)
            win_native_compat.enable_case_sensitive_dir(root / label)
        metadata = root / label / 'config'
        metadata.mkdir(parents=True)
        for index, part in enumerate(parts):
            tree = root / label / part
            tree.mkdir(parents=True)
            if os.name == 'nt':
                win_native_compat.enable_case_sensitive_dir(tree)
            inner = tree / 'system' if part == 'system' else tree
            (inner / 'etc/selinux').mkdir(parents=True)
            (inner / 'etc/selinux/fixture.cil').write_text('(type fixture_file)\n')
            if part == 'odm':
                (inner / 'etc/build.prop').write_text('ro.product.device=sample\nro.product.model=Sample device\n')
            elif part == 'product':
                (inner / 'etc/build.prop').write_text('ro.product.build.version.incremental=SAMPLE.20261115\nro.build.version.security_patch=2026-10-05\n')
            elif part == 'system':
                (inner / 'build.prop').write_text('ro.build.version.security_patch=2026-09-01\n')
            elif part == 'vendor':
                (inner / 'build.prop').write_text('ro.vendor.build.security_patch=2026-11-01\n')
            if part in guest.IMAGE_PARTS:
                blob = inner / 'binary-payload.bin'
                with blob.open('wb') as output:
                    for _ in range(payload_megabytes):
                        output.write(os.urandom(1024 * 1024))
            (inner / 'target').write_text('Source evidence remains available\n')
            (inner / 'relative-link').symlink_to('target')
            (inner / 'absolute-link').symlink_to('/system/target')
            if part == 'mi_ext':
                for required in ('product', 'system_ext', 'system', 'etc'):
                    (tree / required).mkdir(exist_ok=True)
            entries = [tree] + sorted(tree.rglob('*'))
            lines = []
            for path in entries:
                relative = path.relative_to(tree).as_posix()
                key = part if relative == '.' else part + '/' + relative
                mode = '0755' if path.is_dir() and not path.is_symlink() else '0644'
                lines.append(key + ' 0 0 ' + mode)
            (metadata / (part + '_fs_config')).write_text('\n'.join(lines) + '\n')
            (metadata / (part + '_file_contexts')).write_text('/' + part + '(/.*)? u:object_r:fixture_file:s0\n')
            (metadata / (part + '_fs_options')).write_text('Filesystem UUID: 12345678-1234-1234-1234-' + str(index + 1).zfill(12) + '\n')
    # Windows marker links, case-sensitive names and Unicode metadata.
    partition = root / 'donor/system_ext'
    cs_ok = True
    if os.name == 'nt':
        import win_native_compat
        cs_ok = cs_root or win_native_compat.is_case_sensitive_dir(partition)
    (partition / '中文Cygwin链接').write_bytes(b'!<symlink>' + 'target'.encode('utf-16') + b'\0\0')
    if os.name == 'nt':
        win_native_compat.ensure_cygwin_symlink_attr(partition / '中文Cygwin链接')
    (partition / 'CaseFile').write_text('Uppercase name\n')
    lower_name = 'casefile' if cs_ok else 'casefile_alt'
    (partition / lower_name).write_text('Lowercase name\n')
    config = root / 'donor/config/system_ext_fs_config'
    # The original fsconfig parser uses whitespace separators. Host output
    # paths with spaces are tested separately from final partition filenames.
    with config.open('a') as output:
        output.write(f'system_ext/CaseFile 0 0 0644\nsystem_ext/{lower_name} 0 0 0644\n'
                     'system_ext/中文Cygwin链接 0 0 0644\n')
    return root


def subprocess_worker(host, work, port=FRAMEWORK):
    worker_script = HERE / 'test_guest_runner.py'
    output = (work.parent / (work.name + '.console.log')).open('w', encoding='utf-8')
    process = subprocess.Popen([sys.executable, '-u', '-B', str(worker_script),
        '--server', 'http://127.0.0.1:' + str(host.server_port), '--token', 'abcd',
        '--work', str(work), '--port', str(port)], stdout=output, stderr=subprocess.STDOUT)
    return process, output


def await_condition(predicate, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError('Test condition was not reached')


@contextlib.contextmanager
def dedicated_test_mount(root, name='work', size=2 * 1024 ** 3):
    root = root.resolve(strict=True)
    if not root.is_relative_to(TEST_ROOT.resolve(strict=True)):
        raise ValueError('Test disk must belong to the independent test root')
    mount = root / name
    mount.mkdir()
    if os.name == 'nt':
        import win_native_compat
        win_native_compat.enable_case_sensitive_dir(mount)
        yield mount
        return
    volume = root / (name + '.ext4')
    with volume.open('xb') as output:
        output.truncate(size)
    subprocess.run(['mkfs.ext4', '-q', '-F', '-m', '0', '-L', 'OP13TEST',
                    '-E', 'lazy_itable_init=0,lazy_journal_init=0', str(volume)], check=True)
    subprocess.run(['mount', '-o', 'loop,noatime,discard', str(volume), str(mount)], check=True)
    try:
        yield mount
    finally:
        # A failed assertion must still unmount only this test's descendants.
        mounted = guest.Worker.mounted_paths(None)
        owned = [path for path in mounted if path == mount or path.is_relative_to(mount)]
        for path in sorted(owned, key=lambda value: len(value.parts), reverse=True):
            subprocess.run(['umount', str(path)], check=True)


def run_tests_on_work(root, work, report_root):
    report = {'sample_only': True, 'root': str(root), 'checks': [],
              'real_full_rom_patch_pipeline_verified': False, 'hashes_calculated': False,
              'generated_img_readback_performed': False,
              'space_scope': 'dedicated synthetic ext4 loop job disk; not shared WSL root usage'}
    def check(label, condition, **extra):
        assert condition, label
        report['checks'].append({'name': label, 'passed': True, **extra})
    fixture = create_fixture(root / 'input-fixture')
    archive = archive_tree(fixture)
    # GUI/CLI use percent-encoded host output paths independently of ASCII guest paths.
    host_root = root / '宿主 输出 目录'
    with host_server(host_root, {'action': 'build', 'job_id': 'sample-integration',
                'resume': False, 'retain_work': True}, archive) as host:
        host.work = work
        process, output = subprocess_worker(host, work)
        await_condition(lambda: any(event.get('kind') == 'phase' and event.get('label') == 'patch:display'
                                   and event.get('status') == 'running' for event in host.events))
        await_condition(lambda: (work / 'records/sample/silent-child.pid').is_file())
        host.cancel = True
        started = time.monotonic()
        result = process.wait(timeout=25)
        output.close()
        state = json.loads((work / 'guest-state.json').read_text())
        check('cancel-silent-process-and-child-group', result == 130 and state['status'] == 'cancelled',
              cancellation_seconds=time.monotonic() - started)
        child = int((work / 'records/sample/silent-child.pid').read_text())
        if os.name == 'nt':
            import ctypes
            hproc = ctypes.windll.kernel32.OpenProcess(0x1000, False, child)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not hproc:
                dead = True
            else:
                exit_code = ctypes.c_ulong(0)
                ok = ctypes.windll.kernel32.GetExitCodeProcess(ctypes.c_void_p(hproc), ctypes.byref(exit_code))
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(hproc))
                dead = (not ok) or (exit_code.value != 259)  # STILL_ACTIVE == 259
        else:
            child_status = Path('/proc') / str(child) / 'stat'
            dead = not child_status.exists() or child_status.read_text().split()[2] == 'Z'
        check('no-live-child-after-cancel', dead)
        check('completed-phase-preserved-for-resume', state['stages']['patch:base']['status'] == 'succeeded')
        staged_root = (work / 'project') if os.name == 'nt' else (work / 'lower')
        check('inputs-remain-source-bytes', (staged_root / 'system/system/target').read_text()
              == (fixture / 'donor/system/system/target').read_text())
        check('native-and-cygwin-links-imported', (staged_root / 'system_ext/relative-link').is_symlink()
              and os.readlink(staged_root / 'system_ext/中文Cygwin链接') == 'target')
        lower_check_name = 'casefile' if (staged_root / 'system_ext/casefile').exists() and (staged_root / 'system_ext/CaseFile').read_text() != (staged_root / 'system_ext/casefile').read_text() else 'casefile_alt'
        if (staged_root / 'system_ext' / lower_check_name).exists():
            check('case-sensitive-import', (staged_root / 'system_ext/CaseFile').read_text()
                  != (staged_root / 'system_ext' / lower_check_name).read_text())
        report['space_after_cancel'] = guest.tree_usage(staged_root)
        host.cancel = False
        host.job.update(resume=True, transfers=dict(host.transfers))
        (work / 'records/allow-display').write_text('resume sample phase')
        host.fail_images.add('out/images/system.img')
        process, output = subprocess_worker(host, work)
        result = process.wait(timeout=150)
        output.close()
        state = json.loads((work / 'guest-state.json').read_text())
        check('failed-upload-preserves-guest-img', result == 1 and (work / 'out/images/system.img').is_file())
        check('failed-upload-not-committed', 'out/images/system.img' not in state['transfers'])
        check('resume-skips-completed-base', state['stages']['patch:base']['attempt'] == 1)
        expected_order = None
        for node in ast.parse((FRAMEWORK / 'devices/oneplus13/entry.py').read_text()).body:
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                    and target.id == 'PHASE_ORDER' for target in node.targets):
                expected_order = list(ast.literal_eval(node.value))
        successful = [name.removeprefix('patch:') for name in state['stages']
                      if name.startswith('patch:') and state['stages'][name]['status'] == 'succeeded']
        check('current-all20-order-including-tango-usb', expected_order is not None
              and len(successful) == 20 and successful == expected_order == state['phase_order'])
        host.job.update(transfers=dict(host.transfers))
        process, output = subprocess_worker(host, work)
        result = process.wait(timeout=150)
        output.close()
        state = json.loads((work / 'guest-state.json').read_text())
        check('five-real-erofs-images-uploaded', result == 0 and all(
            host.transfers.get('out/images/' + part + '.img', 0) > 4096 for part in guest.IMAGE_PARTS))
        check('guest-images-deleted-only-after-host200', not any((work / 'out/images').glob('*.img'))
              and all(row.get('guest_released') for row in state['transfers'].values()))
        check('sequential-image-peak-one-image', all(row['guest_images']['inodes'] == 2 for row in host.image_peaks))
        report['image_export_samples'] = host.image_peaks
        report['host_img_allocated_bytes'] = guest.tree_usage(host_root / 'out/images')['allocated_bytes']
        report['optimized_unique_work_allocated_bytes'] = sum(guest.tree_usage(work / name)['allocated_bytes']
                        for name in ('lower', 'upper', 'records', 'out', 'cache', 'tmp'))
        report['peak_work_disk_used_bytes'] = state['peak_work_disk_used_bytes']
        report['sample_current_xiaomi_compiler'] = json.loads((work / 'records/sample/compiler-result.json').read_text())
        # Readonly input alias write denial and lower metadata must not copy data.
        worker = guest.Worker(guest.Transport('http://127.0.0.1:' + str(host.server_port), 'abcd'), work, FRAMEWORK)
        worker.adapter = HERE / 'test_sample_adapter.py'
        worker.initialize(host.job)
        worker.mount_project()
        try:
            saved_job = dict(worker.job)
            worker.job.pop('transfers', None)
            check('missing-host-ledger-never-skips-img', not worker.confirmed_transfer('system'))
            worker.job['transfers'] = {'out/images/system.img': host.transfers['out/images/system.img'] + 1}
            check('mismatched-host-ledger-never-skips-img', not worker.confirmed_transfer('system'))
            worker.job = saved_job
            if os.name != 'nt':
                check('source-only-tree-hidden-from-project-search', not (work / 'project/.input-sources').exists()
                      and (work / 'inputs/base/system/system/target').is_file())
                try:
                    (work / 'inputs/donor/system/system/target').write_text('unexpected modification')
                    denied = False
                except OSError:
                    denied = True
                check('input-bind-is-readonly', denied)
                binary = work / 'project/system/system/binary-payload.bin'
                os.chmod(binary, 0o640)
                upper = work / 'upper/system/system/binary-payload.bin'
                metacopy = os.getxattr(upper, 'trusted.overlay.metacopy')
                allocated_metadata = upper.stat().st_blocks * 512
                check('metacopy-keeps-binary-data-in-lower', allocated_metadata <= 8192
                      and allocated_metadata < binary.stat().st_size,
                      logical_bytes=binary.stat().st_size, allocated_upper_bytes=allocated_metadata,
                      metacopy_xattr_present=True, metacopy_xattr_hex=metacopy.hex())
                self_source = work / 'lower/system/system/binary-payload.bin'
                check('metacopy-does-not-alter-source-mode', stat.S_IMODE(self_source.stat().st_mode) == 0o644)
            # Whole-partition deletion must be valid through one project tree.
            shutil.rmtree(work / 'project/mi_ext')
            check('whole-source-partition-whiteout', not (work / 'project/mi_ext').exists()
                  and (work / 'inputs/donor/mi_ext/etc').is_dir())
        finally:
            worker.unmount_all()
        marker = work / 'records/中文 空格 诊断.json'
        marker.write_text('{"sample": true}\n')
        worker.transport.upload(marker, 'records/中文 空格 诊断.json', lambda: None)
        check('percent-encoded-unicode-output', (host_root / 'records/中文 空格 诊断.json').read_text() == marker.read_text())
        # Cleanup only after complete transfers; protected source and output persist.
        host.job.update(retain_work=False, transfers=dict(host.transfers))
        worker.job.update(retain_work=False)
        worker.controls.cancelled.clear()
        worker.cleanup_success()
        check('successful-cleanup-owned-boundary', not (work / 'lower').exists() and not (work / 'project').exists()
              and (fixture / 'donor/system/system/target').is_file()
              and all((host_root / 'out/images' / (part + '.img')).is_file() for part in guest.IMAGE_PARTS))
    # Archive traversal rejection before a single out-of-work write.
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode='w') as archive_out:
        member = tarfile.TarInfo('base/../../escape')
        member.size = 1
        archive_out.addfile(member, io.BytesIO(b'x'))
    bad_work = root / 'bad-work'
    bad_work.mkdir()
    with host_server(root / 'bad-host', {'action': 'build', 'job_id': 'bad-archive'}, data.getvalue()) as host:
        worker = guest.Worker(guest.Transport('http://127.0.0.1:' + str(host.server_port), 'abcd'), bad_work, FRAMEWORK)
        worker.initialize(host.job)
        try:
            worker.receive_inputs()
            rejected = False
        except ValueError:
            rejected = True
        check('archive-traversal-rejected', rejected and not (root / 'escape').exists())
        try:
            worker.delete(root / 'input-fixture')
            rejected_delete = False
        except ValueError:
            rejected_delete = True
        check('cleanup-rejects-unowned-path', rejected_delete)
        private_link = bad_work / 'tmp/private-link'
        private_link.symlink_to(root / 'input-fixture', target_is_directory=True)
        worker.delete(private_link)
        check('cleanup-unlinks-owned-leaf-link-without-following', not private_link.is_symlink()
              and (fixture / 'donor/system/system/target').is_file())
    report['status'] = 'passed'
    report_root.mkdir(parents=True, exist_ok=True)
    target = report_root / 'guest-sample-integration.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'report': str(target), 'checks': len(report['checks']), 'status': 'passed'}))


def run_tests(report_root):
    root = Path(tempfile.mkdtemp(prefix='suite-', dir=TEST_ROOT))
    with dedicated_test_mount(root) as work:
        run_tests_on_work(root, work, report_root)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--report-root', type=Path, default=HERE.parent / 'reports')
    args = parser.parse_args()
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    for path in HERE.glob('*.py'):
        ast.parse(path.read_text(encoding='utf-8'))
    run_tests(args.report_root)


if __name__ == '__main__':
    main()
