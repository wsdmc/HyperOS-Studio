#!/usr/bin/env python3
"""Mute one confirmed malformed Oplus Spatializer log using current ELF semantics.

No offsets, file digests, old library replacement, or additional Python packages
are used. Exported function bounds, literal ADRP/ADD references, argument setup,
and the log import relocation bind the one instruction selected for mutation.
"""
from __future__ import annotations
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import struct
import tempfile

SYMBOL = '_ZN4aidl7android8hardware5audio6effect10EffectImpl12getParameterERKNS3_9Parameter2IdEPS5_'
FORMAT = b'%s getEffectNameWithVersion() = %s, id = %s, param = %s'
TAG = b'AHAL_EffectImpl'
METHOD = b'getParameter'
NOP = bytes.fromhex('1f2003d5')
ID_STRING = '_ZNK4aidl7android8hardware5audio6effect9Parameter2Id8toStringEv'
PARAM_STRING = '_ZNK4aidl7android8hardware5audio6effect9Parameter8toStringEv'

class Unsupported(ValueError):
    pass

def one(values, description):
    values = list(dict.fromkeys(values))
    if len(values) != 1:
        raise Unsupported(f'{description}: expected one, got {len(values)}')
    return values[0]

@dataclass
class Image:
    data: bytes

    def unpack(self, fmt, offset):
        size = struct.calcsize(fmt)
        if offset < 0 or offset + size > len(self.data):
            raise Unsupported('Truncated ELF structure')
        return struct.unpack_from(fmt, self.data, offset)

    def __post_init__(self):
        header = self.unpack('<16sHHIQQQIHHHHHH', 0)
        if header[0][:7] != b'\x7fELF\x02\x01\x01' or header[1:3] != (3, 183):
            raise Unsupported('Expected ELF64 little-endian AArch64 shared library')
        _, _, _, _, _, phoff, shoff, _, ehsize, phsize, phnum, shsize, shnum, _ = header
        if (ehsize, phsize, shsize) != (64, 56, 64) or not phnum or not shnum:
            raise Unsupported('Unsupported ELF header layout')
        self.loads = []
        for index in range(phnum):
            kind, flags, offset, address, _, size, memory_size, _ = self.unpack('<IIQQQQQQ', phoff + index * phsize)
            if kind != 1:
                continue
            if size > memory_size or offset + size > len(self.data):
                raise Unsupported('Invalid LOAD bounds')
            self.loads.append((offset, address, size, flags))
        self.sections = [self.unpack('<IIQQQQIIQQ', shoff + index * shsize) for index in range(shnum)]
        self.symbols = []
        self.symbol_tables = {}
        for index, section in enumerate(self.sections):
            if section[1] not in (2, 11):
                continue
            raw = self.section_data(index)
            strings = self.section_data(section[6])
            if section[9] != 24 or len(raw) % 24:
                raise Unsupported('Invalid symbol table')
            table = []
            for off in range(0, len(raw), 24):
                name, info, _, shndx, address, size = struct.unpack_from('<IBBHQQ', raw, off)
                end = strings.find(b'\0', name)
                if name >= len(strings) or end < 0:
                    raise Unsupported('Invalid symbol name')
                symbol = (strings[name:end].decode('utf-8'), info, shndx, address, size)
                table.append(symbol)
                self.symbols.append(symbol)
            self.symbol_tables[index] = table
        self.import_gots = {}
        for index, section in enumerate(self.sections):
            if section[1] != 4:
                continue
            raw = self.section_data(index)
            if section[9] != 24 or len(raw) % 24 or section[6] not in self.symbol_tables:
                raise Unsupported('Invalid RELA table')
            symbols = self.symbol_tables[section[6]]
            for off in range(0, len(raw), 24):
                address, info, _ = struct.unpack_from('<QQq', raw, off)
                symbol_index, kind = info >> 32, info & 0xffffffff
                if symbol_index >= len(symbols):
                    raise Unsupported('Invalid relocation symbol')
                if kind == 1026:
                    self.import_gots.setdefault(symbols[symbol_index][0], []).append(address)
        self.log_got = one(self.import_gots.get('__android_log_print', []), 'log PLT relocation')

    def section_data(self, index):
        if index >= len(self.sections):
            raise Unsupported('Invalid linked section')
        section = self.sections[index]
        if section[4] + section[5] > len(self.data):
            raise Unsupported('Truncated section')
        return self.data[section[4]:section[4] + section[5]]

    def offset(self, address, size=4, executable=False):
        return one([off + address - va for off, va, length, flags in self.loads
                    if va <= address and address + size <= va + length and (not executable or flags & 1)],
                   'file-backed virtual address')

    def word(self, address):
        return self.unpack('<I', self.offset(address))[0]

    def string(self, address):
        off = self.offset(address, 1)
        end = self.data.find(b'\0', off, off + 256)
        if end < 0:
            raise Unsupported('Unterminated log literal')
        return self.data[off:end]

def sign(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value

def adrp(word, address):
    if word & 0x9f000000 != 0x90000000:
        raise Unsupported('Expected ADRP')
    displacement = sign(((word >> 5) & 0x7ffff) << 2 | ((word >> 29) & 3), 21) << 12
    return word & 31, (address & ~0xfff) + displacement

def literal(image, address, register):
    reg, page = adrp(image.word(address), address)
    add = image.word(address + 4)
    if reg != register or add & 0xffc00000 != 0x91000000 or add & 31 != register or (add >> 5) & 31 != register:
        raise Unsupported('Unexpected literal argument preparation')
    return image.string(page + ((add >> 10) & 0xfff))

def import_plt(image, address, name):
    image.offset(address, 4, executable=True)
    first = image.word(address)
    base = address + 4 if first == 0xd503245f else address
    image.offset(base, 16, executable=True)
    reg, page = adrp(image.word(base), base)
    load, add, branch = [image.word(base + n) for n in (4, 8, 12)]
    if reg != 16 or load & 0xffc003ff != 0xf9400211 or branch != 0xd61f0220:
        raise Unsupported('Unexpected log PLT trampoline')
    got = page + ((load >> 10) & 0xfff) * 8
    if add & 0xffc003ff != 0x91000210 or page + ((add >> 10) & 0xfff) != got or got != one(image.import_gots.get(name, []), name + ' relocation'):
        raise Unsupported('Call does not resolve to current import: ' + name)

def direct_import(image, address, name):
    word = image.word(address)
    if word & 0xfc000000 != 0x94000000:
        raise Unsupported('Expected direct import call: ' + name)
    import_plt(image, address + (sign(word & 0x3ffffff, 26) << 2), name)

def validate_log_plt(image):
    # Validate the import even for an already-NOP site. Scan only executable
    # mappings; neither the PLT position nor its GOT address is hardcoded.
    # Support both classic 16-byte PLT stubs (adrp x16 at entry_va) and
    # BTI-enabled PLT stubs (bti c 0xd503245f at entry_va, adrp x16 at entry_va + 4).
    matches = []
    for off, va, size, flags in image.loads:
        if not flags & 1:
            continue
        for relative in range((-va) % 4, size - 15, 4):
            if struct.unpack_from('<I', image.data, off + relative + 12)[0] != 0xd61f0220:
                continue
            if struct.unpack_from('<I', image.data, off + relative)[0] == 0xd503245f:
                continue
            try:
                import_plt(image, va + relative, '__android_log_print')
            except Unsupported:
                continue
            adrp_va = va + relative
            if relative >= 4 and struct.unpack_from('<I', image.data, off + relative - 4)[0] == 0xd503245f:
                matches.append((adrp_va - 4, adrp_va))
            else:
                matches.append((adrp_va,))
    return frozenset(one(matches, 'current log PLT trampoline'))

def decode(word):
    # Limited decoder for the proven straight-line setup/cleanup contract.
    # Width, operands and immediates remain checked; no guessed instruction is
    # permitted between the last caller-clobbering call and the malformed log.
    for mask, value, name, scale in ((0xffc00000, 0x39400000, 'ldrb', 1),
                                    (0xffc00000, 0xf9400000, 'ldr', 8)):
        if word & mask == value:
            return name, (word & 31, (word >> 5) & 31), ((word >> 10) & 4095) * scale
    if word & 0xffc00000 == 0x91000000:
        return 'add', (word & 31, (word >> 5) & 31), (word >> 10) & 4095
    if word & 0xffe0ffe0 == 0xaa0003e0:
        return 'mov', (word & 31, (word >> 16) & 31), 0
    if word & 0xfffffc00 == 0xb2400000:
        return 'orr-one', (word & 31, (word >> 5) & 31), 1
    if word & 0xfffffc1f == 0x7200001f:
        return 'tst-one', ((word >> 5) & 31,), 1
    if word & 0xffe0fc00 == 0x9a800000:
        return 'csel-eq', (word & 31, (word >> 5) & 31, (word >> 16) & 31), 0
    raise Unsupported('Unknown instruction in log argument/cleanup contract')

def validate_arguments_cleanup(image, call):
    register_map, reverse_map, stack_map, reverse_stack = {}, {}, {}, {}
    def bind(expected, actual):
        # x0..x8 have fixed ABI roles, x29..x31 are frame/link/SP. Temporary
        # allocation may move only within non-ABI temporary registers.
        if expected <= 8 or expected >= 29:
            return expected == actual
        if actual <= 8 or actual >= 29:
            return False
        if expected not in register_map:
            if actual in reverse_map:
                return False
            register_map[expected], reverse_map[actual] = actual, expected
        return register_map[expected] == actual
    def instruction(relative, kind, registers, immediate=0):
        name, actual_regs, actual_imm = decode(image.word(call + relative))
        if name != kind or len(actual_regs) != len(registers) or not all(bind(e, a) for e, a in zip(registers, actual_regs)):
            raise Unsupported('Log argument or cleanup register flow changed')
        if kind in ('ldr', 'ldrb', 'add') and registers[1] == 31:
            if immediate not in stack_map:
                if actual_imm in reverse_stack:
                    raise Unsupported('String stack objects alias')
                stack_map[immediate], reverse_stack[actual_imm] = actual_imm, immediate
            if stack_map[immediate] != actual_imm:
                raise Unsupported('String stack object flow changed')
        elif actual_imm != immediate:
            raise Unsupported('Log argument immediate changed')
    setup = (
        (-100, 'add', (8,31),32), (-96,'mov',(0,23),0),
        (-88,'ldrb',(23,31),32), (-84,'ldr',(24,31),48),
        (-80,'add',(8,31),8), (-76,'mov',(0,22),0), (-72,'add',(22,31),8),
        (-64,'ldrb',(9,31),8), (-60,'add',(8,31),32), (-56,'ldr',(10,31),24),
        (-52,'orr-one',(8,8),1), (-48,'tst-one',(23,),1),
        (-44,'csel-eq',(4,8,24),0), (-40,'orr-one',(8,22),1),
        (-36,'tst-one',(9,),1), (-32,'csel-eq',(5,8,10),0),
        (4,'ldrb',(8,31),8), (12,'ldr',(0,31),24),
        (20,'ldrb',(8,31),32), (28,'ldr',(0,31),48),
    )
    for spec in setup:
        instruction(*spec)
    if stack_map[24] != stack_map[8] + 16 or stack_map[48] != stack_map[32] + 16 or abs(stack_map[32] - stack_map[8]) < 24:
        raise Unsupported('Unsupported std::string object layout')
    direct_import(image, call - 92, ID_STRING)
    direct_import(image, call - 68, PARAM_STRING)
    for relative, target in ((8,20), (24,36)):
        word = image.word(call + relative)
        if word & 0xfff8001f != 0x36000008 or sign((word >> 5) & 0x3fff, 14) * 4 != target - relative:
            raise Unsupported('String cleanup branch changed')
    direct_import(image, call + 16, '_ZdlPv')
    direct_import(image, call + 32, '_ZdlPv')
    # Both no-delete paths converge on this zero-argument call. It overwrites
    # x0 before any later use, proving the removed log return value is dead.
    direct_import(image, call + 36, 'AStatus_newOk')

def branch_target(word, address):
    if word & 0xfc000000 == 0x14000000:
        return address + sign(word & 0x3ffffff, 26) * 4
    if word & 0xff000010 == 0x54000000 or word & 0x7e000000 == 0x34000000:
        return address + sign((word >> 5) & 0x7ffff, 19) * 4
    if word & 0x7e000000 == 0x36000000:
        return address + sign((word >> 5) & 0x3fff, 14) * 4
    return None

def inspect(data):
    image = Image(data)
    name, _, _, address, size = one([s for s in image.symbols if s[0] == SYMBOL and s[1] & 15 == 2 and s[2]],
                                     'getParameter function')
    if not size or size > 65536 or address % 4 or size % 4:
        raise Unsupported('Unsupported function extent')
    image.offset(address, size, executable=True)
    matches = []
    log_target = validate_log_plt(image)
    for call in range(address + 100, address + size - 36, 4):
        try:
            if literal(image, call - 20, 2) != FORMAT:
                continue
        except Unsupported:
            continue
        if literal(image, call - 28, 1) != TAG or literal(image, call - 12, 3) != METHOD:
            raise Unsupported('Matched format has unexpected tag or method')
        if image.word(call - 4) != 0x52800040:
            raise Unsupported('Expected verbose log severity')
        validate_arguments_cleanup(image, call)
        for instruction in range(address, address + size, 4):
            destination = branch_target(image.word(instruction), instruction)
            if destination is not None and call - 100 < destination <= call + 36:
                if (instruction, destination) not in ((call + 8, call + 20), (call + 24, call + 36)):
                    raise Unsupported('Unexpected branch into log setup or cleanup')
        word = image.word(call)
        if word == int.from_bytes(NOP, 'little'):
            state, original = 'patched', None
        elif word & 0xfc000000 == 0x94000000:
            destination = call + (sign(word & 0x3ffffff, 26) << 2)
            if destination not in log_target:
                raise Unsupported('Matched BL does not call current log import')
            state, original = 'original', data[image.offset(call):image.offset(call) + 4].hex()
        else:
            raise Unsupported('Matched site is neither validated log BL nor NOP')
        matches.append((call, image.offset(call, executable=True), state, original))
    call, offset, state, original = one(matches, 'malformed log site')
    return {'state': state, 'function': name, 'function_address': hex(address),
            'call_address': hex(call), 'file_offset': offset, 'original_instruction': original,
            'replacement_instruction': NOP.hex(), 'format': FORMAT.decode(),
            'expected_string_arguments': 4, 'prepared_string_arguments': 3,
            'only_log_call_changed': True, 'runtime_verified': False}

def safe_path(path, *, existing=False):
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        try:
            attributes = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(attributes.st_mode) or getattr(attributes, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
            raise Unsupported('Symlink/reparse path component is unsupported: ' + str(part))
    if path.exists():
        attributes = path.stat()
        if not stat.S_ISREG(attributes.st_mode) or attributes.st_nlink != 1:
            raise Unsupported('Expected an unaliased regular file: ' + str(path))
    elif existing:
        raise Unsupported('Input file is missing: ' + str(path))
    return path

def aliases(left, right):
    if left is None or right is None:
        return False
    return left == right or (left.exists() and right.exists() and os.path.samefile(left, right))

def validate_metadata(contexts, fsconfig):
    expected = '/odm/lib64/soundfx/libOplusSpatializerAidl_DKY.so'
    for path, key, kind in ((contexts, expected, 'contexts'), (fsconfig, expected[1:], 'fsconfig')):
        path = safe_path(path, existing=True)
        entries = []
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            fields = line.split()
            if fields[0].replace('\\', '') == key:
                entries.append(fields)
        entry = one((tuple(e) for e in entries), 'spatializer ' + kind + ' entry')
        if len(entries) != 1:
            raise Unsupported('Duplicate spatializer metadata entry')
        if kind == 'contexts':
            if len(entry) != 2 or entry[1] not in ('u:object_r:vendor_file:s0', 'u:object_r:vendor_lib_file:s0'):
                raise Unsupported('Unexpected ODM spatializer file context')
        elif (len(entry) not in (4, 5) or entry[1:3] != ('0', '0')
              or entry[3] not in ('0644', '644')
              or (len(entry) == 5 and not re.fullmatch(r'capabilities=(?:0|0x0+)', entry[4]))):
            raise Unsupported('Expected spatializer fsconfig 0 0 0644')

def atomic_write(path, data, mode, original_stat=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.' + path.name + '.', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, stat.S_IMODE(mode))
        if original_stat is not None and hasattr(os, 'chown'):
            os.chown(temporary, original_stat.st_uid, original_stat.st_gid)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--in-place', action='store_true')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--contexts', type=Path)
    parser.add_argument('--fsconfig', type=Path)
    parser.add_argument('--expected', choices=('original', 'patched'))
    parser.add_argument('--state-only', action='store_true')
    args = parser.parse_args()
    try:
        if args.output and args.in_place:
            raise Unsupported('Expected regular input and exactly one output mode')
        args.file = safe_path(args.file, existing=True)
        if args.output:
            args.output = safe_path(args.output)
            if aliases(args.output, args.file):
                raise Unsupported('Use --in-place to modify the input')
        if args.report:
            args.report = safe_path(args.report)
            if aliases(args.report, args.file) or aliases(args.report, args.output):
                raise Unsupported('Report must not alias input or output library')
        if bool(args.contexts) != bool(args.fsconfig):
            raise Unsupported('Provide both contexts and fsconfig')
        if args.contexts:
            validate_metadata(args.contexts, args.fsconfig)
            if args.report and (aliases(args.report, safe_path(args.contexts, existing=True)) or aliases(args.report, safe_path(args.fsconfig, existing=True))):
                raise Unsupported('Report must not alias partition metadata')
        data = args.file.read_bytes()
        report = inspect(data)
        if args.expected and report['state'] != args.expected:
            raise Unsupported('Expected state ' + args.expected)
        output = args.file if args.in_place else args.output
        if output is not None:
            updated = bytearray(data)
            offset = report['file_offset']
            updated[offset:offset + 4] = NOP
            updated = bytes(updated)
            if inspect(updated)['state'] != 'patched':
                raise Unsupported('Patched-site verification failed')
            if data[:offset] != updated[:offset] or data[offset + 4:] != updated[offset + 4:]:
                raise Unsupported('Unexpected non-site mutation')
            if not (output == args.file and updated == data):
                attributes = args.file.stat()
                atomic_write(output, updated, attributes.st_mode, attributes if output == args.file else None)
            report['output'] = str(output)
            report['changed'] = updated != data
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(report['state'] if args.state_only else json.dumps(report, ensure_ascii=False))
    except (OSError, ValueError, struct.error) as error:
        print('Spatializer log patch rejected: ' + str(error), file=__import__('sys').stderr)
        return 1
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
