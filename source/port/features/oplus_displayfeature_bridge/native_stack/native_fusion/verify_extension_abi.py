"""Finite caller/virtual-base contract for unmodified official Fusion ELF.

Verifies only the private ABI crossings used by this adapter; runtime Binder,
sensor HAL behavior and entire C++ object semantic compatibility remain open.
"""
from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from native_preflight import Image

EXT_CTOR = '_ZN7android23OplusFusionLightExtImplC2EPNS_13SensorServiceEPK8sensor_tm'
REGISTER = '_ZN7android20SensorServiceExtImpl28registerOplusCustomizeSensorEPK8sensor_tmPNS_13SensorServiceE'


def plt_labels(img):
    result = {s['st_value']: s.name for s in img.syms if s['st_value'] and s['st_info']['type'] == 'STT_FUNC'}
    plt = img.elf.get_section_by_name('.plt')
    if plt:
        ins = list(img.cs.disasm(plt.data(), plt['sh_addr']))
        for n, i in enumerate(ins):
            if i.mnemonic == 'adrp':
                refs = img.got_references(ins[n:n + 3])
                if refs and refs[0]['symbol']:
                    sym_name = refs[0]['symbol']
                    result[i.address] = sym_name
                    if n > 0 and ins[n - 1].mnemonic == 'bti':
                        result[ins[n - 1].address] = sym_name
    return result


def _verify_ext_ctor_storage(body):
    """Symbolically verify extension ctor saves `this` (x0) and stores `service` (x1) at [this, #0x98]."""
    this_regs = {'x0'}
    svc_regs = {'x1'}
    stored_98 = False
    for ins in body:
        mn = ins.mnemonic
        ops = ins.operands
        if mn == 'mov' and len(ops) == 2 and all(o.type == ARM64_OP_REG for o in ops):
            dst, src = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            if src in this_regs:
                this_regs.add(dst)
            else:
                this_regs.discard(dst)
            if src in svc_regs:
                svc_regs.add(dst)
            else:
                svc_regs.discard(dst)
            continue
        if mn in ('str', 'stur') and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
            src = ins.reg_name(ops[0].reg)
            mem = ops[1].mem
            base = ins.reg_name(mem.base)
            if src in svc_regs and base in this_regs and mem.index == 0 and mem.disp == 0x98:
                stored_98 = True
            continue
        if mn in ('bl', 'blr'):
            for idx in range(19):
                this_regs.discard(f'x{idx}')
                svc_regs.discard(f'x{idx}')
            continue
        _reads, writes = ins.regs_access()
        for w in writes:
            rname = ins.reg_name(w)
            this_regs.discard(rname)
            svc_regs.discard(rname)
    return stored_98


def _verify_virtual_sensor_ctor(insns):
    """Symbolically verify VirtualSensor::VirtualSensor() layout without freezing NOPs or scratch/callee reg numbers."""
    if not insns or insns[-1].mnemonic != 'ret':
        return False
    this_regs = {'x0'}
    vtable_cand = set()
    wrote_vtable = False
    wrote_88 = False
    call_count = 0
    for ins in insns[:-1]:
        mn = ins.mnemonic
        ops = ins.operands
        if mn in ('paciasp', 'autiasp', 'bti', 'nop'):
            continue
        if mn == 'mov' and len(ops) == 2 and all(o.type == ARM64_OP_REG for o in ops):
            dst, src = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            if dst == 'x29' and src == 'sp':
                continue
            if src in this_regs:
                this_regs.add(dst)
            else:
                this_regs.discard(dst)
            continue
        if mn in ('stp', 'ldp', 'str', 'ldr', 'stur', 'ldur') and any(
            o.type == ARM64_OP_MEM and ins.reg_name(o.mem.base) in ('sp', 'x29') for o in ops
        ):
            continue
        if mn in ('add', 'sub') and len(ops) == 3 and ins.reg_name(ops[0].reg) in ('sp', 'x29'):
            continue
        if mn in ('adr', 'adrp'):
            dst = ins.reg_name(ops[0].reg)
            this_regs.discard(dst)
            vtable_cand.discard(dst)
            continue
        if mn == 'ldr' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
            dst = ins.reg_name(ops[0].reg)
            vtable_cand.add(dst)
            this_regs.discard(dst)
            continue
        if mn == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
            dst, src = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            if src in vtable_cand and ops[2].imm == 0x10:
                vtable_cand.add(dst)
            continue
        if mn == 'bl':
            call_count += 1
            for idx in range(19):
                this_regs.discard(f'x{idx}')
                vtable_cand.discard(f'x{idx}')
            continue
        if mn in ('str', 'stur') and len(ops) == 2 and ops[1].type == ARM64_OP_MEM:
            src = ins.reg_name(ops[0].reg)
            mem = ops[1].mem
            base = ins.reg_name(mem.base)
            if base not in this_regs or mem.index != 0:
                return False
            if mem.disp == 0 and src in vtable_cand:
                wrote_vtable = True
                continue
            if mem.disp == 0x88 and src == 'x0':
                wrote_88 = True
                continue
            # Reject any write at or beyond extension+0x90 (SensorService* lives at +0x98).
            if mem.disp < 0 or mem.disp >= 0x90:
                return False
            continue
        return False
    return call_count == 2 and wrote_vtable and wrote_88


def verify(sensor_path, ext_path, entry_symbols=None):
    sensor = Image(sensor_path)
    ext = Image(ext_path)
    labels = plt_labels(ext)
    # The initially suspicious page offset must resolve to singleton GOT,
    # not be accepted as a field of SensorService.
    references = ext.got_references(ext.body(EXT_CTOR))
    lock = [r for r in references if r['symbol'] == '_ZN7android9SingletonINS_23OplusSensorServiceUtilsEE5sLockE']
    singleton = [r for r in references if r['symbol'] == '_ZN7android9SingletonINS_23OplusSensorServiceUtilsEE9sInstanceE']
    if not lock or not singleton:
        raise ValueError('Official extension singleton relocation contract changed')
    body = ext.body(EXT_CTOR)
    if not _verify_ext_ctor_storage(body):
        raise ValueError('Official extension SensorService storage contract changed')
    strong = [
        i for i in body
        if i.mnemonic == 'bl' and i.operands and i.operands[0].type == ARM64_OP_IMM
        and labels.get(i.operands[0].imm) == '_ZNK7android7RefBase22incStrongRequireStrongEPKv'
    ]
    if len(strong) != 1:
        raise ValueError('Official extension SensorService lifetime contract changed')
    current_v = sensor.body('_ZN7android13VirtualSensorC2Ev')
    if not _verify_virtual_sensor_ctor(current_v):
        raise ValueError('Current VirtualSensor ctor prefix contract changed')
    required = [
        '_ZN7android13SensorService14registerSensorENSt3__110shared_ptrINS_15SensorInterfaceEEEbbi',
        '_ZNK7android13SensorService28getSensorInterfaceFromHandleEi',
        '_ZN7android13VirtualSensorC2Ev',
    ]
    for n in required:
        sensor.symbol(n)
    calls = []
    for i in ext.body(REGISTER):
        if i.mnemonic == 'bl' and i.operands and i.operands[0].type == ARM64_OP_IMM:
            name = labels.get(i.operands[0].imm)
            if name == required[0]:
                calls.append(i.address)
    if not calls:
        raise ValueError('Official custom registration no longer calls current SensorService registerSensor API')
    entry_symbols = entry_symbols or {}
    entries = [
        'createExtendedFactory',
        '_ZN7android15ExtendedFactory22createSensorServiceExtEv',
        '_ZN7android15ExtendedFactory21createSensorDeviceExtEv',
        '_ZN7android20SensorServiceExtImpl13onSensorFoundEPK8sensor_tm',
        REGISTER,
        '_ZN7android19SensorDeviceExtImpl20activateFusionSensorEib',
        '_ZN7android19SensorDeviceExtImpl17batchFusionSensorEill',
        '_ZN7android23OplusFusionLightExtImpl13setScreenModeEi',
        '_ZN7android23OplusFusionLightNextGen13setScreenModeEii',
    ]
    mapped = {n: entry_symbols.get(n, n) for n in entries}
    for n in mapped.values():
        ext.symbol(n)
    return {
        'status': 'passed-finite-extension-contract',
        'sensor_source': str(sensor_path),
        'extension_source': str(ext_path),
        'entry_symbols': mapped,
        'SensorService_0xee0_claim': 'refuted; page-relative GOT OplusSensorServiceUtils singleton lock',
        'singleton_lock_references': lock,
        'singleton_pointer_references': singleton,
        'SensorService_ownership': 'RefBase virtual base incStrongRequireStrong; stored at extension+0x98',
        'current_virtual_sensor_ctor': [{'mnemonic': i.mnemonic, 'operands': i.op_str} for i in current_v],
        'official_register_calls': calls,
        'required_symbols': required,
        'limitations': [
            'VirtualSensor ctor prefix is finite and rejects recognized layout drift.',
            'No whole SensorService private-object compatibility is claimed.',
            'Shared_ptr/vtable prefix compatibility additionally requires the static cross-library audit.',
            'Sensor HAL event delivery and live registration still require device verification.',
        ],
    }
