"""Windows-native ELF analysis and guarded patch rebasing. No device operations."""
from __future__ import annotations
import io
import lzma
import struct
from pathlib import Path
from collections.abc import Mapping
from elftools.elf.elffile import ELFFile
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64 import ARM64_OP_IMM


class Unsupported(RuntimeError):
    pass


class FunctionSymbols(Mapping):
    """Preserve debug records; reject ambiguous names when used as anchors."""
    def __init__(self):
        self.ranges = {}

    def add(self, name, value):
        self.ranges.setdefault(name, set()).add(value)

    def __getitem__(self, name):
        values = self.ranges[name]
        if len(values) != 1:
            raise Unsupported('同名函数符号范围冲突：' + name)
        return next(iter(values))

    def __iter__(self):
        return iter(self.ranges)

    def __len__(self):
        return len(self.ranges)

    def __contains__(self, name):
        # Presence does not consume a candidate; __getitem__ proves uniqueness.
        return name in self.ranges



class Elf:
    def __init__(self, data: bytes):
        if len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01":
            raise Unsupported('仅支持有效 little-endian ELF64 ARM64 输入')
        self.data = data
        self.elf = ELFFile(io.BytesIO(data))
        if (self.elf.elfclass != 64 or not self.elf.little_endian
                or self.elf['e_machine'] != 'EM_AARCH64'):
            raise Unsupported('仅支持 little-endian ARM64 ELF；不能混入其它 ABI')
        if self.elf['e_type'] not in ('ET_DYN', 'ET_EXEC', 'ET_REL'):
            raise Unsupported('不支持的 ELF 类型')
        self.loads = tuple(p for p in self.elf.iter_segments() if p['p_type'] == 'PT_LOAD')
        for p in self.loads:
            if (p['p_offset'] + p['p_filesz'] > len(data)
                    or p['p_filesz'] > p['p_memsz']):
                raise Unsupported('LOAD 文件/内存范围无效')
        for index, a in enumerate(self.loads):
            for b in self.loads[index + 1:]:
                file_overlap = (a['p_filesz'] and b['p_filesz']
                    and a['p_offset'] < b['p_offset'] + b['p_filesz']
                    and b['p_offset'] < a['p_offset'] + a['p_filesz'])
                memory_overlap = (a['p_memsz'] and b['p_memsz']
                    and a['p_vaddr'] < b['p_vaddr'] + b['p_memsz']
                    and b['p_vaddr'] < a['p_vaddr'] + a['p_memsz'])
                if file_overlap or memory_overlap:
                    raise Unsupported('LOAD 文件或虚拟内存映射重叠，拒绝多候选')
        if self.elf['e_type'] != 'ET_REL' and not any(p['p_flags'] & 1 for p in self.loads):
            raise Unsupported('缺少可执行 LOAD')
        self.symbols = FunctionSymbols()
        for table in (self.elf.get_section_by_name('.dynsym'), self.elf.get_section_by_name('.symtab')):
            if table:
                self._symbols(table)
        debug = self.elf.get_section_by_name('.gnu_debugdata')
        if debug:
            decoder = lzma.LZMADecompressor()
            unpacked = decoder.decompress(debug.data(), max_length=64 * 1024 * 1024)
            if not decoder.eof:
                raise Unsupported('mini debug 超过安全大小限制')
            mini = ELFFile(io.BytesIO(unpacked))
            self._symbols(mini.get_section_by_name('.symtab'))
        self.plt = {}
        plt = self.elf.get_section_by_name('.plt')
        reloc = self.elf.get_section_by_name('.rela.plt')
        if plt and reloc and reloc.num_relocations():
            stride, remain = divmod(plt['sh_size'] - 32, reloc.num_relocations())
            if remain or stride not in (16, 24):
                raise Unsupported('无法识别 PLT 布局')
            dyn = self.elf.get_section(reloc['sh_link'])
            for i, r in enumerate(reloc.iter_relocations()):
                self.plt[plt['sh_addr'] + 32 + i * stride] = dyn.get_symbol(r['r_info_sym']).name
        note = self.elf.get_section_by_name('.note.gnu.build-id')
        self.build_id = next(note.iter_notes())['n_desc'] if note else ''
        self.needed = []
        self.soname = None
        dynamic = self.elf.get_section_by_name('.dynamic')
        if dynamic:
            for tag in dynamic.iter_tags():
                if tag.entry.d_tag == 'DT_NEEDED':
                    self.needed.append(tag.needed)
                if tag.entry.d_tag == 'DT_SONAME':
                    self.soname = tag.soname

    def _symbols(self, table):
        if table:
            for s in table.iter_symbols():
                if s['st_info']['type'] == 'STT_FUNC' and s['st_size'] and s['st_shndx'] != 'SHN_UNDEF':
                    value = (int(s['st_value']), int(s['st_size']))
                    if not s.name:
                        continue
                    self.symbols.add(s.name, value)

    def offset(self, va, size=1, executable=False):
        if not isinstance(va, int) or not isinstance(size, int) or va < 0 or size <= 0:
            raise Unsupported('无效地址/读取长度')
        hits = [p for p in self.loads if p['p_vaddr'] <= va
                and va + size <= p['p_vaddr'] + p['p_filesz']]
        if len(hits) != 1:
            raise Unsupported(f'地址 0x{va:x} 缺少唯一文件映射（{len(hits)} 个匹配）')
        p = hits[0]
        if executable and not p['p_flags'] & 1:
            raise Unsupported(f'函数地址 0x{va:x} 不在可执行 LOAD')
        return int(p['p_offset'] + va - p['p_vaddr'])

    def read(self, va, size):
        o = self.offset(va, size)
        return self.data[o:o + size]

    def containing(self, va):
        items = [(n, a, z) for n, values in self.symbols.ranges.items()
                 for a, z in values if a <= va < a + z]
        if not items:
            raise Unsupported(f'缺少 0x{va:x} 的函数符号，拒绝猜测')
        ranges = {(a, z) for _, a, z in items}
        if len(ranges) != 1:
            raise Unsupported(f'地址 0x{va:x} 所属函数范围歧义，拒绝选择最短函数')
        # C1/C2 and other same-range ABI aliases describe one function. Fold
        # only exact equal ranges; a stable alias does not hide overlap.
        # No alias may conceal a name that also denotes another address.
        names = sorted(n for n, _, _ in items)
        if any(len(self.symbols.ranges[n]) != 1 for n in names):
            raise Unsupported(f'地址 0x{va:x} 的函数名称对应多个范围')
        name = names[0]
        a, z = ranges.pop()
        if a % 4 or z % 4:
            raise Unsupported('函数范围未按 ARM64 指令对齐：' + name)
        self.offset(a, z, executable=True)
        return name, a, z

    def describe(self):
        return dict(build_id=self.build_id, needed=self.needed, soname=self.soname,
                    functions=len(self.symbols), bytes=len(self.data))

    def plt_va(self, symbol_name: str) -> int:
        hits = [addr for addr, name in self.plt.items() if name == symbol_name]
        if len(hits) != 1:
            raise Unsupported(f'目标缺少唯一 PLT 符号：{symbol_name}（{len(hits)} 个匹配）')
        va = hits[0]
        self.offset(va, 4, executable=True)
        return va

    def find_unique_symbol(self, matcher, description: str) -> tuple[str, int, int]:
        if isinstance(matcher, str):
            if matcher not in self.symbols:
                raise Unsupported('缺少函数符号：' + matcher)
            va, sz = self.symbols[matcher]
            if va % 4 or sz % 4:
                raise Unsupported('函数范围未按 ARM64 指令对齐：' + matcher)
            self.offset(va, sz, executable=True)
            return matcher, va, sz
        names = sorted(n for n in self.symbols.ranges if matcher(n))
        if not names:
            raise Unsupported('缺少函数符号：' + description)
        if any(len(self.symbols.ranges[n]) != 1 for n in names):
            raise Unsupported('同名函数符号范围冲突：' + description)
        ranges = {next(iter(self.symbols.ranges[n])) for n in names}
        if len(ranges) != 1:
            raise Unsupported(f'函数符号匹配到多个不同范围：{description}（{len(ranges)} 个）')
        va, sz = ranges.pop()
        if va % 4 or sz % 4:
            raise Unsupported('函数范围未按 ARM64 指令对齐：' + names[0])
        self.offset(va, sz, executable=True)
        return names[0], va, sz


def is_branch_or_call(ins) -> bool:
    mn = ins.mnemonic
    return (mn.startswith('b') or mn in ('cbz', 'cbnz', 'tbz', 'tbnz', 'ret', 'retaa', 'retab'))


def is_safe_displaced_insn(ins, word: int) -> bool:
    """True iff `ins` can be relocated verbatim without PC/SP/flag side effects."""
    if ins is None:
        return False
    mn = ins.mnemonic
    if is_branch_or_call(ins):
        return False
    if mn in ('adr', 'adrp', 'svc', 'hvc', 'smc', 'brk', 'hlt', 'udf', 'nop',
              'paciasp', 'pacibsp', 'autiasp', 'autibsp', 'bti', 'isb', 'dsb', 'dmb',
              'cmp', 'cmn', 'tst', 'ccmp', 'ccmn', 'csel', 'csinc', 'csinv', 'csneg',
              'cset', 'csetm', 'cinc', 'cinv', 'cneg', 'adc', 'adcs', 'sbc', 'sbcs',
              'ngc', 'ngcs', 'mrs', 'msr'):
        return False
    if mn.endswith('s') and mn in ('adds', 'subs', 'ands', 'bics', 'negs'):
        return False
    # Reject PC-relative ADR/ADRP and PC-relative literal loads (ldr/ldrsw/prfm).
    if (word & 0x1f000000) == 0x10000000 or (word & 0x3b000000) == 0x18000000:
        return False
    ops = ins.op_str
    if '!' in ops or '],' in ops:
        return False
    first = ops.split(',', 1)[0].strip() if ops else ''
    if first in ('sp', 'wsp'):
        return False
    return True


def parse_callee_reg(text: str, prefix: str) -> int | None:
    text = text.strip()
    if not text.startswith(prefix) or not text[1:].isdigit():
        return None
    reg = int(text[1:])
    return reg if 19 <= reg <= 28 else None


def parse_gpr_num(text: str, prefix: str) -> int | None:
    text = text.strip()
    if not text.startswith(prefix) or not text[1:].isdigit():
        return None
    reg = int(text[1:])
    return reg if 0 <= reg <= 30 else None


def branch(pc, target, opcode=0x14000000):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise Unsupported('分支越界或未对齐')
    return struct.pack('<I', opcode | ((delta // 4) & 0x3ffffff))


def masked_word(word):
    if word & 0x7c000000 == 0x14000000:
        return word & 0xfc000000
    if word & 0x7e000000 == 0x34000000 or word & 0xff000010 == 0x54000000:
        return word & ~0x00ffffe0
    if word & 0x7e000000 == 0x36000000:
        return word & ~0x0007ffe0
    if word & 0x1f000000 == 0x10000000:
        return word & 0x9f00001f
    return word


class Rebaser:
    """Locate a unique current instruction window inside the named function.

    Reference VAs select audited rules only; they are never reused as a current
    function offset. Register/object layout changes remain unsupported.
    """
    def __init__(self, old: Elf, new: Elf):
        self.old, self.new = old, new
        self.new_plt = {name: a for a, name in new.plt.items()}
        self.mapping = []
        self.cache = {}

    def _candidate(self, va, before, after):
        key = (va, before, after)
        if key in self.cache:
            return self.cache[key]
        name, start, size = self.old.containing(va)
        if name not in self.new.symbols:
            raise Unsupported('目标缺少同签名函数：' + name)
        new_start, new_size = self.new.symbols[name]
        if new_start % 4 or new_size % 4:
            raise Unsupported('目标函数范围未按 ARM64 指令对齐：' + name)
        self.new.offset(new_start, new_size, executable=True)
        relative = va - start
        left = min(before, relative // 4)
        right = min(after, (size-relative)//4)
        count = left + right
        def words(data):
            raw = [x[0] for x in struct.iter_unpack('<I',data)]
            result = [masked_word(x) for x in raw]
            for i in range(1,len(raw)):
                if (raw[i-1]&0x9f000000)==0x90000000 and (raw[i]&0xffc00000)==0x91000000:
                    register=raw[i-1]&31
                    if (raw[i]&31)==register and ((raw[i]>>5)&31)==register:
                        result[i]=raw[i]&~0x003ffc00
            return result
        old_words = words(self.old.read(va-left*4, count*4))
        target_words = words(self.new.read(new_start, new_size-new_size%4))
        matches = [new_start+(i+left)*4 for i in range(len(target_words)-count+1)
                   if target_words[i:i+count] == old_words]
        if len(matches) != 1:
            raise Unsupported(f'当前函数指令窗口不唯一或不支持：{name} '
                              f'（{len(matches)} 个匹配）')
        candidate = matches[0]
        self.cache[key] = (candidate, name, left, right)
        return self.cache[key]

    def _edge_target(self, va):
        if va in self.old.plt:
            name = self.old.plt[va]
            if name not in self.new_plt:
                raise Unsupported('目标缺少 PLT 符号：' + name)
            return self.new_plt[name]
        # A function entry is an ABI symbol, not a byte-offset anchor.
        name, start, _ = self.old.containing(va)
        if start == va:
            if name not in self.new.symbols:
                raise Unsupported('目标缺少调用函数：' + name)
            address, size = self.new.symbols[name]
            if address % 4 or size % 4:
                raise Unsupported('调用函数范围未按 ARM64 指令对齐：' + name)
            self.new.offset(address, size, executable=True)
            return address
        return self._candidate(va, 3, 5)[0]

    def _verify_edges(self, old_start, new_start, count):
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        md.detail = True
        a = list(md.disasm(self.old.read(old_start, count*4), old_start))
        b = list(md.disasm(self.new.read(new_start, count*4), new_start))
        if len(a) != count or len(b) != count:
            raise Unsupported('窗口指令解码不完整')
        branches = {'b','bl','cbz','cbnz','tbz','tbnz'}
        for index,(old_ins,new_ins) in enumerate(zip(a,b)):
            if old_ins.mnemonic in branches or old_ins.mnemonic.startswith('b.'):
                old_dest = old_ins.operands[-1].imm
                new_dest = new_ins.operands[-1].imm
                if old_start <= old_dest < old_start+count*4:
                    expected = new_start+old_dest-old_start
                else:
                    expected = self._edge_target(old_dest)
                if new_dest != expected:
                    raise Unsupported(f'分支语义目标变化：0x{new_ins.address:x}')
            elif old_ins.mnemonic in ('adr','adrp'):
                # Address materialization must retain the same constant/string,
                # not merely the same destination register after masking PCs.
                old_dest = old_ins.operands[-1].imm
                new_dest = new_ins.operands[-1].imm
                if old_ins.mnemonic == 'adrp':
                    if index+1 >= len(a):
                        raise Unsupported('窗口末端 ADRP 缺少配对指令')
                    oa,nb = a[index+1],b[index+1]
                    if (oa.mnemonic != 'add' or nb.mnemonic != 'add'
                        or oa.operands[0].reg != old_ins.operands[0].reg
                        or oa.operands[1].reg != old_ins.operands[0].reg
                        or nb.operands[0].reg != new_ins.operands[0].reg
                        or nb.operands[1].reg != new_ins.operands[0].reg):
                        raise Unsupported('未支持的 ADRP 地址消费结构')
                    old_dest += oa.operands[2].imm
                    new_dest += nb.operands[2].imm
                def pointed(image,address):
                    offset=image.offset(address)
                    stop=image.data.find(b'\0',offset,offset+512)
                    if stop<0:
                        raise Unsupported('地址不是已支持的有界常量/字符串')
                    return image.data[offset:stop+1]
                if pointed(self.old,old_dest) != pointed(self.new,new_dest):
                    raise Unsupported(f'地址指向内容变化：0x{new_ins.address:x}')

    def locate(self, va, guard=True, before=8, after=9):
        if va in self.old.plt:
            return self._edge_target(va)
        if not guard:
            # No fixed-offset escape hatch: even callers with a secondary guard
            # must locate a unique smaller window in the current function.
            before, after = 3, 5
        candidate,name,left,right = self._candidate(va,before,after)
        self._verify_edges(va-left*4,candidate-left*4,left+right)
        self.mapping.append(dict(symbol=name, old=hex(va), new=hex(candidate),
                                 guarded=True,method='unique current function window + branch/address edges'))
        return candidate


def inspect_return_buffer(image: Elf) -> dict:
    """Dynamically locate N001 non-increasing timestamp check in Camera3Stream::returnBuffer."""
    name, start, size = image.find_unique_symbol(
        lambda s: s.startswith('_ZN7android7camera313Camera3Stream12returnBufferE'),
        'Camera3Stream::returnBuffer',
    )
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    ins = list(md.disasm(image.read(start, size), start))
    if len(ins) * 4 != size:
        raise Unsupported('Camera3Stream::returnBuffer 指令解码不完整')

    this_reg = ts_reg = inc_reg = None
    for item in ins:
        if is_branch_or_call(item):
            break
        if item.mnemonic == 'mov':
            parts = [p.strip() for p in item.op_str.split(',')]
            if len(parts) == 2:
                if parts[1] == 'x0':
                    this_reg = parse_callee_reg(parts[0], 'x')
                elif parts[1] == 'x2':
                    ts_reg = parse_callee_reg(parts[0], 'x')
                elif parts[1] == 'w4':
                    inc_reg = parse_callee_reg(parts[0], 'w')
    if None in (this_reg, ts_reg, inc_reg) or len({this_reg, ts_reg, inc_reg}) != 3:
        raise Unsupported('Camera3Stream::returnBuffer 入口参数寄存器追踪失败')

    matches = []
    for k in range(len(ins) - 4):
        i0, i1, i2, i3, i4 = ins[k:k + 5]
        if i0.mnemonic != 'cbz' or i0.op_str.split(',')[0].strip() != f'x{ts_reg}':
            continue
        skip_va = i0.operands[-1].imm
        p1 = [p.strip() for p in i1.op_str.split(',')]
        if i1.mnemonic != 'tbz' or p1[:2] != [f'w{inc_reg}', '#0'] or i1.operands[-1].imm != skip_va:
            continue
        if i2.mnemonic not in ('ldr', 'ldur') or f'[x{this_reg}' not in i2.op_str:
            continue
        tmp_reg = i2.op_str.split(',')[0].strip()
        p3 = [p.strip() for p in i3.op_str.split(',')]
        if i3.mnemonic != 'cmp' or p3 != [f'x{ts_reg}', tmp_reg]:
            continue
        if i4.mnemonic not in ('b.gt', 'b.ge') or i4.operands[-1].imm != skip_va:
            continue
        if not (start <= skip_va < start + size):
            continue
        matches.append((i0.address, skip_va, bytes(i0.bytes)))
    if len(matches) != 1:
        raise Unsupported(f'Camera3Stream::returnBuffer 时间戳分支窗口不唯一（{len(matches)} 个匹配）')
    va, skip_va, before = matches[0]
    return dict(
        symbol=name,
        va=va,
        skip_va=skip_va,
        this_reg=this_reg,
        ts_reg=ts_reg,
        inc_reg=inc_reg,
        before=before,
    )


def inspect_round_buffer_sites(image: Elf) -> dict:
    """Dynamically locate N002/N003 RAW capability & stream-size sites in roundBufferDimensionNearest."""
    name, start, size = image.find_unique_symbol(
        lambda s: s.startswith('_ZN7android7camera325SessionConfigurationUtils27roundBufferDimensionNearestE'),
        'SessionConfigurationUtils::roundBufferDimensionNearest',
    )
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    ins = list(md.disasm(image.read(start, size), start))
    if len(ins) * 4 != size:
        raise Unsupported('roundBufferDimensionNearest 指令解码不完整')
    index_by_va = {item.address: idx for idx, item in enumerate(ins)}

    find_calls = []
    for idx, item in enumerate(ins):
        if item.mnemonic != 'bl':
            continue
        if image.plt.get(item.operands[-1].imm) != '_ZNK7android14CameraMetadata4findEj':
            continue
        window = ins[max(0, idx - 5):idx]
        if any(w.mnemonic == 'mov' and [p.strip() for p in w.op_str.split(',')] == ['w1', '#0xc000c']
               for w in window):
            find_calls.append(idx)
    if len(find_calls) != 1:
        raise Unsupported(f'roundBufferDimensionNearest 缺少唯一 AVAILABLE_CAPABILITIES 查询（{len(find_calls)} 个匹配）')
    find_idx = find_calls[0]

    cap_matches = []
    for k in range(find_idx + 1, min(len(ins) - 2, find_idx + 14)):
        a, b, c = ins[k:k + 3]
        if a.mnemonic != 'ldrb' or not a.op_str.endswith('], #1'):
            continue
        cap_reg = parse_gpr_num(a.op_str.split(',')[0], 'w')
        if cap_reg is None:
            continue
        if b.mnemonic != 'cmp' or [p.strip() for p in b.op_str.split(',')] != [f'w{cap_reg}', '#0xb']:
            continue
        if c.mnemonic != 'b.eq':
            continue
        cap_matches.append((b.address, cap_reg, bytes(b.bytes), c.operands[-1].imm))
    if len(cap_matches) != 1:
        raise Unsupported(f'roundBufferDimensionNearest RAW capability 检查不唯一（{len(cap_matches)} 个匹配）')
    raw_cap_va, cap_reg, raw_cap_before, raw_store_va = cap_matches[0]
    after_raw_va = raw_store_va + 4
    if after_raw_va not in index_by_va:
        raise Unsupported('roundBufferDimensionNearest RAW 写回后块地址无效')

    gate_matches = []
    for k in range(max(0, find_idx - 26), find_idx - 2):
        g0, g1, g2 = ins[k:k + 3]
        if g0.mnemonic != 'tbz' or g0.operands[-1].imm != after_raw_va:
            continue
        g0_parts = [p.strip() for p in g0.op_str.split(',')]
        if len(g0_parts) < 2 or g0_parts[1] != '#0':
            continue
        if g1.mnemonic != 'cmn' or [p.strip() for p in g1.op_str.split(',')][1:] != ['#1']:
            continue
        best_reg = parse_gpr_num(g1.op_str.split(',')[0], 'w')
        if best_reg is None:
            continue
        if g2.mnemonic != 'b.ne' or g2.operands[-1].imm != after_raw_va:
            continue
        gate_matches.append((g0.address, g1.address, best_reg, bytes(g0.bytes)))
    if len(gate_matches) != 1:
        raise Unsupported(f'roundBufferDimensionNearest RAW/尺寸入口门控不唯一（{len(gate_matches)} 个匹配）')
    gate_va, normal_va, best_reg, gate_before = gate_matches[0]

    after_idx = index_by_va[after_raw_va]
    preserve_candidates = set()
    for k in range(after_idx, min(len(ins) - 1, after_idx + 12)):
        item = ins[k]
        if item.mnemonic == 'cmp' and item.op_str.endswith('#0x23') and ins[k + 1].mnemonic == 'b.ne':
            cand = ins[k + 1].operands[-1].imm
            if start <= cand < start + size and image.read(cand - 4, 4) == image.read(raw_store_va, 4):
                preserve_candidates.add(cand)
    if len(preserve_candidates) != 1:
        raise Unsupported(f'roundBufferDimensionNearest preserve 汇合点不唯一（{len(preserve_candidates)} 个匹配）')
    preserve_va = preserve_candidates.pop()

    # cmp w<cap_reg>, #0x3 (YUV_REPROCESSING) replacing #0xb (RAW)
    raw_cap_after = struct.pack('<I', 0x71000c1f | ((cap_reg & 31) << 5))
    return dict(
        symbol=name,
        gate_va=gate_va,
        gate_before=gate_before,
        normal_va=normal_va,
        best_reg=best_reg,
        raw_cap_va=raw_cap_va,
        cap_reg=cap_reg,
        raw_cap_before=raw_cap_before,
        raw_cap_after=raw_cap_after,
        preserve_va=preserve_va,
    )


def patch_basic(target: bytes, baseline: bytes | None = None, kind: str = 'cameraserver'):
    """Symbol-scoped semantic N001 + N002 patcher; zero fixed baseline VA reliance."""
    if baseline is not None:
        Elf(baseline)
    new = Elf(target)
    data = bytearray(target)
    edits = []
    mapping = []
    if kind != 'cameraserver':
        raise Unsupported('该文件尚无可独立执行的规则')

    rb = inspect_round_buffer_sites(new)
    nop_bytes = bytes.fromhex('1f2003d5')
    for dest, before_bytes, replacement, title in [
        (rb['gate_va'], rb['gate_before'], nop_bytes, 'N002 RAW gate（待合入 XPAN）'),
        (rb['raw_cap_va'], rb['raw_cap_before'], rb['raw_cap_after'], 'N002 RAW capability'),
    ]:
        offset = new.offset(dest, 4, executable=True)
        data[offset:offset + 4] = replacement
        edits.append(dict(rule=title, va=hex(dest), before=before_bytes.hex(), after=replacement.hex()))
        mapping.append(dict(symbol=rb['symbol'], new=hex(dest), guarded=True,
                            method='symbol-scoped roundBufferDimensionNearest semantic discovery'))

    ts = inspect_return_buffer(new)
    replacement = branch(ts['va'], ts['skip_va'])
    off = new.offset(ts['va'], 4, executable=True)
    data[off:off + 4] = replacement
    edits.append(dict(rule='N001 非递增时间戳', va=hex(ts['va']),
                      before=ts['before'].hex(), after=replacement.hex()))
    mapping.append(dict(symbol=ts['symbol'], new=hex(ts['va']), guarded=True,
                        method='symbol-scoped returnBuffer parameter/timestamp semantic discovery'))

    Elf(bytes(data))
    return bytes(data), dict(edits=edits, mapping=mapping, runtime_tested=False,
                            complete_camera_patch=False, warning='中间产物，缺少 SAT/XPAN，不可刷入')


def inspect_yuv_sites(image: Elf) -> dict:
    """Dynamically locate AHardwareBuffer_lockPlanes & formatIsYuv hook points and registers."""
    lock_name, lock_a, lock_z = image.find_unique_symbol(
        'AHardwareBuffer_lockPlanes', 'AHardwareBuffer_lockPlanes',
    )
    cls_name, cls_a, cls_z = image.find_unique_symbol(
        lambda s: 'AHardwareBuffer_formatIsYuv' in s, 'AHardwareBuffer_formatIsYuv',
    )
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    ins = list(md.disasm(image.read(lock_a, lock_z), lock_a))
    if len(ins) * 4 != lock_z:
        raise Unsupported('AHardwareBuffer_lockPlanes 指令解码不完整')
    index_by_va = {item.address: idx for idx, item in enumerate(ins)}

    def block_calls_plt(start_va: int, substr: str) -> bool:
        if start_va not in index_by_va:
            return False
        for item in ins[index_by_va[start_va]:min(len(ins), index_by_va[start_va] + 20)]:
            if item.mnemonic == 'bl':
                callee = image.plt.get(item.operands[-1].imm, '')
                if substr in callee:
                    return True
            if item.mnemonic in ('b', 'ret', 'retaa', 'retab'):
                break
        return False

    candidates = []
    for idx, item in enumerate(ins):
        if item.mnemonic != 'mov':
            continue
        parts = [p.strip() for p in item.op_str.split(',')]
        if len(parts) != 2 or parts[1] != '#0x3858':
            continue
        tmp_reg = parse_gpr_num(parts[0], 'w')
        if tmp_reg is None:
            continue
        movk_idx = next(
            (k for k in range(idx + 1, min(len(ins), idx + 5))
             if ins[k].mnemonic == 'movk'
             and [p.strip() for p in ins[k].op_str.split(',')] == [f'w{tmp_reg}', '#0x2020', 'lsl #16']),
            None,
        )
        if movk_idx is None:
            continue
        cmp_idx = next(
            (k for k in range(movk_idx + 1, min(len(ins), movk_idx + 8))
             if ins[k].mnemonic == 'cmp'
             and len(ins[k].op_str.split(',')) == 2
             and ins[k].op_str.split(',')[1].strip() == f'w{tmp_reg}'),
            None,
        )
        if cmp_idx is None:
            continue
        fmt_reg = parse_gpr_num(ins[cmp_idx].op_str.split(',')[0], 'w')
        if fmt_reg is None or fmt_reg == tmp_reg:
            continue
        bgt_idx = next(
            (k for k in range(cmp_idx + 1, min(len(ins) - 2, cmp_idx + 8))
             if ins[k].mnemonic == 'b.gt'),
            None,
        )
        if bgt_idx is None:
            continue
        fourcc_va = ins[bgt_idx].operands[-1].imm
        c1, c2 = ins[bgt_idx + 1], ins[bgt_idx + 2]
        if (c1.mnemonic != 'cmp'
                or [p.strip() for p in c1.op_str.split(',')] != [f'w{fmt_reg}', '#0x3c']
                or c2.mnemonic != 'b.hi'):
            continue
        rgb_lock_va = c2.operands[-1].imm
        if not block_calls_plt(rgb_lock_va, 'GraphicBuffer9lockAsyncE'):
            continue
        if fourcc_va not in index_by_va:
            continue
        yuv_targets = set()
        for f_item in ins[index_by_va[fourcc_va]:min(len(ins), index_by_va[fourcc_va] + 20)]:
            if f_item.address == rgb_lock_va or f_item.mnemonic in ('b', 'ret', 'bl'):
                break
            if f_item.mnemonic == 'b.eq':
                yuv_targets.add(f_item.operands[-1].imm)
        if len(yuv_targets) != 1:
            continue
        yuv_lock_va = yuv_targets.pop()
        if not block_calls_plt(yuv_lock_va, 'lockAsyncYCbCr'):
            continue
        candidates.append((ins[bgt_idx].address, fmt_reg, yuv_lock_va, rgb_lock_va))

    if len(candidates) != 1:
        raise Unsupported(f'AHardwareBuffer_lockPlanes YUV 分发锚点不唯一（{len(candidates)} 个匹配）')
    hook_va, fmt_reg, yuv_lock_va, rgb_lock_va = candidates[0]

    cls_ins = list(md.disasm(image.read(cls_a, min(cls_z, 16)), cls_a))
    if len(cls_ins) < 2:
        raise Unsupported('AHardwareBuffer_formatIsYuv 过短，无法安全挂钩')
    cls_target = cls_ins[1] if cls_ins[0].mnemonic == 'bti' else cls_ins[0]
    cls_hook_va = cls_target.address
    cls_word = struct.unpack('<I', cls_target.bytes)[0]
    if not is_safe_displaced_insn(cls_target, cls_word):
        raise Unsupported(f'AHardwareBuffer_formatIsYuv 入口指令不支持原位搬移：{cls_target.mnemonic} {cls_target.op_str}')

    return dict(
        lock_symbol=lock_name,
        cls_symbol=cls_name,
        hook_va=hook_va,
        fmt_reg=fmt_reg,
        yuv_lock_va=yuv_lock_va,
        rgb_lock_va=rgb_lock_va,
        cls_hook_va=cls_hook_va,
        cls_displaced_word=cls_word,
    )


def build_yuv_helper(helper_va: int, info: dict) -> tuple[bytes, int]:
    """Emit AArch64 lockPlanes trampoline + OEM YUV format classifier dynamically."""
    fmt_reg = info['fmt_reg']
    yuv_lock_va = info['yuv_lock_va']
    rgb_lock_va = info['rgb_lock_va']
    cls_hook_va = info['cls_hook_va']
    cls_word = info['cls_displaced_word']

    def stp_x(rt1, rt2, off):
        return 0xa9000000 | (((off // 8) & 0x7f) << 15) | ((rt2 & 31) << 10) | (31 << 5) | (rt1 & 31)

    def ldp_x(rt1, rt2, off):
        return 0xa9400000 | (((off // 8) & 0x7f) << 15) | ((rt2 & 31) << 10) | (31 << 5) | (rt1 & 31)

    def b_cond(cond, delta):
        if delta % 4 or not -(1 << 20) <= delta < (1 << 20):
            raise Unsupported('YUV 跳板条件跳转越界')
        return 0x54000000 | (((delta // 4) & 0x7ffff) << 5) | cond

    def tbnz_w(rt, bit, delta):
        if delta % 4 or not -(1 << 15) <= delta < (1 << 15):
            raise Unsupported('YUV 跳板 TBNZ 越界')
        return 0x37000000 | ((bit & 31) << 19) | (((delta // 4) & 0x3fff) << 5) | (rt & 31)

    labels = {}
    spec = [
        # lockPlanes trampoline: preserve x0..x19, x29, x30 across classifier call.
        ('insn', lambda pc: 0xd10303ff),                                   # sub sp, sp, #0xc0
        ('insn', lambda pc: stp_x(29, 30, 0x00)),
        *[('insn', (lambda r: lambda pc: stp_x(r, r + 1, 0x10 + (r // 2) * 0x10))(reg))
          for reg in range(0, 20, 2)],
        ('insn', lambda pc: 0x910003fd),                                   # mov x29, sp
        ('insn', lambda pc: 0x2a0003e0 | ((fmt_reg & 31) << 16)),          # mov w0, w<fmt_reg>
        ('insn', lambda pc: struct.unpack('<I', branch(pc, labels['classifier'], 0x94000000))[0]),
        ('insn', lambda pc: 0x7100001f),                                   # cmp w0, #0
        *[('insn', (lambda r: lambda pc: ldp_x(r, r + 1, 0x10 + (r // 2) * 0x10))(reg))
          for reg in range(18, -2, -2)],
        ('insn', lambda pc: ldp_x(29, 30, 0x00)),
        ('insn', lambda pc: 0x910303ff),                                   # add sp, sp, #0xc0
        ('insn', lambda pc: b_cond(0x1, yuv_lock_va - pc)),                # b.ne yuv_lock_va
        ('insn', lambda pc: struct.unpack('<I', branch(pc, rgb_lock_va))[0]),
        ('align16', None),
        ('label', 'classifier'),
        ('insn', lambda pc: 0xd503245f),                                   # bti c
        # Use only caller-dead w12..w15 so w0..w11 remain intact on fallthrough.
        ('insn', lambda pc: 0x2a0003ec),                                   # mov w12, w0
        ('insn', lambda pc: 0x5281800d),                                   # mov w13, #0xc00
        ('insn', lambda pc: 0x72aff46d),                                   # movk w13, #0x7fa3, lsl #16
        ('insn', lambda pc: 0x4a0d018e),                                   # eor w14, w12, w13
        ('insn', lambda pc: 0x710029df),                                   # cmp w14, #0xa
        ('insn', lambda pc: b_cond(0x8, labels['check_113'] - pc)),        # b.hi check_113
        ('insn', lambda pc: 0x5280db6f),                                   # mov w15, #0x6db
        ('insn', lambda pc: 0x1ace25ef),                                   # lsr w15, w15, w14
        ('insn', lambda pc: tbnz_w(15, 0, labels['ret_true'] - pc)),
        ('label', 'check_113'),
        ('insn', lambda pc: 0x51044d8e),                                   # sub w14, w12, #0x113
        ('insn', lambda pc: 0x71000ddf),                                   # cmp w14, #3
        ('insn', lambda pc: b_cond(0x8, labels['check_124'] - pc)),        # b.hi check_124
        ('insn', lambda pc: 0x5280016f),                                   # mov w15, #0xb
        ('insn', lambda pc: 0x1ace25ef),                                   # lsr w15, w15, w14
        ('insn', lambda pc: tbnz_w(15, 0, labels['ret_true'] - pc)),
        ('label', 'check_124'),
        ('insn', lambda pc: 0x7104919f),                                   # cmp w12, #0x124
        ('insn', lambda pc: b_cond(0x0, labels['ret_true'] - pc)),         # b.eq ret_true
        ('insn', lambda pc: cls_word),                                     # displaced classifier insn
        ('insn', lambda pc: struct.unpack('<I', branch(pc, cls_hook_va + 4))[0]),
        ('label', 'ret_true'),
        ('insn', lambda pc: 0x52800020),                                   # mov w0, #1
        ('insn', lambda pc: 0xd65f03c0),                                   # ret
    ]

    cursor = helper_va
    expanded = []
    for kind, item in spec:
        if kind == 'align16':
            while (cursor - helper_va) % 16:
                expanded.append(('insn', lambda pc: 0xd503201f))
                cursor += 4
        elif kind == 'label':
            labels[item] = cursor
        else:
            expanded.append((kind, item))
            cursor += 4

    blob = bytearray()
    pc = helper_va
    for _, emitter in expanded:
        blob += struct.pack('<I', emitter(pc))
        pc += 4

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoded = list(md.disasm(bytes(blob), helper_va))
    if len(decoded) * 4 != len(blob):
        raise Unsupported('动态生成的 YUV 跳板指令解码验证失败')
    return bytes(blob), labels['classifier'] - helper_va


def audit_native(target: bytes, baseline: bytes | None, sites):
    new = Elf(target)
    old = Elf(baseline) if baseline is not None else None
    r = Rebaser(old, new) if old is not None else None
    rows = []
    for name, address in sites:
        try:
            mapped = None
            if 'connect1' in name:
                from advanced import C1_CONNECT_PREFIX, inspect_connect_helper
                mapped = inspect_connect_helper(new, C1_CONNECT_PREFIX, 'connectHelper C1')['va']
            elif 'connect2' in name:
                from advanced import C2_CONNECT_PREFIX, inspect_connect_helper
                mapped = inspect_connect_helper(new, C2_CONNECT_PREFIX, 'connectHelper C2')['va']
            elif 'configure' in name:
                from advanced import inspect_configure_site
                mapped = inspect_configure_site(new)['va']
            elif 'timestamp' in name:
                mapped = inspect_return_buffer(new)['va']
            elif 'size' in name:
                mapped = inspect_round_buffer_sites(new)['gate_va']
            elif 'lockPlanes' in name:
                mapped = inspect_yuv_sites(new)['hook_va']
            elif 'classifier' in name:
                mapped = inspect_yuv_sites(new)['cls_hook_va']
            elif name in ('N006 skip', 'N006 consumer'):
                from advanced import inspect_gbs_sites
                gbs_info = inspect_gbs_sites(new)
                mapped = gbs_info['hook_va'] if 'skip' in name else gbs_info['entry_va']
            elif r is not None:
                window = {'before': 6, 'after': 8} if address == 0x23ea28 else {}
                mapped = r.locate(address, **window)
            else:
                raise Unsupported('缺少 baseline 且非已知动态规则：' + name)
            rows.append(dict(rule=name, state='定位成功，待语义/ABI复核',
                             old=hex(address), new=hex(mapped)))
        except Exception as e:
            rows.append(dict(rule=name, state='阻止自动写入', error=str(e)))
    return new.describe(), rows


def allocate_rx(image: Elf, data: bytearray, size: int):
    segments=list(image.elf.iter_segments())
    choices=[]
    for index, seg in enumerate(segments):
        if seg['p_type']!='PT_LOAD' or seg['p_flags']!=5 or seg['p_filesz']!=seg['p_memsz']:continue
        end=int(seg['p_offset']+seg['p_filesz']);start=(end+31)&~31
        va=int(seg['p_vaddr']+start-seg['p_offset'])
        stop=start+size
        if stop>len(data) or any(data[end:stop]):continue
        if any(s['p_type']=='PT_LOAD' and s is not seg and
               s['p_offset']<stop and s['p_offset']+s['p_filesz']>end for s in segments):continue
        if any(s['p_type']=='PT_LOAD' and s is not seg and s['p_vaddr']<va+size
               and s['p_vaddr']+s['p_memsz']>seg['p_vaddr']+seg['p_memsz'] for s in segments):continue
        # Zero bytes in a named section are not necessarily padding.
        if any(s['sh_type']!='SHT_NOBITS' and s['sh_size'] and s['sh_offset']<stop
               and s['sh_offset']+s['sh_size']>end for s in image.elf.iter_sections()):continue
        choices.append((index,seg,start,va,stop))
    if not choices:raise Unsupported('没有足够且无节区占用的 RX 尾部空洞')
    index,seg,start,va,stop=choices[0]
    header=image.elf['e_phoff']+index*image.elf['e_phentsize']
    length=stop-seg['p_offset']
    struct.pack_into('<Q',data,header+32,length)
    struct.pack_into('<Q',data,header+40,length)
    return start,va


def relocate_branch(word, old_pc, new_pc, target):
    delta=target-new_pc
    if word & 0x7c000000 == 0x14000000:
        return branch(new_pc,target,word&0xfc000000)
    if word & 0x7e000000 == 0x34000000 or word & 0xff000010 == 0x54000000:
        bits,mask=19,0x00ffffe0
    elif word & 0x7e000000 == 0x36000000:
        bits,mask=14,0x0007ffe0
    else:raise Unsupported(f'不支持的跳板重定位 0x{old_pc:x}')
    if delta%4 or not -(1<<(bits+1))<=delta<(1<<(bits+1)):raise Unsupported('条件分支越界')
    return struct.pack('<I',(word&~mask)|(((delta//4)&((1<<bits)-1))<<5))


def patch_yuv(target: bytes, baseline: bytes | None = None, helper: bytes | None = None, kind: str = 'libandroid.so'):
    if kind not in ('libnativewindow.so', 'libandroid.so'):
        raise Unsupported('不是 YUV 提供者')
    if baseline is not None:
        Elf(baseline)
    new = Elf(target)
    info = inspect_yuv_sites(new)
    probe_blob, _ = build_yuv_helper(0x80000, info)
    data = bytearray(target)
    file_start, new_base = allocate_rx(new, data, len(probe_blob))
    patched, cls_offset = build_yuv_helper(new_base, info)
    if len(patched) != len(probe_blob):
        raise Unsupported('YUV 动态跳板长度不一致')
    data[file_start:file_start + len(patched)] = patched

    edits = []
    for va, dest in [(info['hook_va'], new_base), (info['cls_hook_va'], new_base + cls_offset)]:
        off = new.offset(va, 4, executable=True)
        replacement = branch(va, dest)
        edits.append(dict(va=hex(va), before=data[off:off + 4].hex(), after=replacement.hex()))
        data[off:off + 4] = replacement

    check = Elf(bytes(data))
    if check.read(new_base, len(patched)) != patched:
        raise Unsupported('输出跳板映射验证失败')
    mapping = [
        dict(symbol=info['lock_symbol'], new=hex(info['hook_va']),
             format_register=f"w{info['fmt_reg']}",
             yuv_lock_target=hex(info['yuv_lock_va']),
             rgb_lock_target=hex(info['rgb_lock_va']),
             guarded=True, method='symbol-scoped lockPlanes FOURCC/PLT semantic discovery'),
        dict(symbol=info['cls_symbol'], new=hex(info['cls_hook_va']),
             displaced_word=f"0x{info['cls_displaced_word']:08x}",
             guarded=True, method='symbol-scoped formatIsYuv entry instruction discovery'),
    ]
    return bytes(data), dict(
        rule='N004',
        provider=kind,
        helper_va=hex(new_base),
        classifier_va=hex(new_base + cls_offset),
        format_register=f"w{info['fmt_reg']}",
        mapping=mapping,
        edits=edits,
        runtime_tested=False,
        warning='仅本地静态验证；与其他补丁组合前不可单独刷入',
    )
