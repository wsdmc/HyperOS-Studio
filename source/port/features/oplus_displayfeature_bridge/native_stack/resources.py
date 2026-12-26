#!/usr/bin/env python3
"""Prepare current Android color-mode resource carriers without changing the project."""
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ANDROID = '{http://schemas.android.com/apk/res/android}'
AVAILABLE = 'config_availableColorModes'
REQUIRED = (301, 303, 307)


def regular(path):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
        raise ValueError('Expected a regular carrier: ' + str(path))
    return path


def manifest_target(text):
    """Project aapt2 xmltree only to decide which APKs need resource inspection."""
    rows = re.findall(r'^\s*A: .*:targetPackage\([^)]*\)="([^"]+)"', text, re.M)
    if len(rows) > 1:
        raise ValueError('Multiple overlay target packages')
    return rows[0] if rows else None


def has_available(dump):
    return bool(re.search(r'^    resource 0x[0-9a-fA-F]+ array/' + AVAILABLE + r'(?:\s|$)', dump, re.M))


def decoded_target(root):
    manifest = ET.parse(root / 'AndroidManifest.xml').getroot()
    if manifest.get('package') == 'android':
        return AVAILABLE, {'package': 'android', 'kind': 'framework'}
    overlays = manifest.findall('overlay')
    if len(overlays) != 1 or overlays[0].get(ANDROID + 'targetPackage') != 'android':
        return None, {'package': manifest.get('package'), 'kind': 'unrelated'}
    overlay = overlays[0]
    mapping = overlay.get(ANDROID + 'resourcesMap')
    identity = {'package': manifest.get('package'), 'kind': 'overlay',
                'target_package': 'android', 'priority': overlay.get(ANDROID + 'priority'),
                'is_static': overlay.get(ANDROID + 'isStatic'), 'resources_map': mapping}
    if not mapping:
        return AVAILABLE, identity
    match = re.fullmatch(r'@xml/([A-Za-z_][A-Za-z0-9_]*)', mapping)
    if not match:
        raise ValueError('Unsupported explicit overlay resourcesMap: ' + mapping)
    path = root / 'res/xml' / (match[1] + '.xml')
    tree = ET.parse(regular(path)).getroot()
    items = [node for node in tree if node.tag == 'item'
             and node.get('target') in ('array/' + AVAILABLE, 'android:array/' + AVAILABLE)]
    if not items:
        return None, identity
    if len(items) != 1:
        raise ValueError('Ambiguous explicit color-mode resource mapping')
    source = re.fullmatch(r'@array/([A-Za-z_][A-Za-z0-9_]*)', items[0].get('value', ''))
    if not source:
        raise ValueError('Color-mode resourcesMap must select a local array')
    return source[1], identity


def plan(root):
    """Append required modes to every configuration, preserving all other XML."""
    root = Path(root)
    name, identity = decoded_target(root)
    if name is None:
        return {}, {'identity': identity, 'selected': False, 'changes': []}
    edits, changes = {}, []
    for path in sorted((root / 'res').glob('values*/*.xml')):
        regular(path)
        before = path.read_text(encoding='utf-8')
        tree = ET.fromstring(before)
        nodes = [node for node in tree if node.get('name') == name
                 and node.tag in ('integer-array', 'array', 'item')]
        if not nodes:
            continue
        if len(nodes) != 1 or nodes[0].tag == 'item':
            raise ValueError('Ambiguous or aliased color-mode array: ' + str(path))
        node = nodes[0]
        values = []
        for item in node:
            raw = (item.text or '').strip()
            if item.tag != 'item' or list(item) or not re.fullmatch(r'-?(?:0x[0-9a-fA-F]+|[0-9]+)', raw):
                raise ValueError('Color mode must be a literal integer: ' + str(path))
            values.append(int(raw, 16 if '0x' in raw else 10))
        missing = [value for value in REQUIRED if value not in values]
        changes.append({'resource': path.relative_to(root).as_posix(), 'name': name,
                        'before': values, 'after': values + missing, 'added': missing})
        if not missing:
            continue
        pattern = re.compile(r'<(?P<tag>integer-array|array)\b(?P<attrs>[^>]*\bname=["\x27]'
                             + re.escape(name) + r'["\x27][^>]*?)(?:\s*/>|>(?P<body>.*?)</(?P=tag)>)', re.S)
        matches = list(pattern.finditer(before))
        if len(matches) != 1:
            raise ValueError('Color-mode array serialization is not unique: ' + str(path))
        match = matches[0]
        body = match.group('body') or ''
        addition = ''.join('        <item>' + str(value) + '</item>\n' for value in missing)
        replacement = '<' + match.group('tag') + match.group('attrs').rstrip() + '>'
        replacement += (body.rstrip() + '\n' if body.strip() else '\n') + addition
        replacement += '    </' + match.group('tag') + '>'
        after = before[:match.start()] + replacement + before[match.end():]
        left, right = ET.fromstring(before), ET.fromstring(after)
        for current in (left, right):
            for candidate in current:
                if candidate.get('name') == name and candidate.tag in ('array', 'integer-array'):
                    candidate.clear();candidate.text = 'ALLOWED_COLOR_MODES'
        if ET.tostring(left) != ET.tostring(right):
            raise ValueError('Unrelated resource changed: ' + str(path))
        edits[path] = before, after
    if not changes and identity.get('resources_map'):
        raise ValueError('Explicit overlay color-mode array definition is absent')
    return edits, {'identity': identity, 'selected': bool(changes), 'changes': changes,
                   'required_modes': list(REQUIRED), 'mapped_color_modes_changed': False}


class Commands:
    def __init__(self, port, output):
        self.port, self.output = Path(port), Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.rows = []

    def run(self, label, command):
        command = list(map(str, command))
        result = subprocess.run(command, text=True, encoding='utf-8', errors='replace',
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        log = self.output / (label + '.log')
        log.write_text(result.stdout + result.stderr, encoding='utf-8')
        self.rows.append({'label': label, 'command': command, 'exit_code': result.returncode, 'log': str(log)})
        (self.output / 'commands.json').write_text(json.dumps(self.rows, indent=2) + '\n', encoding='utf-8')
        if result.returncode:
            raise RuntimeError(label + ' failed: ' + result.stderr[-1800:])
        return result.stdout

    def shell(self, label, body, *args):
        # The caller selects the repository at runtime; ShellCheck cannot resolve it.
        port_arg = self.port.as_posix() if os.name == 'nt' else str(self.port)
        norm_args = [Path(a).as_posix() if (os.name == 'nt' and isinstance(a, Path)) else a for a in args]
        return self.run(label, ['bash', '-c', 'set -euo pipefail\n# shellcheck source=/dev/null\nsource "$1/tools/apk_patcher.sh"\n' + body,
                               'display-color-resources', port_arg, *norm_args])


def candidate_paths(project):
    project = Path(project)
    system = 'system/system' if (project / 'system/system').is_dir() else 'system'
    overlays = []
    for part in (system, 'system_ext', 'product', 'vendor', 'odm'):
        for path in sorted((project / part / 'overlay').rglob('*.apk')):
            regular(path);overlays.append(path)
    framework = project / system / 'framework/framework-res.apk'
    return overlays, framework


def input_paths(project):
    """Observe even the absent fallback before generation starts."""
    project = Path(project)
    overlays, framework = candidate_paths(project)
    return [path.relative_to(project).as_posix() for path in [*overlays, framework]]


def prepare_carriers(selected, framework, decode, warnings):
    """Explicit maps may define another resource, so resolve before fallback."""
    prepared = []
    for carrier in selected:
        decoded = decode(carrier, len(prepared))
        edits, row = plan(decoded)
        prepared.append((carrier, decoded, edits, row))
    if not any(row['selected'] for _, _, _, row in prepared):
        if framework.exists():
            regular(framework)
            decoded = decode(framework, len(prepared))
            edits, row = plan(decoded)
            prepared.append((framework, decoded, edits, row))
        else:
            warnings.append('Missing framework-res carrier; skip color resources')
    return prepared


def visibility_fields(data):
    """Locate public flags from the current table, including sparse type chunks."""
    def chunks(start, end):
        while start < end:
            if start + 8 > end:
                raise ValueError('Truncated resource chunk')
            kind, header, size = struct.unpack_from('<HHI', data, start)
            if header < 8 or size < header or start + size > end:
                raise ValueError('Invalid resource chunk boundary')
            yield start, kind, header, size
            start += size

    kind, header, size = struct.unpack_from('<HHI', data)
    if kind != 2 or size != len(data):
        raise ValueError('Invalid resource table')
    result = {}
    for package, kind, package_header, package_size in chunks(header, size):
        if kind != 0x200:
            continue
        if package_header < 284:
            raise ValueError('Unsupported resource package header')
        package_id = struct.unpack_from('<I', data, package + 8)[0]
        type_offset = struct.unpack_from('<I', data, package + 284)[0] if package_header >= 288 else 0
        for child, kind, child_header, child_size in chunks(package + package_header, package + package_size):
            if kind not in (0x201, 0x202):
                continue
            if child_header < 16:
                raise ValueError('Truncated resource type header')
            type_id = data[child + 8] + type_offset
            count = struct.unpack_from('<I', data, child + 12)[0]
            if kind == 0x202:
                if child_header + count * 4 > child_size:
                    raise ValueError('Truncated resource type specification')
                for index in range(count):
                    key = ('spec', package_id, type_id, index)
                    if key in result:
                        raise ValueError('Duplicate resource type specification')
                    result[key] = child + child_header + index * 4, '<I', 0x40000000
                continue
            flags = data[child + 9]
            if flags & ~3 or child_header < 24:
                raise ValueError('Unsupported resource type layout')
            entries_start, config_size = struct.unpack_from('<II', data, child + 16)
            if config_size < 4 or 20 + config_size > child_header or entries_start > child_size:
                raise ValueError('Invalid resource configuration')
            config = data[child + 24:child + 20 + config_size].rstrip(b'\0')
            width = 4 if flags & 1 or not flags & 2 else 2
            if child_header + count * width > entries_start:
                raise ValueError('Invalid resource entry index')
            for position in range(count):
                slot = child + child_header + position * width
                if flags & 1:
                    index, offset = struct.unpack_from('<HH', data, slot)
                    offset *= 4
                elif flags & 2:
                    index = position
                    offset = struct.unpack_from('<H', data, slot)[0]
                    offset = 0xffffffff if offset == 0xffff else offset * 4
                else:
                    index = position
                    offset = struct.unpack_from('<I', data, slot)[0]
                if offset == 0xffffffff:
                    continue
                address = child + entries_start + offset
                if address + 8 > child + child_size:
                    raise ValueError('Resource entry outside type chunk')
                key = ('entry', package_id, type_id, index, config)
                if key in result:
                    raise ValueError('Duplicate resource configuration')
                result[key] = address + 2, '<H', 2
    return result


def preserve_visibility(original, rebuilt):
    """Undo Apktool's public.xml exposure without changing values or layout."""
    before, after = visibility_fields(original), visibility_fields(rebuilt)
    if before.keys() != after.keys():
        raise ValueError('Resource identity/configuration inventory changed')
    output = bytearray(rebuilt)
    changed = 0
    for key, (offset, fmt, mask) in after.items():
        old_offset, old_fmt, _ = before[key]
        value = struct.unpack_from(old_fmt, original, old_offset)[0]
        current = struct.unpack_from(fmt, rebuilt, offset)[0]
        if value & ~mask != current & ~mask:
            raise ValueError('Unexpected resource flags change: ' + repr(key))
        if value != current:
            struct.pack_into(fmt, output, offset, value)
            changed += 1
    return bytes(output), changed


def validate_resource_dump(before, after, names):
    """Require identical resources except append-only literal color arrays."""
    def inventory(text):
        headers, values, package, key = [], {}, None, None
        for line in text.splitlines():
            if line.startswith('Package name='):
                package = line
            if line.startswith('    resource '):
                key = (package, line)
                if key in values:
                    raise ValueError('Duplicate dumped resource')
                values[key] = []
            elif line.startswith('      ') and key is not None:
                values[key].append(line)
            else:
                headers.append(line)
                key = None
        return headers, values

    def arrays(lines):
        text = '\n'.join(lines)
        pattern = re.compile(r'      \(([^)]*)\) \(array\) size=([0-9]+)\n\s*\[([0-9a-fA-FxX,\s-]*)\]')
        result = {}
        for match in pattern.finditer(text):
            configuration, count, body = match.groups()
            values = [int(value.strip(), 16 if 'x' in value.lower() else 10)
                      for value in body.split(',') if value.strip()]
            if len(values) != int(count) or configuration in result:
                raise ValueError('Ambiguous color array dump')
            result[configuration] = values
        if not result or pattern.sub('', text).strip():
            raise ValueError('Unsupported color array dump')
        return result

    old_headers, original = inventory(before)
    new_headers, modified = inventory(after)
    if old_headers != new_headers or original.keys() != modified.keys():
        raise ValueError('Resource identities or public flags changed')
    seen = set()
    for key, old_lines in original.items():
        name = key[1].split()[2]
        if name not in names:
            if old_lines != modified[key]:
                raise ValueError('Non-target resource value changed: ' + name)
            continue
        old, new = arrays(old_lines), arrays(modified[key])
        expected = {config: values + [mode for mode in REQUIRED if mode not in values]
                    for config, values in old.items()}
        if new != expected:
            raise ValueError('Color array is not append-only: ' + name)
        seen.add(name)
    if seen != set(names):
        raise ValueError('Expected color array absent from final resource dump')


def build(project, port, output):
    project, port = Path(project).resolve(strict=True), Path(port).resolve(strict=True)
    output = Path(output).absolute()
    if any(p.is_symlink() for p in (output, *output.parents)):
        raise ValueError('Symbolic output path')
    output = output.resolve()
    if output.is_relative_to(project) or project.is_relative_to(output):
        raise ValueError('Output must be outside project')
    if output.exists() and any(output.iterdir()):
        raise ValueError('Output must be empty')
    output.mkdir(parents=True, exist_ok=True)
    commands = Commands(port, output / 'logs')
    report = {'schema': 1, 'complete': False, 'carriers': [], 'scanned_inputs': [], 'warnings': [],
              'input_inventory': input_paths(project),
              'project_written': False, 'new_signature': False, 'device_operations': False}
    try:
        with tempfile.TemporaryDirectory(prefix='display-color-resources-') as directory:
            temporary = Path(directory)
            jar = commands.shell('resolve-apktool', 'tool="${PORT_APKTOOL_JAR:-}"\n'
                                 'if [[ -z "$tool" ]]; then\n'
                                 '  toolchain_resolve_apktool\n'
                                 '  tool="${_port_toolchain_paths[apktool]:-}"\n'
                                 'fi\n'
                                 '[[ "$tool" == *.jar && -f "$tool" ]]\nprintf "%s\\n" "$tool"\n').strip()
            regular(jar)
            aapt_entry = 'prebuilt/windows/aapt2.exe' if os.name == 'nt' else 'prebuilt/linux/aapt2'
            aapt = temporary / ('aapt2.exe' if os.name == 'nt' else 'aapt2')
            with zipfile.ZipFile(jar) as archive:
                aapt.write_bytes(archive.read(aapt_entry))
            aapt.chmod(0o755)
            overlays, framework = candidate_paths(project)
            selected = []
            for index, carrier in enumerate(overlays):
                relative = carrier.relative_to(project).as_posix()
                report['scanned_inputs'].append(relative)
                manifest = commands.run('manifest-' + str(index), [aapt, 'dump', 'xmltree', '--file', 'AndroidManifest.xml', carrier])
                if manifest_target(manifest) != 'android':
                    continue
                dump = commands.run('resources-' + str(index), [aapt, 'dump', 'resources', carrier])
                if has_available(dump) or re.search(r':resourcesMap\(', manifest):
                    selected.append(carrier)
            def decode(carrier, index):
                decoded = temporary / ('decoded-' + str(index))
                relative = carrier.relative_to(project).as_posix()
                if relative not in report['scanned_inputs']:
                    report['scanned_inputs'].append(relative)
                commands.shell('decode-' + str(index), 'apk_patcher_resolve_apktool\n'
                               '"${APK_PATCHER_APKTOOL_COMMAND[@]}" d -f -s -o "$2" "$3"\n', decoded, carrier)
                return decoded

            prepared = prepare_carriers(selected, framework, decode, report['warnings'])
            for index, (carrier, decoded, edits, row) in enumerate(prepared):
                relative = carrier.relative_to(project).as_posix()
                row['target'] = relative
                report['carriers'].append(row)
                if not row['selected']:
                    continue
                changes = []
                for path, (before, after) in edits.items():
                    changes.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                   fromfile='a/' + path.relative_to(decoded).as_posix(),
                                   tofile='b/' + path.relative_to(decoded).as_posix()))
                    path.write_text(after, encoding='utf-8')
                (output / ('carrier-' + str(index) + '.patch')).write_text(''.join(changes), encoding='utf-8')
                row['changed'] = bool(edits)
                if not edits:
                    row['changed_entries'] = []
                    continue
                rebuilt = temporary / ('rebuilt-' + str(index) + '.apk')
                commands.shell('build-' + str(index), 'apk_patcher_resolve_apktool\n'
                               '"${APK_PATCHER_APKTOOL_COMMAND[@]}" b -o "$2" "$3"\n', rebuilt, decoded)
                candidate = output / 'candidates' / relative
                candidate.parent.mkdir(parents=True, exist_ok=True)
                final_dir = temporary / ('final-' + str(index));final_dir.mkdir()
                with zipfile.ZipFile(carrier) as archive:
                    file_resources = any(name.startswith('res/') for name in archive.namelist())
                if file_resources:
                    commands.run('resource-paths-' + str(index), [sys.executable, '-B', port / 'tools/apk_resource_paths.py',
                                 carrier, rebuilt, carrier, final_dir / 'resources.arsc',
                                 output / ('resource-paths-' + str(index) + '.json'), jar])
                else:
                    with zipfile.ZipFile(rebuilt) as archive:
                        (final_dir / 'resources.arsc').write_bytes(archive.read('resources.arsc'))
                with zipfile.ZipFile(carrier) as archive:
                    table, restored = preserve_visibility(archive.read('resources.arsc'),
                                                          (final_dir / 'resources.arsc').read_bytes())
                (final_dir / 'resources.arsc').write_bytes(table)
                row['visibility_flags_restored'] = restored
                shutil.copyfile(carrier, candidate)
                commands.shell('finalize-' + str(index), '''cd -- "$2"
zip -q -0 "$3" resources.arsc
printf '%s\\n' resources.arsc > changed.entries
apk_patcher_compare_contract "$4" "$3" changed.entries
apk_patcher_resolve_zipalign
"$APK_PATCHER_ZIPALIGN_COMMAND" -f -P 16 4 "$3" aligned.apk
python3 "$1/tools/apk_signing_block.py" extract "$4" signing.before
python3 "$1/tools/apk_signing_block.py" insert aligned.apk signing.before
apk_patcher_compare_contract "$4" aligned.apk changed.entries
cp --attributes-only --preserve=all -- "$4" aligned.apk
cp --preserve=all -- aligned.apk "$3"
''', final_dir, candidate, carrier)
                with zipfile.ZipFile(carrier) as original, zipfile.ZipFile(candidate) as result:
                    changed = [name for name in original.namelist() if original.read(name) != result.read(name)]
                    if changed != ['resources.arsc']:
                        raise ValueError('Unexpected changed archive members: ' + str(changed))
                before_dump = commands.run('original-final-dump-' + str(index), [aapt, 'dump', 'resources', carrier])
                after_dump = commands.run('candidate-final-dump-' + str(index), [aapt, 'dump', 'resources', candidate])
                validate_resource_dump(before_dump, after_dump, {'array/' + change['name'] for change in row['changes']})
                row.update(candidate=str(candidate), changed_entries=changed,
                           resource_semantics_checked=True,
                           pipeline='repository Apktool -> resources.arsc only -> zipalign -> original Signing Block')
            report['complete'] = any(row['selected'] for row in report['carriers'])
    except (OSError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile) as error:
        report['error'] = str(error)
        raise
    finally:
        (output / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('project', 'port', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    try:
        report = build(args.project, args.port, args.output)
    except (OSError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile) as error:
        parser.exit(1, 'Color resource preparation failed: ' + str(error) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['complete'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
