"""Host bridge lifecycle checks; no Android or real action commands are used."""
from pathlib import Path
import ctypes
import json
import os
import signal
import socket
import subprocess
import tempfile
import time


HERE = Path(__file__).resolve().parent


def live(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().split()[2] != 'Z'
    except FileNotFoundError:
        return False


# Adopt only this test's detached mock children so temporary tests leave no zombies.
if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):
    raise RuntimeError('Cannot enable host test child subreaper')

with tempfile.TemporaryDirectory(prefix='tristate-bridge-lifecycle-') as temporary:
    root = Path(temporary)
    module = root / 'module'
    module.mkdir()
    worker = module / 'worker.py'
    worker.write_text('''import os,signal,sys,time
from pathlib import Path
directory = Path(__file__).resolve().parent
action = sys.argv[1]
if action == 'ring':
    child = os.fork()
    if child == 0:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        (directory / 'descendant.pid').write_text(str(os.getpid()))
        while True: time.sleep(1)
    while True: time.sleep(1)
elif action == 'toast':
    child = os.fork()
    if child != 0: sys.exit(0)
    (directory / 'background.pid').write_text(str(os.getpid()))
    while True: time.sleep(1)
else:
    (directory / 'custom.pid').write_text(str(os.getpid()))
    while True: time.sleep(1)
''')
    script = module / 'actions.sh'
    script.write_text('#!/bin/sh\nexec python3 "${0%/*}/worker.py" "$1"\n')
    script.chmod(0o644)
    address = 'tristate_lifecycle_' + str(os.getpid())
    binary = root / 'bridge'
    subprocess.run([
        'cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
        '-DTRI_HOST_TEST=1', '-DTRI_ALLOWED_UID=' + str(os.getuid()),
        '-DTRI_SOCKET_NAME="' + address + '"', '-DTRI_SHELL="/bin/sh"',
        '-DTRI_STOP_GRACE_MS=150', '-DTRI_STOP_REAP_MS=150',
        str(HERE / 'src-native/tristate_actions.c'), '-o', str(binary),
    ], check=True)
    # The binary uses a host-only SO_PEERSEC adapter, not the host LSM label.
    context_cases = {
        '!missing': b'ERR peer context unavailable\n',
        '!truncated': b'ERR peer context truncated\n',
        '!empty': b'ERR peer context truncated\n',
        '!embedded': b'ERR unauthorized peer context\n',
        'u:r:system_app:s0': b'ERR unauthorized peer context\n',
        'u:r:system_server:s0:c1': b'ERR unauthorized peer context\n',
        '!no-nul': b'OK\n',
        'u:r:system_server:s0': b'OK\n',
    }
    for index, (fixture, expected) in enumerate(context_cases.items()):
        environment = dict(os.environ, TRI_HOST_PEER_CONTEXT=fixture)
        context_log = (root / f'context-{index}.log').open('w')
        probe = subprocess.Popen([str(binary), str(module)], env=environment,
                                 stdout=context_log, stderr=context_log)
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                        client.settimeout(4)
                        client.connect('\0' + address)
                        client.sendall(b'_probe 0 0 0\n')
                        actual = client.recv(256)
                    assert actual == expected, (fixture, actual, expected)
                    break
                except ConnectionRefusedError:
                    time.sleep(.01)
            else:
                raise AssertionError('Context fixture bridge did not listen')
            if expected != b'OK\n':
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(4)
                    client.connect('\0' + address)
                    client.sendall(b'custom_script 1 0 0\n')
                    assert client.recv(256) == expected
                assert not (module / 'custom.pid').exists()
        finally:
            probe.terminate()
            probe.wait(timeout=3)
            context_log.close()
    pids = []
    log = (root / 'bridge.log').open('w')
    environment = dict(os.environ, TRI_HOST_PEER_CONTEXT='u:r:system_server:s0')
    process = subprocess.Popen([str(binary), str(module)], env=environment,
                               stdout=log, stderr=log)

    def request(payload):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(4)
            client.connect('\0' + address)
            client.sendall(payload)
            return client.recv(256)

    def wait_for_file(name):
        path = module / name
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if path.exists():
                pid = int(path.read_text())
                pids.append(pid)
                return pid
            time.sleep(.01)
        raise AssertionError('Missing worker evidence: ' + name)

    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                assert request(b'_probe 0 0 0\n') == b'OK\n'
                break
            except ConnectionRefusedError:
                time.sleep(.01)
        else:
            raise AssertionError('Bridge did not listen')
        assert request(b'custom_script 1 0 0\n') == b'OK\n'
        custom = wait_for_file('custom.pid')
        # Outlive both the request timeout and the much shorter stop grace.
        time.sleep(2.2)
        assert live(custom), 'An intentionally long custom script was killed'
        assert request(b'toast 1 0 0\n') == b'OK\n'
        background = wait_for_file('background.pid')
        assert request(b'ring 1 0 0\n') == b'OK\n'
        descendant = wait_for_file('descendant.pid')
        time.sleep(.1)
        assert live(background), 'Normal worker exit killed a started background task'
        assert request(b'_probe 0 0 0\n') == b'OK\n'
        started = time.monotonic()
        process.terminate()
        assert process.wait(timeout=3) == 0
        elapsed = time.monotonic() - started
        assert elapsed < 2, 'Bridge exceeded its bounded shutdown wait'
        assert not live(custom), 'Active custom worker survived service shutdown'
        assert not live(descendant), 'TERM-ignoring descendant survived group KILL'
        assert live(background), 'Already detached background work was unexpectedly killed'
        print(json.dumps({
            'peer_context_fixture_cases': len(context_cases),
            'authentication_evidence_is_host_simulation_only': True,
            'custom_outlived_request_timeout': True,
            'normal_exit_preserved_background_task': True,
            'stop_killed_active_worker_and_term_ignoring_descendant': True,
            'detached_background_task_requires_init_cgroup_or_owner_cleanup': True,
            'stop_seconds': round(elapsed, 4),
        }, indent=2))
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for name in ('custom.pid', 'descendant.pid', 'background.pid'):
            path = module / name
            if path.exists():
                pids.append(int(path.read_text()))
        for pid in set(pids):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                adopted, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if not adopted:
                time.sleep(.01)
        log.close()
