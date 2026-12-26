"""Finite native event and registration identity contract for this ROM input.

All addresses come from symbols/literal references in the current input. This
checks the static consumer/provider ABI; it does not claim runtime delivery.
"""
from __future__ import annotations

import struct

from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG

from native_preflight import Image

THREAD = '_ZN7android13SensorService10threadLoopEv'
CONVERT = '_ZN7android8hardware7sensors14implementation20convertToSensorEventERKN4aidl7android8hardware7sensors5EventEP15sensors_event_t'
GET = '_ZNK7android13SensorService28getSensorInterfaceFromHandleEi'
REGISTER = '_ZN7android13SensorService14registerSensorENSt3__110shared_ptrINS_15SensorInterfaceEEEbbi'
PROCESS = '_ZN7android22OplusFusionLightSensor7processEP15sensors_event_tRKS1_'
CTOR = '_ZN7android22OplusFusionLightSensorC2EPNS_13SensorServiceEPK8sensor_tm'
NAME = b'OPLUS Fusion Light Sensor Next Gen\0'


def check(value, label):
    if not value:
        raise ValueError(label)


def _check_thread_loop(insns):
    """Verify SensorInterface::process virtual slot 0x10 and 104-byte scratch event copy."""
    process_slots = set()
    for idx, ins in enumerate(insns):
        if ins.mnemonic != 'blr' or len(ins.operands) != 1 or ins.operands[0].type != ARM64_OP_REG:
            continue
        fn_reg = ins.reg_name(ins.operands[0].reg)
        win = insns[max(0, idx - 8):idx]
        vt_regs = set()
        fn_ok = False
        stack_off = None
        arg2_reg = None
        for w in win:
            ops = w.operands
            if w.mnemonic == 'ldr' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
                dst = w.reg_name(ops[0].reg)
                mem = ops[1].mem
                base = w.reg_name(mem.base)
                if base == 'x0' and mem.index == 0 and mem.disp == 0:
                    vt_regs.add(dst)
                elif base in vt_regs and mem.index == 0 and mem.disp == 0x10 and dst == fn_reg:
                    fn_ok = True
            elif w.mnemonic in ('add', 'sub') and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
                dst, src = w.reg_name(ops[0].reg), w.reg_name(ops[1].reg)
                if dst == 'x1' and src in ('sp', 'x29'):
                    shift = ops[2].shift.value if ops[2].shift.type else 0
                    imm = ops[2].imm << shift
                    stack_off = (src, -imm if w.mnemonic == 'sub' else imm)
            elif w.mnemonic == 'mov' and len(ops) == 2 and all(o.type == ARM64_OP_REG for o in ops):
                if w.reg_name(ops[0].reg) == 'x2':
                    cand = w.reg_name(ops[1].reg)
                    if cand not in ('x0', 'x1', 'xzr'):
                        arg2_reg = cand
        if fn_ok and stack_off is not None and arg2_reg is not None:
            process_slots.add(stack_off)
    check(len(process_slots) == 1, 'Virtual process dispatch/argument ABI drift')
    slot_base, slot_disp = next(iter(process_slots))

    # Confirm 0x68 (104-byte) output event copy from that same stack buffer.
    copy_ok = False
    for idx, ins in enumerate(insns):
        ops = ins.operands
        if ins.mnemonic in ('add', 'sub') and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
            src = ins.reg_name(ops[1].reg)
            shift = ops[2].shift.value if ops[2].shift.type else 0
            imm = ops[2].imm << shift
            disp = -imm if ins.mnemonic == 'sub' else imm
            if (src, disp) != (slot_base, slot_disp):
                continue
            neighborhood = insns[max(0, idx - 4):min(len(insns), idx + 6)]
            imms_68 = [
                w for w in neighborhood
                if w.mnemonic in ('mov', 'movz') and len(w.operands) == 2
                and w.operands[1].type == ARM64_OP_IMM and w.operands[1].imm == 0x68
            ]
            if len(imms_68) >= 1 and any(w.reg_name(w.operands[0].reg) in ('w2', 'x2') for w in imms_68):
                copy_ok = True
                break
    check(copy_ok, 'Virtual output event copy stride drift')


def _norm_xreg(name):
    if len(name) >= 2 and name[0] in ('w', 'x') and name[1:].isdigit():
        return 'x' + name[1:]
    return name


def _check_convert_event(insns):
    """CFG-aware check of native sensors_event_t size 0x68, data offset 0x18, 64-byte private payload, and 0x10000 threshold."""
    if not insns:
        raise ValueError('Empty convertToSensorEvent')
    addr_to_idx = {ins.address: idx for idx, ins in enumerate(insns)}
    states = {0: ({'x1': 0}, {}, {})}  # idx -> (ptr_off, const_regs, loaded_q)
    queue = [0]
    size_stored = False
    has_threshold = False
    copied_slices = set()

    while queue:
        idx = queue.pop(0)
        ptr_off, const_regs, loaded_q = states[idx]
        ptr_off = dict(ptr_off)
        const_regs = dict(const_regs)
        loaded_q = dict(loaded_q)
        ins = insns[idx]
        mn = ins.mnemonic
        ops = ins.operands

        if mn in ('mov', 'movz') and len(ops) == 2 and ops[0].type == ARM64_OP_REG:
            dst = _norm_xreg(ins.reg_name(ops[0].reg))
            if ops[1].type == ARM64_OP_IMM:
                shift = ops[1].shift.value if ops[1].shift.type else 0
                const_regs[dst] = ops[1].imm << shift
                ptr_off.pop(dst, None)
            elif ops[1].type == ARM64_OP_REG:
                src = _norm_xreg(ins.reg_name(ops[1].reg))
                if src in ptr_off:
                    ptr_off[dst] = ptr_off[src]
                else:
                    ptr_off.pop(dst, None)
                if src in const_regs:
                    const_regs[dst] = const_regs[src]
                else:
                    const_regs.pop(dst, None)
        elif mn == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
            dst = _norm_xreg(ins.reg_name(ops[0].reg))
            src = _norm_xreg(ins.reg_name(ops[1].reg))
            shift = ops[2].shift.value if ops[2].shift.type else 0
            imm = ops[2].imm << shift
            if src in ptr_off:
                ptr_off[dst] = ptr_off[src] + imm
            else:
                ptr_off.pop(dst, None)
            const_regs.pop(dst, None)
        elif mn == 'cmp' and len(ops) == 2 and ops[1].type == ARM64_OP_IMM:
            shift = ops[1].shift.value if ops[1].shift.type else 0
            val = ops[1].imm << shift
            if val in (0x10000, 0xFFFF):
                has_threshold = True
        elif mn in ('str', 'stur', 'strb', 'strh') and len(ops) >= 2 and ops[1].type == ARM64_OP_MEM:
            raw_src = ins.reg_name(ops[0].reg)
            src = _norm_xreg(raw_src)
            mem = ops[1].mem
            base = _norm_xreg(ins.reg_name(mem.base))
            is_pre = '!' in ins.op_str
            is_post = len(ops) == 3 and ops[2].type == ARM64_OP_IMM
            if base in ptr_off and mem.index == 0:
                if is_pre:
                    ptr_off[base] += mem.disp
                    eff_off = ptr_off[base]
                else:
                    eff_off = ptr_off[base] + mem.disp
                if mn in ('str', 'stur') and eff_off == 0 and const_regs.get(src) == 0x68:
                    size_stored = True
                elif raw_src.startswith('q') and raw_src in loaded_q:
                    copied_slices.add((loaded_q[raw_src], eff_off))
                if is_post:
                    ptr_off[base] += ops[2].imm
        elif mn in ('ldr', 'ldur', 'ldrb', 'ldrh') and len(ops) >= 2 and ops[1].type == ARM64_OP_MEM:
            raw_dst = ins.reg_name(ops[0].reg)
            mem = ops[1].mem
            base = _norm_xreg(ins.reg_name(mem.base))
            if raw_dst.startswith('q') and base == 'x0' and mem.index == 0:
                loaded_q[raw_dst] = mem.disp
            else:
                dst = _norm_xreg(raw_dst)
                const_regs.pop(dst, None)
                ptr_off.pop(dst, None)
                if raw_dst.startswith('q'):
                    loaded_q.pop(raw_dst, None)
        elif mn == 'ldp' and len(ops) >= 3 and ops[2].type == ARM64_OP_MEM:
            d0, d1 = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            mem = ops[2].mem
            if d0.startswith('q') and _norm_xreg(ins.reg_name(mem.base)) == 'x0' and mem.index == 0:
                loaded_q[d0] = mem.disp
                loaded_q[d1] = mem.disp + 0x10
            else:
                for d in (d0, d1):
                    ptr_off.pop(_norm_xreg(d), None)
                    const_regs.pop(_norm_xreg(d), None)
                    loaded_q.pop(d, None)
        elif mn == 'stp' and len(ops) >= 3 and ops[2].type == ARM64_OP_MEM:
            s0, s1 = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            mem = ops[2].mem
            base = _norm_xreg(ins.reg_name(mem.base))
            is_pre = '!' in ins.op_str
            is_post = len(ops) == 4 and ops[3].type == ARM64_OP_IMM
            if base in ptr_off and mem.index == 0:
                if is_pre:
                    ptr_off[base] += mem.disp
                    eff_off = ptr_off[base]
                else:
                    eff_off = ptr_off[base] + mem.disp
                if s0.startswith('q') and s0 in loaded_q and s1 in loaded_q:
                    copied_slices.add((loaded_q[s0], eff_off))
                    copied_slices.add((loaded_q[s1], eff_off + 0x10))
                if is_post:
                    ptr_off[base] += ops[3].imm
        elif mn in ('bl', 'blr'):
            for r in range(19):
                ptr_off.pop(f'x{r}', None)
                const_regs.pop(f'x{r}', None)
            loaded_q.clear()
        elif mn not in ('b', 'br', 'ret', 'nop', 'bti', 'paciasp', 'autiasp') and not mn.startswith(('b.', 'cb', 'tb')):
            _reads, writes = ins.regs_access()
            for w in writes:
                rname = ins.reg_name(w)
                ptr_off.pop(_norm_xreg(rname), None)
                const_regs.pop(_norm_xreg(rname), None)
                loaded_q.pop(rname, None)

        succs = []
        if mn in ('ret', 'br'):
            succs = []
        elif mn == 'b':
            if ops and ops[0].type == ARM64_OP_IMM and ops[0].imm in addr_to_idx:
                succs = [addr_to_idx[ops[0].imm]]
        elif mn.startswith(('b.', 'cbz', 'cbnz', 'tbz', 'tbnz')):
            if idx + 1 < len(insns):
                succs.append(idx + 1)
            for op in ops:
                if op.type == ARM64_OP_IMM and op.imm in addr_to_idx:
                    succs.append(addr_to_idx[op.imm])
        elif idx + 1 < len(insns):
            succs = [idx + 1]

        for s_idx in succs:
            if s_idx not in states:
                states[s_idx] = (dict(ptr_off), dict(const_regs), dict(loaded_q))
                queue.append(s_idx)
            else:
                old_p, old_c, old_q = states[s_idx]
                mp = {k: v for k, v in old_p.items() if ptr_off.get(k) == v}
                mc = {k: v for k, v in old_c.items() if const_regs.get(k) == v}
                mq = {k: v for k, v in old_q.items() if loaded_q.get(k) == v}
                if (mp, mc, mq) != (old_p, old_c, old_q):
                    states[s_idx] = (mp, mc, mq)
                    queue.append(s_idx)

    check(size_stored, 'Native sensors_event_t size drift')
    expected_slices = {(0x18, 0x18), (0x28, 0x28), (0x38, 0x38), (0x48, 0x48)}
    check(expected_slices <= copied_slices, 'Private sensor payload copy drift')
    check(has_threshold, 'Private generic type threshold drift')


def _check_get_sensor_interface(insns):
    """Verify shared_ptr<SensorInterface> 16-byte indirect-result (x8) sret ABI."""
    sret_regs = {'x8'}
    for ins in insns[:20]:
        if ins.mnemonic == 'mov' and len(ins.operands) == 2 and all(o.type == ARM64_OP_REG for o in ins.operands):
            dst, src = ins.reg_name(ins.operands[0].reg), ins.reg_name(ins.operands[1].reg)
            if src == 'x8' and dst.startswith('x') and dst[1:].isdigit() and 19 <= int(dst[1:]) <= 28:
                sret_regs.add(dst)
    check(len(sret_regs) >= 2 or any(
        ins.mnemonic in ('str', 'stp') and any(o.type == ARM64_OP_MEM and ins.reg_name(o.mem.base) == 'x8' for o in ins.operands)
        for ins in insns
    ), 'getSensorInterface shared_ptr sret ABI drift')

    wrote_16 = False
    wrote_empty = False
    for ins in insns:
        mn = ins.mnemonic
        ops = ins.operands
        if mn in ('str', 'stur') and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
            src = ins.reg_name(ops[0].reg)
            mem = ops[1].mem
            if ins.reg_name(mem.base) in sret_regs and mem.index == 0 and mem.disp == 0 and src.startswith('q'):
                wrote_16 = True
        elif mn == 'stp' and len(ops) == 3 and ops[2].type == ARM64_OP_MEM:
            s0, s1 = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            mem = ops[2].mem
            if ins.reg_name(mem.base) in sret_regs and mem.index == 0 and mem.disp == 0:
                if s0 == 'xzr' and s1 == 'xzr':
                    wrote_empty = True
                elif s0.startswith('x') and s1.startswith('x'):
                    wrote_16 = True
    check(wrote_16, 'getSensorInterface shared_ptr width drift')
    check(wrote_empty, 'getSensorInterface empty return drift')


def _check_register_sensor(insns):
    """Verify virtual SensorInterface::getSensor() const slot 0x38 (slot 7) on *shared_ptr arg (x1)."""
    sp_regs = {'x1'}
    iface_regs = set()
    vt_regs = set()
    fn_regs = set()
    found_slot = 0
    for ins in insns:
        mn = ins.mnemonic
        ops = ins.operands
        if mn == 'mov' and len(ops) == 2 and all(o.type == ARM64_OP_REG for o in ops):
            dst, src = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            for group in (sp_regs, iface_regs, vt_regs, fn_regs):
                if src in group:
                    group.add(dst)
                else:
                    group.discard(dst)
        elif mn == 'ldr' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM and ops[1].mem.index == 0:
            dst, base, disp = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].mem.base), ops[1].mem.disp
            was_sp = base in sp_regs
            was_iface = base in iface_regs
            was_vt = base in vt_regs
            for group in (sp_regs, iface_regs, vt_regs, fn_regs):
                group.discard(dst)
            if disp == 0 and was_sp:
                iface_regs.add(dst)
            elif disp == 0 and was_iface:
                vt_regs.add(dst)
            elif disp == 0x38 and was_vt:
                fn_regs.add(dst)
        elif mn == 'blr' and len(ops) == 1 and ops[0].type == ARM64_OP_REG:
            fn = ins.reg_name(ops[0].reg)
            if fn in fn_regs and 'x0' in iface_regs:
                found_slot += 1
            for r in range(19):
                for group in (sp_regs, iface_regs, vt_regs, fn_regs):
                    group.discard(f'x{r}')
        elif mn == 'bl':
            for r in range(19):
                for group in (sp_regs, iface_regs, vt_regs, fn_regs):
                    group.discard(f'x{r}')
        else:
            _reads, writes = ins.regs_access()
            for w in writes:
                rname = ins.reg_name(w)
                for group in (sp_regs, iface_regs, vt_regs, fn_regs):
                    group.discard(rname)
    check(found_slot >= 1, 'getSensor const reference virtual slot changed')


def _check_fusion_process_and_ctor(off, process_sym, ctor_sym):
    p_insns = off.body(process_sym)
    c_insns = off.body(ctor_sym)

    # 1. Verify raw type filter 0x1fa267e and incoming event type offset +8 in process().
    consts = {}
    has_raw_filter = False
    in_event_regs = {'x2'}
    has_type_off8 = False
    pairs = []
    adrp_regs = {}
    for ins in p_insns:
        mn = ins.mnemonic
        ops = ins.operands
        if mn == 'adrp' and len(ops) == 2:
            adrp_regs[ins.reg_name(ops[0].reg)] = ops[1].imm
        elif mn in ('mov', 'movz') and len(ops) == 2 and ops[0].type == ARM64_OP_REG:
            dst = ins.reg_name(ops[0].reg)
            if ops[1].type == ARM64_OP_IMM:
                shift = ops[1].shift.value if ops[1].shift.type else 0
                consts[dst] = (ops[1].imm << shift) & 0xFFFFFFFF
                if consts[dst] == 0x1FA267E:
                    has_raw_filter = True
            elif ops[1].type == ARM64_OP_REG:
                src = ins.reg_name(ops[1].reg)
                if src in in_event_regs:
                    in_event_regs.add(dst)
        elif mn == 'movk' and len(ops) == 2 and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_IMM:
            dst = ins.reg_name(ops[0].reg)
            shift = ops[1].shift.value if ops[1].shift.type else 0
            if dst in consts:
                consts[dst] = ((consts[dst] & ~(0xFFFF << shift)) | ((ops[1].imm & 0xFFFF) << shift)) & 0xFFFFFFFF
                if consts[dst] == 0x1FA267E:
                    has_raw_filter = True
        elif mn == 'ldr' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
            dst = ins.reg_name(ops[0].reg)
            mem = ops[1].mem
            base = ins.reg_name(mem.base)
            if dst.startswith('w') and base in in_event_regs and mem.index == 0 and mem.disp == 8:
                has_type_off8 = True
            elif dst.startswith('d') and base in adrp_regs and mem.index == 0:
                pairs.append(struct.unpack('<ii', off.read(adrp_regs[base] + mem.disp, 8)))
    check(has_raw_filter, 'Fusion raw type filter changed')
    check(has_type_off8, 'Fusion native event type offset changed')
    check((1001, 5) in pairs, 'Fusion output handle/type changed')

    # 2. Verify sensor_t input stride 0x68 and descriptor name construction in ctor.
    has_stride_68 = any(
        ins.mnemonic == 'add' and len(ins.operands) == 3 and ins.operands[2].type == ARM64_OP_IMM
        and ins.reg_name(ins.operands[0].reg) == ins.reg_name(ins.operands[1].reg)
        and ins.operands[2].imm == 0x68
        for ins in c_insns
    )
    check(has_stride_68, 'Fusion sensor_t input stride drift')

    regs = {}
    names = []
    for ins in c_insns:
        mn = ins.mnemonic
        ops = ins.operands
        if mn in ('adr', 'adrp') and len(ops) == 2:
            regs[ins.reg_name(ops[0].reg)] = ops[1].imm
        elif mn == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
            src = ins.reg_name(ops[1].reg)
            dst = ins.reg_name(ops[0].reg)
            if src in regs:
                shift = ops[2].shift.value if ops[2].shift.type else 0
                regs[dst] = regs[src] + (ops[2].imm << shift)
            else:
                regs.pop(dst, None)
        elif mn in ('stp', 'str', 'stur') and any(o.type == ARM64_OP_MEM for o in ops):
            for o in ops[:-1]:
                if o.type == ARM64_OP_REG:
                    rname = ins.reg_name(o.reg)
                    if rname in regs:
                        try:
                            names.append(off.read(regs[rname], len(NAME)))
                        except ValueError:
                            pass
        else:
            _reads, writes = ins.regs_access()
            for w in writes:
                regs.pop(ins.reg_name(w), None)
    check(NAME in names, 'Fusion registered descriptor name changed')


def _check_sensor_api_getters(api):
    def non_hint(sym):
        insns = api.body(sym)
        check(bool(insns) and insns[-1].mnemonic == 'ret', f'{sym} missing ret')
        return [i for i in insns[:-1] if i.mnemonic not in ('bti', 'nop', 'paciasp', 'autiasp')]

    name_body = non_hint('_ZNK7android6Sensor7getNameEv')
    check(
        name_body == []
        or (len(name_body) == 1 and name_body[0].mnemonic == 'add' and name_body[0].op_str == 'x0, x0, #0'),
        'getName reference ABI drift',
    )
    for sym, disp, label in (
        ('_ZNK7android6Sensor7getTypeEv', 0x14, 'getType API ABI drift'),
        ('_ZNK7android6Sensor9getHandleEv', 0x10, 'getHandle API ABI drift'),
    ):
        gbody = non_hint(sym)
        check(
            len(gbody) == 1
            and gbody[0].mnemonic == 'ldr'
            and len(gbody[0].operands) == 2
            and gbody[0].reg_name(gbody[0].operands[0].reg) == 'w0'
            and gbody[0].operands[1].type == ARM64_OP_MEM
            and gbody[0].reg_name(gbody[0].operands[1].mem.base) == 'x0'
            and gbody[0].operands[1].mem.index == 0
            and gbody[0].operands[1].mem.disp == disp,
            label,
        )


def verify_event_contract(sensor, extension, sensor_api, entry_symbols=None):
    mapping = entry_symbols or {}
    cur, off, api = Image(sensor), Image(extension), Image(sensor_api)
    _check_thread_loop(cur.body(THREAD))
    _check_convert_event(cur.body(CONVERT))
    _check_get_sensor_interface(cur.body(GET))
    _check_register_sensor(cur.body(REGISTER))
    _check_fusion_process_and_ctor(off, mapping.get(PROCESS, PROCESS), mapping.get(CTOR, CTOR))
    _check_sensor_api_getters(api)
    return {
        'status': 'passed-finite-event-and-registration-contract',
        'sensor': str(sensor),
        'extension': str(extension),
        'sensor_api': str(sensor_api),
        'native_event_bytes': 104,
        'native_data_offset': 24,
        'private_generic_payload_bytes': 64,
        'process_vtable_slot': 16,
        'getSensor_vtable_slot': 56,
        'shared_ptr_return_bytes': 16,
        'shared_ptr_return_register': 'x8',
        'fusion_output': {'handle': 1001, 'type': 5, 'name': NAME[:-1].decode()},
        'sensor_identity_api_verified': ['getName', 'getType', 'getHandle'],
        'coverage': 'Current poll/process/event conversion, shared_ptr sret and registration identity APIs; runtime delivery unobserved',
        'unresolved': [
            'Actual raw event delivery and physical activation status',
            'Hardware CWB lifecycle on device',
            'DDIC effects beyond DPU sampling',
        ],
    }
