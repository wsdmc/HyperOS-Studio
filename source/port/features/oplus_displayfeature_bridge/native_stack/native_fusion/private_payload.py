"""Stage the official FusionLight algorithm subgraph with private ELF identities.

Current ROM libraries remain providers; no bundled ROM main library is copied.
Exact symbol-version closure is static evidence, not C++ layout or live linker
namespace proof. The caller owns the bootstrap ABI checks and final transaction.
"""
from __future__ import annotations

import io
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import struct
from collections import deque

from elftools.elf.elffile import ELFFile


PRIVATE_NAMES = (
    'libsensorserviceextimpl.so', 'libcwb_client.so', 'libguiextimpl.so',
    'libocenter.so', 'libostatslog.so', 'libprotobuf-cpp-lite.so',
    'libsilibBals.so', 'ocenter-aidl-cpp.so', 'silibBalsCorr_v44_rm.so',
    'vendor.oplus.hardware.cwb-V2-ndk.so', 'vendor.oplus.hardware.cwb@1.0.so',
    'vendor.oplus.hardware.displaypanelfeature-V1-ndk.so',
    'vendor.oplus.hardware.displaypanelfeature@1.0.so',
    'vendor.oplus.hardware.oplusSensor-V1-ndk.so',
    'vendor.oplus.hardware.oplusSensor@1.0.so',
)
INSTALL_DIR = 'system_ext/lib64/op13fusion'
PROTOBUF_FROM = '6google8protobuf'
PROTOBUF_TO = '10op13fusion8protobuf'
VISIBLE = ('STV_DEFAULT', 'STV_PROTECTED')


def sleb_value(data, at):
    start, value, shift = at, 0, 0
    while at < len(data) and shift < 70:
        byte = data[at]; at += 1
        value |= (byte & 127) << shift; shift += 7
        if not byte & 128:
            if byte & 64:
                value -= 1 << shift
            return value, at, data[start:at]
    raise ValueError('Invalid packed relocation SLEB128')


def sleb_bytes(value):
    output = bytearray()
    while True:
        byte = value & 127; value >>= 7
        done = (value == 0 and not byte & 64) or (value == -1 and bool(byte & 64))
        output.append(byte if done else byte | 128)
        if done:
            return bytes(output)


def packed_relocations(data, index_map=None):
    if not data.startswith(b'APS2'):
        raise ValueError('Unknown Android packed relocation encoding')
    at, output = 4, bytearray(b'APS2')
    def read(remap=False):
        nonlocal at
        value, at, encoded = sleb_value(data, at)
        if remap and index_map is not None:
            index, kind = value >> 32, value & 0xffffffff
            if index not in index_map:
                raise ValueError('Packed relocation dynamic symbol index out of range')
            value = (index_map[index] << 32) | kind
            encoded = sleb_bytes(value)
        output.extend(encoded)
        return value
    count, offset = read(), read()
    addend, rows = 0, []
    if count < 0:
        raise ValueError('Negative packed relocation count')
    while len(rows) < count:
        group, flags = read(), read()
        if group <= 0 or len(rows) + group > count or flags & ~15:
            raise ValueError('Invalid packed relocation group')
        delta = read() if flags & 2 else None
        info = read(True) if flags & 1 else None
        adelta = read() if flags & 8 and flags & 4 else None
        for _ in range(group):
            if not flags & 2:
                delta = read()
            offset += delta
            if not flags & 1:
                info = read(True)
            if flags & 8:
                if not flags & 4:
                    adelta = read()
                addend += adelta
            else:
                addend = 0
            rows.append((offset, info >> 32, info & 0xffffffff, addend))
    if any(data[at:]):
        raise ValueError('Trailing nonzero packed relocation data')
    return rows, bytes(output)


def relocation_inventory(blob):
    elf = ELFFile(io.BytesIO(blob)); symbols = list(elf.get_section_by_name('.dynsym').iter_symbols())
    rows = []
    for section in elf.iter_sections():
        if section['sh_type'] == 0x60000002:
            values, _ = packed_relocations(section.data())
        elif section['sh_type'] == 'SHT_RELA':
            values = [(row['r_offset'], row['r_info_sym'], row['r_info_type'], row['r_addend'])
                      for row in section.iter_relocations()]
        elif section['sh_type'] == 'SHT_REL':
            values = [(row['r_offset'], row['r_info_sym'], row['r_info_type'], None)
                      for row in section.iter_relocations()]
        elif section['sh_type'] in ('SHT_RELR', 0x6fffff00):
            values, next_address = [], 0
            for (entry,) in struct.iter_unpack('<Q', section.data()):
                if not entry & 1:
                    values.append((entry, 0, 1027, None)); next_address = entry + 8
                else:
                    for bit in range(1, 64):
                        if entry & (1 << bit):
                            values.append((next_address + (bit - 1) * 8, 0, 1027, None))
                    next_address += 63 * 8
            # RELR's implicit addend is the original file-backed pointer value.
            explicit = []
            for offset, index, kind, _ in values:
                mapped = next((segment for segment in elf.iter_segments() if segment['p_type'] == 'PT_LOAD'
                               and segment['p_vaddr'] <= offset and offset + 8 <= segment['p_vaddr'] + segment['p_memsz']), None)
                if mapped is None:
                    raise ValueError('RELR target outside mapped segment')
                relative = offset - mapped['p_vaddr']
                addend = struct.unpack_from('<Q', blob, mapped['p_offset'] + relative)[0] if relative + 8 <= mapped['p_filesz'] else 0
                explicit.append((offset, index, kind, addend))
            values = explicit
        else:
            continue
        for offset, index, kind, addend in values:
            if index >= len(symbols):
                raise ValueError('Relocation symbol index outside .dynsym')
            rows.append((section.name, offset, symbols[index].name if index else '', kind, addend))
    return rows


def verify_loader_relocations(before, candidate):
    """Verify current-loader edits without mutating bytes or assuming dynsym order."""
    original, patched = Path(before).read_bytes(), Path(candidate).read_bytes()
    old_rows, new_rows = relocation_inventory(original), relocation_inventory(patched)
    if old_rows != new_rows:
        first = next(((left, right) for left, right in zip(old_rows, new_rows) if left != right), None)
        raise ValueError('Loader relocation identities changed: ' + repr(first))
    return {'before': str(before), 'candidate': str(candidate), 'relocations': len(old_rows),
            'android_aps2_relr_and_ordinary_identity_preserved': True, 'files_changed_by_verifier': False}


def repair_android_relocations(original, candidate, names):
    before_blob, after_blob = Path(original).read_bytes(), Path(candidate).read_bytes()
    before, after = ELFFile(io.BytesIO(before_blob)), ELFFile(io.BytesIO(after_blob))
    old_symbols = list(before.get_section_by_name('.dynsym').iter_symbols())
    new_symbols = list(after.get_section_by_name('.dynsym').iter_symbols())
    def key(symbol, rename=False):
        return (names.get(symbol.name, symbol.name) if rename else symbol.name,
                symbol['st_value'], symbol['st_size'], symbol['st_info']['bind'], symbol['st_info']['type'],
                symbol['st_other']['visibility'], symbol['st_shndx'] == 'SHN_UNDEF')
    new_indices = {}
    for index, symbol in enumerate(new_symbols):
        identity = key(symbol)
        if identity in new_indices:
            raise ValueError('Ambiguous post-patchelf symbol index')
        new_indices[identity] = index
    index_map = {index: new_indices[key(symbol, True)] for index, symbol in enumerate(old_symbols)}
    rewritten = bytearray(after_blob); changes = []
    for old_section in before.iter_sections():
        if old_section['sh_type'] != 0x60000002:
            continue
        _, encoded = packed_relocations(old_section.data(), index_map)
        new_index, new_section = next((index, section) for index, section in enumerate(after.iter_sections())
                                      if section.name == old_section.name)
        old_size = new_section['sh_size']
        location, address = new_section['sh_offset'], new_section['sh_addr']
        if len(encoded) <= old_size:
            rewritten[location:location + old_size] = encoded + bytes(old_size - len(encoded))
            storage = 'original-section-capacity'
        else:
            # Append to the final existing non-executable PT_LOAD. Its highest
            # mapped address has no following segment, so extension cannot
            # overlap another load or the original Android table neighbours.
            segments = [(index, segment) for index, segment in enumerate(after.iter_segments())
                        if segment['p_type'] == 'PT_LOAD']
            segment_index, segment = max(segments, key=lambda pair: pair[1]['p_vaddr'] + pair[1]['p_memsz'])
            if segment['p_flags'] & 1 or segment['p_filesz'] != segment['p_memsz']:
                raise ValueError('Packed relocation append requires final file-backed non-executable load')
            delta = segment['p_vaddr'] - segment['p_offset']
            location = (len(rewritten) + 7) & ~7
            address = location + delta
            if address < segment['p_vaddr'] + segment['p_memsz']:
                raise ValueError('Packed relocation append overlaps mapped data')
            rewritten.extend(bytes(location - len(rewritten))); rewritten.extend(encoded)
            load_size = len(rewritten) - segment['p_offset']
            phdr = after['e_phoff'] + segment_index * after['e_phentsize']
            struct.pack_into('<Q', rewritten, phdr + 32, load_size)
            struct.pack_into('<Q', rewritten, phdr + 40, load_size)
            storage = 'extended-final-private-metadata-load'
        shdr = after['e_shoff'] + new_index * after['e_shentsize']
        struct.pack_into('<Q', rewritten, shdr + 16, address)
        struct.pack_into('<Q', rewritten, shdr + 24, location)
        struct.pack_into('<Q', rewritten, shdr + 32, len(encoded))
        dynamic = after.get_section_by_name('.dynamic')
        tags = list(dynamic.iter_tags())
        changed_tags = set()
        for index, tag in enumerate(tags):
            tag_offset = dynamic['sh_offset'] + index * 16
            numeric_tag, _ = struct.unpack_from('<QQ', rewritten, tag_offset)
            if numeric_tag == 0x60000011:
                struct.pack_into('<Q', rewritten, tag_offset + 8, address); changed_tags.add(numeric_tag)
            elif numeric_tag == 0x60000012:
                struct.pack_into('<Q', rewritten, tag_offset + 8, len(encoded)); changed_tags.add(numeric_tag)
        if changed_tags != {0x60000011, 0x60000012}:
            raise ValueError('Missing Android RELA dynamic address/size tags')
        changes.append({'section': old_section.name, 'old_size': old_size, 'new_size': len(encoded),
                        'storage': storage, 'address': address, 'offset': location})
    Path(candidate).write_bytes(rewritten)
    expected = [(section, offset, names.get(symbol, symbol), kind, addend)
                for section, offset, symbol, kind, addend in relocation_inventory(before_blob)]
    actual = relocation_inventory(rewritten)
    if expected != actual:
        mismatch = next(((left, right) for left, right in zip(expected, actual) if left != right), None)
        raise ValueError('Relocation identity/addend/offset changed: ' + repr(mismatch))
    return {'relocations': len(actual), 'all_identity_offset_type_addend_preserved': True,
            'android_packed_sections': changes, 'ordinary_relocations_also_verified': True}


def read_elf(path):
    path = Path(path)
    blob = path.read_bytes()
    elf = ELFFile(io.BytesIO(blob))
    dynamic = elf.get_section_by_name('.dynamic')
    tags = list(dynamic.iter_tags()) if dynamic else []
    needs, definitions, versions = [], [], {}
    vr = elf.get_section_by_name('.gnu.version_r')
    if vr:
        for row, entries in vr.iter_versions():
            names = []
            for entry in entries:
                versions[entry['vna_other'] & 0x7fff] = {'name': entry.name, 'provider': row.name}
                names.append(entry.name)
            needs.append({'provider': row.name, 'versions': names})
    vd = elf.get_section_by_name('.gnu.version_d')
    if vd:
        for row, entries in vd.iter_versions():
            names = [entry.name for entry in entries]
            if not names:
                raise ValueError('Empty version definition: ' + str(path))
            # The first auxiliary is the exported version, later entries parents.
            versions[row['vd_ndx'] & 0x7fff] = {'name': names[0], 'provider': None}
            definitions.append({'name': names[0], 'parents': names[1:], 'flags': row['vd_flags']})
    symbols = []
    dynsym = elf.get_section_by_name('.dynsym')
    vs = elf.get_section_by_name('.gnu.version')
    for index, symbol in enumerate(dynsym.iter_symbols() if dynsym else []):
        vi = vs.get_symbol(index)['ndx'] if vs else None
        hidden = isinstance(vi, int) and bool(vi & 0x8000)
        vi = vi & 0x7fff if isinstance(vi, int) else vi
        symbols.append({'name': symbol.name, 'undefined': symbol['st_shndx'] == 'SHN_UNDEF',
                        'type': symbol['st_info']['type'], 'bind': symbol['st_info']['bind'],
                        'visibility': symbol['st_other']['visibility'], 'value': symbol['st_value'],
                        'size': symbol['st_size'], 'version': versions.get(vi), 'version_hidden': hidden})
    preserved = {}
    loader_metadata = {'.dynamic', '.dynsym', '.dynstr', '.hash', '.gnu.hash',
                       '.gnu.version', '.gnu.version_r', '.gnu.version_d'}
    for section in elf.iter_sections():
        if ((section['sh_flags'] & 2 and section.name not in loader_metadata
             and section['sh_type'] not in ('SHT_REL', 'SHT_RELA', 'SHT_RELR', 0x60000002, 0x60000001, 0x6fffff00))
                or section.name.startswith('.note.')):
            preserved[section.name] = {'address': section['sh_addr'], 'size': section['sh_size'],
                                      'contents': section.data() if section['sh_type'] != 'SHT_NOBITS' else None}
    return {'path': str(path), 'machine': elf['e_machine'], 'bits': elf.elfclass,
            'type': elf['e_type'], 'little_endian': elf.little_endian,
            'soname': next((tag.soname for tag in tags if tag.entry.d_tag == 'DT_SONAME'), None),
            'needed': [tag.needed for tag in tags if tag.entry.d_tag == 'DT_NEEDED'],
            'runpath': [tag.runpath for tag in tags if tag.entry.d_tag == 'DT_RUNPATH'],
            'verneeds': needs, 'verdefs': definitions, 'symbols': symbols,
            'so_literals': sorted(set(value.decode('ascii') for value in blob.split(b'\x00')
                                     if value.endswith(b'.so') and re.fullmatch(rb'[A-Za-z0-9_./@+-]+', value))),
            '_preserved': preserved}


def exports(row, strong=False):
    return [symbol for symbol in row['symbols'] if symbol['name'] and not symbol['undefined']
            and symbol['visibility'] in VISIBLE
            and symbol['bind'] in (('STB_GLOBAL', 'STB_GNU_UNIQUE') if strong else
                                   ('STB_GLOBAL', 'STB_WEAK', 'STB_GNU_UNIQUE'))]


def unique_name(name):
    stem = name[:-3] if name.endswith('.so') else name
    stem = stem[3:] if stem.startswith('lib') else stem
    return 'libop13fusion_' + stem + '.so'


def regular(path):
    path = Path(path)
    if not path.is_file() or any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError('Expected regular ELF input: ' + str(path))
    return path


def provider_directories(stage, extra):
    roots = [stage.project / stage.system / 'lib64', stage.project / 'system_ext/lib64',
             stage.project / 'product/lib64', stage.project / stage.system / 'lib64/bootstrap']
    return list(dict.fromkeys([*map(Path, extra), *roots]))


def parse_proto_fields(blob):
    """Decode wire framing only; field meanings belong to their explicit caller."""
    def varint(offset):
        value, shift = 0, 0
        while offset < len(blob) and shift < 70:
            byte = blob[offset]; offset += 1
            value |= (byte & 127) << shift
            if not byte & 128:
                return value, offset
            shift += 7
        raise ValueError('Invalid protobuf varint')
    fields, offset = [], 0
    while offset < len(blob):
        key, offset = varint(offset)
        field, wire = key >> 3, key & 7
        if not field:
            raise ValueError('Invalid protobuf field')
        if wire == 0:
            value, offset = varint(offset)
        elif wire == 2:
            length, offset = varint(offset)
            value = blob[offset:offset + length]; offset += length
            if len(value) != length:
                raise ValueError('Truncated protobuf field')
        elif wire in (1, 5):
            length = 8 if wire == 1 else 4
            value = blob[offset:offset + length]; offset += length
            if len(value) != length:
                raise ValueError('Truncated protobuf scalar')
        else:
            raise ValueError('Unsupported protobuf wire type')
        fields.append((field, wire, value))
    return fields


def namespace_evidence(stage, providers):
    result = {'runtime_namespace_validated': False, 'files': [],
              'apex_providers': {key: str(value) for key, value in providers.items()},
              'requirements': ['The system_server caller namespace must link public statsd libraries by SONAME.',
                               'Private $ORIGIN directories remain within permitted system_ext paths.',
                               'No vendor namespace or hidden namespace API is assumed.']}
    for part in (stage.system, 'system_ext', 'product'):
        relative = part + '/etc/linker.config.pb'
        path = stage.target(relative)
        if not path.is_file():
            continue
        fields = parse_proto_fields(path.read_bytes())
        literal = [value.decode('utf-8', 'replace') for _, wire, value in fields if wire == 2]
        result['files'].append({'target': relative, 'statsd_literals': [value for value in literal if 'stats' in value],
                                'note': 'Partition linker configuration is not the generated /linkerconfig/ld.config.txt.'})
    return result


def version_matches(reference, definition):
    required = reference['version']
    provided = definition['version']
    if required:
        return bool(provided and provided['name'] == required['name'])
    return not definition['version_hidden']


def versioned_closure(stage, private, directories, apex_providers, bootstrap, cache):
    def observed(path, external=False):
        path = Path(path)
        if path not in cache:
            if external:
                stage.observe_external(regular(path))
            elif path.is_relative_to(stage.project):
                stage.target(path.relative_to(stage.project).as_posix())
            cache[path] = read_elf(path)
        return cache[path]

    def locate(name):
        if name in private:
            return private[name]
        for directory in directories:
            path = directory / name
            if path.is_file() and not path.is_symlink():
                return observed(path)
        if name in apex_providers:
            return observed(apex_providers[name], external=True)
        return None

    # The adapter itself is part of the load group, not merely an export donor.
    # Its dependencies and strong undefined symbols must pass the same audit.
    queue = deque([*private.values(), *bootstrap])
    graph, missing, edges = {}, [], []
    while queue:
        row = queue.popleft()
        if row['path'] in graph:
            continue
        graph[row['path']] = row
        if row['machine'] != 'EM_AARCH64' or row['bits'] != 64:
            missing.append({'from': row['path'], 'reason': 'Non-AArch64 provider'})
            continue
        for name in row['needed']:
            provider = locate(name)
            edges.append({'from': row['path'], 'needed': name, 'provider': provider['path'] if provider else None})
            if provider:
                queue.append(provider)
            else:
                missing.append({'from': row['path'], 'needed': name, 'reason': 'No examined current provider'})
    all_exports = {}
    for row in graph.values():
        for symbol in exports(row):
            all_exports.setdefault(symbol['name'], []).append((row, symbol))
    unresolved, matches, weak = [], [], []
    references = {row['path']: row for row in [*private.values(), *bootstrap,
                 *[cache[Path(value)] for value in apex_providers.values() if Path(value) in cache]]}
    for row in references.values():
        for reference in row['symbols']:
            if not reference['undefined'] or not reference['name']:
                continue
            candidates = all_exports.get(reference['name'], [])
            acceptable = [(provider, symbol) for provider, symbol in candidates
                          if version_matches(reference, symbol)
                          and (not reference['version'] or provider['soname'] == reference['version']['provider'])]
            entry = {'from': row['path'], 'symbol': reference['name'], 'version': reference['version']}
            if acceptable:
                entry['providers'] = [provider['path'] for provider, _ in acceptable]
                matches.append(entry)
            elif reference['bind'] == 'STB_WEAK':
                weak.append(entry)
            else:
                entry['name_only_providers'] = [provider['path'] for provider, _ in candidates]
                unresolved.append(entry)
    return {'provider_directories': list(map(str, directories)), 'closure_files': sorted(graph),
            'edges': edges, 'missing_dependencies': missing, 'unresolved_strong': unresolved,
            'optional_weak_unresolved': weak, 'versioned_matches': matches,
            'scope': 'Every private library, final bootstrap adapter and explicitly extracted statsd APEX library; providers remain current ROM.',
            'bootstrap_dependencies_and_undefined_symbols_audited': [row['path'] for row in bootstrap],
            'static_export_closure_passed': not missing and not unresolved,
            'limitations': ['Symbol names and versions do not prove C++ object layout or calling semantics.',
                            'GLOBAL preload order and generated Android linker namespace links need runtime validation.',
                            'Current runtime bootstrap bionic is a static provider; mounted APEX must still match.']}


def factory_name(symbol):
    return symbol == 'createExtendedFactory' or '15ExtendedFactory' in symbol


def collision_inventory(stage, private, directories, bootstrap, cache):
    names = {symbol['name'] for row in private.values() for symbol in exports(row, strong=True)}
    weak_vendor_names = {symbol['name'] for row in private.values() for symbol in exports(row) if symbol['bind'] == 'STB_WEAK'
                         and any(marker in symbol['name'] for marker in ('7android', '4aidl', '6vendor', '5oplus', '3com'))}
    relevant_names = names | weak_vendor_names
    encoded_relevant = {name.encode('utf-8') for name in relevant_names}
    weak_collision_matches = {}
    matches, examined = {}, []
    for directory in directories:
        for path in sorted(directory.glob('*.so')):
            if path.is_symlink() or not path.is_file():
                continue
            # This scan observes actual current GLOBAL candidates, not package libraries.
            if path.is_relative_to(stage.project):
                stage.target(path.relative_to(stage.project).as_posix())
            else:
                stage.observe_external(regular(path))
            examined.append(str(path))
            if path in cache:
                candidate_symbols = exports(cache[path])
            else:
                # Reject unrelated providers by their exact dynamic string table
                # before decoding their possibly enormous full symbol inventory.
                try:
                    elf = ELFFile(io.BytesIO(path.read_bytes()))
                    strings = elf.get_section_by_name('.dynstr')
                    possible = encoded_relevant.intersection(strings.data().split(b'\x00') if strings else ())
                    candidate_symbols = []
                    if possible:
                        dynsym = elf.get_section_by_name('.dynsym')
                        for symbol in dynsym.iter_symbols() if dynsym else ():
                            if (symbol['st_shndx'] != 'SHN_UNDEF' and symbol['st_info']['bind'] in ('STB_GLOBAL', 'STB_WEAK', 'STB_GNU_UNIQUE')
                                    and symbol['st_other']['visibility'] in VISIBLE and symbol.name in relevant_names):
                                candidate_symbols.append({'name': symbol.name, 'bind': symbol['st_info']['bind']})
                except Exception as error:
                    raise ValueError('Cannot audit GLOBAL candidate ' + str(path)) from error
            for symbol in candidate_symbols:
                if symbol['name'] in names and symbol['bind'] in ('STB_GLOBAL', 'STB_GNU_UNIQUE'):
                    matches.setdefault(symbol['name'], []).append(str(path))
                if symbol['name'] in weak_vendor_names:
                    weak_collision_matches.setdefault(symbol['name'], []).append(str(path))
    for row in bootstrap:
        for symbol in exports(row, strong=True):
            if symbol['name'] in names:
                matches.setdefault(symbol['name'], []).append(row['path'])
    owners = {}
    for row in private.values():
        for symbol in exports(row, strong=True):
            owners.setdefault(symbol['name'], []).append(row['path'])
    private_duplicates = {name: values for name, values in owners.items() if len(values) > 1}
    return {'examined_current_files': examined, 'private_strong_export_count': len(names),
            'current_strong_collisions': [{'symbol': name, 'private': owners[name], 'current': values}
                                          for name, values in sorted(matches.items())],
            'private_strong_duplicates': private_duplicates,
            'private_vendor_weak_collisions': [{'symbol': name, 'current': values} for name, values in sorted(weak_collision_matches.items())],
            'protobuf_names_remaining': sorted(name for name in names if PROTOBUF_FROM in name),
            'weak_std_allocator_symbols_preserved': True,
            'note': 'SONAME separation alone does not isolate exported symbols. Collisions require an explicit ABI decision.'}


def stage_private_payload(stage, payload, work=None, bootstrap_paths=(), current_provider_dirs=(),
                          apex_providers=None, patchelf='patchelf', strict=False):
    payload = Path(payload)
    work = Path(work) if work else stage.output / 'private-payload-work'
    work.mkdir(parents=True, exist_ok=True)
    graph = {}
    source_root = payload / 'system/system_ext/lib64'
    for name in PRIVATE_NAMES:
        source = source_root / name if name == 'libsensorserviceextimpl.so' else source_root / 'op13' / name
        stage.observe_external(regular(source))
        row = read_elf(source)
        if row['machine'] != 'EM_AARCH64' or row['bits'] != 64 or row['type'] != 'ET_DYN' or not row['little_endian']:
            raise ValueError('Expected AArch64 LE shared library: ' + name)
        if row['soname'] != name:
            raise ValueError('Unexpected private SONAME: ' + name)
        graph[name] = row
    mapping = {name: unique_name(name) for name in PRIVATE_NAMES}
    if len(set(mapping.values())) != len(mapping):
        raise ValueError('Private SONAME collision')
    protobuf_map = {symbol['name']: symbol['name'].replace(PROTOBUF_FROM, PROTOBUF_TO)
                    for row in graph.values() for symbol in row['symbols'] if PROTOBUF_FROM in symbol['name']}
    # Resolve ELF GLOBAL collisions before transformation, from actual current
    # input symbols. All private references to the same definition follow it.
    cache = {}
    bootstrap = []
    for path in bootstrap_paths:
        stage.observe_external(regular(path))
        row = read_elf(path)
        if row['machine'] != 'EM_AARCH64' or row['bits'] != 64:
            raise ValueError('Unexpected bootstrap architecture')
        bootstrap.append(row)
        cache[Path(path)] = row
    directories = provider_directories(stage, current_provider_dirs)
    initial_collisions = collision_inventory(stage, graph, directories, bootstrap, cache)
    collision_map = {entry['symbol']: 'op13fusion_private_' + entry['symbol']
                     for entry in initial_collisions['current_strong_collisions']
                     if not factory_name(entry['symbol']) and PROTOBUF_FROM not in entry['symbol']}
    # Generated private interface/capture weak vtables and guards also participate
    # in lookup. Shared Android BaseSensor/Vector templates stay on current ABI.
    shared_weak_abi = {'_ZTVN7android10BaseSensorE', '_ZTVN7android12SortedVectorIPvEE',
                       '_ZTVN7android6VectorINS_7String8EEE', '_ZTVN7android6VectorINS_8String16EEE'}
    weak_map = {entry['symbol']: 'op13fusion_private_' + entry['symbol']
                for entry in initial_collisions['private_vendor_weak_collisions']
                if entry['symbol'] not in shared_weak_abi}
    collision_map.update(weak_map)
    global_rename_map = {**protobuf_map, **collision_map}
    factory_maps, duplicate_maps = {}, {}
    for name, row in graph.items():
        own_stem = unique_name(name)[len('libop13fusion_'):-3].replace('.', '_').replace('@', '_').replace('-', '_')
        own_prefix = 'op13fusion_' + own_stem + '_'
        factory_maps[name] = {symbol['name']: own_prefix + symbol['name']
                              for symbol in row['symbols'] if factory_name(symbol['name'])}
        duplicate_maps[name] = {}
        for duplicate, owners in initial_collisions['private_strong_duplicates'].items():
            if factory_name(duplicate):
                continue
            # Each original OCenter DSO carries its own generated implementation,
            # and no other private library imports these duplicate names.
            external_imports = [other_name for other_name, other in graph.items()
                                if any(symbol['undefined'] and symbol['name'] == duplicate
                                       for symbol in other['symbols'])]
            if external_imports:
                raise ValueError('Ambiguous duplicate private implementation imports: ' + duplicate)
            if row['path'] in owners:
                duplicate_maps[name][duplicate] = own_prefix + duplicate
    defined = {symbol['name'] for row in graph.values() for symbol in exports(row)}
    unresolved_proto = sorted({symbol['name'] for row in graph.values() for symbol in row['symbols']
                               if symbol['undefined'] and symbol['bind'] != 'STB_WEAK'
                               and PROTOBUF_FROM in symbol['name'] and symbol['name'] not in defined})
    if unresolved_proto:
        raise ValueError('Private protobuf has external strong ABI references: ' + ', '.join(unresolved_proto))
    rename_file = work / 'protobuf-symbol-rename.map'
    rename_file.write_text(''.join(old + ' ' + new + '\n' for old, new in sorted(global_rename_map.items())))
    report = {'backend': 'coloros-native', 'private_directory': INSTALL_DIR, 'sonames': mapping,
              'source_payload': str(payload),
              'protobuf': {'renamed_symbols': len(protobuf_map), 'old_namespace': 'google::protobuf',
                           'new_namespace': 'op13fusion::protobuf', 'map': str(rename_file),
                           'rtti_vtable_symbols_included': True, 'algorithm_rodata_unchanged': True},
              'libraries': [], 'commands': [], 'project_written': False, 'device_operations': False}
    report['symbol_isolation'] = {'private_collisions_renamed': len(collision_map),
                                  'map': str(rename_file), 'initial_collisions': initial_collisions,
                                  'factory_per_library': factory_maps,
                                  'duplicate_definitions_per_library': duplicate_maps,
                                  'shared_weak_android_abi': sorted(shared_weak_abi),
                                  'private_interface_weak_renamed': len(weak_map),
                                  'binder_descriptor_strings_preserved': True,
                                  'external_undefined_symbols_preserved': True}
    extension_map = {**factory_maps['libsensorserviceextimpl.so'], **duplicate_maps['libsensorserviceextimpl.so']}
    report['entry_symbols'] = {symbol['name']: extension_map.get(symbol['name'],
                              global_rename_map.get(symbol['name'], symbol['name']))
                              for symbol in exports(graph['libsensorserviceextimpl.so'])}
    private = {}
    for name, before in graph.items():
        new_name = mapping[name]
        output = work / new_name
        shutil.copyfile(before['path'], output)
        local_map = {**global_rename_map, **factory_maps[name], **duplicate_maps[name]}
        local_rename_file = work / (new_name + '.symbols.map')
        local_rename_file.write_text(''.join(old + ' ' + new + '\n' for old, new in sorted(local_map.items())))
        command = [str(patchelf), '--set-soname', new_name, '--set-rpath', '$ORIGIN',
                   '--rename-dynamic-symbols', str(local_rename_file)]
        for dependency in before['needed']:
            if dependency in mapping:
                command += ['--replace-needed', dependency, mapping[dependency]]
        command.append(str(output))
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace')
        report['commands'].append({'argv': command, 'exit': result.returncode,
                                   'stdout': result.stdout, 'stderr': result.stderr})
        if result.returncode:
            raise ValueError('Private ELF patch failed: ' + result.stderr)
        relocation_report = repair_android_relocations(before['path'], output, local_map)
        after = read_elf(output)
        expected_needed = [mapping.get(dependency, dependency) for dependency in before['needed']]
        expected_versions = [{'provider': mapping.get(row['provider'], row['provider']), 'versions': row['versions']}
                             for row in before['verneeds']]
        if after['soname'] != new_name or after['needed'] != expected_needed or after['runpath'] != ['$ORIGIN']:
            raise ValueError('ELF identity/dependency verification failed: ' + name)
        if after['verneeds'] != expected_versions:
            raise ValueError('Version provider rename was not complete: ' + name)
        if after['_preserved'] != before['_preserved']:
            raise ValueError('Algorithm section bytes/address or GNU note changed: ' + name)
        before_symbols = {(symbol['name'], symbol['undefined'], symbol['value'], symbol['size'], symbol['type'],
                           symbol['bind'], symbol['visibility'], symbol['version_hidden']) for symbol in before['symbols']}
        expected_symbols = {(local_map.get(row[0], row[0]), *row[1:]) for row in before_symbols}
        after_symbols = {(symbol['name'], symbol['undefined'], symbol['value'], symbol['size'], symbol['type'],
                          symbol['bind'], symbol['visibility'], symbol['version_hidden']) for symbol in after['symbols']}
        if after_symbols != expected_symbols:
            raise ValueError('Unexpected dynamic symbol body/identity change: ' + name)
        if any(PROTOBUF_FROM in symbol['name'] for symbol in after['symbols']):
            raise ValueError('Unisolated protobuf dynamic symbol: ' + name)
        dynamic_loader = [symbol['name'] for symbol in before['symbols'] if symbol['undefined']
                          and symbol['name'] in ('dlopen', 'android_dlopen_ext', 'dlsym')]
        extra_literals = [literal.rstrip('\x00') for literal in before['so_literals']
                          if literal.rstrip('\x00') not in before['needed'] + [name]]
        if any(literal in mapping for literal in extra_literals) and dynamic_loader:
            raise ValueError('Private static dlopen literal needs explicit runtime patch: ' + name)
        relative = INSTALL_DIR + '/' + new_name
        current_path = stage.target(relative)
        if relative in stage.files:
            current_path = Path(stage.files[relative]['candidate'])
        if not current_path.exists() or current_path.read_bytes() != output.read_bytes():
            stage.file(relative, output, 'Official algorithm dependency with private SONAME/protobuf linkage')
        if not (stage.project / relative).is_file():
            stage.runtime_metadata(relative, 'u:object_r:system_lib_file:s0')
            parent = PurePosixPath(relative).parent
            while str(parent) != '.':
                directory = parent.as_posix()
                if not (stage.project / directory).exists():
                    stage.merge_metadata('system_ext', 'contexts', ['/' + re.escape(directory) + ' u:object_r:system_file:s0'])
                parent = parent.parent
        private[new_name] = after
        report['libraries'].append({'source': name, 'target': relative, 'candidate': str(output),
                                    'needed': after['needed'], 'verneeds': after['verneeds'],
                                    'algorithm_sections_and_gnu_notes_preserved': True,
                                    'relocations': relocation_report,
                                    'dynamic_loader_imports': dynamic_loader, 'extra_so_literals': extra_literals})
    providers = {name: Path(path) for name, path in (apex_providers or {}).items()}
    report['closure'] = versioned_closure(stage, private, directories, providers, bootstrap, cache)
    report['collisions'] = collision_inventory(stage, private, directories, bootstrap, cache)
    report['namespace'] = namespace_evidence(stage, providers)
    report['runtime_paths'] = {'extension': '/' + INSTALL_DIR + '/' + mapping['libsensorserviceextimpl.so'],
                               'cwb_client': '/' + INSTALL_DIR + '/' + mapping['libcwb_client.so']}
    report['static_export_closure_passed'] = report['closure']['static_export_closure_passed']
    report['requires_explicit_collision_decision'] = bool(report['collisions']['current_strong_collisions']
                                                        or report['collisions']['private_strong_duplicates'])
    report['runtime_validated'] = False
    report_path = stage.output / 'private-payload.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    if strict and (not report['static_export_closure_passed'] or report['requires_explicit_collision_decision']):
        raise ValueError('Private dependency closure/collision audit has unresolved decisions: ' + str(report_path))
    return report


def finalize_private_audit(stage, report, bootstrap_paths=(), apex_providers=None, strict=True,
                           current_provider_dirs=()):
    """Revalidate staged bytes against original input and the final bootstrap.

    Does not rerun patchelf or restage library candidates. Useful for the prepare
    sequence: stage private graph -> compile mapped bootstrap -> final audit.
    """
    private, cache, bootstrap = {}, {}, []
    global_names = {}
    rename_map = Path(report['symbol_isolation']['map'])
    for line in rename_map.read_text().splitlines():
        old, new = line.split(); global_names[old] = new
    for row in report['libraries']:
        target = row['target']
        candidate = Path(stage.files[target]['candidate']) if target in stage.files else stage.target(target)
        if not candidate.is_file():
            raise ValueError('Final private library missing from Stage/current target: ' + target)
        current = read_elf(candidate)
        source_name = row['source']
        source = Path(report['source_payload']) / 'system/system_ext/lib64'
        source = source / source_name if source_name == 'libsensorserviceextimpl.so' else source / 'op13' / source_name
        stage.observe_external(regular(source))
        original = read_elf(source)
        names = {**global_names, **report['symbol_isolation']['factory_per_library'][source_name],
                 **report['symbol_isolation']['duplicate_definitions_per_library'][source_name]}
        expected = [(section, offset, names.get(symbol, symbol), kind, addend)
                    for section, offset, symbol, kind, addend in relocation_inventory(source.read_bytes())]
        actual = relocation_inventory(candidate.read_bytes())
        if expected != actual or current['_preserved'] != original['_preserved']:
            raise ValueError('Final private algorithm/relocation verification failed: ' + source_name)
        def dynamic_inventory(data, rename=False):
            return {(names.get(symbol['name'], symbol['name']) if rename else symbol['name'],
                     symbol['undefined'], symbol['value'], symbol['size'], symbol['type'], symbol['bind'],
                     symbol['visibility'], symbol['version_hidden']) for symbol in data['symbols']}
        if dynamic_inventory(original, True) != dynamic_inventory(current):
            raise ValueError('Final private dynamic symbol identity changed: ' + source_name)
        if (current['needed'] != row['needed'] or current['verneeds'] != row['verneeds']
                or current['soname'] != report['sonames'][source_name] or current['runpath'] != ['$ORIGIN']):
            raise ValueError('Final private dependency/version table changed: ' + source_name)
        private[current['soname']] = current
    for path in bootstrap_paths:
        stage.observe_external(regular(path)); current = read_elf(path)
        bootstrap.append(current); cache[Path(path)] = current
    providers = {name: Path(path) for name, path in (apex_providers or report['namespace']['apex_providers']).items()}
    directories = provider_directories(stage, current_provider_dirs)
    report['closure'] = versioned_closure(stage, private, directories, providers, bootstrap, cache)
    report['collisions'] = collision_inventory(stage, private, directories, bootstrap, cache)
    report['static_export_closure_passed'] = report['closure']['static_export_closure_passed']
    report['requires_explicit_collision_decision'] = bool(report['collisions']['current_strong_collisions']
                                                        or report['collisions']['private_strong_duplicates'])
    remaining_weak = {row['symbol'] for row in report['collisions']['private_vendor_weak_collisions']}
    if not remaining_weak.issubset(set(report['symbol_isolation']['shared_weak_android_abi'])):
        raise ValueError('Unreviewed private weak interface collision remains')
    report['final_bootstrap_paths'] = list(map(str, bootstrap_paths))
    report['final_staged_relocation_and_algorithm_audit_passed'] = True
    report_path = stage.output / 'private-payload.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    if strict and (not report['static_export_closure_passed'] or report['requires_explicit_collision_decision']):
        raise ValueError('Final private dependency audit has unresolved decisions: ' + str(report_path))
    return report
