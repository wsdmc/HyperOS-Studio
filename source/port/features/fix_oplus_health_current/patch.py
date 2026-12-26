"""Normalize the proved Oplus milliamp current contract in the current QTI ELF.

Select CURRENT_NOW using diagnostic strings, current-input xrefs, field flow,
property id=2 and unwind ranges. Change only its dump/update/property readers.
Original reader, parse failures and unsupported average remain in place.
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
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile
from elftools.dwarf.callframe import FDE

MARKER = b'OP13_HEALTH_CURRENT_MA_TO_UA_V1\0'
CURRENT_DUMP = b'current now: %d\n\0'
CURRENT_PATH = b'%s/%s/current_now\0'
CURRENT_WARNING = b'<4>healthd: BatteryCurrentNowPath not found\n\0'


def only(items, label):
    values = list(items)
    if len(values) != 1:
        raise ValueError(label + ': expected one, got ' + str(len(values)))
    return values[0]


def require(condition, label):
    if not condition:
        raise ValueError(label)


def branch(source, destination, link=False):
    delta = destination - source
    require(delta % 4 == 0 and -(1 << 27) <= delta < (1 << 27), 'Branch out of range')
    return struct.pack('<I', (0x94000000 if link else 0x14000000) | ((delta // 4) & 0x3ffffff))


class Image:
    def __init__(self, data):
        self.data = data
        self.elf = ELFFile(io.BytesIO(data))
        require(self.elf.elfclass == 64 and self.elf.little_endian and self.elf['e_machine'] == 'EM_AARCH64', 'Requires little-endian AArch64 ELF')
        text = self.elf.get_section_by_name('.text')
        require(text is not None, 'Missing .text')
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.md.detail = True
        self.insns = list(self.md.disasm(text.data(), text['sh_addr']))
        self.by_address = {i.address: i for i in self.insns}
        self.ranges = [(int(x['initial_location']), int(x['initial_location'] + x['address_range']))
                       for x in self.elf.get_dwarf_info().EH_CFI_entries() if isinstance(x, FDE)]

    def offset(self, address):
        seg = only((s for s in self.elf.iter_segments() if s['p_type'] == 'PT_LOAD' and s['p_vaddr'] <= address < s['p_vaddr'] + s['p_filesz']), 'file-backed address')
        return int(seg['p_offset'] + address - seg['p_vaddr'])

    def string(self, token):
        hits = []
        for sec in self.elf.iter_sections():
            if not sec['sh_flags'] & 2 or sec['sh_flags'] & 4 or sec['sh_type'] == 'SHT_NOBITS':
                continue
            raw = sec.data()
            at = -1
            while (at := raw.find(token, at + 1)) != -1:
                hits.append(sec['sh_addr'] + at)
        return only(hits, repr(token))

    def pairs(self, address):
        result = []
        for a, b in zip(self.insns, self.insns[1:]):
            if a.mnemonic != 'adrp' or b.mnemonic != 'add' or len(b.operands) != 3:
                continue
            ao, bo = a.operands, b.operands
            if ao[1].type == ARM64_OP_IMM and bo[2].type == ARM64_OP_IMM and ao[0].reg == bo[0].reg == bo[1].reg and ao[1].imm + bo[2].imm == address:
                result.append((a, b))
        return result

    def body(self, address):
        start, end = only((r for r in self.ranges if r[0] <= address < r[1]), 'unwind function')
        return [i for i in self.insns if start <= i.address < end]

    def at(self, address):
        require(address in self.by_address, 'Expected aligned instruction')
        return self.by_address[address]

    def _plt_entry(self, name):
        rels = self.elf.get_section_by_name('.rela.plt')
        sec = self.elf.get_section_by_name('.plt')
        require(rels is not None and sec is not None, 'Missing PLT')
        symbols = self.elf.get_section(rels['sh_link'])
        slot = only((r['r_offset'] for r in rels.iter_relocations() if symbols.get_symbol(r['r_info_sym']).name == name), 'PLT symbol ' + name)
        insns = list(self.md.disasm(sec.data(), sec['sh_addr']))
        matches = []
        for i, a in enumerate(insns[:-3]):
            b, c, d = insns[i+1:i+4]
            if (a.mnemonic, b.mnemonic, c.mnemonic, d.mnemonic) != ('adrp', 'ldr', 'add', 'br'):
                continue
            if a.op_str.startswith('x16, ') and b.operands[1].type == ARM64_OP_MEM and b.reg_name(b.operands[1].mem.base) == 'x16' and a.operands[1].imm + b.operands[1].mem.disp == slot:
                require(b.reg_name(b.operands[0].reg) == 'x17' and d.op_str == 'x17', 'Unsupported PLT dispatch')
                if i > 0 and insns[i-1].bytes == b'\x5f\x24\x03\xd5':
                    matches.append((insns[i-1].address, a.address))
                else:
                    matches.append((a.address, a.address))
        return only(matches, 'PLT entry ' + name)

    def plt(self, name):
        return self._plt_entry(name)[0]

    def plt_targets(self, name):
        entry_va, adrp_va = self._plt_entry(name)
        return {entry_va, adrp_va}


def expect(ins, mnemonic, operands=None):
    require(ins.mnemonic == mnemonic and (operands is None or ins.op_str == operands), 'Unknown instruction/flow at ' + hex(ins.address))


def immediate(ins, dst, src):
    expect(ins, 'add')
    o = ins.operands
    require(len(o) == 3 and ins.reg_name(o[0].reg) == dst and ins.reg_name(o[1].reg) == src and o[2].type == ARM64_OP_IMM, 'Unknown field address')
    return int(o[2].imm)


def locate(data):
    image = Image(data)
    # Diagnostic association discovers current path and field offsets, without
    # retaining a previous ELF coordinate as an execution selector.
    dump_pairs = image.pairs(image.string(CURRENT_DUMP))
    require(len(dump_pairs) == 2, 'Expected raw/cached current dump pair')
    direct = []
    for a, b in dump_pairs:
        before = image.at(a.address - 4)
        if before.mnemonic == 'mov' and before.op_str == 'w4, w0':
            call = image.at(a.address - 8)
            expect(call, 'bl')
            direct.append(call)
    dump = only(direct, 'current dump read')
    reader = int(dump.operands[0].imm)
    field = immediate(image.at(dump.address-4), 'x0', 'x8')
    load = image.at(dump.address-8)
    expect(load, 'ldr')
    require(load.reg_name(load.operands[0].reg) == 'x8' and load.operands[1].type == ARM64_OP_MEM, 'Current config pointer')
    config_owner = load.reg_name(load.operands[1].mem.base)
    config_offset = int(load.operands[1].mem.disp)
    expect(image.at(dump.address-16), 'bl')
    length = int(image.at(dump.address-16).operands[0].imm)
    require(length in image.plt_targets('_ZNK7android7String86lengthEv'), 'Expected String8::length guard')
    expect(image.at(dump.address-12), 'cbz')
    require(image.at(dump.address-12).op_str.startswith('x0, '), 'Current existence guard register')
    # A real current_now path initialization and warning must share one function.
    warning = only(image.pairs(image.string(CURRENT_WARNING)), 'current warning xref')
    init_body = image.body(warning[0].address)
    path_pairs = image.pairs(image.string(CURRENT_PATH))
    require(len(path_pairs) == 1 and any(i.address == path_pairs[0][0].address for i in init_body), 'Current path initialization association')
    warning_index = next(i for i,x in enumerate(init_body) if x.address == warning[0].address)
    require(any(x.mnemonic == 'add' and x.op_str.endswith(', #' + hex(field)) for x in init_body[max(0,warning_index-7):warning_index]), 'Current warning field association')
    # Shared getIntField remains intact. Verify its parsing/read failure flow.
    reader_body = image.body(reader)
    require(reader_body[0].address == reader, 'Integer reader entry')
    expect(reader_body[0], 'paciasp')
    strtoll_targets = image.plt_targets('strtoll')
    require(any(i.mnemonic == 'bl' and i.operands[0].imm in strtoll_targets for i in reader_body), 'Integer parser contract')
    require(any(i.mnemonic == 'mov' and i.op_str == 'w21, wzr' for i in reader_body), 'Reader failure result')
    require(any(i.mnemonic == 'autiasp' for i in reader_body), 'Reader PAC return')
    # Direct periodic update: same config field, existence guard, original reader,
    # and current result written into the cached HealthInfo field.
    updates = []
    for call in image.insns:
        if call.mnemonic != 'bl' or call.operands[0].imm != reader or call.address == dump.address:
            continue
        previous = image.at(call.address-4)
        if previous.mnemonic != 'add' or previous.op_str != 'x0, x8, #' + hex(field):
            continue
        following = [image.at(call.address + 4), image.at(call.address + 8)]
        if following[0].mnemonic == 'ldr' and following[1].mnemonic == 'str' and following[1].op_str.startswith('w0, [x8, '):
            updates.append(call)
    update = only(updates, 'current periodic update')
    update_load = image.at(update.address-8)
    expect(update_load, 'ldr')
    require(update_load.operands[1].type == ARM64_OP_MEM and update_load.operands[1].mem.disp == config_offset, 'Shared config pointer field')
    expect(image.at(update.address-16), 'bl', '#' + hex(length))
    expect(image.at(update.address-12), 'cbz')
    require(image.at(update.address-12).operands[-1].imm == update.address+12, 'Current update guard destination')
    cache_field = int(image.at(update.address+8).operands[1].mem.disp)
    require(any(image.at(a.address-4).mnemonic == 'ldr' and image.at(a.address-4).op_str.startswith('w4, ') and image.at(a.address-4).operands[1].mem.disp == cache_field for a,b in dump_pairs if image.at(a.address-4).mnemonic == 'ldr'), 'Current cached dump/result association')
    # Locate property ID 2 and its dedicated branch into a shared integer return.
    routes = []
    for i, cmp in enumerate(image.insns[:-8]):
        if cmp.mnemonic != 'cmp' or cmp.op_str != 'w1, #2':
            continue
        body = image.insns[i:i+9]
        if [x.mnemonic for x in body] != ['cmp','b.ne','ldr','add','bl','cbz','ldr','add','b']:
            continue
        if body[3].op_str != 'x0, x8, #' + hex(field) or body[7].op_str != body[3].op_str or body[4].operands[0].imm != length:
            continue
        expect(body[2], 'ldr', 'x8, [x20]')
        expect(body[6], 'ldr', body[2].op_str)
        common = image.at(body[8].operands[0].imm)
        expect(common, 'bl', '#' + hex(reader))
        result = image.at(common.address+4)
        expect(result, 'mov', 'w8, w0')
        expect(image.at(common.address+8), 'mov', 'w0, wzr')
        expect(image.at(common.address+12), 'sxtw', 'x8, w8')
        expect(image.at(common.address+16), 'str', 'x8, [x19]')
        failure = image.at(body[5].operands[-1].imm)
        require(failure.mnemonic == 'mov' and failure.op_str in ('w0, #-2', 'w0, #0xfffffffe'), 'Property missing result')
        function = image.body(cmp.address)
        require(any(x.mnemonic == 'mov' and x.op_str == 'x19, x2' for x in function[:12]), 'Property output pointer')
        routes.append((body[8], result.address, common.address))
    route, result, common = only(routes, 'property id=2 route')
    return image, {
        'dump_call': dump.address, 'update_call': update.address,
        'property_branch': route.address, 'property_result': result,
        'property_common_reader_call': common,
        'reader': reader, 'errno_plt': image.plt('__errno'),
        'config_offset': config_offset, 'current_path_field': field,
        'current_cache_field': cache_field, 'config_owner': config_owner,
    }


def compile_payload(image, found, compiler, work):
    executable = only((s for s in image.elf.iter_segments() if s['p_type'] == 'PT_LOAD' and s['p_flags'] == 5), 'RX load')
    require(executable['p_filesz'] == executable['p_memsz'], 'Unexpected executable BSS')
    end = int(executable['p_offset'] + executable['p_filesz'])
    offset = (end + 15) & ~15
    address = int(executable['p_vaddr'] + offset - executable['p_offset'])
    asm = Path(__file__).with_name('current_fix.S.in').read_text(encoding='utf-8')
    source = work / 'current_fix.S'
    source.write_text(asm, encoding='utf-8')
    script = work / 'current_fix.ld'
    script.write_text('SECTIONS { . = ' + hex(address) + '; .text : { *(.text) } /DISCARD/ : { *(.note*) *(.comment*) *(.eh_frame*) } }\n'
                      + '\n'.join(f'{name} = {found[key]:#x};' for name,key in [('original_reader','reader'),('errno_plt','errno_plt'),('property_result','property_result')]) + '\n', encoding='utf-8')
    linked = work / 'current_fix.elf'
    compiler_exec = (os.path.abspath(compiler)
                     if (os.path.sep in str(compiler) or (os.path.altsep and os.path.altsep in str(compiler)))
                     else str(compiler))
    command = [compiler_exec, '-nostdlib', '-static', '-no-pie', '-Wl,--build-id=none', '-Wl,-e,current_fix', '-Wl,-T,current_fix.ld', 'current_fix.S', '-o', 'current_fix.elf']
    compiled = subprocess.run(command, cwd=work, encoding='utf-8', errors='replace', capture_output=True)
    require(compiled.returncode == 0, 'Assembly failed: ' + compiled.stderr)
    with linked.open('rb') as stream:
        payload = ELFFile(stream)
        section = payload.get_section_by_name('.text')
        blob = section.data()
        require(section['sh_addr'] == address, 'Payload address changed')
        symbols = payload.get_section_by_name('.symtab')
        entries = {name: only((s['st_value'] for s in symbols.iter_symbols() if s.name == name), 'payload symbol') for name in ('current_fix','property_current_fix')}
        require(not any(s['sh_type'] in ('SHT_REL','SHT_RELA') and s['sh_size'] for s in payload.iter_sections()), 'Payload relocation unresolved')
    limit = min([int(s['p_offset']) for s in image.elf.iter_segments() if s['p_type'] == 'PT_LOAD' and s['p_offset'] >= offset] + [len(image.data)])
    require(offset + len(blob) <= limit and image.data[end:offset+len(blob)] == b'\0'*(offset+len(blob)-end), 'No safe zero RX gap')
    for section in image.elf.iter_sections():
        if section['sh_type'] != 'SHT_NOBITS' and section['sh_size']:
            require(section['sh_offset'] + section['sh_size'] <= end or section['sh_offset'] >= offset+len(blob), 'Payload overlaps ELF section')
    index = only((i for i,s in enumerate(image.elf.iter_segments()) if s['p_type'] == 'PT_LOAD' and s['p_flags'] == 5), 'RX index')
    phdr = int(image.elf['e_phoff'] + index*image.elf['e_phentsize'])
    size = offset + len(blob) - executable['p_offset']
    edits = []
    for pos in (phdr + 32, phdr + 40):
        edits.append({'offset':pos, 'before':image.data[pos:pos+8].hex(), 'after':struct.pack('<Q',size).hex()})
    for key, target, link in [('dump_call','current_fix',True),('update_call','current_fix',True),('property_branch','property_current_fix',False)]:
        pos = image.offset(found[key])
        edits.append({'offset':pos, 'before':image.data[pos:pos+4].hex(), 'after':branch(found[key],entries[target],link).hex(), 'semantic':key})
    return blob, offset, edits, entries, command


def patch_bytes(data, compiler, work):
    original = data
    previous = None
    if data.endswith(MARKER):
        size = struct.unpack('<Q', data[-len(MARKER)-8:-len(MARKER)])[0]
        start = len(data)-len(MARKER)-8-size
        require(0 <= start < len(data), 'Invalid patch metadata')
        previous = json.loads(data[start:start+size])
        require(previous.get('version') == 1 and previous['input_size'] == start, 'Unknown patch trailer')
        restored = bytearray(data[:start])
        for edit in previous['edits']:
            pos = edit['offset']; before = bytes.fromhex(edit['before']); after = bytes.fromhex(edit['after'])
            require(len(before) == len(after) and restored[pos:pos+len(after)] == after, 'Existing patch differs')
            restored[pos:pos+len(after)] = before
        pos = previous['payload_offset']; count = previous['payload_size']
        require(0 <= pos < pos+count <= start, 'Invalid payload bounds')
        previous_blob = bytes(restored[pos:pos+count])
        restored[pos:pos+count] = b'\0'*count
        data = bytes(restored)
    elif MARKER in data:
        raise ValueError('Incomplete current patch marker')
    image, found = locate(data)
    blob, offset, edits, entries, command = compile_payload(image, found, compiler, work)
    if previous:
        require(previous_blob == blob, 'Existing payload differs from rebuilt code')
    record = {'version':1, 'input_size':len(data), 'locator':found, 'payload_offset':offset,
              'payload_size':len(blob), 'entries':entries, 'edits':edits,
              'contract':'Oplus battery mA discharge-positive -> Android uA charge-positive',
              'conversion':-1000, 'average':'original unsupported behavior retained'}
    out = bytearray(data)
    for edit in edits:
        pos = edit['offset']; before = bytes.fromhex(edit['before'])
        require(out[pos:pos+len(before)] == before, 'Write preflight differs')
        out[pos:pos+len(before)] = bytes.fromhex(edit['after'])
    out[offset:offset+len(blob)] = blob
    encoded = json.dumps(record, sort_keys=True, separators=(',',':')).encode()
    out.extend(encoded + struct.pack('<Q',len(encoded)) + MARKER)
    if previous:
        require(bytes(out) == original, 'Idempotence/current-input verification failed')
    return bytes(out), dict(record, changed=previous is None, compile_command=command)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('input','output','compiler','report','work'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    try:
        require(args.input.is_file() and not args.input.is_symlink(), 'Input must be regular file')
        require(args.input.resolve() != args.output.resolve(), 'Input/output alias')
        if args.output.exists():
            require(not args.output.is_symlink() and not os.path.samefile(args.input,args.output), 'Output inode alias')
        args.work.mkdir(parents=True, exist_ok=True)
        result, record = patch_bytes(args.input.read_bytes(), args.compiler, args.work)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=args.output.parent,delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(result)
        try:
            os.chmod(temporary,args.input.stat().st_mode & 0o7777)
            os.replace(temporary,args.output)
        finally:
            if temporary.exists():
                temporary.unlink()
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n', encoding='utf-8')
        print(json.dumps(record,ensure_ascii=False))
    except (ValueError,OSError,KeyError,struct.error,ELFError) as error:
        parser.exit(1,'current unit fix failed: '+str(error)+'\n')


if __name__ == '__main__':
    main()
