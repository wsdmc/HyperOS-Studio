#!/usr/bin/env python3
"""Plan current project boot/server cache invalidation without touching /data or APEX."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys

sys.dont_write_bytecode = True
NAMES = {1: 'BOOTCLASSPATH', 2: 'SYSTEMSERVERCLASSPATH',
         3: 'DEX2OATBOOTCLASSPATH', 4: 'STANDALONE_SYSTEMSERVER_JARS'}
PARTS = ('system', 'system_ext', 'product')
ISAS = {'arm', 'arm64', 'x86', 'x86_64', 'riscv64'}
CACHE = r'(?:\.classes(?:[2-9]|[1-9][0-9]+))?\.(?:art|odex|vdex|oat)(?:\.fsv_meta)?'
BOOT = re.compile(r'boot(?:-[A-Za-z0-9_.@+-]+)?\.(?:art|oat|vdex)(?:\.fsv_meta)?')


def safe_path(value, *, leaf_link=False):
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts or any(c in str(path) for c in '\n\r\t'):
        raise ValueError('Unsafe absolute path: ' + str(path))
    for component in reversed((path, *path.parents)):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) and not (leaf_link and component == path):
            raise ValueError('Symlink path component: ' + str(component))
        if component != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError('Non-directory ancestor: ' + str(component))
    return path


def regular(path):
    path = safe_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Expected independent regular file: ' + str(path))
    return info


def jar_path(value):
    path = PurePosixPath(value)
    if (str(path) != value or '..' in path.parts or '\\' in value or
            any(c.isspace() for c in value) or not value.endswith('.jar') or
            not value.startswith(('/system/framework/', '/system_ext/framework/',
                                  '/product/framework/', '/apex/')) or
            not re.fullmatch(r'/[A-Za-z0-9_./@+-]+', value)):
        raise ValueError('Unsupported classpath JAR: ' + value)
    if value.startswith('/apex/') and not re.fullmatch(r'/apex/[^/]+/javalib/[^/]+\.jar', value):
        raise ValueError('Unknown APEX JAR layout: ' + value)
    return value


def protobuf_fields(data):
    cursor = 0

    def varint():
        nonlocal cursor
        result = 0
        for shift in range(0, 70, 7):
            if cursor >= len(data):
                raise ValueError('Truncated classpath protobuf')
            byte = data[cursor]
            cursor += 1
            result |= (byte & 127) << shift
            if byte < 128:
                return result
        raise ValueError('Invalid classpath protobuf varint')

    fields = []
    while cursor < len(data):
        tag = varint()
        field, wire = tag >> 3, tag & 7
        if field == 0:
            raise ValueError('Invalid protobuf field zero')
        if wire == 0:
            value = varint()
        elif wire == 2:
            length = varint()
            if cursor + length > len(data):
                raise ValueError('Truncated classpath protobuf field')
            value = data[cursor:cursor + length]
            cursor += length
        else:
            raise ValueError('Unknown classpath protobuf wire: ' + str(wire))
        fields.append((field, value))
    return fields


def read_fragment(path):
    regular(path)
    result = []
    for field, value in protobuf_fields(path.read_bytes()):
        if field != 1 or not isinstance(value, bytes):
            raise ValueError('Unknown classpath protobuf top-level field: ' + str(path))
        row = {}
        for key, item in protobuf_fields(value):
            if key not in (1, 2, 3, 4) or key in row:
                raise ValueError('Unknown/duplicate classpath record field: ' + str(path))
            row[key] = item
        if not isinstance(row.get(1), bytes) or row.get(2) not in NAMES:
            raise ValueError('Unknown classpath record schema/type: ' + str(path))
        jar = jar_path(row[1].decode('utf-8'))
        limits = {}
        for key in (3, 4):
            if key in row:
                if not isinstance(row[key], bytes):
                    raise ValueError('Invalid SDK constraint: ' + str(path))
                sdk = row[key].decode('ascii')
                if not re.fullmatch(r'[0-9]+|[A-Z][A-Za-z]+', sdk):
                    raise ValueError('Unknown SDK constraint: ' + sdk)
                limits[str(key)] = sdk
        result.append({'jar': jar, 'type': NAMES[row[2]], 'sdk_constraints': limits})
    if not result:
        raise ValueError('Empty classpath fragment: ' + str(path))
    return result


def runtime_root(project, part):
    return project / part / ('system' if part == 'system' else '')


def init_rc_target(project, path):
    """Resolve only RC leaf links inside the Android project's init locations."""
    roots = [runtime_root(project, part) / 'etc/init' for part in PARTS]
    environ = project / 'system/init.environ.rc'
    seen = set()
    for _ in range(32):
        path = safe_path(path, leaf_link=True)
        if path.suffix != '.rc' or not (path == environ or any(path.is_relative_to(root) for root in roots)):
            raise ValueError('Init RC link escapes current init locations: ' + str(path))
        if path in seen:
            raise ValueError('Cyclic init RC link: ' + str(path))
        seen.add(path)
        if not path.is_symlink():
            if path.exists():
                regular(path)
            return path
        target = os.readlink(path)
        if any(char in target for char in '\n\r\t\\'):
            raise ValueError('Unsafe init RC link target: ' + target)
        if target.startswith('/'):
            runtime = PurePosixPath(target)
            if '..' in runtime.parts or len(runtime.parts) < 3 or runtime.parts[1] not in PARTS:
                raise ValueError('Unsupported Android rooted init RC link: ' + target)
            path = runtime_root(project, runtime.parts[1]).joinpath(*runtime.parts[2:])
        else:
            path = Path(os.path.normpath(path.parent / target))
    raise ValueError('Init RC link chain exceeds limit: ' + str(path))


def discover_config(project, targets):
    """Full literal init exports are authoritative; PBs alone are partial APEX fragments."""
    exports, sources, fragments = {}, [], []
    init_paths = [project / 'system/init.environ.rc',
                  project / 'system/system/etc/init/hw/init.environ.rc']
    # Check the other current project init fragments for competing classpath
    # assignments. Never source/evaluate init syntax or host environment values.
    for part in PARTS:
        init_dir = runtime_root(project, part) / 'etc/init'
        safe_path(init_dir)
        if init_dir.exists():
            for root, directories, files in os.walk(init_dir, followlinks=False):
                for name in directories:
                    safe_path(Path(root) / name)
                for name in files:
                    if name.endswith('.rc'):
                        path = Path(root) / name
                        if path not in init_paths:
                            init_paths.append(path)
    seen_init = set()
    for original in init_paths:
        path = init_rc_target(project, original)
        if path in seen_init:
            continue
        seen_init.add(path)
        if not path.exists():
            continue
        regular(path)
        event = None
        for raw in path.read_text(encoding='utf-8').splitlines():
            line = raw.split('#', 1)[0].strip()
            if line.startswith('on '):
                event = line[3:]
            if not any(name in line for name in NAMES.values()):
                continue
            match = re.fullmatch(r'export (BOOTCLASSPATH|DEX2OATBOOTCLASSPATH|SYSTEMSERVERCLASSPATH|STANDALONE_SYSTEMSERVER_JARS)\s+(\S+)', line)
            if not match or event not in ('early-init', 'init'):
                raise ValueError('Unknown/conditional classpath init configuration: ' + str(path))
            name, value = match.groups()
            rows = [jar_path(jar) for jar in value.split(':')]
            if len(rows) != len(set(rows)) or name in exports:
                raise ValueError('Duplicate/ambiguous classpath export: ' + name)
            exports[name] = rows
        if any(name in path.read_text(encoding='utf-8') for name in NAMES.values()) or path.name == 'init.environ.rc':
            sources.append(path.relative_to(project).as_posix())
    for part in PARTS:
        directory = runtime_root(project, part) / 'etc/classpaths'
        safe_path(directory)
        if not directory.exists():
            continue
        if not directory.is_dir():
            raise ValueError('Invalid classpath directory: ' + str(directory))
        for path in sorted(directory.iterdir()):
            if path.suffix != '.pb':
                continue
            if path.name not in ('bootclasspath.pb', 'systemserverclasspath.pb'):
                raise ValueError('Unknown classpath fragment filename: ' + str(path))
            rows = read_fragment(path)
            allowed = {'BOOTCLASSPATH', 'DEX2OATBOOTCLASSPATH'} if path.name == 'bootclasspath.pb' else {'SYSTEMSERVERCLASSPATH', 'STANDALONE_SYSTEMSERVER_JARS'}
            if any(row['type'] not in allowed for row in rows):
                raise ValueError('Classpath type conflicts with fragment filename: ' + str(path))
            fragments.append({'source': path.relative_to(project).as_posix(), 'rows': rows})
            sources.append(path.relative_to(project).as_posix())
    if exports and set(exports) != set(NAMES.values()):
        raise ValueError('Partial init classpath exports cannot establish active merged configuration')
    classpaths = {name: [] for name in NAMES.values()}
    for fragment in fragments:
        for row in fragment['rows']:
            rows = classpaths[row['type']]
            if row['jar'] in rows:
                raise ValueError('Duplicate JAR in classpath fragments: ' + row['jar'])
            rows.append(row['jar'])
    if exports:
        for name, fragment_rows in classpaths.items():
            positions = [exports[name].index(jar) if jar in exports[name] else -1 for jar in fragment_rows]
            if -1 in positions or positions != sorted(positions):
                raise ValueError('Init exports disagree with current classpath fragment: ' + name)
        classpaths = exports
        mode = 'literal_merged_init_exports'
    else:
        if not all(classpaths[name] for name in ('BOOTCLASSPATH', 'DEX2OATBOOTCLASSPATH', 'SYSTEMSERVERCLASSPATH')):
            raise ValueError('Missing current boot/dex2oat/server classpath configuration')
        mode = 'partial_fragments_conservative_actual_framework_cache'
    dex, boot = classpaths['DEX2OATBOOTCLASSPATH'], classpaths['BOOTCLASSPATH']
    positions = [boot.index(jar) if jar in boot else -1 for jar in dex]
    if -1 in positions or positions != sorted(positions):
        raise ValueError('DEX2OATBOOTCLASSPATH is not an ordered BOOTCLASSPATH subset')
    for target in targets:
        jar_path(target)
        if target not in dex or target not in boot:
            raise ValueError('Selected boot JAR is absent from current boot/dex2oat config: ' + target)
        if not exports and any(row['jar'] == target and row['sdk_constraints'] for fragment in fragments for row in fragment['rows']):
            raise ValueError('Selected JAR has unresolved SDK-conditioned fragment membership')
    return {'mode': mode, 'sources': sources, 'classpaths': classpaths,
            'counts': {name: len(rows) for name, rows in classpaths.items()}, 'fragments': fragments,
            'selected_primary_positions': {target: dex.index(target) for target in targets},
            'dependency_policy': 'invalidate entire actual system boot family; server compilation depends on boot images; PB fragments do not claim complete active APEX configuration'}


def inventory(project):
    result = []
    for part in PARTS:
        directory = runtime_root(project, part) / 'framework'
        safe_path(directory)
        if not directory.exists():
            continue
        if not directory.is_dir():
            raise ValueError('Invalid framework directory: ' + str(directory))
        locations = [(directory, 'shared')]
        for child in sorted(directory.iterdir()):
            if child.name in ISAS:
                safe_path(child)
                if not child.is_dir():
                    raise ValueError('Invalid framework ISA directory: ' + str(child))
                locations.append((child, 'isa'))
            elif child.name == 'oat':
                safe_path(child)
                if not child.is_dir():
                    raise ValueError('Invalid framework oat directory: ' + str(child))
                for isa in sorted(child.iterdir()):
                    safe_path(isa)
                    if isa.name not in ISAS or not isa.is_dir():
                        raise ValueError('Unknown framework oat ISA/layout: ' + str(isa))
                    locations.append((isa, 'server'))
            elif child.is_dir() and not child.is_symlink():
                # Never infer a new architecture from arbitrary nested directories.
                if any(BOOT.fullmatch(item.name) for item in child.iterdir()):
                    raise ValueError('Unknown boot-cache directory: ' + str(child))
        for location, kind in locations:
            for child in sorted(location.iterdir()):
                if child.name.startswith('boot') and re.search(r'\.(art|oat|vdex)(?:\.fsv_meta)?$', child.name) and not BOOT.fullmatch(child.name):
                    raise ValueError('Unknown boot-cache filename: ' + str(child))
                if BOOT.fullmatch(child.name) or (kind == 'server' and re.fullmatch(r'[A-Za-z0-9_.@+-]+\.(art|odex|vdex|oat)(?:\.fsv_meta)?', child.name)):
                    result.append((child, kind))
    return result


def selected_cache(project, config):
    server_jars = config['classpaths']['SYSTEMSERVERCLASSPATH'] + config['classpaths']['STANDALONE_SYSTEMSERVER_JARS']
    conservative = config['mode'].startswith('partial_')
    selected = []
    for path, location in inventory(project):
        rel = path.relative_to(project).as_posix()
        if BOOT.fullmatch(path.name):
            reason = 'whole_boot_family'
        elif conservative:
            reason = 'server_precompiled_partial_apex_config'
        else:
            reason = None
            for jar in server_jars:
                if jar.startswith('/apex/'):
                    encoded = jar.lstrip('/').replace('/', '@') + '@classes'
                    pattern = re.escape(encoded) + r'(?:[2-9]|[1-9][0-9]+)?\.(?:art|odex|vdex|oat)(?:\.fsv_meta)?'
                    parent = 'system/system/framework/oat/'
                else:
                    parent = jar.lstrip('/')
                    if parent.startswith('system/'):
                        parent = 'system/' + parent
                    parent = str(PurePosixPath(parent).parent) + '/oat/'
                    pattern = re.escape(PurePosixPath(jar).stem) + CACHE
                if rel.startswith(parent) and re.fullmatch(pattern, path.name):
                    reason = 'server_depends_on_boot:' + jar
                    break
            if reason is None:
                continue
        safe_path(path, leaf_link=True)
        info = path.lstat()
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
            raise ValueError('Cache member is not a file/link: ' + str(path))
        selected.append({'path': rel, 'reason': reason, 'symlink': stat.S_ISLNK(info.st_mode)})
    # Only known intra-family shared VDEX/FSV links are accepted; never follow them.
    selected_paths = {item['path'] for item in selected}
    for item in selected:
        if not item['symlink']:
            continue
        path = project / item['path']
        target = os.readlink(path)
        suffix = '.vdex.fsv_meta' if path.name.endswith('.vdex.fsv_meta') else '.vdex'
        if (item['reason'] != 'whole_boot_family' or not path.name.endswith(suffix) or
                target != '../' + path.name or
                not re.fullmatch(r'\.\./boot(?:-[A-Za-z0-9_.@+-]+)?\.vdex(?:\.fsv_meta)?', target)):
            raise ValueError('Unsafe/unknown cache symlink: ' + str(path))
        referent = path.parent.parent / target[3:]
        safe_path(referent)
        if referent.relative_to(project).as_posix() not in selected_paths or not referent.is_file():
            raise ValueError('Boot VDEX link target absent from cleanup family: ' + str(path))
    return sorted(selected, key=lambda item: item['path'])


def metadata_paths(port, project):
    script = '''set -euo pipefail
source "$1/tools/tools.sh"
init_port_env "$2"
for part in system system_ext product; do
    printf '%s\\t%s\\t%s\\n' "$part" "$(get_part_contexts_path "$part")" "$(get_part_fsconfig_path "$part")"
done
'''
    port_arg = port.as_posix() if os.name == 'nt' else str(port)
    project_arg = project.as_posix() if os.name == 'nt' else str(project)
    process = subprocess.run(['bash', '-c', script, 'boot-metadata', port_arg, project_arg],
                             text=True, encoding='utf-8', errors='replace', capture_output=True,
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    if process.returncode:
        raise ValueError('Port metadata resolution failed: ' + process.stderr.strip())
    rows = {}
    for line in process.stdout.splitlines():
        fields = line.split('\t')
        if len(fields) == 3 and fields[0] in PARTS:
            rows[fields[0]] = {'contexts': fields[1], 'fsconfig': fields[2]}
    if set(rows) != set(PARTS):
        raise ValueError('Incomplete port metadata interface result')
    return rows


def load_metadata(port):
    path = safe_path(port / 'tools/partition_metadata.py')
    regular(path)
    spec = importlib.util.spec_from_file_location('boot_partition_metadata', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_metadata(project, port, rows, paths):
    from cache_batch_metadata import remove_prefixes
    metadata = load_metadata(port)
    groups = {}
    for rel in paths:
        part, _ = rel.split('/', 1)
        groups.setdefault(part, []).append(rel)
    for part, relatives in groups.items():
        for kind in ('contexts', 'fsconfig'):
            path = safe_path(rows[part][kind])
            if not path.is_relative_to(project):
                raise ValueError('Metadata is outside project: ' + str(path))
            regular(path)
            lines = metadata.read_lines(path)
            prefixes = [('/' if kind == 'contexts' else '') + rel for rel in relatives]
            lines = remove_prefixes(lines, kind, prefixes, metadata)
            metadata.normalize_lines_for_write(path, lines, kind)


def sidecars(project, targets):
    result = []
    for target in targets:
        relative = target.lstrip('/')
        if relative.startswith('system/'):
            relative = 'system/' + relative
        path = project / relative
        regular(path)
        for suffix in ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta'):
            child = safe_path(str(path) + suffix)
            if child.exists():
                regular(child)
            # Even absent carrier sidecars may have stale exact metadata.
            result.append({'path': relative + suffix, 'reason': 'changed_carrier_sidecar',
                           'symlink': False, 'present': child.exists()})
    return result


def create_plan(project, port, targets, *, metadata=None):
    project, port = safe_path(project), safe_path(port)
    if not project.is_dir() or not port.is_dir():
        raise ValueError('Project and port must be existing directories')
    config = discover_config(project, targets)
    paths = selected_cache(project, config) + sidecars(project, targets)
    paths.sort(key=lambda item: item['path'])
    rows = metadata if metadata is not None else metadata_paths(port, project)
    check_metadata(project, port, rows, [item['path'] for item in paths])
    return {'schema': 1, 'project': str(project), 'port': str(port), 'targets': targets,
            'config': config, 'metadata': rows, 'removals': paths,
            'cache_count': sum(item['reason'] != 'changed_carrier_sidecar' for item in paths),
            'no_data_or_apex_payload_operations': True}


def write_json(path, value):
    path = safe_path(path)
    if not path.parent.is_dir():
        raise ValueError('Output parent must exist: ' + str(path))
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--jar', action='append', required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--emit', action='store_true', help='emit validated relative deletion paths as TSV')
    args = parser.parse_args()
    try:
        plan = create_plan(args.project, args.port, list(dict.fromkeys(args.jar)))
        if args.output:
            output = safe_path(args.output)
            if output.is_relative_to(args.project) or output.is_relative_to(args.port):
                raise ValueError('Plan output must be outside project/port')
            write_json(output, plan)
        if args.emit:
            for item in plan['removals']:
                part, relative = item['path'].split('/', 1)
                print(part + '\t' + relative)
        else:
            print(json.dumps({'mode': plan['config']['mode'], 'cache_count': plan['cache_count'],
                              'targets': plan['targets'], 'preflight': 'passed'}))
    except (OSError, ValueError, RuntimeError, UnicodeError) as error:
        print('Boot cache preflight: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
