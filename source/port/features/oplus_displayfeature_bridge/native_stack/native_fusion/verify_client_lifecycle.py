"""Finite current native policy/lock API contract used by asynchronous forwarding."""
import struct

from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from native_preflight import Image
from verify_extension_abi import plt_labels

UPDATE = '_ZN7android12SensorDevice37updateSensorActivationsForIdentLockedEPv'
DESTROY = '_ZN7android12SensorDevice25notifyConnectionDestroyedEPv'
UID = '_ZN7android12SensorDevice24setUidStateForConnectionEPvNS_13SensorService8UidStateE'
DISABLE = '_ZN7android12SensorDevice33setConnectionDisabledStatusLockedEPvNS0_14DisabledReasonEb'
QUERY = '_ZNK7android12SensorDevice16isClientDisabledEPv'
QUERY_LOCKED = '_ZNK7android12SensorDevice22isClientDisabledLockedEPv'


def _verify_opaque_client_query(insns):
    """CFG-aware check that `x1` (client ident) is hashed/compared as an opaque key and never dereferenced."""
    if not insns:
        return False
    addr_to_idx = {ins.address: idx for idx, ins in enumerate(insns)}
    states = {0: frozenset({'x1'})}
    queue = [0]
    stored_to_stack = False
    compared_key = False

    while queue:
        idx = queue.pop(0)
        ident_regs = set(states[idx])
        ins = insns[idx]
        mn = ins.mnemonic
        ops = ins.operands

        # Reject if opaque client pointer is ever dereferenced as memory base.
        for op in ops:
            if op.type == ARM64_OP_MEM and ins.reg_name(op.mem.base) in ident_regs:
                return False

        if mn == 'mov' and len(ops) == 2 and all(o.type == ARM64_OP_REG for o in ops):
            dst, src = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            if src in ident_regs:
                ident_regs.add(dst)
            else:
                ident_regs.discard(dst)
        elif mn in ('str', 'stur', 'stp') and any(o.type == ARM64_OP_MEM for o in ops):
            mem = ops[-1].mem
            if ins.reg_name(mem.base) in ('sp', 'x29') and any(
                o.type == ARM64_OP_REG and ins.reg_name(o.reg) in ident_regs for o in ops[:-1]
            ):
                stored_to_stack = True
        elif mn == 'cmp' and len(ops) == 2 and all(o.type == ARM64_OP_REG for o in ops):
            r0, r1 = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
            if r0 in ident_regs or r1 in ident_regs:
                compared_key = True
        elif mn in ('bl', 'blr'):
            for r in range(19):
                ident_regs.discard(f'x{r}')
        elif mn not in ('b', 'ret', 'nop', 'bti', 'paciasp', 'autiasp') and not mn.startswith(('b.', 'cb', 'tb')):
            _reads, writes = ins.regs_access()
            for w in writes:
                ident_regs.discard(ins.reg_name(w))

        # Compute CFG successors within this function.
        succs = []
        if mn == 'ret' or mn == 'br':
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

        nxt_set = frozenset(ident_regs)
        for s_idx in succs:
            if s_idx not in states:
                states[s_idx] = nxt_set
                queue.append(s_idx)
            else:
                # Must-alias intersection at CFG merge points.
                merged = states[s_idx] & nxt_set
                if merged != states[s_idx]:
                    states[s_idx] = merged
                    queue.append(s_idx)

    return stored_to_stack and compared_key


def _verify_update_fast_prefix(img):
    """Verify updateSensorActivationsForIdentLocked 5-word prologue satisfies hook_engine.h device contract."""
    sym = img.symbol(UPDATE)
    if sym['st_size'] < 20:
        return False
    w = struct.unpack('<5I', img.read(sym['st_value'], 20))
    # hook_engine.h requires: w[0]==bti c, w[1]==ldr x8, [x0, #0xe8], w[2]==cbz x8, ..., w[3]==paciasp,
    # and w[4] must not be PC-relative since w[0..4] are replayed in trampoline.
    if w[0] != 0xD503245F or w[1] != 0xF9407408 or (w[2] & 0xFF00001F) != 0xB4000008 or w[3] != 0xD503233F:
        return False
    w4 = w[4]
    if (
        (w4 & 0x1F000000) == 0x10000000
        or (w4 & 0x3B000000) == 0x18000000
        or (w4 & 0x7C000000) == 0x14000000
        or (w4 & 0xFF000010) == 0x54000000
        or (w4 & 0x7E000000) in (0x34000000, 0x36000000)
    ):
        return False
    return True


def verify(sensor):
    img = Image(sensor)
    labels = plt_labels(img)

    def calls(name):
        return [
            labels.get(i.operands[0].imm, '')
            for i in img.body(name)
            if i.mnemonic in ('bl', 'b') and i.operands and i.operands[0].type == ARM64_OP_IMM
        ]

    for name in [UPDATE, DESTROY, UID, DISABLE, QUERY, QUERY_LOCKED]:
        img.symbol(name)
    for name in [UID, DISABLE]:
        if calls(name).count(UPDATE) != 1:
            raise ValueError('Current native policy no longer forwards through one updateSensorActivationsForIdentLocked')
    uidcalls = calls(UID)
    if 'pthread_mutex_lock' not in uidcalls or 'pthread_mutex_unlock' not in uidcalls:
        raise ValueError('Current UID policy lock contract changed')
    querycalls = calls(QUERY)
    if 'pthread_mutex_lock' not in querycalls or 'pthread_mutex_unlock' not in querycalls:
        raise ValueError('Current isClientDisabled no longer owns native map lock')
    query_body = img.body(QUERY)
    if not _verify_opaque_client_query(query_body):
        if QUERY_LOCKED not in querycalls or not _verify_opaque_client_query(img.body(QUERY_LOCKED)):
            raise ValueError('Current disabled query no longer hashes opaque client key')
    if not _verify_update_fast_prefix(img):
        raise ValueError('Current native policy fast-prefix changed')
    if any('SensorDevice8activate' in call for call in calls(UPDATE)):
        raise ValueError('Current native policy update changed to public activate; reevaluate event forwarding')
    destroycalls = calls(DESTROY)
    if 'pthread_mutex_lock' not in destroycalls or 'pthread_mutex_unlock' not in destroycalls:
        raise ValueError('Current connection destroy native map locking changed')
    return {
        'status': 'passed-finite-native-policy-contract',
        'source': str(sensor),
        'symbols': {
            name: dict(va=img.symbol(name)['st_value'], size=img.symbol(name)['st_size'], calls=calls(name))
            for name in [UPDATE, DESTROY, UID, DISABLE, QUERY]
        },
        'locking': 'Native update occurs under device mutex. Hook only queues opaque identity; worker query locks/unlocks device before Fusion lock and official raw reentry.',
        'identity': 'Bounded128 tracked Fusion identities with generation fence; no connection pointer dereference after destroy; stale queued destroy rejected on pointer reuse.',
        'limitations': ['Finite call graph rejects unknown policy layout. Device Binder and worker ordering still need runtime verification.'],
    }
