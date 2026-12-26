"""Read the current KO's imports and modversions; never patch ELF contents."""
from pathlib import Path
import struct


def inspect(path):
    data = Path(path).read_bytes()
    if len(data) < 64 or data[:6] != b'\x7fELF\x02\x01':
        raise ValueError('Expected ELF64 little-endian module')
    elf_type, machine = struct.unpack_from('<HH', data, 16)
    if elf_type != 1 or machine != 183:
        raise ValueError('Expected AArch64 relocatable module')
    offset = struct.unpack_from('<Q', data, 40)[0]
    width, count, strings_index = struct.unpack_from('<HHH', data, 58)
    if width != 64 or not count or strings_index >= count or offset + width * count > len(data):
        raise ValueError('Invalid ELF section table')
    headers = [struct.unpack_from('<IIQQQQIIQQ', data, offset + index * width) for index in range(count)]

    def contents(header):
        start, length = header[4:6]
        if start + length > len(data):
            raise ValueError('ELF section outside carrier')
        return data[start:start + length]

    def name(strings, start):
        end = strings.find(b'\0', start)
        if start >= len(strings) or end < 0:
            raise ValueError('Invalid ELF string')
        return strings[start:end].decode('utf-8')

    names = contents(headers[strings_index])
    sections = {}
    for header in headers:
        section_name = name(names, header[0])
        if section_name in sections:
            raise ValueError('Duplicate ELF section')
        if header[1] != 8:  # SHT_NOBITS has no file payload.
            sections[section_name] = contents(header)
    versions = {}
    payload = sections.get('__versions', b'')
    if not payload or len(payload) % 64:
        raise ValueError('Empty or malformed __versions')
    for index in range(0, len(payload), 64):
        symbol = name(payload[index + 8:index + 64], 0)
        if not symbol or symbol in versions:
            raise ValueError('Invalid duplicate modversion symbol')
        versions[symbol] = hex(struct.unpack_from('<Q', payload, index)[0])
    modinfo = [entry.decode('utf-8') for entry in sections.get('.modinfo', b'').split(b'\0') if entry]
    symbols = sections.get('.symtab', b'')
    strings = sections.get('.strtab', b'')
    if not symbols or len(symbols) % 24:
        raise ValueError('Invalid symbol table')
    undefined = []
    for index in range(0, len(symbols), 24):
        string_offset, info, other, section_index, value, length = struct.unpack_from('<IBBHQQ', symbols, index)
        symbol = name(strings, string_offset)
        if section_index == 0 and symbol:
            undefined.append(symbol)
    if not versions.get('module_layout') or set(undefined) - set(versions):
        raise ValueError('Incomplete import modversions')
    return {'elf_type': elf_type, 'elf_machine': machine, 'modinfo': modinfo,
            'versions': versions, 'undefined_symbols': sorted(undefined)}
