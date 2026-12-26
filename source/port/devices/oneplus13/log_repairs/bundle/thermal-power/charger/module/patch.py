"""Current-input ARM64 charger optional-node capability backoff.

No old carrier replay. The only matched path is the proved presentation node;
unknown control flow, multiple selectors, or unsafe layout fail before output.
"""
import argparse
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_REG
from elftools.elf.elffile import ELFFile
from elftools.dwarf.callframe import FDE

TARGET = b"/sys/class/oplus_chg/wireless/max_w_power\0"
MISSING = b"%s: path(%s): not exist\0"
MARKER = b"OP13_CHARGER_BACKOFF_V1\0"
PACIASP = bytes.fromhex("3f2303d5")


def align(n, a=16):
    return (n + a - 1) // a * a


def branch(src, dst):
    delta = dst - src
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError("ARM64 hook branch out of range")
    return struct.pack("<I", 0x14000000 | ((delta // 4) & 0x3ffffff))


class Image:
    def __init__(self, data):
        self.data = data
        self.elf = ELFFile(io.BytesIO(data))
        if self.elf['e_machine'] != 'EM_AARCH64' or self.elf.elfclass != 64 or not self.elf.little_endian:
            raise ValueError("Requires little-endian ELF64 AArch64")
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.md.detail = True
        self.text = self.elf.get_section_by_name('.text')
        if not self.text:
            raise ValueError("No executable text section")
        self.instructions = list(self.md.disasm(self.text.data(), self.text['sh_addr']))
        self.fdes = [(x['initial_location'], x['address_range']) for x in self.elf.get_dwarf_info().EH_CFI_entries() if isinstance(x, FDE)]

    def offset(self, va):
        for seg in self.elf.iter_segments():
            if seg['p_type'] == 'PT_LOAD' and seg['p_vaddr'] <= va < seg['p_vaddr'] + seg['p_filesz']:
                return seg['p_offset'] + va - seg['p_vaddr']
        raise ValueError("Address not file-backed: " + hex(va))

    def string(self, token):
        hits = []
        for sec in self.elf.iter_sections():
            if not sec['sh_flags'] & 2 or sec['sh_type'] == 'SHT_NOBITS' or sec['sh_flags'] & 4:
                continue
            raw, pos = sec.data(), 0
            while (pos := raw.find(token, pos)) >= 0:
                hits.append(sec['sh_addr'] + pos)
                pos += 1
        if len(hits) != 1:
            raise ValueError("Semantic string not unique: " + repr(token))
        return hits[0]

    def function(self, address):
        matches = [(a, n) for a, n in self.fdes if a <= address < a+n]
        if len(matches) != 1:
            raise ValueError("Unwind function not unique: " + hex(address))
        a, n = matches[0]
        return [i for i in self.instructions if a <= i.address < a+n]

    def xrefs(self, address):
        regs, hits = {}, []
        for i in self.instructions:
            o = i.operands
            if i.mnemonic in ('adr', 'adrp'):
                regs[i.reg_name(o[0].reg)] = o[1].imm
            elif i.mnemonic == 'add' and len(o) == 3 and o[2].type == ARM64_OP_IMM:
                src = i.reg_name(o[1].reg)
                if src in regs:
                    dst = i.reg_name(o[0].reg)
                    regs[dst] = regs[src] + o[2].imm
                    if regs[dst] == address:
                        hits.append(i)
            else:
                try:
                    _, written = i.regs_access()
                    for r in written:
                        regs.pop(i.reg_name(r), None)
                except Exception:
                    regs.clear()
        return hits

    def plt(self):
        rels = self.elf.get_section_by_name('.rela.plt')
        sec = self.elf.get_section_by_name('.plt')
        dynamic = self.elf.get_section_by_name('.dynamic')
        if not rels or not sec or not dynamic:
            raise ValueError("Required PLT sections unavailable")
        symbols = self.elf.get_section(rels['sh_link'])
        symbol_names=[s.name for s in symbols.iter_symbols()]
        bases = [t['d_ptr'] for t in dynamic.iter_tags() if t['d_tag'] == 'DT_PLTGOT']
        if len(bases) != 1:
            raise ValueError("PLT GOT base not unique")
        relocations = list(rels.iter_relocations())
        ins = list(self.md.disasm(sec.data(), sec['sh_addr']))
        # Closed current Android PLT grammar. All calls here are direct BL/B;
        # the resolver has BTI, while each current entry is ADRP/LDR/ADD/BR
        # followed by two NOPs. A changed BTI/layout variant fails explicitly.
        if sec['sh_size'] != 32 + 24 * len(relocations) or len(ins) != 8 + 6 * len(relocations):
            raise ValueError("Unsupported complete PLT layout")
        def binding(slot):
            page, disp = slot & ~4095, slot & 4095
            memory = 'x17, [x16' + (', #'+hex(disp) if disp else '') + ']'
            immediate = hex(disp) if disp else '0'
            return [('adrp', 'x16, '+address_operand(page)),
                    ('ldr', memory), ('add', 'x16, x16, #'+immediate),
                    ('br', 'x17')]
        require_body(ins[:8], [('bti', 'c'), ('stp', 'x16, x30, [sp, #-0x10]!'),
                              *binding(bases[0]+16), ('nop', ''), ('nop', '')],
                     "PLT resolver BTI/register/branch flow")
        result = {}
        for n, relocation in enumerate(relocations):
            slot = bases[0] + 24 + 8*n
            name = symbols.get_symbol(relocation['r_info_sym']).name
            if relocation['r_info_type'] != 1026 or relocation['r_addend'] != 0 or relocation['r_offset'] != slot or not name or name in result or symbol_names.count(name)!=1:
                raise ValueError("Unknown/ambiguous AArch64 PLT relocation binding")
            entry = ins[8+6*n:14+6*n]
            require_body(entry, [*binding(slot), ('nop', ''), ('nop', '')],
                         "PLT binding "+name+" complete register/branch flow")
            result[name] = entry[0].address
        for name in ('stat', '__errno', 'strcmp', 'clock_gettime', 'fopen', 'fclose',
                     '__android_log_print', '__stack_chk_fail'):
            if name not in result:
                raise ValueError("Required PLT binding unavailable: " + name)
        return result

    def read_string(self, address):
        off=self.offset(address)
        end=self.data.find(b'\0',off)
        if end<0 or end-off>512:
            raise ValueError("Unbounded semantic string")
        return self.data[off:end+1]


def require_body(body, template, description):
    """Closed instruction grammar: every register, operand and CFG edge checked.

    Template entries are mnemonic/operand pairs. Literal addresses always come
    from this input's FDEs, PLT or branch labels, never an earlier build.
    """
    if len(body)!=len(template):
        raise ValueError(description+": unsupported instruction count")
    for n,(instruction,(mnemonic,operands)) in enumerate(zip(body,template)):
        if instruction.address!=body[0].address+4*n or instruction.mnemonic!=mnemonic or instruction.op_str!=operands:
            raise ValueError(description+": unknown instruction/register/CFG at "+hex(instruction.address))


def address_operand(address):
    return '#'+hex(address)


def string_pair(image, body, index, register, token):
    """Resolve current ADRP+ADD and verify both registers and pointed string."""
    a,b=body[index:index+2]
    if a.mnemonic!='adrp' or len(a.operands)!=2 or a.reg_name(a.operands[0].reg)!=register or b.mnemonic!='add' or len(b.operands)!=3 or b.reg_name(b.operands[0].reg)!=register or b.reg_name(b.operands[1].reg)!=register or b.operands[2].type!=ARM64_OP_IMM:
        raise ValueError("Unknown semantic string parameter register")
    va=a.operands[1].imm+b.operands[2].imm
    if image.read_string(va)!=token:
        raise ValueError("Unexpected semantic string argument")
    return [('adrp',register+', '+address_operand(a.operands[1].imm)),
            ('add',register+', '+register+', #'+hex(b.operands[2].imm))]


def verify_exists_cfg(image, body, pls):
    if len(body)!=30:
        raise ValueError("Capability helper unknown complete body")
    guard=body[22].operands[0].imm if body[22].mnemonic=='bl' else -1
    # The stack-check helper must only set flags and scratch registers. A w0
    # write here would destroy the stat/errno result before returning.
    guard_body=image.function(guard)
    if guard_body[0].address!=guard:
        raise ValueError("Capability stack-check call skips helper entry")
    require_body(guard_body,[
        ('bti','c'),('ldr','x8, [x19, #0x28]'),('ldur','x9, [x29, #-8]'),
        ('cmp','x8, x9'),('ret','')],"Capability stack-check result preservation")
    edge=lambda n:address_operand(body[n].address)
    require_body(body,[
        ('paciasp',''),('sub','sp, sp, #0xb0'),('stp','x29, x30, [sp, #0x90]'),
        ('str','x19, [sp, #0xa0]'),('add','x29, sp, #0x90'),
        ('movi','v0.2d, #0000000000000000'),('mrs','x19, tpidr_el0'),
        ('mov','x1, sp'),('ldr','x8, [x19, #0x28]'),('stur','x8, [x29, #-8]'),
        ('stp','q0, q0, [sp]'),('stp','q0, q0, [sp, #0x20]'),
        ('stp','q0, q0, [sp, #0x40]'),('stp','q0, q0, [sp, #0x60]'),
        ('bl',address_operand(pls['stat'])),('cbz','w0, '+edge(21)),
        ('bl',address_operand(pls['__errno'])),('ldr','w8, [x0]'),
        ('cmp','w8, #2'),('cset','w0, ne'),('b',edge(22)),('mov','w0, #1'),
        # Index 21 is the true constant, index 22 is the flags helper. Build
        # targets below from the actual instruction positions, not this prose.
        ('bl',address_operand(guard)),('b.ne',edge(29)),
        ('ldp','x29, x30, [sp, #0x90]'),('ldr','x19, [sp, #0xa0]'),
        ('add','sp, sp, #0xb0'),('autiasp',''),('ret',''),
        ('bl',address_operand(pls['__stack_chk_fail']))],"Capability complete parameter/result CFG")


def verify_selector_cfg(image, body, exists, pls, deleter):
    if len(body)!=60:
        raise ValueError("Selector unknown complete body")
    logtag=body[23].operands[0].imm if body[23].mnemonic=='bl' else -1
    tag=image.function(logtag)
    if tag[0].address!=logtag or len(tag)!=4 or tag[2].mnemonic!='adr' or tag[2].reg_name(tag[2].operands[0].reg)!='x1' or image.read_string(tag[2].operands[1].imm)!=b'ChargerInfo\0':
        raise ValueError("Selector log helper result/parameter flow unknown")
    require_body(tag,[('bti','c'),('nop',''),('adr','x1, '+address_operand(tag[2].operands[1].imm)),('ret','')],"Selector log helper parameters")
    require_body(image.function(deleter),[
        ('bti','c'),('cbz','x0, '+address_operand(deleter+12)),
        ('b',address_operand(pls['fclose'])),('ret','')],"Selector original unique_ptr deleter")
    edge=lambda n:address_operand(body[n].address)
    mode=string_pair(image,body,18,'x1',b'rb\0')
    openmsg=string_pair(image,body,24,'x2',b'%s: open file(%s) fail\0')
    nullmsg=string_pair(image,body,29,'x2',b'%s: path is null\0')
    missing=string_pair(image,body,36,'x2',MISSING)
    backup=string_pair(image,body,44,'x2',b'%s: path(%s) and backupPath(%s) not exist\0')
    require_body(body,[
        ('paciasp',''),('stp','x29, x30, [sp, #-0x30]!'),
        ('stp','x22, x21, [sp, #0x10]'),('stp','x20, x19, [sp, #0x20]'),
        ('mov','x29, sp'),('mov','x20, x0'),('mov','x19, x8'),
        ('cbz','x1, '+edge(28)),('mov','x0, x1'),('mov','x22, x2'),('mov','x21, x1'),
        ('bl',address_operand(exists)),('tbnz','w0, #0, '+edge(18)),
        ('cbz','x22, '+edge(35)),('mov','x0, x22'),('bl',address_operand(exists)),
        ('tbz','w0, #0, '+edge(43)),('mov','x21, x22'),
        *mode,('mov','x0, x21'),('bl',address_operand(pls['fopen'])),
        ('cbnz','x0, '+edge(52)),('bl',address_operand(logtag)),*openmsg,
        ('mov','w0, #6'),('b',edge(39)),('bl',address_operand(logtag)),*nullmsg,
        ('mov','w0, #3'),('mov','x3, x20'),('bl',address_operand(pls['__android_log_print'])),
        ('b',edge(51)),('bl',address_operand(logtag)),*missing,('mov','w0, #3'),
        ('mov','x3, x20'),('mov','x4, x21'),('bl',address_operand(pls['__android_log_print'])),
        ('b',edge(51)),('bl',address_operand(logtag)),*backup,('mov','w0, #3'),
        ('mov','x3, x20'),('mov','x4, x21'),('mov','x5, x22'),
        ('bl',address_operand(pls['__android_log_print'])),('mov','x0, xzr'),
        ('nop',''),('adr','x8, '+address_operand(deleter)),('stp','x0, x8, [x19]'),
        ('ldp','x20, x19, [sp, #0x20]'),('ldp','x22, x21, [sp, #0x10]'),
        ('ldp','x29, x30, [sp], #0x30'),('autiasp',''),('ret','')],"Selector complete name/path/backup/sret CFG")


def verify_registration(image, caller, index):
    block=caller[index-3:index+8]
    if len(block)!=11 or block[10].mnemonic!='bl':
        raise ValueError("Wireless registration constructor call missing")
    constructor=block[10].operands[0].imm
    require_body(block,[
        *string_pair(image,block,0,'x1',b'wlsAdapterPower\0'),
        *string_pair(image,block,2,'x2',TARGET),
        ('add','x0, x21, #0x6e0'),('add','x5, sp, #0x190'),
        ('mov','w3, #0x11'),('mov','w4, #5'),
        ('str','wzr, [sp, #0x190]'),('str','w20, [sp, #0x1a8]'),
        ('bl',address_operand(constructor))],"Wireless registration complete parameters/call")
    body=image.function(constructor)
    if body[0].address!=constructor or len(body)!=20 or body[12].mnemonic!='bl' or body[19].mnemonic!='b':
        raise ValueError("Wireless name/path constructor CFG unknown")
    require_body(body,[
        ('paciasp',''),('stp','x29, x30, [sp, #-0x20]!'),
        ('str','x19, [sp, #0x10]'),('mov','x29, sp'),('mov','x19, x0'),
        ('stp','x1, x2, [x0]'),('mov','x1, x5'),
        ('str','xzr, [x0, #0x10]'),('str','xzr, [x0, #0x40]'),
        ('str','w3, [x0, #0x50]'),('strb','w4, [x0, #0x54]'),
        ('add','x0, x0, #0x58'),('bl',address_operand(body[12].operands[0].imm)),
        ('strb','wzr, [x19, #0x78]'),('add','x0, x19, #0x20'),
        ('strb','wzr, [x19, #0x98]'),('ldr','x19, [sp, #0x10]'),
        ('ldp','x29, x30, [sp], #0x20'),('autiasp',''),
        ('b',address_operand(body[19].operands[0].imm))],
        "Wireless constructor name/path store and return CFG")
    return constructor


def locate(data):
    image = Image(data)
    missing_va, target_va = image.string(MISSING), image.string(TARGET)
    refs = image.xrefs(missing_va)
    candidates = {image.function(r.address)[0].address for r in refs if r.op_str.startswith('x2,')}
    if len(candidates) != 1:
        raise ValueError("Expected one original missing-path selector, got " + str(len(candidates)))
    selector = image.function(next(iter(candidates)))
    pls = image.plt()
    calls = [i for i in selector if i.mnemonic == 'bl']
    # The selector must test primary and optional backup with the same helper.
    pair = [i for i in calls if sum(c.operands[0].imm == i.operands[0].imm for c in calls) == 2]
    pair = [i for i in pair if i.operands[0].imm not in pls.values()]
    if len(pair) != 2 or pair[0].operands[0].imm != pair[1].operands[0].imm:
        raise ValueError("Selector primary/backup capability helper unknown")
    exists = image.function(pair[0].operands[0].imm)
    ecalls = [i.operands[0].imm for i in exists if i.mnemonic == 'bl']
    if ecalls[:2] != [pls['stat'], pls['__errno']]:
        raise ValueError("Capability helper is not stat then errno")
    # Precisely prove only ENOENT -> false; all other errors remain present.
    j = next((n for n, i in enumerate(exists) if i.mnemonic == 'bl' and i.operands[0].imm == pls['stat']), -1)
    block = exists[j+1:j+8]
    if len(block) != 7 or [i.mnemonic for i in block] != ['cbz', 'bl', 'ldr', 'cmp', 'cset', 'b', 'mov']:
        raise ValueError("Unknown stat/errno result control flow")
    if block[0].operands[1].imm != block[6].address or block[1].operands[0].imm != pls['__errno'] or block[2].op_str != 'w8, [x0]' or block[3].op_str != 'w8, #2' or block[4].op_str != 'w0, ne' or block[6].op_str != 'w0, #1':
        raise ValueError("ENOENT return-value proof failed")
    # Current AAPCS argument/result flow must remain valid for the wrapper.
    if selector[0].mnemonic != 'paciasp' or exists[0].mnemonic != 'paciasp':
        raise ValueError("Unsupported function prologue or previous unknown hook")
    if exists[1].mnemonic!='sub' or exists[1].op_str!='sp, sp, #0xb0' or selector[1].mnemonic!='stp' or selector[1].op_str!='x29, x30, [sp, #-0x30]!':
        raise ValueError("Unknown displaced prologue stack flow")
    required = ['mov x20, x0', 'mov x19, x8', 'cbz x1,', 'mov x0, x1', 'mov x22, x2', 'mov x21, x1']
    serialized = '\n'.join(i.mnemonic + ' ' + i.op_str for i in selector)
    if any(s not in serialized for s in required):
        raise ValueError("Selector original arguments not proved")
    zeros = [i for i in selector if i.mnemonic == 'mov' and i.op_str == 'x0, xzr']
    if len(zeros) != 1:
        raise ValueError("Selector null result path unknown")
    z = selector.index(zeros[0])
    tail = selector[z+1:z+4]
    if [i.mnemonic for i in tail] != ['nop', 'adr', 'stp'] or tail[1].op_str.split(',')[0] != 'x8' or tail[2].op_str != 'x0, x8, [x19]':
        raise ValueError("Null unique_ptr result/deleter not proved")
    verify_exists_cfg(image, exists, pls)
    verify_selector_cfg(image, selector, exists[0].address, pls, tail[1].operands[1].imm)
    target_refs = image.xrefs(target_va)
    if len(target_refs) != 1 or not target_refs[0].op_str.startswith('x2,'):
        raise ValueError("Optional wireless path registration is not unique")
    caller = image.function(target_refs[0].address)
    r = caller.index(target_refs[0])
    image.string(b'wlsAdapterPower\0')  # Registration semantic key is unique.
    constructor=verify_registration(image,caller,r)
    return image, {'selector': selector[0].address, 'exists': exists[0].address,
                   'exists_replay': exists[1].mnemonic+' '+exists[1].op_str,
                   'selector_replay': selector[1].mnemonic+' '+selector[1].op_str,
                   'deleter': tail[1].operands[1].imm, 'plt': pls,
                   'target': target_va, 'target_registration': target_refs[0].address,
                   'registration_constructor':constructor}


def validate_loads(image, replacements=None):
    """Reject mapping ambiguity at both supported Android loader page sizes.

    Checking file padding alone does not establish virtual/page safety. The
    current payload strategy intentionally supports disjoint 16-KiB-aligned
    LOADs only; future carriers with shared pages require a different strategy.
    """
    replacements=replacements or {}
    loads=[]
    for n,s in enumerate(image.elf.iter_segments()):
        if s['p_type']!='PT_LOAD':
            continue
        values={k:s[k] for k in ('p_offset','p_vaddr','p_filesz','p_memsz','p_align','p_flags')}
        values.update(replacements.get(n,{}))
        offset,va,filesz,memsz,a=(values[k] for k in ('p_offset','p_vaddr','p_filesz','p_memsz','p_align'))
        if a<16384 or a&(a-1) or (va-offset)%a:
            raise ValueError("Unsupported LOAD alignment/congruence")
        if filesz>memsz or offset+filesz>len(image.data) or va+memsz>1<<64:
            raise ValueError("Invalid LOAD file/memory bounds")
        if values['p_flags'] not in (4,5,6):
            raise ValueError("Unsupported LOAD access flags")
        loads.append((n,values))
    for i,(ni,one) in enumerate(loads):
        for nj,two in loads[i+1:]:
            for page in (4096,16384):
                for base,length,label in (('p_vaddr','p_memsz','virtual'),('p_offset','p_filesz','file')):
                    if not one[length] or not two[length]:
                        continue
                    a=one[base]//page*page;b=align(one[base]+one[length],page)
                    c=two[base]//page*page;d=align(two[base]+two[length],page)
                    if max(a,c)<min(b,d):
                        raise ValueError("LOAD "+label+" pages overlap: "+str((ni,nj,page)))
    return loads


def payload(image, found, compiler, work):
    validate_loads(image)
    loads = [(i,s) for i,s in enumerate(image.elf.iter_segments()) if s['p_type']=='PT_LOAD']
    rx = [(i,s) for i,s in loads if s['p_flags'] == 5 and s['p_vaddr'] <= found['selector'] < s['p_vaddr']+s['p_filesz']]
    bss=image.elf.get_section_by_name('.bss')
    rw = [(i,s) for i,s in loads if s['p_flags']==6 and s['p_memsz'] > s['p_filesz']
          and bss is not None and s['p_vaddr']<=bss['sh_addr']<s['p_vaddr']+s['p_memsz']]
    if len(rx)!=1 or len(rw)!=1:
        raise ValueError("Requires unique RX and final loader-zeroed BSS segment")
    ri, rs = rx[0]; wi, ws = rw[0]
    if rs['p_filesz']!=rs['p_memsz']:
        raise ValueError("RX existing zero-fill is unsupported; must preserve filesz == memsz")
    code = align(rs['p_vaddr'] + rs['p_filesz'])
    codeoff = rs['p_offset'] + code - rs['p_vaddr']
    state = align(ws['p_vaddr'] + ws['p_memsz'], 8)
    if any(s['p_vaddr'] > ws['p_vaddr'] for _,s in loads):
        raise ValueError("Existing BSS is not final LOAD")
    if bss['sh_addr']+bss['sh_size']>ws['p_vaddr']+ws['p_memsz']:
        raise ValueError("Existing BSS exceeds final LOAD")
    for page in (4096,16384):
        if align(state+8,page)!=align(ws['p_vaddr']+ws['p_memsz'],page):
            raise ValueError("New BSS state would cross existing loader page boundary")
    symbols = {'original_continue': found['exists']+8, 'selector_continue':found['selector']+8,
               'original_deleter':found['deleter'], 'missing_until':state,
               'carrier_strcmp':found['plt']['strcmp'], 'carrier_clock_gettime':found['plt']['clock_gettime']}
    link = '\n'.join('%s = 0x%x;'%(k,v) for k,v in symbols.items())
    link += '\nSECTIONS { . = 0x%x; .text : { *(.text*) } .rodata : { *(.rodata*) } /DISCARD/ : { *(.comment*) *(.note*) *(.eh_frame*) } }\n'%code
    (work/'payload.ld').write_text(link)
    source = Path(__file__).parent
    hooks = (source/'hooks.S.in').read_text().replace('@EXISTS_CONTINUE@','original_continue').replace('@SELECTOR_CONTINUE@','selector_continue').replace('@DELETER@','original_deleter').replace('@EXISTS_REPLAY@',found['exists_replay']).replace('@SELECTOR_REPLAY@',found['selector_replay'])
    (work/'hooks.S').write_text(hooks)
    run = lambda args: subprocess.run(args, check=True, capture_output=True, text=True, encoding='utf-8', errors='replace')
    common = [str(compiler), '-O2', '-fPIC', '-fno-stack-protector', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-mbranch-protection=standard']
    run(common + ['-Wall','-Wextra','-Werror','-c',str(source/'backoff.c'),'-o',str(work/'backoff.o')])
    run(common + ['-c',str(work/'hooks.S'),'-o',str(work/'hooks.o')])
    run([str(compiler),'-nostdlib','-static','-Wl,--no-undefined','-Wl,--build-id=none','-Wl,-T,'+str(work/'payload.ld'),str(work/'backoff.o'),str(work/'hooks.o'),'-o',str(work/'payload.elf')])
    objcopy = compiler.parent/'llvm-objcopy'
    run([str(objcopy),'-O','binary',str(work/'payload.elf'),str(work/'payload.bin')])
    blob = (work/'payload.bin').read_bytes()
    with (work/'payload.elf').open('rb') as f:
        pe=ELFFile(f); sy=pe.get_section_by_name('.symtab')
        values={s.name:s['st_value'] for s in sy.iter_symbols()}
        if any(s['sh_type']=='SHT_NOBITS' and s['sh_size'] for s in pe.iter_sections()):
            raise ValueError("Unexpected payload BSS")
        if any(s['sh_type'] in ('SHT_REL','SHT_RELA') and s['sh_size'] for s in pe.iter_sections()):
            raise ValueError("Payload has unresolved relocation entries")
    nextload = min(s['p_offset'] for _,s in loads if s['p_offset']>rs['p_offset'])
    if codeoff + len(blob) > nextload or any(image.data[codeoff:codeoff+len(blob)]):
        raise ValueError("No safe unused RX tail padding for current input")
    validate_loads(image,{ri:{'p_filesz':code-rs['p_vaddr']+len(blob),
                             'p_memsz':code-rs['p_vaddr']+len(blob)},
                          wi:{'p_memsz':state+8-ws['p_vaddr']}})
    for s in image.elf.iter_sections():
        if s['sh_type']!='SHT_NOBITS' and s['sh_size'] and max(codeoff,s['sh_offset'])<min(codeoff+len(blob),s['sh_offset']+s['sh_size']):
            raise ValueError("Payload padding overlaps existing section: "+s.name)
    # Record changes only, never a copy of original carrier in module assets.
    patches=[]
    for start,name in ((found['exists'],'capability_hook'),(found['selector'],'selector_hook')):
        # Retain the original PACIASP as a valid indirect BTI call landing pad.
        # Hooks replay the displaced stack instruction before continuation.
        va=start+4
        off=image.offset(va)
        patches.append({'offset':off,'before':image.data[off:off+4].hex(),'after':branch(va,values[name]).hex()})
    eh=image.elf.header
    for i,s,fields in ((ri,rs,{'p_filesz':code-rs['p_vaddr']+len(blob),'p_memsz':code-rs['p_vaddr']+len(blob)}),(wi,ws,{'p_memsz':state+8-ws['p_vaddr']})):
        for k,new in fields.items():
            off=eh['e_phoff']+i*eh['e_phentsize']+({'p_filesz':32,'p_memsz':40}[k])
            patches.append({'offset':off,'before':struct.pack('<Q',s[k]).hex(),'after':struct.pack('<Q',new).hex()})
    return blob, codeoff, patches, {'code_va':code,'state_va':state,'symbols':{k:values[k] for k in ('capability_exists','capability_hook','selector_hook','cached_target')},'payload_bytes':len(blob)}


def patch_bytes(data, compiler, work):
    original=data; previous=None
    if data.endswith(MARKER):
        size=struct.unpack('<Q',data[-len(MARKER)-8:-len(MARKER)])[0]
        start=len(data)-len(MARKER)-8-size
        previous=json.loads(data[start:start+size])
        if previous.get('version')!=1: raise ValueError("Unknown backoff metadata")
        restored=bytearray(data[:previous['input_size']])
        for p in previous['patches']:
            off=p['offset']; after=bytes.fromhex(p['after'])
            if restored[off:off+len(after)]!=after: raise ValueError("Patched hook or LOAD changed")
            restored[off:off+len(after)]=bytes.fromhex(p['before'])
        off=previous['payload_offset']
        previous_blob=data[off:off+previous['payload_bytes']]
        restored[off:off+previous['payload_bytes']]=b'\0'*previous['payload_bytes']
        data=bytes(restored)
    elif MARKER in data:
        raise ValueError("Conflicting/incomplete charger backoff marker")
    image, found=locate(data)
    blob,off,patches,details=payload(image,found,compiler,work)
    if previous and previous_blob!=blob:
        raise ValueError("Existing payload bytes differ from independently regenerated payload")
    out=bytearray(data)
    for p in patches:
        pos=p['offset']; before=bytes.fromhex(p['before'])
        if out[pos:pos+len(before)]!=before: raise ValueError("Write preflight changed")
        out[pos:pos+len(before)]=bytes.fromhex(p['after'])
    out[off:off+len(blob)]=blob
    record={'version':1,'input_size':len(data),'payload_offset':off,'payload_bytes':len(blob),'patches':patches,'locator':found,'payload':details,'backoff_ns':1000000000,'status':'partial','node':TARGET[:-1].decode()}
    encoded=json.dumps(record,sort_keys=True,separators=(',',':')).encode()
    out.extend(encoded+struct.pack('<Q',len(encoded))+MARKER)
    if previous and bytes(out)!=original:
        raise ValueError("Existing patch does not match regenerated current-input semantics")
    record['changed']=previous is None
    return bytes(out),record


def regular(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink!=1:
        raise ValueError("Requires independent regular file, no link aliases: "+str(path))
    for p in path.parents:
        if p.is_symlink(): raise ValueError("Unsafe parent symlink: "+str(p))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input',type=Path,required=True); ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--compiler',type=Path,required=True); ap.add_argument('--report',type=Path,required=True)
    ap.add_argument('--work',type=Path,required=True)
    a=ap.parse_args()
    try:
        regular(a.input)
        if a.output.exists():
            regular(a.output)
            if a.output.resolve()==a.input.resolve() or os.path.samefile(a.input,a.output):
                raise ValueError("Input/output inode alias")
        a.work.mkdir(parents=True,exist_ok=True)
        data=a.input.read_bytes(); out,record=patch_bytes(data,a.compiler,a.work)
        a.output.parent.mkdir(parents=True,exist_ok=True)
        # All lookup, compile and layout checks precede any carrier mutation.
        with tempfile.NamedTemporaryFile(dir=a.output.parent,delete=False) as f:
            tmp=Path(f.name); f.write(out)
        try:
            os.chmod(tmp,a.input.stat().st_mode & 0o7777)
            os.replace(tmp,a.output)
        finally:
            if tmp.exists(): tmp.unlink()
        a.report.parent.mkdir(parents=True,exist_ok=True)
        a.report.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
        print('charger optional max_w_power: '+('patched' if record['changed'] else 'already applied'))
    except (ValueError,OSError,subprocess.CalledProcessError,KeyError) as e:
        detail=e.stderr if isinstance(e,subprocess.CalledProcessError) else str(e)
        ap.exit(1,'charger backoff failed: '+str(detail)+'\n')

if __name__=='__main__': main()
