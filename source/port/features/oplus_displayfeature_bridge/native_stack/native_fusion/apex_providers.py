"""Read only the current statsd APEX's two public dependency providers."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import zipfile


NAMES = ('libstatspull.so', 'libstatssocket.so')


def _msys_path(path: Path) -> str:
    raw = str(path)
    if os.name != 'nt':
        return raw
    norm = raw.replace('\\', '/')
    if norm.startswith('//?/'):
        norm = norm[4:]
    m = re.match(r'^([A-Za-z]):(/.*)?$', norm)
    return f'/cygdrive/{m.group(1).lower()}{m.group(2) or ""}' if m else norm


def current_statsd_providers(stage, work=None):
    work = Path(work or stage.output / 'native-fusion-apex')
    if any(path.is_symlink() for path in (work, *work.parents)):
        raise ValueError('Unsafe APEX provider output')
    work.mkdir(parents=True, exist_ok=True)
    relative = stage.system + '/apex/com.android.os.statsd.apex'
    apex = stage.target(relative)
    if not apex.is_file():
        raise ValueError('Current statsd APEX is required for official Fusion dependency audit')
    payload = work / 'apex_payload.img'
    with zipfile.ZipFile(apex) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError('Duplicate current statsd APEX entries')
        if 'apex_payload.img' not in archive.namelist():
            raise ValueError('Unsupported current statsd APEX payload packaging')
        with archive.open('apex_payload.img') as source, payload.open('xb') as output:
            shutil.copyfileobj(source, output)
    with payload.open('rb') as source:
        source.seek(1080)
        ext4 = source.read(2) == b'\x53\xef'
    if not ext4:
        raise ValueError('Statsd APEX provider extractor requires reviewed ext4 payload format')
    debugfs = shutil.which('debugfs') or ('/usr/sbin/debugfs' if Path('/usr/sbin/debugfs').is_file() else None)
    if debugfs is None:
        raise ValueError('Statsd APEX dependency audit requires debugfs')
    providers = {}
    for name in NAMES:
        target = work / name
        target_msys = _msys_path(target)
        # debugfs -R has its own lexer. Reject characters it would interpret.
        if any(char.isspace() or char in '\\"\'' for char in target_msys):
            raise ValueError('APEX extractor output path is not representable by debugfs')
        command = [debugfs, '-R', 'dump /lib64/' + name + ' ' + target_msys, _msys_path(payload)]
        result = subprocess.run(command, text=True, encoding='utf-8', errors='replace', capture_output=True)
        stage.commands.append({'command': command, 'exit': result.returncode,
                               'stdout': result.stdout, 'stderr': result.stderr})
        if result.returncode or not target.is_file() or target.read_bytes()[:4] != b'\x7fELF':
            raise ValueError('Current statsd APEX does not expose expected provider: ' + name)
        providers[name] = target
    return providers
