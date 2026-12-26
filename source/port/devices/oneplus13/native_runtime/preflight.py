"""Validate selected original native assets before any project mutation; no hashes."""
from pathlib import Path
import argparse
import json
import os
import struct
import sys

from inspect_module import inspect

HERE = Path(__file__).absolute().parent
PORT = HERE.parents[2]
sys.path.insert(0, str(PORT / 'tools'))
from partition_metadata import (MetadataError, merge_metadata, metadata_key,
                                normalize_lines_for_write, read_lines)

MODULES = (
    ('millet', 'millet_core.ko', 'load.sh', 'load_millet.sh', 'init.op13_millet.rc'),
    ('board', 'op13_board_temp.ko', 'load_board_temp.sh', 'load_board_temp.sh', 'init.op13_board_temp.rc'),
)


def safe(path):
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError('Symlink path rejected: ' + str(item))
        if item != path and item.exists() and not item.is_dir():
            raise ValueError('Parent path is not a directory: ' + str(item))
    if path.exists() and not (path.is_file() or path.is_dir()):
        raise ValueError('Unsupported filesystem type: ' + str(path))
    if path.is_file() and path.stat().st_nlink != 1:
        raise ValueError('Hardlinked carrier rejected: ' + str(path))
    return path


def fresh_record(record, project):
    record = safe(record)
    for root in (project, PORT):
        if record.is_relative_to(root) or root.is_relative_to(record):
            raise ValueError('Native record overlaps project or port: ' + str(record))
    if record.exists() and (not record.is_dir() or any(record.iterdir())):
        raise ValueError('Native record must be a fresh empty directory: ' + str(record))
    return record


def properties(project):
    values = []
    for relative in ('product/etc/build.prop', 'product/build.prop',
                     'system/system/build.prop', 'system/system/etc/build.prop'):
        path = safe(project / relative)
        if not path.exists():
            continue
        if not path.is_file():
            raise ValueError('Current property path is not a file: ' + str(path))
        found = []
        for raw in path.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if line.startswith('#'):
                continue
            key, separator, value = line.partition('=')
            if key.strip() == 'ro.millet.netlink':
                if not separator:
                    raise ValueError('Malformed current Millet protocol: ' + str(path))
                found.append(value.strip())
        if len(found) > 1:
            raise ValueError('Duplicate current Millet protocol: ' + str(path))
        values.extend(found)
    if not values:
        return None
    if set(values) != {'31'}:
        raise ValueError('Unknown or conflicting current Millet protocol: ' + repr(values))
    return '31'


def kcfi_type_ids(path, symbols):
    """Read the AArch64 KCFI word immediately before each selected function."""
    data = path.read_bytes()
    offset = struct.unpack_from('<Q', data, 40)[0]
    size, count, string_index = struct.unpack_from('<HHH', data, 58)
    headers = [struct.unpack_from('<IIQQQQIIQQ', data, offset + i * size) for i in range(count)]
    header = headers[string_index]
    names = data[header[4]:header[4] + header[5]]
    sections = {names[h[0]:].split(b'\0', 1)[0].decode(): data[h[4]:h[4] + h[5]] for h in headers}
    strings, table = sections['.strtab'], sections['.symtab']
    result = {}
    for index in range(0, len(table), 24):
        name_offset, info, other, section, value, length = struct.unpack_from('<IBBHQQ', table, index)
        name = strings[name_offset:].split(b'\0', 1)[0].decode()
        if name not in symbols:
            continue
        if name in result or value < 4 or section >= len(headers) or value > headers[section][5]:
            raise ValueError('Unknown or ambiguous KCFI function: ' + name)
        result[name] = hex(struct.unpack_from('<I', data, headers[section][4] + value - 4)[0])
    if set(result) != set(symbols):
        raise ValueError('KCFI function evidence missing')
    return result


def validate_sources(contract):
    sources = {}
    for kind, name, loader, installed_loader, rc in MODULES:
        source = safe(HERE / kind)
        needed = [source / name, source / loader, *[source / 'config' / f for f in
                  ('system_contexts', 'system_fsconfig', 'selinux_bundle.tsv', 'selinux_policy.cil.in', rc)]]
        for path in needed:
            if not safe(path).is_file():
                raise ValueError('Required packaged native source missing: ' + str(path))
        current, expected = inspect(source / name), contract['payloads'][kind]
        for key in ('size', 'elf_type', 'elf_machine', 'modinfo', 'versions', 'undefined_without_version'):
            if current[key] != expected[key]:
                raise ValueError('Selected original KO contract mismatch: ' + kind + ' ' + key)
        if kind == 'board':
            ids = kcfi_type_ids(source / name, contract['board_kcfi_type_ids'])
            if ids != contract['board_kcfi_type_ids']:
                raise ValueError('Selected original board KCFI type IDs differ')
        sources[kind] = source
    return sources


def check_metadata(patch, target, kind):
    original = read_lines(target)
    existing = {}
    for line in original:
        key = metadata_key(line, kind)
        if key is not None:
            existing.setdefault(key, set()).add(tuple(line.split()[1:]))
    for line in patch.splitlines():
        key = metadata_key(line, kind)
        if key in existing and existing[key] != {tuple(line.split()[1:])}:
            raise ValueError('Conflicting reserved native ' + kind + ' metadata: ' + key)
    # Validate the actual upstream merge result before any payload copy.
    merged = merge_metadata(patch.splitlines(), original, kind)
    normalize_lines_for_write(target, merged, kind)


def prepare(project, contexts, fsconfig, record):
    project = safe(project)
    if not project.is_dir():
        raise ValueError('Project directory missing: ' + str(project))
    record = fresh_record(record, project)
    contract_path = safe(HERE / 'config/abi_contract.json')
    contract = json.loads(contract_path.read_text(encoding='utf-8'))
    sources = validate_sources(contract)
    contexts, fsconfig = safe(contexts), safe(fsconfig)
    for path in (contexts, fsconfig):
        if not path.is_relative_to(project):
            raise ValueError('Native metadata is outside project: ' + str(path))
    rows, context_rows, fs_rows, policies, selected, skipped = [], [], [], [], [], []
    inner_init = safe(project / 'system/system/etc/init')
    if inner_init.exists() and not inner_init.is_dir():
        raise ValueError('Inner system/init is not a directory')
    if not inner_init.is_dir():
        skipped.append({'module': 'all', 'reason': 'inner system/init tree missing'})
    elif not contexts.is_file() or not fsconfig.is_file():
        raise ValueError('Current metadata profile is incomplete')
    protocol = properties(project) if inner_init.is_dir() else None
    for kind, name, loader, installed_loader, rc in MODULES:
        if not inner_init.is_dir():
            continue
        if kind == 'millet' and protocol is None:
            skipped.append({'module': kind, 'reason': 'current ro.millet.netlink property missing'})
            continue
        source = sources[kind]
        targets = [(source / name, 'system/system/op13-compat/' + name),
                   (source / loader, 'system/system/op13-compat/' + installed_loader),
                   (source / 'config' / rc, 'system/system/etc/init/' + rc)]
        for src, relative in targets:
            target = safe(project / relative)
            if target.exists() and (not target.is_file() or target.read_bytes() != src.read_bytes()):
                raise ValueError('Existing different native target refused: ' + str(target))
            src_path = src.as_posix() if os.name == 'nt' else str(src)
            rows.append(src_path + '\t' + relative + '\t0644')
        contexts_text = (source / 'config/system_contexts').read_text(encoding='utf-8')
        contexts_text = '\n'.join('/system/system' + line[len('/system'):] if line.startswith('/system') else line
                                  for line in contexts_text.splitlines()) + '\n'
        fs_text = (source / 'config/system_fsconfig').read_text(encoding='utf-8')
        check_metadata(contexts_text, contexts, 'contexts')
        check_metadata(fs_text, fsconfig, 'fsconfig')
        context_rows.extend(contexts_text.splitlines())
        fs_rows.extend(fs_text.splitlines())
        policies.append((source / 'config/selinux_policy.cil.in').read_text(encoding='utf-8'))
        selected.append(kind)
    outputs = {'payload.tsv': '\n'.join(rows) + '\n' if rows else '',
               'selected.txt': '\n'.join(selected) + '\n' if selected else '',
               'system_contexts.patch': '\n'.join(dict.fromkeys(context_rows)) + '\n' if context_rows else '',
               'system_fsconfig.patch': '\n'.join(dict.fromkeys(fs_rows)) + '\n' if fs_rows else '',
               'native-policy.cil': '\n'.join(policies)}
    report = {'status': 'prepared' if selected else 'skipped', 'selected': selected,
              'skipped': skipped, 'protocol': protocol,
              'target_partition': 'system', 'board_kcfi_type_ids': contract['board_kcfi_type_ids'],
              'runtime_validation': 'Module loading on the resulting ROM is checked on the device',
              'policy': 'Full CIL including proc/sysfs genfscon; early native then registry bundle, original Maga and Xiaomi secilc'}
    # This is the first write; every project/source/record carrier is validated.
    record.mkdir(parents=True, exist_ok=True)
    outputs['preflight.json'] = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    for name, text in outputs.items():
        (record / name).write_text(text, encoding='utf-8', newline='\n')
    print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ('project', 'contexts', 'fsconfig', 'record'):
        parser.add_argument('--' + argument, type=Path, required=True)
    args = parser.parse_args()
    prepare(args.project, args.contexts, args.fsconfig, args.record)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, IndexError, struct.error, MetadataError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
