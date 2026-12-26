"""Explicit compatibility-bound native generators, all outputs experimental."""
import struct
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from native import (
    Elf,
    Rebaser,
    Unsupported,
    allocate_rx,
    branch,
    inspect_round_buffer_sites,
    is_branch_or_call,
    is_safe_displaced_insn,
    masked_word,
    parse_callee_reg,
    parse_gpr_num,
    patch_basic,
    relocate_branch,
)


def equivalent_leaf_wrapper(old,new,name):
    """Narrow proof for the 7-instruction surfaceToSurfaceType wrapper only."""
    if name!='_ZN7android9flagtools20surfaceToSurfaceTypeERKNS_2spINS_7SurfaceEEE':
        raise Unsupported('非已支持的兼容桥 wrapper')
    oa,on=old.symbols[name];na,nn=new.symbols[name]
    if on!=28 or nn!=28:raise Unsupported('surface wrapper 长度变化')
    md=Cs(CS_ARCH_ARM64,CS_MODE_ARM);md.detail=True
    expected=[('bti','c'),('ldr','x0, [x0]'),('str','x0, [x8]'),
              ('cbz',None),('mov','x1, x8'),('b',None),('ret','')]
    callees=[]
    for e,start in [(old,oa),(new,na)]:
        ins=list(md.disasm(e.read(start,28),start))
        if len(ins)!=7:raise Unsupported('wrapper 解码不完整')
        for i,(mnemonic,op) in enumerate(expected):
            if ins[i].mnemonic!=mnemonic or (op is not None and ins[i].op_str!=op):raise Unsupported('wrapper 数据/参数流变化')
        if ins[3].op_str.split(',')[0]!='x0' or ins[3].operands[-1].imm!=start+24:
            raise Unsupported('wrapper 空指针路径变化')
        callee=e.plt.get(ins[5].operands[-1].imm)
        if callee!='_ZNK7android7RefBase9incStrongEPKv':raise Unsupported('wrapper 尾调用不再是 RefBase::incStrong')
        callees.append(callee)
    return dict(check='7 条完整指令及实参/返回对象/内部跳转/PLT 符号匹配',callee=callees[0])


def sleb(data,pos):
    value=0;shift=0
    for _ in range(10):
        if pos>=len(data):raise Unsupported('截断的 APS2')
        byte=data[pos];pos+=1;value|=(byte&127)<<shift;shift+=7
        if not byte&128:
            if byte&64:value-=1<<shift
            return value,pos
    raise Unsupported('无效 APS2 整数')


def packed_relocations(data):
    if data[:4]!=b'APS2':raise Unsupported('未知 packed relocation 格式')
    pos=4;count,pos=sleb(data,pos);offset,pos=sleb(data,pos);addend=0;done=0
    if not 0<=count<=2000000:raise Unsupported('relocation 数量越界')
    while done<count:
        size,pos=sleb(data,pos);flags,pos=sleb(data,pos)
        if size<=0 or size>count-done or flags&~15:raise Unsupported('无效 APS2 分组')
        grouped_info=flags&1;grouped_offset=flags&2;grouped_addend=flags&4;has_addend=flags&8
        if grouped_offset:offset_delta,pos=sleb(data,pos)
        if grouped_info:info,pos=sleb(data,pos)
        if has_addend and grouped_addend:addend_delta,pos=sleb(data,pos)
        for _ in range(size):
            if not grouped_offset:offset_delta,pos=sleb(data,pos)
            offset+=offset_delta
            if not grouped_info:info,pos=sleb(data,pos)
            if has_addend:
                if not grouped_addend:addend_delta,pos=sleb(data,pos)
                addend+=addend_delta
            else:addend=0
            yield offset,info>>32,info&0xffffffff,addend
        done+=size


def pointer_symbols(image):
    values={}
    for section in image.elf.iter_sections():
        records=[]
        if section['sh_type']=='SHT_RELA':
            records=((r['r_offset'],r['r_info_sym'],r['r_info_type'],r['r_addend']) for r in section.iter_relocations())
        elif section['sh_type']==0x60000002 or section.name in ('.android.rela.dyn','.android.rela'):
            records=packed_relocations(section.data())
        else:continue
        table=image.elf.get_section(section['sh_link']) if section['sh_link'] else image.elf.get_section_by_name('.dynsym')
        for offset,index,kind,addend in records:
            if index:
                symbol=table.get_symbol(index)
                values[offset]=(symbol.name,int(symbol['st_value'])+addend)
            elif kind==1027:values[offset]=('',addend)
    return values


def vtable_slot(image,vtable,slot):
    table=image.elf.get_section_by_name('.dynsym')
    matches=[s for s in table.iter_symbols() if s.name==vtable and s['st_shndx']!='SHN_UNDEF']
    if len(matches)!=1:raise Unsupported('无法唯一识别虚表 '+vtable)
    symbol=matches[0]
    if slot+24>symbol['st_size']:raise Unsupported('虚表槽越界')
    return pointer_symbols(image).get(symbol['st_value']+16+slot,('',0))


def replace_dynamic_string(data,old,new,tag_kind):
    image=Elf(data);dynamic=image.elf.get_section_by_name('.dynamic')
    strings=image.elf.get_section(dynamic['sh_link'])
    tags=[]
    for tag in dynamic.iter_tags():
        if tag.entry.d_tag==tag_kind:
            text=tag.needed if tag_kind=='DT_NEEDED' else tag.soname
            if text==old:tags.append(tag.entry.d_val)
    if len(tags)!=1:raise Unsupported(f'{tag_kind}: 无法唯一识别 {old}')
    if len(new)>len(old):raise Unsupported('动态字符串空间不足，需 ELF 重建')
    for tag in dynamic.iter_tags():
        if tag.entry.d_tag in ('DT_NEEDED','DT_SONAME','DT_RPATH','DT_RUNPATH'):
            value=tag.entry.d_val
            if tags[0]<value<=tags[0]+len(old):raise Unsupported('动态条目共享待改名字符串的后缀')
    offset=strings['sh_offset']+tags[0]
    if data[offset:offset+len(old)+1]!=old.encode()+b'\0':raise Unsupported('动态字符串原件不一致')
    # No symbol/other string may share the rewritten suffix.
    dynsym=image.elf.get_section_by_name('.dynsym')
    if any(tags[0]<=s['st_name']<=tags[0]+len(old) for s in dynsym.iter_symbols() if s.name):
        raise Unsupported('SONAME/NEEDED 与动态符号共享字符串，拒绝原位覆盖')
    result=bytearray(data);result[offset:offset+len(old)+1]=new.encode()+b'\0'*(len(old)+1-len(new))
    return bytes(result)


def relocate_helper(blob,old_base,new_base,code_size,mapper,overrides=None):
    overrides=overrides or {};out=bytearray(blob)
    md=Cs(CS_ARCH_ARM64,CS_MODE_ARM);md.detail=True
    records=[]
    for offset in range(0,code_size,4):
        raw=blob[offset:offset+4];word=struct.unpack('<I',raw)[0]
        if raw==b'\0'*4:continue
        ins=next(md.disasm(raw,old_base+offset),None)
        if ins is None:raise Unsupported('跳板解码失败')
        isbranch=ins.mnemonic in ('b','bl','cbz','cbnz','tbz','tbnz') or ins.mnemonic.startswith('b.')
        if isbranch or ins.mnemonic=='adr':
            target=ins.operands[-1].imm
            if old_base<=target<old_base+len(blob):mapped=new_base+target-old_base
            elif target in overrides:mapped=overrides[target]
            else:mapped=mapper.locate(target)
            if ins.mnemonic=='adr':
                delta=mapped-(new_base+offset)
                if not -(1<<20)<=delta<(1<<20):raise Unsupported('ADR 越界')
                bits=delta&0x1fffff
                replacement=struct.pack('<I',(word&0x9f00001f)|((bits&3)<<29)|((bits>>2)<<5))
            else:replacement=relocate_branch(word,old_base+offset,new_base+offset,mapped)
            out[offset:offset+4]=replacement
            records.append(dict(at=hex(new_base+offset),kind=ins.mnemonic,target=hex(mapped)))
        elif ins.mnemonic=='adrp' or (word&0x3b000000)==0x18000000:
            raise Unsupported('跳板存在尚未支持的字面量/页地址重定位')
    return bytes(out),records


C1_CONNECT_PREFIX = (
    '_ZN7android13CameraService13connectHelperINS_8hardware13ICameraClientENS0_6ClientEEE'
)
C2_CONNECT_PREFIX = (
    '_ZN7android13CameraService13connectHelperINS_8hardware7camera222ICameraDeviceCallbacksENS_18CameraDeviceClientEEE'
)


def _callee_names_at(image: Elf, target_va: int) -> list[str]:
    if target_va in image.plt:
        return [image.plt[target_va]]
    return [
        name for name, values in image.symbols.ranges.items()
        for start, _ in values if start == target_va
    ]


def _insn_touches_sp(ins) -> bool:
    ops = ins.op_str
    if not ops:
        return False
    first = ops.split(',', 1)[0].strip()
    if first in ('sp', 'wsp'):
        return True
    if 'sp' in ops and ('!' in ops or '],' in ops):
        return True
    return False


def _insn_writes_gpr(ins, reg_num: int) -> bool:
    mn = ins.mnemonic
    if is_branch_or_call(ins) or mn.startswith(('str', 'stp', 'stur', 'stlr', 'cmp', 'cmn', 'tst')):
        return False
    parts = [p.strip() for p in ins.op_str.split(',')] if ins.op_str else []
    write_count = 2 if mn.startswith(('ldp', 'ldxp', 'ldaxp')) else 1
    targets = {f'x{reg_num}', f'w{reg_num}'}
    return any(p in targets for p in parts[:write_count])


def inspect_connect_helper(image: Elf, sym_prefix: str, label: str = 'connectHelper') -> dict:
    """Dynamically analyze CameraService::connectHelper prologue, x4 register, and packageName offset."""
    name, start, size = image.find_unique_symbol(
        lambda s: s.startswith(sym_prefix) and 'AttributionSourceState' in s,
        label,
    )
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    scan_bytes = min(size, 0x200)
    ins = list(md.disasm(image.read(start, scan_bytes), start))
    if len(ins) * 4 != scan_bytes:
        raise Unsupported(f'{label} 入口指令解码不完整')

    first_branch_idx = next((idx for idx, item in enumerate(ins) if is_branch_or_call(item)), None)
    if first_branch_idx is None or first_branch_idx < 6:
        raise Unsupported(f'{label} 入口基本块过短或异常')
    entry = ins[:first_branch_idx]

    last_sp_idx = -1
    has_fp = False
    attr_moves = []
    for idx, item in enumerate(entry):
        if _insn_touches_sp(item):
            last_sp_idx = idx
        if item.mnemonic in ('mov', 'add') and item.op_str.startswith('x29, sp'):
            has_fp = True
        if item.mnemonic == 'mov':
            parts = [p.strip() for p in item.op_str.split(',')]
            if len(parts) == 2 and parts[1] == 'x4':
                reg = parse_callee_reg(parts[0], 'x')
                if reg is not None:
                    attr_moves.append((idx, reg))
    if not has_fp or last_sp_idx < 0:
        raise Unsupported(f'{label} 未识别标准栈帧建立序列')
    if len(attr_moves) != 1:
        raise Unsupported(f'{label} 入口基本块 x4 (AttributionSourceState) 寄存器保存不唯一（{len(attr_moves)} 个）')
    attr_idx, attr_reg = attr_moves[0]
    if any(_insn_writes_gpr(item, attr_reg) for item in entry[attr_idx + 1:]):
        raise Unsupported(f'{label} 入口基本块内 x{attr_reg} 被提前覆写')

    safe_after = []
    for idx in range(max(last_sp_idx, attr_idx) + 1, first_branch_idx):
        word = struct.unpack('<I', entry[idx].bytes)[0]
        if is_safe_displaced_insn(entry[idx], word):
            safe_after.append((entry[idx], word))

    pre_displaced = False
    if safe_after:
        hook_ins, displaced_word = safe_after[-1]
    elif attr_idx > last_sp_idx:
        attr_word = struct.unpack('<I', entry[attr_idx].bytes)[0]
        if not is_safe_displaced_insn(entry[attr_idx], attr_word):
            raise Unsupported(f'{label} 无安全可搬移指令')
        hook_ins, displaced_word = entry[attr_idx], attr_word
        pre_displaced = True
    else:
        raise Unsupported(f'{label} 在 mov x{attr_reg}, x4 之后未找到安全挂钩指令')

    # Dynamically extract/verify AttributionSourceState::packageName offset from prologue usage.
    live_attr_regs = {attr_reg}
    verified_offs = set()
    candidate_offs = set()
    for idx in range(attr_idx + 1, len(ins)):
        item = ins[idx]
        if item.mnemonic == 'add':
            parts = [p.strip() for p in item.op_str.split(',')]
            if len(parts) == 3 and parts[0] == 'x0' and parts[2].startswith('#'):
                rn = parse_gpr_num(parts[1], 'x')
                if rn in live_attr_regs:
                    imm = int(parts[2].lstrip('#'), 0)
                    if 0x08 <= imm <= 0x80 and imm % 8 == 0:
                        candidate_offs.add(imm)
                        for look in ins[idx + 1:min(len(ins), idx + 15)]:
                            if look.mnemonic == 'bl':
                                callees = _callee_names_at(image, look.operands[-1].imm)
                                if any('optional' in c and 'value_or' in c for c in callees):
                                    verified_offs.add(imm)
                                break
                            if _insn_writes_gpr(look, 0) or (is_branch_or_call(look) and look.mnemonic != 'bl'):
                                break
        if item.mnemonic == 'mov':
            parts = [p.strip() for p in item.op_str.split(',')]
            if len(parts) == 2:
                dst = (parse_gpr_num(parts[0], 'x') if parts[0].startswith('x')
                       else parse_gpr_num(parts[0], 'w'))
                src = parse_gpr_num(parts[1], 'x') if parts[1].startswith('x') else None
                if dst is not None:
                    if src in live_attr_regs and parts[0].startswith('x'):
                        live_attr_regs.add(dst)
                    else:
                        live_attr_regs.discard(dst)
                continue
        for tracked in list(live_attr_regs):
            if _insn_writes_gpr(item, tracked):
                live_attr_regs.discard(tracked)
        if not live_attr_regs:
            break

    if len(verified_offs) > 1:
        raise Unsupported(f'{label} AttributionSourceState::packageName 偏移存在歧义：{sorted(verified_offs)}')
    if len(verified_offs) == 1:
        pkg_off = next(iter(verified_offs))
        pkg_source = 'optional<string>::value_or call'
    elif len(candidate_offs) == 1:
        pkg_off = next(iter(candidate_offs))
        pkg_source = 'prologue AttributionSourceState field add'
    else:
        pkg_off = 0x18
        pkg_source = 'AttributionSourceState AIDL parcelable default'

    return dict(
        symbol=name,
        va=hook_ins.address,
        func_start=start,
        func_size=size,
        attr_reg=attr_reg,
        pkg_off=pkg_off,
        pkg_off_source=pkg_source,
        displaced_word=displaced_word,
        displaced_text=f'{hook_ins.mnemonic} {hook_ins.op_str}',
        pre_displaced=pre_displaced,
    )


def inspect_configure_site(image: Elf) -> dict:
    """Dynamically track x0 (this), x2 (sessionParams), and displaced load in configureStreamsLocked."""
    name, ns, nz = image.find_unique_symbol(
        lambda s: s.startswith('_ZN7android13Camera3Device22configureStreamsLockedE'),
        'Camera3Device::configureStreamsLocked',
    )
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    scan_bytes = min(nz, 0x180)
    ins = list(md.disasm(image.read(ns, scan_bytes), ns))
    if len(ins) * 4 != scan_bytes:
        raise Unsupported('configureStreamsLocked 入口指令解码不完整')

    call_idx = next((idx for idx, item in enumerate(ins) if is_branch_or_call(item)), None)
    if call_idx is None or call_idx + 4 >= len(ins):
        raise Unsupported('configureStreamsLocked 缺少预期入口调用块')
    call = ins[call_idx]
    if call.mnemonic != 'bl' or image.plt.get(call.operands[-1].imm) != 'atrace_get_enabled_tags':
        raise Unsupported('configureStreamsLocked 首个调用不是 atrace_get_enabled_tags')

    this_moves = []
    params_moves = []
    for idx, item in enumerate(ins[:call_idx]):
        if item.mnemonic == 'mov':
            parts = [p.strip() for p in item.op_str.split(',')]
            if len(parts) == 2:
                if parts[1] == 'x0':
                    reg = parse_callee_reg(parts[0], 'x')
                    if reg is not None:
                        this_moves.append((idx, reg))
                elif parts[1] == 'x2':
                    reg = parse_callee_reg(parts[0], 'x')
                    if reg is not None:
                        params_moves.append((idx, reg))
    if len(this_moves) != 1 or len(params_moves) != 1:
        raise Unsupported('configureStreamsLocked 入口 this/sessionParams 寄存器追踪不唯一')
    this_idx, this_reg = this_moves[0]
    params_idx, params_reg = params_moves[0]
    if this_reg == params_reg:
        raise Unsupported('configureStreamsLocked this 与 sessionParams 寄存器冲突')
    if any(_insn_writes_gpr(item, this_reg) for item in ins[this_idx + 1:call_idx]):
        raise Unsupported('configureStreamsLocked this 寄存器在入口被提前覆写')
    if any(_insn_writes_gpr(item, params_reg) for item in ins[params_idx + 1:call_idx]):
        raise Unsupported('configureStreamsLocked sessionParams 寄存器在入口被提前覆写')

    trace, load, gate, arg = ins[call_idx + 1:call_idx + 5]
    trace_parts = [p.strip() for p in trace.op_str.split(',')]
    if trace.mnemonic != 'tbnz' or trace_parts[:2] != ['w0', '#0xa']:
        raise Unsupported('configureStreamsLocked trace 分支结构变化')
    if not (ns <= trace.operands[-1].imm < ns + nz):
        raise Unsupported('configureStreamsLocked trace 分支越出当前函数')

    load_word = struct.unpack('<I', load.bytes)[0]
    if load.mnemonic != 'ldr' or not is_safe_displaced_insn(load, load_word):
        raise Unsupported('configureStreamsLocked 待搬移加载指令异常')
    load_parts = [p.strip() for p in load.op_str.split(',', 1)]
    tmp_reg = parse_gpr_num(load_parts[0], 'x') if len(load_parts) == 2 else None
    if tmp_reg is None or not (0 <= tmp_reg <= 17):
        raise Unsupported('configureStreamsLocked 临时加载寄存器异常')
    mem_expr = load_parts[1]
    if not (mem_expr.startswith(f'[x{this_reg}') and mem_expr.endswith(']')):
        raise Unsupported(f'configureStreamsLocked 加载基址不是 x{this_reg}：{load.op_str}')
    inner = mem_expr[1:-1]
    field_off = 0
    if ',' in inner:
        off_str = inner.split(',', 1)[1].strip()
        if not off_str.startswith('#'):
            raise Unsupported(f'configureStreamsLocked 非立即数成员偏移：{load.op_str}')
        field_off = int(off_str.lstrip('#'), 0)

    if (gate.mnemonic != 'cbnz'
            or gate.op_str.split(',')[0].strip() != f'x{tmp_reg}'
            or gate.operands[-1].imm != load.address + 16):
        raise Unsupported('configureStreamsLocked 成员判空分支结构变化')
    if arg.mnemonic != 'mov' or [p.strip() for p in arg.op_str.split(',')] != ['x0', f'x{params_reg}']:
        raise Unsupported('configureStreamsLocked sessionParams 传参锚点变化')

    return dict(
        symbol=name,
        va=load.address,
        this_reg=this_reg,
        params_reg=params_reg,
        field_off=field_off,
        tmp_reg=tmp_reg,
        displaced_word=load_word,
        displaced_text=f'{load.mnemonic} {load.op_str}',
    )


def configure_site(mapper_or_image):
    image = mapper_or_image.new if hasattr(mapper_or_image, 'new') else mapper_or_image
    info = inspect_configure_site(image)
    if hasattr(mapper_or_image, 'mapping'):
        mapper_or_image.mapping.append(dict(
            symbol=info['symbol'],
            new=hex(info['va']),
            this_register=f"x{info['this_reg']}",
            params_register=f"x{info['params_reg']}",
            field_offset=hex(info['field_off']),
            guarded=True,
            method='dynamic symbol-scoped parameter-origin / trace-call / displaced-load sequence',
        ))
    return info['va']


PRIVILEGED_CAMERA_PACKAGES = (
    b'com.oplus.camera',
    b'com.oneplus.camera',
    b'com.vivo.camera',
    b'com.android.camera',
    b'org.codeaurora.snapcam',
)

# Non-standard OEM aspect-ratio & sensor stream dimensions (matched bidirectionally: WxH and HxW).
COMMON_CUSTOM_STREAM_SIZES = (
    # OnePlus / Hasselblad XPAN & 65:24
    (1920, 864), (2136, 788), (2560, 944), (3840, 1416), (4096, 1512), (7872, 2912), (8192, 3024),
    # OnePlus & Vivo 1:1 square preview / snapshot
    (1080, 1080), (1088, 1088), (1440, 1440), (1600, 1600), (2160, 2160), (2448, 2448),
    (2992, 2992), (3000, 3000), (3060, 3060), (3072, 3072), (3472, 3472), (6144, 6144),
    # OnePlus & Vivo 16:9 custom preview / snapshot
    (2136, 1200), (2400, 1350), (2560, 1440), (3264, 1836), (4000, 2250), (4000, 2252),
    (4080, 2296), (4096, 2304), (4624, 2600), (8192, 4608),
    # OnePlus Full (2.20:1) & Vivo Full (20:9 = 2.222:1)
    (2400, 1080), (2412, 1080), (2640, 1200), (2800, 1260), (3168, 1440), (3200, 1440),
    (4000, 1800), (4080, 1836), (4096, 1840), (4096, 1864), (4624, 2104), (8192, 3728),
    # Vivo Zeiss cinematic (2.39:1 / 2.35:1), 3:2 street & 4000/4080/4624 sensor bases
    (1920, 804), (2160, 904), (2400, 1004), (3840, 1608), (4096, 1714),
    (4080, 2720), (4096, 2730), (4000, 3000), (4000, 3008), (4080, 3060), (4624, 3472),
)


def inspect_round_buffer_frame(image, preserve_va):
    """Dynamically extract live registers & frame-slot store from roundBufferDimensionNearest."""
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    store_raw = image.read(preserve_va - 4, 4)
    store_word = struct.unpack('<I', store_raw)[0]
    store_ins = next(md.disasm(store_raw, preserve_va - 4), None)
    if store_ins is None or store_ins.mnemonic != 'stp' or (store_word & 0xffc00000) != 0x29000000:
        raise Unsupported('roundBufferDimensionNearest 尺寸写回指令结构变化')
    stp_rt = store_word & 31
    stp_rt2 = (store_word >> 10) & 31
    stp_rn = (store_word >> 5) & 31
    if stp_rn != 29:
        raise Unsupported('roundBufferDimensionNearest 栈帧基址寄存器变化')

    # Inspect ABI call setup immediately at `preserve` (w1=width, w2=height, w3=format, x4=packageName).
    tail = list(md.disasm(image.read(preserve_va, 0x28), preserve_va))
    arg_sources = {}
    for ins in tail:
        if ins.mnemonic == 'bl':
            break
        if ins.mnemonic == 'mov':
            parts = [p.strip() for p in ins.op_str.split(',')]
            if len(parts) == 2:
                arg_sources[parts[0]] = parts[1]
    for required in ('w1', 'w2', 'w3', 'x4'):
        if required not in arg_sources:
            raise Unsupported(f'roundBufferDimensionNearest 缺少 {required} 参数传递锚点')

    def reg_num(text, prefix):
        if not text.startswith(prefix) or not text[1:].isdigit():
            raise Unsupported(f'未支持的寄存器操作数：{text}')
        num = int(text[1:])
        if not 19 <= num <= 28:
            raise Unsupported(f'参数未保存在预期 callee-saved 寄存器：{text}')
        return num

    width_reg = reg_num(arg_sources['w1'], 'w')
    height_reg = reg_num(arg_sources['w2'], 'w')
    format_reg = reg_num(arg_sources['w3'], 'w')
    pkg_reg = reg_num(arg_sources['x4'], 'x')
    if len({width_reg, height_reg, format_reg, pkg_reg}) != 4:
        raise Unsupported('roundBufferDimensionNearest 关键寄存器重用冲突')
    if stp_rt != height_reg or stp_rt2 != width_reg:
        raise Unsupported('roundBufferDimensionNearest 栈槽写回寄存器与调用实参不一致')
    return dict(
        width_reg=width_reg,
        height_reg=height_reg,
        format_reg=format_reg,
        pkg_reg=pkg_reg,
        store_word=store_word,
    )


def build_stream_size_helper(helper_va, normal_va, preserve_va, frame_info,
                             packages=PRIVILEGED_CAMERA_PACKAGES,
                             sizes=COMMON_CUSTOM_STREAM_SIZES):
    """Emit AArch64 two-tier bypass cave (OEM package format pass-through + WxH/HxW table).
    Uses only caller-dead scratch registers x8, x10..x14; preserves w9 for `cmn w9, #1` at `normal`."""
    w_reg = frame_info['width_reg']
    h_reg = frame_info['height_reg']
    f_reg = frame_info['format_reg']
    p_reg = frame_info['pkg_reg']
    store_word = frame_info['store_word']

    def sub_w_imm(rd, rn, imm12): return 0x51000000 | ((imm12 & 0xfff) << 10) | (rn << 5) | rd
    def cmp_w_imm(rn, imm12): return 0x7100001f | ((imm12 & 0xfff) << 10) | (rn << 5)
    def cmp_w_reg(rn, rm): return 0x6b00001f | (rm << 16) | (rn << 5)
    def b_cond(cond, delta):
        if delta % 4 or not -(1 << 20) <= delta < (1 << 20): raise Unsupported('跳板条件跳转越界')
        return 0x54000000 | (((delta // 4) & 0x7ffff) << 5) | cond
    def cbz_x(rt, delta): return 0xb4000000 | (((delta // 4) & 0x7ffff) << 5) | rt
    def cbz_w(rt, delta): return 0x34000000 | (((delta // 4) & 0x7ffff) << 5) | rt
    def cbnz_w(rt, delta): return 0x35000000 | (((delta // 4) & 0x7ffff) << 5) | rt
    def adr_x(rd, delta):
        if not -(1 << 20) <= delta < (1 << 20): raise Unsupported('跳板 ADR 越界')
        bits = delta & 0x1fffff
        return 0x10000000 | ((bits & 3) << 29) | ((bits >> 2) << 5) | rd

    # Layout instruction indices (each 4 bytes):
    #  0: sub w8, w_fmt, #0x21         ; 0x21=BLOB, 0x22=IMPL_DEFINED, 0x23=YUV_420_888
    #  1: cmp w8, #2
    #  2: b.ls check_pkg (idx 5)
    #  3: cmp w_fmt, #0x36             ; 0x36=YCBCR_P010
    #  4: b.ne check_sizes (idx 21)
    #  5: check_pkg: cbz x_pkg, check_sizes (idx 21)
    #  6: ldr x10, [x_pkg]             ; String8::mString
    #  7: cbz x10, check_sizes (idx 21)
    #  8: adr x11, pkg_table
    #  9: pkg_outer: ldrb w12, [x11]
    # 10: cbz w12, check_sizes (idx 21)
    # 11: mov x13, x10
    # 12: pkg_inner: ldrb w12, [x11], #1
    # 13: ldrb w14, [x13], #1
    # 14: cmp w12, w14
    # 15: b.ne pkg_skip (idx 18)
    # 16: cbnz w12, pkg_inner (idx 12)
    # 17: b allow_preserve (idx 33)
    # 18: pkg_skip: cbz w12, pkg_outer (idx 9)
    # 19: pkg_skip_loop: ldrb w12, [x11], #1
    # 20: cbnz w12, pkg_skip_loop (idx 19) -> wait: need `b pkg_outer` at 21!
    # Let's index cleanly using a two-pass label assembler!
    labels = {}
    spec = [
        ('insn', lambda pc: sub_w_imm(8, f_reg, 0x21)),
        ('insn', lambda pc: cmp_w_imm(8, 2)),
        ('insn', lambda pc: b_cond(0x9, labels['check_pkg'] - pc)),        # b.ls
        ('insn', lambda pc: cmp_w_imm(f_reg, 0x36)),
        ('insn', lambda pc: b_cond(0x1, labels['check_sizes'] - pc)),      # b.ne
        ('label', 'check_pkg'),
        ('insn', lambda pc: cbz_x(p_reg, labels['check_sizes'] - pc)),
        ('insn', lambda pc: 0xf9400000 | (p_reg << 5) | 10),               # ldr x10, [x_pkg]
        ('insn', lambda pc: cbz_x(10, labels['check_sizes'] - pc)),
        ('insn', lambda pc: adr_x(11, labels['pkg_table'] - pc)),
        ('label', 'pkg_outer'),
        ('insn', lambda pc: 0x39400000 | (11 << 5) | 12),                  # ldrb w12, [x11]
        ('insn', lambda pc: cbz_w(12, labels['check_sizes'] - pc)),
        ('insn', lambda pc: 0xaa0a03ed),                                   # mov x13, x10
        ('label', 'pkg_inner'),
        ('insn', lambda pc: 0x38401400 | (11 << 5) | 12),                  # ldrb w12, [x11], #1
        ('insn', lambda pc: 0x38401400 | (13 << 5) | 14),                  # ldrb w14, [x13], #1
        ('insn', lambda pc: cmp_w_reg(12, 14)),
        ('insn', lambda pc: b_cond(0x1, labels['pkg_skip'] - pc)),         # b.ne
        ('insn', lambda pc: cbnz_w(12, labels['pkg_inner'] - pc)),
        ('insn', lambda pc: struct.unpack('<I', branch(pc, labels['allow_preserve']))[0]),
        ('label', 'pkg_skip'),
        ('insn', lambda pc: cbz_w(12, labels['pkg_outer'] - pc)),
        ('label', 'pkg_skip_loop'),
        ('insn', lambda pc: 0x38401400 | (11 << 5) | 12),                  # ldrb w12, [x11], #1
        ('insn', lambda pc: cbnz_w(12, labels['pkg_skip_loop'] - pc)),
        ('insn', lambda pc: struct.unpack('<I', branch(pc, labels['pkg_outer']))[0]),
        ('label', 'check_sizes'),
        ('insn', lambda pc: adr_x(11, labels['size_table'] - pc)),
        ('label', 'size_loop'),
        ('insn', lambda pc: 0xb8404400 | (11 << 5) | 12),                  # ldr w12, [x11], #4
        ('insn', lambda pc: cbz_w(12, labels['reject_normal'] - pc)),
        ('insn', lambda pc: 0x12003c00 | (12 << 5) | 13),                  # and w13, w12, #0xffff
        ('insn', lambda pc: 0x53107c00 | (12 << 5) | 14),                  # lsr w14, w12, #16
        ('insn', lambda pc: cmp_w_reg(w_reg, 13)),
        ('insn', lambda pc: b_cond(0x1, labels['check_swapped'] - pc)),    # b.ne
        ('insn', lambda pc: cmp_w_reg(h_reg, 14)),
        ('insn', lambda pc: b_cond(0x0, labels['allow_preserve'] - pc)),   # b.eq
        ('label', 'check_swapped'),
        ('insn', lambda pc: cmp_w_reg(w_reg, 14)),
        ('insn', lambda pc: b_cond(0x1, labels['size_loop'] - pc)),        # b.ne
        ('insn', lambda pc: cmp_w_reg(h_reg, 13)),
        ('insn', lambda pc: b_cond(0x0, labels['allow_preserve'] - pc)),   # b.eq
        ('insn', lambda pc: struct.unpack('<I', branch(pc, labels['size_loop']))[0]),
        ('label', 'allow_preserve'),
        ('insn', lambda pc: store_word),
        ('insn', lambda pc: struct.unpack('<I', branch(pc, preserve_va))[0]),
        ('label', 'reject_normal'),
        ('insn', lambda pc: struct.unpack('<I', branch(pc, normal_va))[0]),
    ]

    cursor = helper_va
    for kind, item in spec:
        if kind == 'label':
            labels[item] = cursor
        else:
            cursor += 4

    pkg_blob = bytearray()
    for pkg in packages:
        if not pkg or b'\0' in pkg:
            raise Unsupported('无效的相机包名条目')
        pkg_blob += pkg + b'\0'
    pkg_blob += b'\0'
    while len(pkg_blob) % 4:
        pkg_blob += b'\0'

    labels['pkg_table'] = cursor
    cursor += len(pkg_blob)
    labels['size_table'] = cursor

    size_blob = bytearray()
    for w_dim, h_dim in sizes:
        if not (1 <= w_dim <= 65535 and 1 <= h_dim <= 65535):
            raise Unsupported(f'流尺寸超出 16-bit 表范围：{w_dim}x{h_dim}')
        size_blob += struct.pack('<HH', w_dim, h_dim)
    size_blob += struct.pack('<I', 0)

    code_blob = bytearray()
    pc = helper_va
    for kind, item in spec:
        if kind == 'insn':
            code_blob += struct.pack('<I', item(pc))
            pc += 4

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoded = list(md.disasm(bytes(code_blob), helper_va))
    if len(decoded) * 4 != len(code_blob):
        raise Unsupported('动态生成的尺寸放行跳板指令解码验证失败')

    total = bytes(code_blob + pkg_blob + size_blob)
    edges = [
        dict(at=hex(labels['allow_preserve'] + 4), kind='b', target=hex(preserve_va)),
        dict(at=hex(labels['reject_normal']), kind='b', target=hex(normal_va)),
    ]
    meta = dict(
        code_bytes=len(code_blob),
        total_bytes=len(total),
        packages=[p.decode('ascii') for p in packages],
        formats=['0x21 (BLOB)', '0x22 (IMPLEMENTATION_DEFINED)', '0x23 (YUV_420_888)', '0x36 (YCBCR_P010)'],
        size_pairs=len(sizes),
        orientations=len(sizes) * 2,
        frame_registers=dict(width=f'w{w_reg}', height=f'w{h_reg}', format=f'w{f_reg}', package=f'x{p_reg}'),
    )
    return total, edges, meta


def build_sat_helper(helper_va: int, c1_info: dict, c2_info: dict, cfg_info: dict,
                     plt_targets: dict, package_tag: int | None = None,
                     configure_injector: tuple[str, str] | None = None) -> tuple[bytes, dict, list[dict]]:
    """Dynamically emit ARM64 c1/c2/configure trampolines + dlopen/dlsym loader."""
    if configure_injector is None:
        if not isinstance(package_tag, int) or not 0x80000000 <= package_tag <= 0xffffffff:
            raise Unsupported('需要明确验证的 com.oplus.packageName vendor tag 或动态注入器')

    plt_dlopen = plt_targets['dlopen']
    plt_dlsym = plt_targets['dlsym']

    def stp_x(rt1, rt2, off):
        return 0xa9000000 | (((off // 8) & 0x7f) << 15) | ((rt2 & 31) << 10) | (31 << 5) | (rt1 & 31)

    def ldp_x(rt1, rt2, off):
        return 0xa9400000 | (((off // 8) & 0x7f) << 15) | ((rt2 & 31) << 10) | (31 << 5) | (rt1 & 31)

    def add_x_imm(rd, rn, imm12):
        if not (0 <= imm12 <= 0xfff):
            raise Unsupported(f'ADD 立即数越界：{imm12}')
        return 0x91000000 | ((imm12 & 0xfff) << 10) | ((rn & 31) << 5) | (rd & 31)

    def mov_x_reg(rd, rm):
        return 0xaa0003e0 | ((rm & 31) << 16) | (rd & 31)

    def adr_x(rd, delta):
        if not -(1 << 20) <= delta < (1 << 20):
            raise Unsupported('SAT 跳板 ADR 越界')
        bits = delta & 0x1fffff
        return 0x10000000 | ((bits & 3) << 29) | ((bits >> 2) << 5) | (rd & 31)

    def cbz_x(rt, delta):
        if delta % 4 or not -(1 << 20) <= delta < (1 << 20):
            raise Unsupported('SAT 跳板 CBZ 越界')
        return 0xb4000000 | (((delta // 4) & 0x7ffff) << 5) | (rt & 31)

    def cbnz_w(rt, delta):
        if delta % 4 or not -(1 << 20) <= delta < (1 << 20):
            raise Unsupported('SAT 跳板 CBNZ 越界')
        return 0x35000000 | (((delta // 4) & 0x7ffff) << 5) | (rt & 31)

    def connect_stub(label_name: str, info: dict) -> list[tuple[str, object]]:
        items = [('label', label_name)]
        if info.get('pre_displaced'):
            items.append(('insn', (lambda w: lambda pc: w)(info['displaced_word'])))
        items.extend([
            ('insn', lambda pc: 0xa9bf7be0),                                   # stp x0, x30, [sp, #-0x10]!
            ('insn', (lambda r, o: lambda pc: add_x_imm(0, r, o))(info['attr_reg'], info['pkg_off'])),
            ('edge_bl', ('register_wrapper', None)),
            ('insn', lambda pc: 0xa8c17be0),                                   # ldp x0, x30, [sp], #0x10
        ])
        if not info.get('pre_displaced'):
            items.append(('insn', (lambda w: lambda pc: w)(info['displaced_word'])))
        items.append(('edge_b', (None, info['va'] + 4)))
        items.append(('align16', None))
        return items

    cfg_body = []
    if configure_injector is not None:
        cfg_body.extend([
            ('insn', lambda pc: adr_x(0, labels['str_cfg_lib'] - pc)),
            ('insn', lambda pc: 0x52800041),                                   # mov w1, #2
            ('edge_bl', (None, plt_dlopen)),
            ('insn', lambda pc: cbz_x(0, labels['cfg_done'] - pc)),
            ('insn', lambda pc: adr_x(1, labels['str_cfg_sym'] - pc)),
            ('edge_bl', (None, plt_dlsym)),
            ('insn', lambda pc: cbz_x(0, labels['cfg_done'] - pc)),
            ('insn', lambda pc: mov_x_reg(16, 0)),
            ('insn', (lambda r: lambda pc: mov_x_reg(0, r))(cfg_info['params_reg'])),
            ('insn', lambda pc: 0xd63f0200),                                   # blr x16
        ])
    else:
        plt_strcmp = plt_targets['strcmp']
        plt_update = plt_targets['metadata_update']
        tag_lo = package_tag & 0xffff
        tag_hi = (package_tag >> 16) & 0xffff
        cfg_body.extend([
            ('insn', lambda pc: adr_x(0, labels['str_bridge_lib'] - pc)),
            ('insn', lambda pc: 0x52800041),                                   # mov w1, #2
            ('edge_bl', (None, plt_dlopen)),
            ('insn', lambda pc: cbz_x(0, labels['cfg_done'] - pc)),
            ('insn', lambda pc: adr_x(1, labels['str_get_current'] - pc)),
            ('edge_bl', (None, plt_dlsym)),
            ('insn', lambda pc: cbz_x(0, labels['cfg_done'] - pc)),
            ('insn', lambda pc: mov_x_reg(16, 0)),
            ('insn', lambda pc: 0xd63f0200),                                   # blr x16
            ('insn', lambda pc: cbz_x(0, labels['cfg_done'] - pc)),
            ('insn', lambda pc: adr_x(1, labels['str_oplus_camera'] - pc)),
            ('edge_bl', (None, plt_strcmp)),
            ('insn', lambda pc: cbnz_w(0, labels['cfg_done'] - pc)),
            ('insn', (lambda r: lambda pc: mov_x_reg(0, r))(cfg_info['params_reg'])),
            ('insn', lambda pc: 0x52800001 | (tag_lo << 5)),                   # movz w1, #tag_lo
            ('insn', lambda pc: 0x72a00001 | (tag_hi << 5)),                   # movk w1, #tag_hi, lsl #16
            ('insn', lambda pc: adr_x(2, labels['str_oplus_camera'] - pc)),
            ('insn', lambda pc: 0xd2800223),                                   # mov x3, #17
            ('edge_bl', (None, plt_update)),
        ])

    labels = {}
    spec = [
        *connect_stub('c1_entry', c1_info),
        *connect_stub('c2_entry', c2_info),
        ('label', 'cfg_entry'),
        ('insn', lambda pc: 0xd10303ff),                                       # sub sp, sp, #0xc0
        ('insn', lambda pc: stp_x(29, 30, 0x00)),
        *[('insn', (lambda r: lambda pc: stp_x(r, r + 1, 0x10 + (r // 2) * 0x10))(reg))
          for reg in range(0, 20, 2)],
        ('insn', lambda pc: 0xd53b4209),                                       # mrs x9, nzcv
        ('insn', lambda pc: stp_x(20, 9, 0xb0)),
        ('insn', lambda pc: 0x910003fd),                                       # mov x29, sp
        *cfg_body,
        ('label', 'cfg_done'),
        ('insn', lambda pc: ldp_x(20, 9, 0xb0)),
        ('insn', lambda pc: 0xd51b4209),                                       # msr nzcv, x9
        *[('insn', (lambda r: lambda pc: ldp_x(r, r + 1, 0x10 + (r // 2) * 0x10))(reg))
          for reg in range(18, -2, -2)],
        ('insn', lambda pc: ldp_x(29, 30, 0x00)),
        ('insn', lambda pc: 0x910303ff),                                       # add sp, sp, #0xc0
        ('insn', (lambda w: lambda pc: w)(cfg_info['displaced_word'])),
        ('edge_b', (None, cfg_info['va'] + 4)),
        ('align16', None),
        ('label', 'register_wrapper'),
        ('insn', lambda pc: 0xd503245f),                                       # bti c
        ('insn', lambda pc: 0xd102c3ff),                                       # sub sp, sp, #0xb0
        ('insn', lambda pc: stp_x(29, 30, 0x00)),
        *[('insn', (lambda idx, r: lambda pc: stp_x(r, r + 1, 0x10 + idx * 0x10))(idx, reg))
          for idx, reg in enumerate(range(1, 19, 2))],
        ('insn', lambda pc: 0xd53b4209),                                       # mrs x9, nzcv
        ('insn', lambda pc: stp_x(19, 9, 0xa0)),
        ('insn', lambda pc: 0x910003fd),                                       # mov x29, sp
        ('insn', lambda pc: mov_x_reg(19, 0)),                                 # mov x19, x0
        ('insn', lambda pc: adr_x(0, labels['str_bridge_lib'] - pc)),
        ('insn', lambda pc: 0x52800041),                                       # mov w1, #2
        ('edge_bl', (None, plt_dlopen)),
        ('insn', lambda pc: cbz_x(0, labels['reg_done'] - pc)),
        ('insn', lambda pc: adr_x(1, labels['str_register_client'] - pc)),
        ('edge_bl', (None, plt_dlsym)),
        ('insn', lambda pc: cbz_x(0, labels['reg_done'] - pc)),
        ('insn', lambda pc: mov_x_reg(16, 0)),
        ('insn', lambda pc: mov_x_reg(0, 19)),
        ('insn', lambda pc: 0xd63f0200),                                       # blr x16
        ('label', 'reg_done'),
        ('insn', lambda pc: ldp_x(19, 9, 0xa0)),
        ('insn', lambda pc: 0xd51b4209),                                       # msr nzcv, x9
        *[('insn', (lambda idx, r: lambda pc: ldp_x(r, r + 1, 0x10 + idx * 0x10))(idx, reg))
          for idx, reg in reversed(list(enumerate(range(1, 19, 2))))],
        ('insn', lambda pc: ldp_x(29, 30, 0x00)),
        ('insn', lambda pc: 0x9102c3ff),                                       # add sp, sp, #0xb0
        ('insn', lambda pc: 0xd65f03c0),                                       # ret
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

    string_specs = [
        ('str_bridge_lib', b'libsatbridge.so'),
        ('str_register_client', b'oplus_pkg_register_client'),
    ]
    if configure_injector is not None:
        cfg_lib, cfg_sym = configure_injector
        string_specs.extend([
            ('str_cfg_lib', cfg_lib.encode('ascii')),
            ('str_cfg_sym', cfg_sym.encode('ascii')),
        ])
    else:
        string_specs.extend([
            ('str_get_current', b'oplus_pkg_get_current'),
            ('str_oplus_camera', b'com.oplus.camera'),
        ])

    str_blob = bytearray()
    for s_label, raw_bytes in string_specs:
        if not raw_bytes or b'\0' in raw_bytes:
            raise Unsupported('无效跳板字符串常量')
        labels[s_label] = cursor + len(str_blob)
        str_blob += raw_bytes + b'\0'
    while len(str_blob) % 4:
        str_blob += b'\0'

    code_blob = bytearray()
    edges = []
    pc = helper_va
    for kind, item in expanded:
        if kind == 'insn':
            code_blob += struct.pack('<I', item(pc))
        elif kind in ('edge_b', 'edge_bl'):
            lbl, explicit_va = item
            dest = labels[lbl] if lbl is not None else explicit_va
            opc = 0x94000000 if kind == 'edge_bl' else 0x14000000
            code_blob += branch(pc, dest, opc)
            edges.append(dict(at=hex(pc), kind='bl' if kind == 'edge_bl' else 'b', target=hex(dest)))
        pc += 4

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoded = list(md.disasm(bytes(code_blob), helper_va))
    if len(decoded) * 4 != len(code_blob):
        raise Unsupported('动态生成的 SAT/configure 跳板指令解码验证失败')

    offsets = dict(
        c1=labels['c1_entry'] - helper_va,
        c2=labels['c2_entry'] - helper_va,
        cfg=labels['cfg_entry'] - helper_va,
        register_wrapper=labels['register_wrapper'] - helper_va,
        code_bytes=len(code_blob),
        total_bytes=len(code_blob) + len(str_blob),
    )
    return bytes(code_blob + str_blob), offsets, edges


def patch_server(target: bytes, baseline: bytes | None = None, sat: bytes | None = None,
                 xpan: bytes | None = None, package_tag: int | None = None,
                 configure_injector: tuple[str, str] | None = None):
    if configure_injector is None:
        if not isinstance(package_tag, int) or not 0x80000000 <= package_tag <= 0xffffffff:
            raise Unsupported('需要明确验证的 com.oplus.packageName vendor tag，不允许猜编号')
    initial, basic = patch_basic(target, baseline, 'cameraserver')
    new = Elf(target)
    c1_info = inspect_connect_helper(new, C1_CONNECT_PREFIX, 'CameraService::connectHelper<ICameraClient, Client>')
    c2_info = inspect_connect_helper(new, C2_CONNECT_PREFIX, 'CameraService::connectHelper<ICameraDeviceCallbacks, CameraDeviceClient>')
    cfg_info = inspect_configure_site(new)
    rb_sites = inspect_round_buffer_sites(new)
    if rb_sites['best_reg'] in {8, 10, 11, 12, 13, 14}:
        raise Unsupported(f"roundBufferDimensionNearest bestWidth 寄存器 w{rb_sites['best_reg']} 与跳板临时寄存器冲突")
    frame_info = inspect_round_buffer_frame(new, rb_sites['preserve_va'])

    plt_targets = dict(
        dlopen=new.plt_va('dlopen'),
        dlsym=new.plt_va('dlsym'),
    )
    if configure_injector is None:
        plt_targets['strcmp'] = new.plt_va('strcmp')
        plt_targets['metadata_update'] = new.plt_va('_ZN7android14CameraMetadata6updateEjPKhm')

    probe_sat, probe_off, _ = build_sat_helper(
        0x387000, c1_info, c2_info, cfg_info, plt_targets,
        package_tag=package_tag, configure_injector=configure_injector,
    )
    xpan_offset = (len(probe_sat) + 31) & ~31
    probe_xp, _, _ = build_stream_size_helper(
        0x387000 + xpan_offset, rb_sites['normal_va'], rb_sites['preserve_va'], frame_info,
    )

    data = bytearray(initial)
    file_base, base = allocate_rx(new, data, xpan_offset + len(probe_xp))
    sat_blob, sat_offsets, sat_edges = build_sat_helper(
        base, c1_info, c2_info, cfg_info, plt_targets,
        package_tag=package_tag, configure_injector=configure_injector,
    )
    xp_blob, xpan_edges, xpan_meta = build_stream_size_helper(
        base + xpan_offset, rb_sites['normal_va'], rb_sites['preserve_va'], frame_info,
    )
    if len(sat_blob) != len(probe_sat) or sat_offsets != probe_off or len(xp_blob) != len(probe_xp):
        raise Unsupported('动态生成的服务跳板长度不一致')

    data[file_base:file_base + len(sat_blob)] = sat_blob
    data[file_base + xpan_offset:file_base + xpan_offset + len(xp_blob)] = xp_blob

    hooks = [
        (c1_info['va'], base + sat_offsets['c1']),
        (c2_info['va'], base + sat_offsets['c2']),
        (cfg_info['va'], base + sat_offsets['cfg']),
        (rb_sites['gate_va'], base + xpan_offset),
    ]
    for address, to in hooks:
        off = new.offset(address, 4, executable=True)
        data[off:off + 4] = branch(address, to)

    result = replace_dynamic_string(bytes(data), 'libcamera_client.so', 'libsatbridge.so', 'DT_NEEDED')
    checked = Elf(result)
    if 'libsatbridge.so' not in checked.needed or 'libcamera_client.so' in checked.needed:
        raise Unsupported('NEEDED 替换验证失败')

    mapping = list(basic['mapping']) + [
        dict(symbol=c1_info['symbol'], new=hex(c1_info['va']),
             attr_register=f"x{c1_info['attr_reg']}", pkg_offset=hex(c1_info['pkg_off']),
             pkg_offset_source=c1_info['pkg_off_source'],
             displaced_word=f"0x{c1_info['displaced_word']:08x}",
             displaced_insn=c1_info['displaced_text'],
             guarded=True, method='dynamic symbol-scoped connectHelper prologue analyzer'),
        dict(symbol=c2_info['symbol'], new=hex(c2_info['va']),
             attr_register=f"x{c2_info['attr_reg']}", pkg_offset=hex(c2_info['pkg_off']),
             pkg_offset_source=c2_info['pkg_off_source'],
             displaced_word=f"0x{c2_info['displaced_word']:08x}",
             displaced_insn=c2_info['displaced_text'],
             guarded=True, method='dynamic symbol-scoped connectHelper prologue analyzer'),
        dict(symbol=cfg_info['symbol'], new=hex(cfg_info['va']),
             this_register=f"x{cfg_info['this_reg']}", params_register=f"x{cfg_info['params_reg']}",
             field_offset=hex(cfg_info['field_off']),
             displaced_word=f"0x{cfg_info['displaced_word']:08x}",
             displaced_insn=cfg_info['displaced_text'],
             guarded=True, method='dynamic symbol-scoped configureStreamsLocked analyzer'),
    ]
    report = dict(
        basic=basic,
        mapping=mapping,
        plt_resolved={k: hex(v) for k, v in plt_targets.items()},
        cave_va=hex(base),
        sat_offsets={k: (hex(base + v) if k in ('c1', 'c2', 'cfg', 'register_wrapper') else v)
                     for k, v in sat_offsets.items()},
        hook_edges=[dict(at=hex(a), target=hex(b)) for a, b in hooks],
        helper_edges=sat_edges + xpan_edges,
        stream_size_gate=xpan_meta,
        runtime_tested=False,
        note='以新系统服务为底，全符号动态提取包名偏移、寄存器、PLT 与流尺寸放行；不包含旧 CameraImpl 虚表',
    )
    if package_tag is not None:
        report['package_tag'] = hex(package_tag)
    if configure_injector is not None:
        report['configure_injector'] = dict(library=configure_injector[0], symbol=configure_injector[1])
    return result, report


def find_vtable_slot_offset(image: Elf, vtable_name: str, target_symbol: str) -> int:
    table = image.elf.get_section_by_name('.dynsym')
    if not table:
        raise Unsupported('缺少 .dynsym，无法核验虚表 ' + vtable_name)
    matches = [s for s in table.iter_symbols() if s.name == vtable_name and s['st_shndx'] != 'SHN_UNDEF']
    if len(matches) != 1:
        raise Unsupported('无法唯一识别虚表 ' + vtable_name)
    sym = matches[0]
    if sym['st_size'] < 24:
        raise Unsupported('虚表尺寸异常：' + vtable_name)
    ptrs = pointer_symbols(image)
    vtable_base = int(sym['st_value']) + 16
    slot_offs = [
        off for off in range(0, int(sym['st_size']) - 16, 8)
        if ptrs.get(vtable_base + off, ('', 0))[0] == target_symbol
    ]
    if len(slot_offs) != 1:
        raise Unsupported(f'虚表 {vtable_name} 中 {target_symbol} 槽位不唯一（{len(slot_offs)} 个匹配）')
    return slot_offs[0]


def inspect_gbs_sites(image: Elf) -> dict:
    """Dynamically locate GraphicBufferSource constructor mConsumer load, new-call, and carlink skip."""
    name, start, size = image.find_unique_symbol(
        lambda s: s.startswith('_ZN7android19GraphicBufferSourceC') and s.endswith('Ev'),
        'GraphicBufferSource::GraphicBufferSource',
    )
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    ins = list(md.disasm(image.read(start, size), start))
    if len(ins) * 4 != size:
        raise Unsupported('GraphicBufferSource 构造函数指令解码不完整')

    this_reg = None
    for item in ins:
        if is_branch_or_call(item):
            break
        if item.mnemonic == 'mov':
            parts = [p.strip() for p in item.op_str.split(',')]
            if len(parts) == 2 and parts[1] == 'x0':
                this_reg = parse_callee_reg(parts[0], 'x')
    if this_reg is None:
        raise Unsupported('GraphicBufferSource 构造函数缺少 this 寄存器保存')

    bq_calls = [
        idx for idx, item in enumerate(ins)
        if item.mnemonic == 'bl'
        and 'createBufferQueue' in image.plt.get(item.operands[-1].imm, '')
    ]
    if len(bq_calls) != 1:
        raise Unsupported(f'GraphicBufferSource 缺少唯一 createBufferQueue 调用（{len(bq_calls)} 个匹配）')
    bq_idx = bq_calls[0]

    consumer_off = None
    for item in ins[bq_idx + 1:min(len(ins), bq_idx + 8)]:
        if item.mnemonic == 'ldr':
            parts = [p.strip() for p in item.op_str.split(',', 1)]
            if len(parts) == 2 and parts[0].startswith('x') and parts[1].startswith(f'[x{this_reg}, #') and parts[1].endswith(']'):
                off_str = parts[1].split(',', 1)[1].rstrip(']').strip()
                consumer_off = int(off_str.lstrip('#'), 0)
                break
    if consumer_off is None or consumer_off <= 0 or consumer_off >= 0x8000 or consumer_off % 8 != 0:
        raise Unsupported('GraphicBufferSource 无法提取有效 mConsumer 成员偏移')

    blr_idx = next(
        (k for k in range(bq_idx + 1, min(len(ins) - 2, bq_idx + 18)) if ins[k].mnemonic == 'blr'),
        None,
    )
    if blr_idx is None:
        raise Unsupported('GraphicBufferSource 未识别 setConsumerName 虚调用')
    entry_ins, finish_ins = ins[blr_idx + 1], ins[blr_idx + 2]
    entry_word = struct.unpack('<I', entry_ins.bytes)[0]
    if (not is_safe_displaced_insn(entry_ins, entry_word)
            or finish_ins.mnemonic != 'bl'
            or image.plt.get(finish_ins.operands[-1].imm) != '_Znwm'):
        raise Unsupported('GraphicBufferSource setConsumerName 后置分配序列变化')
    entry_va = entry_ins.address
    finish_va = finish_ins.address

    # Detect optional Xiaomi getpid()/cmdline ("com.miui.carlink") pre-check block.
    hook_va = resume_va = None
    getpid_calls = [
        idx for idx in range(bq_idx)
        if ins[idx].mnemonic == 'bl' and image.plt.get(ins[idx].operands[-1].imm) == 'getpid'
    ]
    if getpid_calls:
        first_gp_idx = getpid_calls[0]
        cand_hook = ins[first_gp_idx].address
        # Look for the cmdline comparison branch (`cbnz x<tmp>, resume_va`) skipping to the block before createBufferQueue.
        resume_cands = set()
        for k in range(first_gp_idx + 1, bq_idx):
            item = ins[k]
            if item.mnemonic == 'cbnz' and item.op_str.split(',')[0].strip().startswith('x'):
                dest = item.operands[-1].imm
                if cand_hook + 0x20 <= dest <= ins[bq_idx].address:
                    # Verify this cbnz precedes __system_property_get / String8 setup.
                    resume_cands.add(dest)
        if len(resume_cands) == 1:
            cand_resume = resume_cands.pop()
            # Ensure no branch outside [cand_hook, cand_resume) jumps into the 28-byte inline cave [cand_hook+4, cand_hook+32).
            outside_jump = False
            for item in ins:
                if cand_hook <= item.address < cand_resume:
                    continue
                if item.mnemonic in ('b', 'bl', 'cbz', 'cbnz', 'tbz', 'tbnz') or item.mnemonic.startswith('b.'):
                    dest = item.operands[-1].imm
                    if cand_hook + 4 <= dest < cand_hook + 32:
                        outside_jump = True
                        break
            if not outside_jump:
                hook_va, resume_va = cand_hook, cand_resume

    return dict(
        symbol=name,
        this_reg=this_reg,
        consumer_off=consumer_off,
        entry_va=entry_va,
        entry_displaced_word=entry_word,
        finish_va=finish_va,
        hook_va=hook_va,
        resume_va=resume_va,
    )


def patch_gbs(target: bytes, baseline: bytes | None = None, gui: bytes | None = None):
    if baseline is not None:
        Elf(baseline)
    if gui is None:
        raise Unsupported('patch_gbs 需要当前 ROM 的 libgui.so 以核验 BufferQueueConsumer 虚表')
    new = Elf(target)
    target_sym = '_ZN7android19BufferQueueConsumer19allowUnlimitedSlotsEb'
    vtable_off = find_vtable_slot_offset(Elf(gui), '_ZTVN7android19BufferQueueConsumerE', target_sym)
    if vtable_off < 0 or vtable_off >= 0x8000 or vtable_off % 8 != 0:
        raise Unsupported(f'allowUnlimitedSlots 虚表偏移异常：0x{vtable_off:x}')

    info = inspect_gbs_sites(new)
    ldr_consumer = 0xf9400000 | (((info['consumer_off'] // 8) & 0xfff) << 10) | ((info['this_reg'] & 31) << 5) | 0
    ldr_vslot = 0xf9400108 | (((vtable_off // 8) & 0xfff) << 10)

    data = bytearray(target)
    if info['hook_va'] is not None and info['resume_va'] is not None:
        cave_va = info['hook_va'] + 4
        cave_off = new.offset(cave_va, 28, executable=True)
        hook_off = new.offset(info['hook_va'], 4, executable=True)
        data[hook_off:hook_off + 4] = branch(info['hook_va'], info['resume_va'])
    else:
        cave_off, cave_va = allocate_rx(new, data, 32)

    words = [
        ldr_consumer,                  # ldr x0, [x<this_reg>, #<consumer_off>]
        0x52800021,                    # mov w1, #1
        0xf9400008,                    # ldr x8, [x0]
        ldr_vslot,                     # ldr x8, [x8, #<vtable_off>]
        0xd63f0100,                    # blr x8
        info['entry_displaced_word'],  # displaced allocation size setup (e.g. mov w0, #0x28)
    ]
    payload = b''.join(struct.pack('<I', w) for w in words) + branch(cave_va + 24, info['finish_va'])

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    if len(list(md.disasm(payload, cave_va))) * 4 != len(payload):
        raise Unsupported('GraphicBufferSource 动态跳板指令解码验证失败')

    entry_off = new.offset(info['entry_va'], 4, executable=True)
    data[entry_off:entry_off + 4] = branch(info['entry_va'], cave_va)
    data[cave_off:cave_off + len(payload)] = payload

    Elf(bytes(data))
    mapping = []
    if info['hook_va'] is not None:
        mapping.append(dict(
            symbol=info['symbol'],
            new=hex(info['hook_va']),
            resume=hex(info['resume_va']),
            guarded=True,
            method='dynamic getpid/carlink skip discovery',
        ))
    mapping.append(dict(
        symbol=info['symbol'],
        new=hex(info['entry_va']),
        cave=hex(cave_va),
        this_register=f"x{info['this_reg']}",
        consumer_offset=hex(info['consumer_off']),
        vtable_offset=hex(vtable_off),
        guarded=True,
        method='dynamic createBufferQueue / mConsumer / vtable semantic discovery',
    ))
    return bytes(data), dict(
        rule='N006',
        mapping=mapping,
        consumer_slot=target_sym,
        vtable_offset=hex(vtable_off),
        consumer_offset=hex(info['consumer_off']),
        runtime_tested=False,
        note='动态提取 this/mConsumer 偏移与 libgui 虚表槽位放行缓冲槽限制；对共享编码入口生效',
    )


def validate_string_block(old,new,a,b,size):
    md=Cs(CS_ARCH_ARM64,CS_MODE_ARM);md.detail=True
    def string_pair(image,address):
        ins=list(md.disasm(image.read(address,8),address))
        if len(ins)!=2 or ins[0].mnemonic!='adrp' or ins[1].mnemonic!='add':raise Unsupported('非地址构造对')
        if ins[0].operands[0].reg!=ins[1].operands[0].reg or ins[1].operands[0].reg!=ins[1].operands[1].reg:
            raise Unsupported('地址构造寄存器变化')
        target=ins[0].operands[1].imm+ins[1].operands[2].imm
        offset=image.offset(target);end=image.data.find(b'\0',offset,offset+512)
        if end<0:raise Unsupported('地址不是已识别的短字符串')
        return image.data[offset:end]
    for offset in range(0,size,4):
        x=struct.unpack('<I',old.read(a+offset,4))[0];y=struct.unpack('<I',new.read(b+offset,4))[0]
        if masked_word(x)==masked_word(y):continue
        if offset>=4 and (x&0xffc00000)==0x91000000 and (x&0xffc003ff)==(y&0xffc003ff):
            if string_pair(old,a+offset-4)==string_pair(new,b+offset-4):continue
        raise Unsupported(f'指令/字符串语义变化：0x{a+offset:x} → 0x{b+offset:x}')
