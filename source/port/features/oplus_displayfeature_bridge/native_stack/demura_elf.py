"""Resolve current ARM/arm64 ELF strings, their readers and calls without running the library."""
import io
import lzma
import struct

from capstone import Cs, CS_ARCH_ARM, CS_ARCH_ARM64, CS_MODE_ARM, CS_MODE_THUMB
from elftools.elf.elffile import ELFFile


def need(test, message):
    if not test:
        raise ValueError(message)


def one(items, label):
    items = list(items)
    need(len(items) == 1, 'Missing/ambiguous ' + label)
    return items[0]


def sign(value, bits):
    return (value ^ (1 << (bits - 1))) - (1 << (bits - 1))


class Image:
    def __init__(self, raw, bits, soname):
        self.raw, self.bits = raw, bits
        elf = self.elf = ELFFile(io.BytesIO(raw))
        need(elf.elfclass == bits and elf.little_endian and elf['e_type'] == 'ET_DYN' and
             elf['e_machine'] == {32:'EM_ARM', 64:'EM_AARCH64'}[bits], 'Unexpected ABI for ' + soname)
        names = [t.soname for t in elf.get_section_by_name('.dynamic').iter_tags('DT_SONAME')]
        need(names == [soname], 'Unexpected SONAME for ' + soname)
        self.loads = list(elf.iter_segments(type='PT_LOAD'))
        self.ro = elf.get_section_by_name('.rodata')
        need(self.ro is not None and self.ro['sh_type'] == 'SHT_PROGBITS' and
             self.ro['sh_flags'] & 7 == 2, 'Expected allocated read-only .rodata')
        dyn = elf.get_section_by_name('.dynsym')
        self.symbols, self.names = {}, {}
        debug = elf.get_section_by_name('.gnu_debugdata')
        tabs = [dyn]
        if debug is not None:
            # Minidebug provides local snprintf/ifstream/set_panel_name bodies on current stock.
            decoder = lzma.LZMADecompressor(memlimit=64 << 20)
            data = decoder.decompress(debug.data(), max_length=(16 << 20) + 1)
            need(decoder.eof and len(data) <= 16 << 20, 'Unsupported or oversized ELF mini-debug data')
            tabs.append(ELFFile(io.BytesIO(data)).get_section_by_name('.symtab'))
        for tab in tabs:
            if tab is None:
                continue
            for s in tab.iter_symbols():
                if s['st_info']['type'] != 'STT_FUNC' or not s['st_size'] or not s['st_value']:
                    continue
                pc = s['st_value']
                val = (pc, s['st_size'])
                self.symbols.setdefault(s.name, set()).add(val)
                self.names.setdefault(pc & ~1, set()).add(s.name)
        self.got = {}
        rel = elf.get_section_by_name('.rela.plt' if bits == 64 else '.rel.plt')
        for entry in rel.iter_relocations():
            self.got[entry['r_offset']] = dyn.get_symbol(entry['r_info_sym']).name
        self.plt = elf.get_section_by_name('.plt')
        self.cs = Cs(CS_ARCH_ARM64 if bits == 64 else CS_ARCH_ARM, CS_MODE_ARM if bits == 64 else CS_MODE_THUMB)

    def offset(self, addr, size, flags):
        seg = one((s for s in self.loads if s['p_vaddr'] <= addr and
                   addr+size <= s['p_vaddr']+s['p_filesz']), 'file-backed segment for ' + hex(addr))
        need(seg['p_flags'] == flags, 'Unsupported segment permissions at ' + hex(addr))
        off = seg['p_offset'] + addr-seg['p_vaddr']
        need(0 <= off <= len(self.raw)-size, 'File mapping outside image')
        return off

    def words(self, choices, label):
        hits = []
        for word in choices:
            needle = b'\0' + word + b'\0'
            start = self.raw.find(needle)
            if start < 0:
                continue
            need(self.raw.find(needle, start+1) < 0, 'Duplicate bounded literal: ' + label)
            off = start+1
            s = self.ro
            need(s['sh_offset'] <= start and start+len(needle) <= s['sh_offset']+s['sh_size'],
                 'Non-rodata literal: ' + label)
            addr = s['sh_addr']+off-s['sh_offset']
            need(self.offset(addr-1, len(needle), 4) == start, 'Invalid rodata mapping: ' + label)
            hits.append((word, off, addr))
        return one(hits, label)

    def proc(self, name):
        ptr, size = one(self.symbols.get(name, ()), 'function ' + name)
        pc = ptr & ~1
        need((self.bits == 64 and pc % 4 == 0 and ptr == pc) or
             (self.bits == 32 and ptr % 2 == 1), 'Unsupported instruction mode: ' + name)
        off = self.offset(pc, size, 5)
        return list(self.cs.disasm_lite(self.raw[off:off+size], pc))

    def named_call(self, target):
        # Decode the actual PLT GOT slot; 16- and 24-byte AArch64 entries coexist across these files.
        if not (self.plt['sh_addr'] <= target < self.plt['sh_addr'] + self.plt['sh_size']):
            return self.names.get(target, set())
        p = self.offset(target, 12, 5)
        a, b, c = struct.unpack_from('<III', self.raw, p)
        if self.bits == 64:
            if a & 0x9f00001f != 0x90000010 or b & 0xffc003ff != 0xf9400211:
                return set()
            delta = sign(((a >> 5 & 0x7ffff) << 2) | (a >> 29 & 3), 21)
            slot = (target & ~4095) + (delta << 12) + ((b >> 10 & 4095) << 3)
        else:
            if a & 0xfffff000 != 0xe28fc000 or b & 0xfffff000 != 0xe28cc000 or c & 0xfffff000 != 0xe5bcf000:
                return set()
            def rotated(w):
                n, v = 2*(w >> 8 & 15), w & 255
                return ((v >> n) | (v << ((32-n) % 32))) & 0xffffffff
            slot = (target+8+rotated(a)+rotated(b)+(c & 4095)) & 0xffffffff
        return {self.got[slot]} if slot in self.got else set()

    def calls(self, ins):
        return [(pc, self.named_call(int(op[1:], 0))) for pc, _, mn, op in ins
                if mn in ('bl', 'blx') and op.startswith('#')]

    def reject_data_aliases(self, ranges):
        """Also reject references through an address stored in data, including Android packed addends."""
        width = self.bits // 8
        for seg in self.loads:
            if seg['p_flags'] != 6:
                continue
            data = seg.data()
            fmt = '<Q' if width == 8 else '<I'
            need(not any(value in ranges for value, in struct.iter_unpack(fmt, data[:len(data)//width*width])),
                 'Unexpected writable pointer to a path literal')
        # REL/RELR implicit addends are stored at relocated locations, checked above for RW data.
        # RELA can instead carry the address directly or relative to a defined dynamic symbol.
        elf = self.elf
        dyn = elf.get_section_by_name('.dynsym')
        mask = (1 << self.bits)-1
        def check(info,addend):
            index = info >> (32 if self.bits == 64 else 8)
            need(index < dyn.num_symbols(),'Unsupported relocation symbol')
            base = dyn.get_symbol(index)['st_value'] if index else 0
            need((base+addend)&mask not in ranges, 'Unexpected relocation into a path literal')
        for section in elf.iter_sections():
            if section['sh_type']=='SHT_RELA':
                for entry in section.iter_relocations():
                    check(entry['r_info'],entry['r_addend'])
                continue
            if section['sh_type'] not in (0x60000001,0x60000002):
                continue
            data=section.data()
            need(data.startswith(b'APS2'),'Unknown Android packed relocation encoding')
            index=4
            def sleb():
                nonlocal index
                value=0
                for shift in range(0,70,7):
                    need(index < len(data),'Truncated packed relocation')
                    byte=data[index];index+=1;value|=(byte&127)<<shift
                    if not byte&128:
                        return value-(1<<(shift+7)) if byte&64 else value
                raise ValueError('Invalid packed relocation')
            count,offset,processed,addend=sleb(),sleb(),0,0
            need(0<=count<=2_000_000,'Unsupported packed relocation count')
            while processed<count:
                group,flags=sleb(),sleb()
                need(0<group<=count-processed and 0<=flags<16 and
                     (not flags&4 or flags&8), 'Invalid packed relocation group')
                if flags&2: delta=sleb()
                if flags&1: info=sleb()
                if flags&8 and flags&4: adelta=sleb()
                for _ in range(group):
                    if not flags&2: delta=sleb()
                    offset+=delta
                    if not flags&1: info=sleb()
                    if flags&8:
                        if not flags&4: adelta=sleb()
                        addend+=adelta
                    else:
                        addend=0
                    check(info,addend)
                processed+=group
            need(index==len(data),'Trailing packed relocation bytes')

    def xrefs(self, addresses):
        """Conservative scan over every RX LOAD for the reviewed direct position-independent forms."""
        result = {a:set() for a in addresses}
        pages = {a & ~4095 for a in addresses}
        for seg in self.loads:
            if seg['p_flags'] != 5:
                continue
            data, start = seg.data(), seg['p_vaddr']
            if self.bits == 64:
                words = [n for n, in struct.iter_unpack('<I', data[:len(data)//4*4])]
                for j,w in enumerate(words):
                    kind = w & 0x9f000000
                    if kind not in (0x10000000,0x90000000):
                        continue
                    pc = start+4*j
                    delta = sign(((w >> 5 & 0x7ffff) << 2) | (w >> 29 & 3), 21)
                    if kind == 0x10000000:
                        if pc+delta in result:
                            result[pc+delta].add((pc,w&31))
                        continue
                    page = (pc & ~4095) + (delta << 12)
                    if page not in pages:
                        continue
                    for k,add in enumerate(words[j+1:j+9], 1):
                        if add & 0xffc00000 == 0x91000000 and add >> 5 & 31 == w & 31:
                            a = page + (add >> 10 & 4095)
                            if a in result:
                                result[a].add((pc+4*k,add&31))
                        # The nearest producer of this same base supersedes our ADRP.
                        if add & 0x9f000000 in (0x10000000,0x90000000) and add & 31 == w & 31:
                            break
            else:
                hs = [n for n, in struct.iter_unpack('<H', data[:len(data)//2*2])]
                for j,h in enumerate(hs):
                    # Thumb ADD (high register) Rd, PC; find its PC-relative pool load.
                    if h & 0xff78 != 0x4478:
                        continue
                    reg,pc = (h&7) | ((h>>4)&8),start+2*j
                    for k in range(j-1, max(-1,j-18), -1):
                        first,pp = hs[k],start+2*k
                        if first & 0xf800 == 0x4800 and first >> 8 & 7 == reg:
                            pool = ((pp+4)&~3) + (first&255)*4
                        elif first in (0xf8df,0xf85f) and k+1 < j and hs[k+1] >> 12 == reg:
                            pool = ((pp+4)&~3) + (hs[k+1]&4095)*(1 if first == 0xf8df else -1)
                        else:
                            continue
                        if start <= pool <= start+len(data)-4:
                            delta, = struct.unpack_from('<i',data,pool-start)
                            a=(pc+4+delta) & 0xffffffff
                            if a in result:
                                result[a].add((pc,reg))
                        break
        return result
