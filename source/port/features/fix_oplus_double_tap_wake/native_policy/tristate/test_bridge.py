"""Host-only socket protocol tests. Compiles a distinct test socket and mock script."""
from pathlib import Path
import os
import socket
import subprocess
import tempfile
import time

HERE=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(prefix='tristate-bridge-test-') as directory:
    root=Path(directory)
    module=root/'module'
    module.mkdir()
    script=module/'actions.sh'
    script.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "${0%/*}/calls.txt"\nif [ "$1" = custom_script ]; then sleep 2; fi\n')
    script.chmod(0o644)
    def compile_server(name,uid,native=None,data=None):
        binary=root/name
        address='tristate_test_'+str(os.getpid())+'_'+name
        definitions = [] if native is None else ['-DTRI_NATIVE_DIRECTORY="'+str(native)+'"','-DTRI_DATA_DIRECTORY="'+str(data)+'"']
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-DTRI_HOST_TEST=1','-DTRI_ALLOWED_UID='+str(uid),'-DTRI_SOCKET_NAME="'+address+'"','-DTRI_SHELL="/bin/sh"',*definitions,str(HERE/'src-native/tristate_actions.c'),'-o',str(binary)],check=True)
        return binary,address
    binary,address=compile_server('allowed',os.getuid())
    def request(payload,endpoint=address):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(4)
            client.connect('\0'+endpoint)
            client.sendall(payload)
            return client.recv(256).decode()
    def start(binary,address,runner=module):
        log=(root/(binary.name+'.log')).open('w')
        process=subprocess.Popen([str(binary),str(runner)],stderr=log,stdout=log)
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            try:
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client: client.connect('\0'+address)
                return process,log
            except ConnectionRefusedError: time.sleep(.02)
        process.terminate()
        raise AssertionError('Bridge failed to start')
    process,log=start(binary,address)
    try:
        assert request(b'_probe 0 0 0\n')=='OK\n'
        assert request(b'ring 3 0 12\n')=='OK\n'
        for payload in [b'unknown 0 0 0\n',b'ring;id 0 0 0\n',b'ring 4 0 0\n',b'ring 00 0 0\n',b'ring 0 999 0\n',b'ring 0 0 -1\n',b'ring 0 0 0 extra\n',b'ring 0 0 0\0\n',b'custom_script 0 0 0\n',b'x'*129+b'\n']:
            assert request(payload).startswith('ERR '),payload
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(4)
            client.connect('\0'+address)
            client.sendall(b'r')
            started=time.monotonic()
            time.sleep(1.4)
            client.sendall(b'i')
            assert client.recv(256)==b'ERR invalid request\n'
            assert time.monotonic()-started < 3, 'Request deadline restarted after a partial read'
        deadline=time.monotonic()+2
        while not (module/'calls.txt').exists() and time.monotonic()<deadline: time.sleep(.02)
        assert (module/'calls.txt').read_text()=='ring 3 0 12\n'
        # Four long script workers fit; the fifth is rejected, but diagnostics still work.
        time.sleep(.05)
        for _ in range(4): assert request(b'custom_script 1 0 0\n')=='OK\n'
        assert request(b'ring 3 0 0\n')=='ERR action workers busy\n'
        assert request(b'_probe 0 0 0\n')=='OK\n'
    finally:
        process.terminate(); process.wait(timeout=3); log.close()
    denied,denied_address=compile_server('denied',os.getuid()+1)
    process,log=start(denied,denied_address)
    try: assert request(b'_probe 0 0 0\n',denied_address)=='ERR unauthorized peer\n'
    finally: process.terminate(); process.wait(timeout=3); log.close()

    native=root/'native-system'
    native.mkdir()
    (native/'actions.sh').write_text(script.read_text())
    for name in ('t-stage.sh','cust.sh'):
        (native/name).write_text('#!/bin/sh\n# first version of '+name+'\n')
        (native/name).chmod(0o644)
    user_templates=root/'native-data'
    native_binary,native_address=compile_server('native',os.getuid(),native,user_templates)
    process,log=start(native_binary,native_address,native)
    try:
        assert request(b'_probe 0 0 0\n',native_address)=='OK\n'
        assert user_templates.stat().st_mode & 0o777 == 0o700
        for name in ('t-stage.sh','cust.sh'):
            assert (user_templates/name).read_bytes()==(native/name).read_bytes()
            assert (user_templates/name).stat().st_mode & 0o777 == 0o600
        assert request(b'custom_script 1 0 12\n',native_address)=='OK\n'
    finally: process.terminate(); process.wait(timeout=3); log.close()
    # A ROM update preserves the user's edits and only recreates missing templates.
    custom=b'#!/bin/sh\n# user customization survives ROM upgrades\n'
    (user_templates/'t-stage.sh').write_bytes(custom)
    (user_templates/'cust.sh').unlink()
    for name in ('t-stage.sh','cust.sh'):
        (native/name).write_text('#!/bin/sh\n# upgraded defaults of '+name+'\n')
    process,log=start(native_binary,native_address,native)
    try:
        assert (user_templates/'t-stage.sh').read_bytes()==custom
        assert (user_templates/'cust.sh').read_bytes()==(native/'cust.sh').read_bytes()
        (user_templates/'t-stage.sh').chmod(0o666)
        assert request(b'custom_script 1 0 12\n',native_address)=='ERR invalid native template\n'
        (user_templates/'t-stage.sh').chmod(0o600)
        (user_templates/'t-stage.sh').unlink()
        (user_templates/'t-stage.sh').symlink_to(native/'t-stage.sh')
        assert request(b'custom_script 1 0 12\n',native_address)=='ERR invalid native template\n'
    finally: process.terminate(); process.wait(timeout=3); log.close()
    assert subprocess.run([str(native_binary),str(native)],capture_output=True).returncode==2
    (user_templates/'t-stage.sh').unlink()
    (user_templates/'t-stage.sh').write_bytes(custom)
    (user_templates/'t-stage.sh').chmod(0o600)
    if os.getuid()==0:
        os.chown(user_templates/'t-stage.sh',1000,1000)
        assert subprocess.run([str(native_binary),str(native)],capture_output=True).returncode==2
        os.chown(user_templates/'t-stage.sh',0,0)
    (user_templates/'t-stage.sh').unlink()
    os.mkfifo(user_templates/'t-stage.sh',0o600)
    assert subprocess.run([str(native_binary),str(native)],capture_output=True,timeout=2).returncode==2
    (user_templates/'t-stage.sh').unlink()
    (user_templates/'t-stage.sh').write_bytes(custom)
    (user_templates/'t-stage.sh').chmod(0o600)
    user_templates.chmod(0o755)
    assert subprocess.run([str(native_binary),str(native)],capture_output=True).returncode==2
print('Bridge protocol, UID, fixed arguments, deadline, worker limit, native template creation/preservation and path permissions passed')
