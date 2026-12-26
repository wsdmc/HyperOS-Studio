"""Offline ZIP/content checks; never runs Android actions or installation guards."""
from pathlib import Path, PurePosixPath
import argparse
import io
import json
import re
import stat
import struct
import subprocess
import tempfile
import zipfile

CARRIERS = {
    'system/framework/services.jar',
    'system/system_ext/framework/miui-services.jar',
    'system/system_ext/priv-app/Settings/Settings.apk',
    'system/product/app/SecurityCoreAdd/SecurityCoreAdd.apk',
}
SCRIPTS = {'customize.sh', 'action.sh', 'service.sh', 'diagnose.sh',
           'actions.sh', 't-stage.sh', 'cust.sh',
           'META-INF/com/google/android/update-binary'}
KEYLAYOUTS = {'system/odm/usr/keylayout/hall_tri_state_key.kl',
              'system/odm/usr/keylayout/oplus_hall_tri_state_key.kl'}
OAT_MARKERS = {str(PurePosixPath(path).parent / 'oat/.replace')
               for path in CARRIERS if path.endswith('.apk')}


def check(module):
    results = []
    with tempfile.TemporaryDirectory(prefix='tristate-module-tests-') as tmp, zipfile.ZipFile(module) as archive:
        infos = archive.infolist()
        names = {item.filename for item in infos}
        if len(infos) != len(names): raise AssertionError('Duplicate module ZIP member')
        for item in infos:
            path = PurePosixPath(item.filename)
            if (path.is_absolute() or '..' in path.parts or '\\' in item.filename
                    or str(path) != item.filename.rstrip('/') or not path.parts):
                raise AssertionError('Unsafe module member: ' + item.filename)
            mode = item.external_attr >> 16
            if stat.S_ISLNK(mode): raise AssertionError('Unexpected module symlink: ' + item.filename)
        expected = CARRIERS | SCRIPTS | KEYLAYOUTS | {'module.prop', 'bin/tristate-actions',
                    'META-INF/com/google/android/updater-script'}
        if not expected <= names: raise AssertionError('Incomplete module: ' + ', '.join(sorted(expected - names)))
        bad = archive.testzip()
        if bad is not None: raise AssertionError('Invalid ZIP member CRC: ' + bad)
        results.append('ZIP integrity, unique safe paths and required files')

        for path in sorted(CARRIERS):
            with zipfile.ZipFile(io.BytesIO(archive.read(path))) as carrier:
                entries = carrier.namelist()
                if len(entries) != len(set(entries)) or carrier.testzip() is not None:
                    raise AssertionError('Invalid APK/JAR ZIP: ' + path)
                if 'classes.dex' not in entries or carrier.getinfo('classes.dex').file_size == 0:
                    raise AssertionError('APK/JAR payload missing: ' + path)
                if path.endswith('.apk') and 'AndroidManifest.xml' not in entries:
                    raise AssertionError('APK manifest missing: ' + path)
        results.append('four APK/JAR carriers contain intact payloads, including miui-services.jar')

        bridge = archive.getinfo('bin/tristate-actions')
        data = archive.read(bridge)
        if len(data) < 64 or data[:7] != b'\x7fELF\x02\x01\x01':
            raise AssertionError('Action bridge must be a little-endian ELF64 executable')
        elf_type, machine, version = struct.unpack_from('<HHI', data, 16)
        if elf_type != 3 or machine != 183 or version != 1:
            raise AssertionError('Action bridge must be an arm64 PIE executable')
        phoff = struct.unpack_from('<Q', data, 32)[0]
        phsize, phcount = struct.unpack_from('<HH', data, 54)
        if not phcount or phsize != 56 or phoff < 64 or phoff + phsize * phcount > len(data):
            raise AssertionError('Action bridge program headers are incomplete')
        mode = bridge.external_attr >> 16
        if not stat.S_ISREG(mode) or mode & 0o111 != 0o111 or mode & 0o022:
            raise AssertionError('Action bridge needs regular-file executable permissions')
        results.append('root bridge is arm64 ELF64 PIE with executable ZIP permissions')

        root = Path(tmp)
        for index, name in enumerate(sorted(names)):
            if name.endswith('.sh') or name.endswith('/update-binary'):
                data = archive.read(name)
                if not data or b'\r' in data: raise AssertionError('Empty or CRLF shell script: ' + name)
                script = root / ('script-' + str(index) + '.sh')
                script.write_bytes(data)
                subprocess.run(['sh', '-n', str(script)], check=True, capture_output=True, text=True)
                if name in SCRIPTS and (archive.getinfo(name).external_attr >> 16) & 0o111 != 0o111:
                    raise AssertionError('Required script is not executable: ' + name)
        results.append('all shell entry points and action templates have valid syntax and permissions')

        customize = archive.read('customize.sh').decode('utf-8')
        executable = '\n'.join(line for line in customize.splitlines() if not line.lstrip().startswith('#'))
        if re.search(r'contract-checks|tri_check_contracts|contracts/(?:dex|properties)\.txt', executable):
            raise AssertionError('customize.sh must not invoke the removed installation guards')
        results.append('customize.sh does not invoke ROM/DEX/property installation guards')

        markers = {name for name in names if PurePosixPath(name).name == '.replace'}
        if not markers <= OAT_MARKERS:
            raise AssertionError('Replacement scope exceeds the two application oat directories')
        if any(archive.getinfo(name).file_size for name in markers):
            raise AssertionError('oat .replace markers must be empty')
        if 'contracts/oat.txt' in names:
            declared = {line + '/.replace' for line in archive.read('contracts/oat.txt').decode().splitlines() if line}
            if declared != markers: raise AssertionError('oat marker list disagrees with ZIP contents')
        results.append('replacement markers are limited to Settings/SecurityCoreAdd oat directories')

        for path in sorted(KEYLAYOUTS):
            rows = [line.split('#', 1)[0].split() for line in archive.read(path).decode().splitlines()]
            if [row for row in rows if row] != [['key', '61', 'F3', 'WAKE']]:
                raise AssertionError('Unexpected slider keylayout: ' + path)
        results.append('both original and comma-normalized driver keylayouts map scan 61 to F3 WAKE')
        service = archive.read('service.sh').decode('utf-8')
        if 'bin/tristate-actions' not in service:
            raise AssertionError('service.sh does not start the action bridge')
        if re.search(r'/dev/input/event[0-9]+', service):
            raise AssertionError('service.sh must not hardcode an input event number')
        results.append('boot service starts the action bridge without a fixed input event number')
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('module', type=Path)
    args = parser.parse_args()
    try:
        results = check(args.module)
        report = {'status': 'passed', 'tests': results, 'phone_operations': False,
                  'installation_guards': 'not required or executed'}
        args.module.with_suffix('.tests.json').write_text(json.dumps(report, indent=2) + '\n')
        print('Offline module checks passed:', len(results))
    except (AssertionError, OSError, UnicodeError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        raise SystemExit('Offline module checks failed: ' + str(error))
