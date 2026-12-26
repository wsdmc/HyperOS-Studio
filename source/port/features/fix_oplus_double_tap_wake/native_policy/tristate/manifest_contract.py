"""Read current APK manifest contracts with the framework's bundled aapt2."""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import zipfile


def elements(tree):
    stack, nodes = [], []
    for line in tree.splitlines():
        indent = len(line) - len(line.lstrip())
        entry = re.match(r'\s*E: (\S+)', line)
        if entry:
            while stack and stack[-1]['indent'] >= indent: stack.pop()
            node = {'tag': entry[1], 'indent': indent, 'attrs': {}}
            nodes.append(node)
            stack.append(node)
        attr = re.match(r'\s*A: ([^\s(=]+)(?:\([^)]*\))?=(.*)', line)
        if attr and stack:
            value = attr[2]
            quoted = re.match(r'"([^"\n]*)"', value)
            name = attr[1].replace('http://schemas.android.com/apk/res/android:', 'android:')
            stack[-1]['attrs'][name] = quoted[1] if quoted else value
    return nodes


def validate_tree(tree, package, activity=None):
    nodes = elements(tree)
    manifests = [n for n in nodes if n['tag'] == 'manifest']
    if len(manifests) != 1: raise RuntimeError('Unsupported manifest tree')
    attrs = manifests[0]['attrs']
    if attrs.get('package') != package or attrs.get('android:sharedUserId') != 'android.uid.system':
        raise RuntimeError('Expected current system-UID package: ' + package)
    if not any(n['tag'] == 'uses-permission' and n['attrs'].get('android:name') == 'android.permission.WRITE_SECURE_SETTINGS' for n in nodes):
        raise RuntimeError('Secure settings permission missing: ' + package)
    if activity:
        def full(name):
            if name.startswith('.'): return package + name
            return name if '.' in name else package + '.' + name
        found = [n for n in nodes if n['tag'] == 'activity' and full(n['attrs'].get('android:name', '')) == activity]
        if len(found) != 1: raise RuntimeError('Discovered Activity missing/ambiguous in current manifest')
    return {'package': package, 'system_uid': True, 'write_secure_settings': True,
            'activity': activity, 'manifest_changed': False}


def validate(port, settings, core, activity):
    result = []
    with tempfile.TemporaryDirectory(prefix='tristate-manifest-') as temp:
        aapt_entry = 'prebuilt/windows/aapt2.exe' if os.name == 'nt' else 'prebuilt/linux/aapt2'
        aapt = Path(temp) / ('aapt2.exe' if os.name == 'nt' else 'aapt2')
        # Same bundled tool and extraction pattern as tools/apk_resource_paths.py.
        with zipfile.ZipFile(Path(port) / 'host_tools/apktool_3.0.3.jar') as archive:
            aapt.write_bytes(archive.read(aapt_entry))
        aapt.chmod(0o755)
        for session, package, target in ((settings, 'com.android.settings', None), (core, 'com.miui.securitycore', activity)):
            command = [str(aapt), 'dump', 'xmltree', str(session/'original.archive'), '--file', 'AndroidManifest.xml']
            dump = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', check=True)
            result.append(validate_tree(dump.stdout, package, target))
    return result
