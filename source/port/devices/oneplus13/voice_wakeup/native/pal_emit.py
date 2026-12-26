"""Minimal AArch64 encoder and safe, file-backed RX tail placement."""
from __future__ import annotations

import struct

from pal_elf import require


def word(value):
    return struct.pack('<I', value)


def number(register):
    require(register.startswith('r') and register[1:].isdigit(), 'invalid register')
    result = int(register[1:])
    require(0 <= result <= 30, 'register number outside general-purpose range')
    return result


def branch(address, target):
    delta = target - address
    require(delta % 4 == 0 and -(1 << 27) <= delta < (1 << 27),
            'direct branch exceeds AArch64 imm26 reach')
    return word(0x14000000 | ((delta >> 2) & 0x3ffffff))


def conditional(address, target, condition):
    delta = target - address
    require(delta % 4 == 0 and -(1 << 20) <= delta < (1 << 20), 'conditional branch out of range')
    return word(0x54000000 | (((delta >> 2) & 0x7ffff) << 5) | condition)


def cbz(address, target, register, width):
    delta = target - address
    require(delta % 4 == 0 and -(1 << 20) <= delta < (1 << 20), 'CBZ branch out of range')
    return word((0xb4000000 if width == 64 else 0x34000000)
                | (((delta >> 2) & 0x7ffff) << 5) | register)


def memory(register, base, offset, width, store=False):
    scale = width // 8
    require(width in (32, 64), 'unsupported guard memory width')
    if offset >= 0 and offset % scale == 0 and offset // scale < 4096:
        opcode = (0xf9000000 if width == 64 else 0xb9000000) if store else (
            0xf9400000 if width == 64 else 0xb9400000)
        return word(opcode | ((offset // scale) << 10) | (base << 5) | register)
    require(-256 <= offset < 256, 'guard memory offset requires an unsupported address expansion')
    opcode = (0xf8000000 if width == 64 else 0xb8000000) if store else (
        0xf8400000 if width == 64 else 0xb8400000)
    return word(opcode | ((offset & 511) << 12) | (base << 5) | register)


def guard(evidence, cave):
    submit, failure = evidence['submit'], evidence['error_tail']
    a, b = map(number, submit['scratch_registers'])
    base = number(submit['session_register'])
    payload = submit['payload_offset'] - submit['session_bias']
    size = submit['size_offset'] - submit['session_bias']
    code, labels, fixups = [], {}, []

    def emit(value):
        require(len(value) == 4, 'guard instruction width mismatch')
        code.append(value)

    def jump(kind, label, *args):
        fixups.append((len(code), kind, label, args))
        emit(bytes(4))

    jump('cbz', 'resume', 0, 32)
    emit(memory(a, 31, submit['type_sp_offset'], 32))
    emit(word(0x7100001f | (17 << 10) | (a << 5)))  # cmp Wscratch, VOICE_UI ABI
    jump('cond', 'resume', 1)
    emit(word(0x3100001f | (22 << 10)))             # cmn w0, EINVAL
    jump('cond', 'error', 1)
    if size == payload + 8 and payload % 8 == 0 and -512 <= payload <= 504:
        emit(word(0xa9400000 | (((payload // 8) & 127) << 15)
                  | (b << 10) | (base << 5) | a))
    else:
        emit(memory(a, base, payload, 64))
        emit(memory(b, base, size, 64))
    emit(word(0xaa000000 | (b << 16) | (a << 5) | a))  # ORR full uint64 pointer/size
    jump('cbz', 'resume', a, 64)
    labels['error'] = len(code)
    error = failure['error_location']
    if error['kind'] == 'register':
        emit(word(0x2a0003e0 | number(error['register'])))
    else:
        emit(memory(0, 31, error['offset'], 32, store=True))
    emit(branch(cave + len(code) * 4, failure['entry']))
    labels['resume'] = len(code)
    emit(bytes.fromhex(submit['displaced_bytes']))
    emit(branch(cave + len(code) * 4, submit['resume']))
    for index, kind, label, args in fixups:
        address, target = cave + index * 4, cave + labels[label] * 4
        code[index] = conditional(address, target, *args) if kind == 'cond' else cbz(address, target, *args)
    return b''.join(code)


def tail_layout(image, start):
    rx = [s for s in image.loads if s['p_flags'] == 5
          and s['p_vaddr'] <= start < s['p_vaddr'] + s['p_filesz']]
    rx = rx[0] if len(rx) == 1 else None
    require(rx is not None, 'start is not in one read/execute-only segment')
    sections = [s for s in image.elf.iter_sections() if s['sh_flags'] & 2
                and rx['p_vaddr'] <= s['sh_addr'] < rx['p_vaddr'] + rx['p_memsz']]
    require(sections and all(s['sh_addr'] + s['sh_size'] <= rx['p_vaddr'] + rx['p_memsz']
                            for s in sections), 'executable section/segment extent mismatch')
    cave = max(int(s['sh_addr'] + s['sh_size']) for s in sections)
    require(cave % 4 == 0, 'RX tail is not instruction aligned')
    offset = int(rx['p_offset'] + cave - rx['p_vaddr'])
    original_size = cave - int(rx['p_vaddr'])
    require(rx['p_filesz'] == rx['p_memsz'] and rx['p_filesz'] >= original_size,
            'RX tail has an unsupported file/memory layout')
    ph_index = next(i for i, s in enumerate(image.segments) if s is rx)
    ph_sizes = int(image.elf['e_phoff'] + ph_index * image.elf['e_phentsize'] + 32)
    return {'va': cave, 'offset': offset, 'original_size': original_size,
            'mapped_extra': int(rx['p_filesz']) - original_size,
            'ph_sizes_offset': ph_sizes, 'segment_index': ph_index,
            'segment_va': int(rx['p_vaddr']), 'segment_offset': int(rx['p_offset'])}


def check_tail_space(image, layout, size):
    cave, offset = layout['va'], layout['offset']
    require(size > 0 and size % 4 == 0 and offset + size <= len(image.data),
            'RX guard has no available file bytes')
    own = image.segments[layout['segment_index']]
    for seg in image.loads:
        if seg is own:
            continue
        require(not (seg['p_offset'] < offset + size and offset < seg['p_offset'] + seg['p_filesz']),
                'RX guard overlaps another file-backed segment')
        require(not (seg['p_vaddr'] < cave + size and cave < seg['p_vaddr'] + seg['p_memsz']),
                'RX guard overlaps another mapped segment')
        # Preserve page permissions for the 4K and 16K Android loader layouts.
        for page in (4096, 16384):
            left = cave // page * page
            right = (cave + size + page - 1) // page * page
            begin = seg['p_vaddr'] // page * page
            end = (seg['p_vaddr'] + seg['p_memsz'] + page - 1) // page * page
            require(not (left < end and begin < right) or seg['p_flags'] == 5,
                    'guard would share an RX page with another permission class')
    for section in image.elf.iter_sections():
        if section['sh_type'] == 'SHT_NOBITS' or not section['sh_size']:
            continue
        require(not (section['sh_offset'] < offset + size
                     and offset < section['sh_offset'] + section['sh_size']),
                'guard overlaps an existing ELF file section')
    for begin, length in ((0, int(image.elf['e_ehsize'])),
                          (int(image.elf['e_phoff']), int(image.elf['e_phentsize'] * image.elf['e_phnum'])),
                          (int(image.elf['e_shoff']), int(image.elf['e_shentsize'] * image.elf['e_shnum']))):
        require(not (begin < offset + size and offset < begin + length), 'guard overlaps ELF headers')
    require(not any(cave - 7 <= r['offset'] < cave + size for r in image.relocations),
            'guard overlaps a relocation target')
    require(not any(cave <= int(s['st_value']) < cave + size for s in image.symbols.values()),
            'guard overlaps a defined ELF symbol')
