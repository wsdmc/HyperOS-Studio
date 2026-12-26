"""Read binary APK metadata and verify the upstream packaging contract.

No signing, digest computation, installation, or verifier bypass is performed.
Only named DEX entries and the existing versionCode integer may change.
"""
import importlib.util
import re
import struct
from pathlib import Path
from zipfile import ZipFile

MAX_VERSION = 2147483647
NO_INDEX = 0xFFFFFFFF


def strings(data, start):
    kind, header, size = struct.unpack_from('<HHI', data, start)
    if kind != 1 or header < 28:
        raise ValueError('Invalid AXML string pool')
    count, styles, flags, base, style_base = struct.unpack_from('<IIIII', data, start + 8)
    if start + size > len(data) or header + 4 * count > size:
        raise ValueError('String pool exceeds document')
    result = []
    for index in range(count):
        offset = start + base + struct.unpack_from('<I', data, start + header + index * 4)[0]
        def length8(pos):
            value = data[pos]
            return (((value & 127) << 8) | data[pos + 1], pos + 2) if value & 128 else (value, pos + 1)
        def length16(pos):
            value = struct.unpack_from('<H', data, pos)[0]
            return (((value & 32767) << 16) | struct.unpack_from('<H', data, pos + 2)[0], pos + 4) if value & 32768 else (value, pos + 2)
        if flags & 0x100:
            _, offset = length8(offset)
            length, offset = length8(offset)
            value = data[offset:offset + length].decode('utf-8')
        else:
            length, offset = length16(offset)
            value = data[offset:offset + length * 2].decode('utf-16-le')
        result.append(value)
    return result


def manifest_info(data):
    if len(data) < 8 or struct.unpack_from('<H', data)[0] != 3:
        raise ValueError('Expected binary AndroidManifest.xml')
    header, total = struct.unpack_from('<HI', data, 2)
    if total != len(data):
        raise ValueError('AXML size mismatch')
    pool = None
    offset = header
    nodes = []
    while offset < total:
        kind, chunk_header, size = struct.unpack_from('<HHI', data, offset)
        if size < chunk_header or size < 8 or offset + size > total:
            raise ValueError('AXML chunk bounds invalid')
        if kind == 1:
            if pool is not None:
                raise ValueError('Multiple string pools')
            pool = strings(data, offset)
        elif kind == 0x102:
            if pool is None or chunk_header < 16 or size < 36:
                raise ValueError('Invalid start element')
            name_idx = struct.unpack_from('<I', data, offset + 20)[0]
            if pool[name_idx] == 'manifest':
                attr_start, attr_size, count = struct.unpack_from('<HHH', data, offset + 24)
                if attr_size != 20 or 16 + attr_start + count * attr_size > size:
                    raise ValueError('Unsupported manifest attributes')
                values, positions = {}, {}
                for i in range(count):
                    pos = offset + 16 + attr_start + i * attr_size
                    ns, name, raw = struct.unpack_from('<III', data, pos)
                    vsize, reserved, typ, value = struct.unpack_from('<HBBI', data, pos + 12)
                    if vsize != 8 or reserved:
                        raise ValueError('Invalid typed value')
                    key = pool[name]
                    namespace = None if ns == NO_INDEX else pool[ns]
                    if key in ('versionCode', 'versionCodeMajor', 'versionName') and namespace != 'http://schemas.android.com/apk/res/android':
                        continue
                    if key == 'package' and namespace is not None:
                        continue
                    if key in values:
                        raise ValueError('Duplicate manifest attribute ' + key)
                    if typ == 3:
                        parsed = pool[value]
                    elif typ in (0x10, 0x11, 0x12):
                        parsed = value
                    elif raw != NO_INDEX:
                        parsed = pool[raw]
                    else:
                        parsed = '@%08x' % value
                    values[key] = parsed
                    positions[key] = {'offset': pos + 16, 'type': typ}
                nodes.append((values, positions))
        offset += size
    if len(nodes) != 1:
        raise ValueError('Expected one root manifest')
    values, positions = nodes[0]
    if not isinstance(values.get('package'), str) or not isinstance(values.get('versionCode'), int):
        raise ValueError('Missing package or integer versionCode')
    return {k: values.get(k) for k in ('package', 'versionName', 'versionCode', 'versionCodeMajor')}, positions


def patch_version(data, maximum=True):
    before, positions = manifest_info(data)
    if not maximum:
        return data, before
    entry = positions['versionCode']
    if entry['type'] not in (0x10, 0x11):
        raise ValueError('versionCode is not a literal integer')
    patched = bytearray(data)
    struct.pack_into('<I', patched, entry['offset'], MAX_VERSION)
    after, _ = manifest_info(patched)
    if after['package'] != before['package'] or after['versionCode'] != MAX_VERSION:
        raise ValueError('Version patch verification failed')
    return bytes(patched), after


def apk_info(path):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('Duplicate ZIP names')
        info, _ = manifest_info(archive.read('AndroidManifest.xml'))
        info['dex_entries'] = sorted(n for n in names if re.fullmatch(r'classes\d*\.dex', n))
        if not info['dex_entries']:
            raise ValueError('APK contains no DEX')
        info['bytes'] = Path(path).stat().st_size
        return info


def _raw_data_offset(zf, info):
    zf.fp.seek(info.header_offset)
    header = zf.fp.read(30)
    if len(header) != 30 or header[:4] != b'PK\x03\x04':
        raise ValueError('Invalid ZIP local file header: ' + info.filename)
    fname_len, extra_len = struct.unpack_from('<HH', header, 26)
    return info.header_offset + 30 + fname_len + extra_len


def _raw_streams_equal(source, before, target, after):
    if before.compress_size != after.compress_size:
        return False
    remaining = before.compress_size
    if remaining == 0:
        return True
    left_off = _raw_data_offset(source, before)
    right_off = _raw_data_offset(target, after)
    source.fp.seek(left_off)
    target.fp.seek(right_off)
    while remaining > 0:
        chunk = 1024 * 1024 if remaining > 1024 * 1024 else remaining
        if source.fp.read(chunk) != target.fp.read(chunk):
            return False
        remaining -= chunk
    return True


def compare_contract(original, candidate, changed_entries, maximum=True, verify_zip_crc=True):
    changed = set(changed_entries)
    if maximum:
        changed.add('AndroidManifest.xml')
    with ZipFile(original) as source, ZipFile(candidate) as target:
        if source.namelist() != target.namelist():
            raise ValueError('ZIP names/order changed')
        verified = 0
        for before, after in zip(source.infolist(), target.infolist()):
            if before.filename in changed:
                if before.filename != 'AndroidManifest.xml':
                    with target.open(after) as stream:
                        while stream.read(1024 * 1024):
                            pass
                continue
            if before.compress_type != after.compress_type:
                raise ValueError('Non-target compression changed: ' + before.filename)
            if (before.file_size == after.file_size and before.CRC == after.CRC
                    and _raw_streams_equal(source, before, target, after)):
                verified += 1
                continue
            with source.open(before) as left, target.open(after) as right:
                while True:
                    block = left.read(1024 * 1024)
                    if block != right.read(1024 * 1024):
                        raise ValueError('Non-target content changed: ' + before.filename)
                    if not block:
                        break
            verified += 1
        expected, info = patch_version(source.read('AndroidManifest.xml'), maximum)
        if target.read('AndroidManifest.xml') != expected:
            raise ValueError('Unexpected manifest edits')
        if verify_zip_crc and target.testzip() is not None:
            raise ValueError('ZIP CRC validation failed')
    return {'non_target_entries_unchanged': verified, 'manifest': info,
            'new_signature': False, 'original_signature_cryptographically_valid': False}


def signing_tool():
    file = Path(__file__).parent / 'vendor' / 'apk_signing_block.py'
    spec = importlib.util.spec_from_file_location('privacy_original_signing_block', file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
