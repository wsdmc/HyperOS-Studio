"""ELF and AArch64 call-target decoding for the portable PAL patcher.

All addresses are obtained from the input ELF. Disassembler PLT labels are not
used: an imported call is named only by its actual GOT relocation.
"""
from __future__ import annotations

import io
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.elf.elffile import ELFFile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sleb(data, pos):
    value = shift = 0
    while True:
        require(pos < len(data) and shift < 70, 'malformed SLEB128')
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        shift += 7
        if not byte & 128:
            return (value - (1 << shift) if byte & 64 else value), pos


def packed_rela(data):
    require(data[:4] == b'APS2', 'unknown Android relocation encoding')
    count, pos = sleb(data, 4)
    offset, pos = sleb(data, pos)
    require(0 <= count <= len(data) * 128, 'invalid APS2 relocation count')
    emitted = addend = 0
    while emitted < count:
        size, pos = sleb(data, pos)
        flags, pos = sleb(data, pos)
        require(size > 0 and emitted + size <= count and not flags & ~15,
                'invalid APS2 group')
        delta = info = grouped_addend = 0
        if flags & 2:
            delta, pos = sleb(data, pos)
        if flags & 1:
            info, pos = sleb(data, pos)
        if flags & 8 and flags & 4:
            grouped_addend, pos = sleb(data, pos)
        if not flags & 8:
            require(not flags & 4, 'APS2 addend flag mismatch')
            addend = 0
        for _ in range(size):
            if not flags & 2:
                delta, pos = sleb(data, pos)
            offset += delta
            if not flags & 1:
                info, pos = sleb(data, pos)
            if flags & 8:
                if flags & 4:
                    addend += grouped_addend
                else:
                    step, pos = sleb(data, pos)
                    addend += step
            yield offset, info, addend
        emitted += size
    require(pos == len(data), 'trailing APS2 data')


def relocations(elf):
    for section in elf.iter_sections():
        kind = section['sh_type']
        if kind == 'SHT_RELA':
            entries = ((int(r['r_offset']), int(r['r_info']), int(r['r_addend']))
                       for r in section.iter_relocations())
        elif kind == 0x60000002:
            entries = packed_rela(section.data())
        elif section.name == '.relr.dyn' or kind == 'SHT_RELR':
            cursor = 0
            raw = section.data()
            require(len(raw) % 8 == 0, 'unaligned RELR')
            for (entry,) in struct.iter_unpack('<Q', raw):
                if entry & 1:
                    for bit in range(1, 64):
                        if entry & (1 << bit):
                            yield {'offset': cursor + (bit - 1) * 8,
                                   'type': 1027, 'symbol': '', 'encoding': 'RELR'}
                    cursor += 63 * 8
                else:
                    cursor = entry + 8
                    yield {'offset': entry, 'type': 1027,
                           'symbol': '', 'encoding': 'RELR'}
            continue
        else:
            continue
        symbols = elf.get_section(int(section['sh_link']))
        require(hasattr(symbols, 'get_symbol'), 'relocation symbol table missing')
        for offset, info, addend in entries:
            symbol = symbols.get_symbol(info >> 32)
            yield {'offset': offset, 'type': info & 0xffffffff,
                   'symbol': symbol.name, 'value': int(symbol['st_value']),
                   'defined': symbol['st_shndx'] != 'SHN_UNDEF',
                   'addend': addend, 'encoding': section.name}


class Image:
    def __init__(self, data: bytes):
        self.data = data
        self.elf = elf = ELFFile(io.BytesIO(data))
        require(elf.elfclass == 64 and elf.little_endian
                and elf['e_machine'] == 'EM_AARCH64'
                and elf['e_type'] == 'ET_DYN',
                'requires a little-endian ELF64 AArch64 shared library')
        require(elf['e_phentsize'] == 56, 'unexpected ELF64 program header size')
        self.segments = list(elf.iter_segments())
        self.loads = [s for s in self.segments if s['p_type'] == 'PT_LOAD']
        for seg in self.loads:
            alignment = int(seg['p_align'])
            require(alignment in (0, 1) or alignment & (alignment - 1) == 0,
                    'load segment alignment is not a power of two')
            require(alignment <= 1 or seg['p_offset'] % alignment == seg['p_vaddr'] % alignment,
                    'load segment file and virtual alignment disagree')
            require(seg['p_vaddr'] + seg['p_memsz'] <= 1 << 64,
                    'load segment virtual extent overflows ELF64')
            require(seg['p_filesz'] <= seg['p_memsz']
                    and seg['p_offset'] + seg['p_filesz'] <= len(data),
                    'invalid file-backed segment extent')
        self.cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.cs.detail = True
        self.symbols = {}
        self.names_at = {}
        for section in elf.iter_sections():
            if section['sh_type'] not in ('SHT_DYNSYM', 'SHT_SYMTAB'):
                continue
            for symbol in section.iter_symbols():
                if not symbol.name or symbol['st_shndx'] == 'SHN_UNDEF':
                    continue
                if symbol.name in self.symbols:
                    previous = self.symbols[symbol.name]
                    require(previous['st_value'] == symbol['st_value']
                            and previous['st_info']['type'] == symbol['st_info']['type']
                            and previous['st_size'] == symbol['st_size'],
                            'conflicting symbol: ' + symbol.name)
                self.symbols[symbol.name] = symbol
                if symbol['st_info']['type'] == 'STT_FUNC':
                    self.names_at.setdefault(int(symbol['st_value']), set()).add(symbol.name)
        self.relocations = list(relocations(elf))
        self.reloc_at = {}
        for row in self.relocations:
            self.reloc_at.setdefault(row['offset'], []).append(row)
        self.plt_sections = [s for s in elf.iter_sections()
                             if s.name in ('.plt', '.plt.sec', '.iplt')]
        self.fdes = {}
        if elf.get_section_by_name('.eh_frame') is not None:
            for item in elf.get_dwarf_info().EH_CFI_entries():
                if hasattr(item, 'header') and 'initial_location' in item.header:
                    start, size = int(item['initial_location']), int(item['address_range'])
                    require(start not in self.fdes or self.fdes[start] == size,
                            'ambiguous EH frame function extent')
                    self.fdes[start] = size
        self.call_cache = {}
        self.used_functions = {}
        self.used_calls = {}

    def offset(self, address, size=4):
        require(isinstance(address, int) and isinstance(size, int) and size > 0
                and 0 <= address < address + size <= 1 << 64, 'invalid virtual extent')
        matches = [s for s in self.loads if s['p_vaddr'] <= address
                   and address + size <= s['p_vaddr'] + s['p_filesz']]
        require(len(matches) == 1, f'unmapped or ambiguous VA {address:#x}+{size}')
        seg = matches[0]
        return int(seg['p_offset'] + address - seg['p_vaddr'])

    def read(self, address, size):
        offset = self.offset(address, size)
        return self.data[offset:offset + size]

    def executable(self, address, size):
        offset = self.offset(address, size)
        overlaps = [s for s in self.loads if s['p_vaddr'] < address + size
                    and address < s['p_vaddr'] + s['p_memsz']]
        require(len(overlaps) == 1 and overlaps[0]['p_flags'] == 5,
                f'instruction extent is not exclusively RX at {address:#x}')
        require(not any(s is not overlaps[0] and s['p_offset'] < offset + size
                        and offset < s['p_offset'] + s['p_filesz'] for s in self.loads),
                'instruction bytes have another load mapping')

    def disasm(self, address, size):
        require(address % 4 == 0 and size > 0 and size % 4 == 0,
                'invalid AArch64 instruction extent')
        self.executable(address, size)
        insns = list(self.cs.disasm(self.read(address, size), address))
        require(sum(i.size for i in insns) == size and all(i.size == 4 for i in insns),
                f'incomplete instruction decoding at {address:#x}')
        return insns

    def one(self, address):
        return self.disasm(address, 4)[0]

    def symbol(self, name):
        require(name in self.symbols, 'required ELF symbol missing: ' + name)
        return self.symbols[name]

    def function(self, name):
        symbol = self.symbol(name)
        require(symbol['st_info']['type'] == 'STT_FUNC', 'required symbol is not a function: ' + name)
        exported = current = int(symbol['st_value'])
        thunks = []
        seen = set()
        for _ in range(8):
            require(current not in seen, 'cyclic function thunk: ' + name)
            seen.add(current)
            first = self.one(current)
            branch = self.one(current + 4) if first.mnemonic in ('bti', 'nop') else first
            if branch.mnemonic == 'b' and branch.operands[0].type == ARM64_OP_IMM:
                target = int(branch.operands[0].imm)
                require(target != current and target % 4 == 0, 'invalid function thunk')
                thunks.append((current, branch.address + 4 - current))
                current = target
                continue
            break
        else:
            raise ValueError('too many function thunks: ' + name)
        size = self.fdes.get(current)
        if size is not None and current == exported and int(symbol['st_size']):
            require(int(symbol['st_size']) == size,
                    'ELF symbol and EH frame implementation extents disagree: ' + name)
        if size is None and current == exported:
            size = int(symbol['st_size'])
        require(size is not None and 4 <= size <= 1024 * 1024,
                'cannot establish implementation extent: ' + name)
        require(not any(start != current and start < current + size and current < start + length
                        for start, length in self.fdes.items()),
                'overlapping EH frame function extents: ' + name)
        code = self.disasm(current, size)
        self.used_functions[name] = {'symbol': name, 'export_va': exported,
                                     'body_va': current, 'size': size,
                                     'bounds': 'eh_frame' if current in self.fdes else 'symbol',
                                     'thunks': thunks}
        return code

    def resolve(self, target):
        if target in self.call_cache:
            return self.call_cache[target]
        row = {'target': target, 'name': None, 'kind': 'local'}
        self.executable(target, 4)
        plt = [s for s in self.plt_sections if s['sh_addr'] <= target < s['sh_addr'] + s['sh_size']]
        require(len(plt) <= 1, 'overlapping PLT section bounds')
        if plt:
            # Symbol identity is read from the GOT relocation after evaluating
            # ADRP/ADD/LDR, including optional BTI. No PLT ordinal assumptions.
            registers = {}  # Each register has exactly one address/GOT provenance.

            def xregister(ins, op):
                require(op.type == ARM64_OP_REG, 'PLT operand is not a register')
                name = ins.reg_name(op.reg)
                require(name in ('fp', 'lr') or name.startswith('x') and name[1:].isdigit()
                        and 0 <= int(name[1:]) <= 30, 'PLT requires 64-bit general registers')
                require(not op.ext and not op.shift.value, 'modified PLT register operand')
                return op.reg

            complete = False
            for index in range(8):
                pc = target + index * 4
                require(pc + 4 <= plt[0]['sh_addr'] + plt[0]['sh_size'],
                        'PLT stub leaves its section')
                ins = self.one(pc)
                ops = ins.operands
                if ins.mnemonic in ('bti', 'nop'):
                    continue
                if ins.mnemonic in ('adrp', 'adr') and len(ops) == 2 and ops[1].type == ARM64_OP_IMM:
                    destination = xregister(ins, ops[0])
                    require(not ops[1].ext and not ops[1].shift.value, 'modified PLT address immediate')
                    registers[destination] = ('address', int(ops[1].imm))
                elif ins.mnemonic == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
                    destination, source = xregister(ins, ops[0]), xregister(ins, ops[1])
                    value = registers.get(source)
                    require(value is not None and value[0] == 'address', 'unresolved PLT ADD source')
                    require(not ops[2].ext and ops[2].shift.type in (0, 1)
                            and ops[2].shift.value in (0, 12), 'unsupported PLT immediate shift')
                    delta = int(ops[2].imm) << ops[2].shift.value
                    registers[destination] = ('address', (value[1] + delta) & ((1 << 64) - 1))
                elif ins.mnemonic == 'ldr' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
                    destination = xregister(ins, ops[0])
                    mem = ops[1].mem
                    value = registers.get(mem.base)
                    require(not mem.index and value is not None and value[0] == 'address'
                            and not ins.writeback and not ops[1].ext and not ops[1].shift.value,
                            'unsupported PLT load address')
                    got = (value[1] + int(mem.disp)) & ((1 << 64) - 1)
                    require(got % 8 == 0, 'unaligned PLT GOT pointer')
                    self.offset(got, 8)
                    registers[destination] = ('got', got)
                elif ins.mnemonic == 'br' and len(ops) == 1:
                    value = registers.get(xregister(ins, ops[0]))
                    require(value is not None and value[0] == 'got', 'PLT branch has no resolved GOT load')
                    got = value[1]
                    hits = self.reloc_at.get(got, [])
                    require(len(hits) == 1 and hits[0].get('symbol')
                            and hits[0]['type'] in (257, 1025, 1026)
                            and hits[0].get('addend') == 0,
                            'ambiguous, offset or unsupported PLT/GOT relocation')
                    row.update(name=hits[0]['symbol'], kind='plt', got=got,
                               relocation=hits[0], stub_size=(index + 1) * 4)
                    complete = True
                    break
                else:
                    raise ValueError(f'unsupported PLT instruction at {ins.address:#x}')
            require(complete, f'unresolved PLT target {target:#x}')
        elif target in self.names_at:
            names = sorted(self.names_at[target])
            require(len(names) == 1, f'ambiguous direct call symbol at {target:#x}: {names}')
            row.update(name=names[0], kind='symbol')
        self.call_cache[target] = row
        return row

    def call(self, ins):
        if ins.mnemonic == 'bl' and ins.operands[0].type == ARM64_OP_IMM:
            row = dict(self.resolve(int(ins.operands[0].imm)))
        else:
            row = {'name': None, 'kind': 'indirect'}
        row['instruction'] = ins.address
        self.used_calls[ins.address] = row
        return row
