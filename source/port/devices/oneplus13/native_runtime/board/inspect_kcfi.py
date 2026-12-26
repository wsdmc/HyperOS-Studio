"""Validate AArch64 KCFI type prefixes on each callback exposed by this module."""
from pathlib import Path
import struct


def inspect(path):
    data = Path(path).read_bytes()
    shoff = struct.unpack_from('<Q', data, 40)[0]
    width, count, names_index = struct.unpack_from('<HHH', data, 58)
    headers = [struct.unpack_from('<IIQQQQIIQQ', data, shoff + index * width) for index in range(count)]
    names_header = headers[names_index]
    names = data[names_header[4]:names_header[4] + names_header[5]]
    sections = {names[header[0]:].split(b'\0', 1)[0].decode(): (index, header)
                for index, header in enumerate(headers)}
    _, symtab = sections['.symtab']
    strings_header = headers[symtab[6]]
    strings = data[strings_header[4]:strings_header[4] + strings_header[5]]
    symbols = {}
    mappings = []
    for offset in range(symtab[4], symtab[4] + symtab[5], 24):
        name_offset, info, other, section, value, size = struct.unpack_from('<IBBHQQ', data, offset)
        name = strings[name_offset:].split(b'\0', 1)[0].decode()
        if name:
            symbols[name] = {'section': section, 'value': value, 'size': size, 'type': info & 15}
            if name.startswith(('$d', '$x')):
                mappings.append((name, section, value))
    callbacks = ('board_sensor_temp_show', 'board_sensor_charge_temp_show', 'init_module', 'cleanup_module')
    result = {}
    for name in callbacks:
        symbol = symbols.get(name)
        prefix = symbols.get('__cfi_' + name)
        if not symbol or symbol['type'] != 2 or symbol['value'] < 4:
            raise ValueError('Missing KCFI prefix for callback: ' + name)
        if prefix:
            if symbol['section'] != prefix['section'] or symbol['value'] - prefix['value'] != 4 or prefix['size'] != 4:
                raise ValueError('Unexpected AArch64 KCFI prefix placement: ' + name)
        else:
            data_mapping = any(key.startswith('$d') and section == symbol['section']
                and value == symbol['value'] - 4 for key, section, value in mappings)
            code_mapping = any(key.startswith('$x') and section == symbol['section']
                and value == symbol['value'] for key, section, value in mappings)
            if not data_mapping or not code_mapping:
                raise ValueError('Missing AArch64 data/code boundary for KCFI prefix: ' + name)
        section = headers[symbol['section']]
        type_id = struct.unpack_from('<I', data, section[4] + symbol['value'] - 4)[0]
        if not type_id:
            raise ValueError('Invalid zero KCFI callback type')
        result[name] = hex(type_id)
    if result['board_sensor_temp_show'] != result['board_sensor_charge_temp_show']:
        raise ValueError('Sysfs callbacks have conflicting KCFI types')
    return {'callback_type_ids': result, 'callback_prefixes_verified': True,
            'limit': 'Compiler-generated type prefixes are present. Live kernel type agreement and runtime callback behavior remain separate evidence.'}
