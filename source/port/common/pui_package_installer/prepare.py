"""Validate the fixed PUI payload and stage partition-local permission edits."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from xml.parsers import expat

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'privacy_cloud_patch'))
from apk_io import apk_info
from build_project import is_pui_installer

PACKAGE = 'com.miui.packageinstaller'
GRANTS = ('android.permission.INSTALL_PACKAGES', 'android.permission.DELETE_PACKAGES')
PERMISSIONS = 'system/system/etc/permissions/privapp-permissions-pui-installer.xml'
PRODUCT = 'product/priv-app/MIUIPackageInstaller'
SYSTEM = 'system/system/priv-app/PackageInstaller'


def checked(project, relative, directory=False, recursive=False):
    path = project / relative
    for item in (path, *path.parents):
        if item == project:
            break
        if item.is_symlink():
            raise ValueError('Symlink in installer target: ' + str(item))
    if path.exists() and (not path.is_dir() if directory else not path.is_file()):
        raise ValueError('Unexpected installer target type: ' + str(path))
    if recursive and path.is_dir():
        for item in path.rglob('*'):
            if item.is_symlink() or not (item.is_file() or item.is_dir()):
                raise ValueError('Unsupported object below installer directory: ' + str(item))
    return path


def remove_old_block(data, path):
    """Preserve all unrelated XML bytes, comments and whitespace."""
    root = ET.fromstring(data)
    if root.tag != 'permissions':
        raise ValueError('Unexpected permissions root: ' + str(path))
    nodes = root.findall("privapp-permissions[@package='com.miui.packageinstaller']")
    if not nodes:
        return data
    encoded = data.encode('utf-8')
    parser = expat.ParserCreate()
    stack, spans = [], []

    def tag_end(start):
        quote = None
        for index in range(start, len(encoded)):
            char = encoded[index]
            if quote is not None:
                if char == quote:
                    quote = None
            elif char in (34, 39):
                quote = char
            elif char == 62:
                return index + 1
        raise ValueError('Unterminated XML tag: ' + str(path))

    def start(name, attributes):
        index = parser.CurrentByteIndex
        end = tag_end(index)
        selected = (len(stack) == 1 and name == 'privapp-permissions'
                    and attributes.get('package') == PACKAGE)
        stack.append((selected, index, end, encoded[index:end].rstrip().endswith(b'/>')))

    def end(_name):
        selected, begin, opening_end, self_closing = stack.pop()
        if selected:
            spans.append((begin, opening_end if self_closing else tag_end(parser.CurrentByteIndex)))

    def reject_doctype(*_args):
        raise ValueError('DTD is unsupported in installer permissions: ' + str(path))

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = reject_doctype
    parser.Parse(encoded, True)
    if len(spans) != len(nodes):
        raise ValueError('Unrecognized installer permission block: ' + str(path))
    for begin, end in reversed(spans):
        encoded = encoded[:begin] + encoded[end:]
    updated = encoded.decode('utf-8')
    expected = ET.fromstring(data)
    for node in expected.findall("privapp-permissions[@package='com.miui.packageinstaller']"):
        expected.remove(node)
    actual = ET.fromstring(updated)
    def structure(node):
        return node.tag, sorted(node.attrib.items()), (node.text or '').strip(), [structure(c) for c in node]
    if structure(actual) != structure(expected):
        raise ValueError('Unrelated permissions changed: ' + str(path))
    return updated


def prepare(project, payload, output):
    project = project.resolve(strict=True)
    info = apk_info(payload)
    if not is_pui_installer(payload, info):
        raise ValueError('Payload must be source-built PUI with package ' + PACKAGE)
    if info.get('versionCode') != 2147483647:
        raise ValueError('PUI payload must use the approved maximum versionCode 2147483647')
    checked(project, SYSTEM, directory=True)
    checked(project, SYSTEM + '/PackageInstaller.apk')
    checked(project, PRODUCT, directory=True)
    checked(project, 'system/system/etc/permissions', directory=True)
    checked(project, PERMISSIONS)
    removals = [PRODUCT, SYSTEM + '/oat']
    removals += [SYSTEM + '/PackageInstaller.apk' + suffix
                 for suffix in ('.fsv_meta', '.prof', '.prof.fsv_meta', '.dm', '.idsig')]
    for relative in removals:
        directory = relative in (PRODUCT, SYSTEM + '/oat')
        checked(project, relative, directory=directory, recursive=directory)
    updates = {}
    # Product allowlists cannot grant privileges to a system APK.
    product_permissions = checked(project, 'product/etc/permissions', directory=True)
    if product_permissions.is_dir():
        for path in sorted(product_permissions.glob('*.xml')):
            # Unrelated partition links are never followed or modified.
            if path.is_symlink():
                continue
            checked(project, path.relative_to(project))
            data = path.read_bytes().decode('utf-8')
            if PACKAGE not in data:
                continue
            updated = remove_old_block(data, path)
            if updated != data:
                updates[path.relative_to(project).as_posix()] = updated
    native = ET.Element('permissions')
    package = ET.SubElement(native, 'privapp-permissions', {'package': PACKAGE})
    for name in GRANTS:
        ET.SubElement(package, 'permission', {'name': name})
    ET.indent(native, space='    ')
    updates[PERMISSIONS] = ET.tostring(native, encoding='unicode') + '\n'
    output.mkdir(parents=True, exist_ok=True)
    for relative, data in updates.items():
        target = output / 'files' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode('utf-8'))
    (output / 'permission-files.txt').write_text(''.join(p + '\n' for p in updates), encoding='utf-8')
    (output / 'removals.txt').write_text(''.join(p + '\n' for p in removals), encoding='utf-8')
    (output / 'result.json').write_text(json.dumps({'payload': info, 'permissions': list(GRANTS),
        'permission_files': list(updates), 'removals': removals}, indent=2) + '\n', encoding='utf-8')
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('project', 'payload', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    info = prepare(args.project, args.payload, args.output)
    print('PUI payload validated: ' + info['package'] + ' ' + str(info['versionName']))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ET.ParseError, expat.ExpatError) as exc:
        print('! PUI installer preparation failed: ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
