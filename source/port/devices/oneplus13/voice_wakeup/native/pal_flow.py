"""Conservative scalar AArch64 provenance and control-flow analysis.

This is static abstract interpretation, not an instruction emulator. Unknown
values merge to TOP; known addresses retain object/stack provenance. Unsupported
instruction effects or indirect control-flow edges are refused. Call effects
follow AAPCS64. No old compiled addresses or function fingerprints are used.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from capstone.arm64 import (ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG,
                            ARM64_SYSREG_NZCV)

from pal_elf import require


ATTRIBUTES = '_ZN6Stream19getStreamAttributesEP21pal_stream_attributes'
MIXER = '_ZN16SessionAlsaUtils17setMixerParameterEP5mixeriPvi'
VOTE = '_ZN15ResourceManager16voteSleepMonitorEP6Streambb'
VOICE_UI = 17  # PAL public pal_stream_type_t ABI, not a code/structure offset.

NORETURN = {
    '__stack_chk_fail', '__cfi_check_fail', '__ubsan_handle_cfi_check_fail_abort',
    '__ubsan_handle_add_overflow_abort', '__ubsan_handle_sub_overflow_abort',
    '__ubsan_handle_mul_overflow_abort', '__ubsan_handle_type_mismatch_v1_abort',
    '__ubsan_handle_out_of_bounds_abort', '__ubsan_handle_pointer_overflow_abort',
    '__ubsan_handle_builtin_unreachable', '__ubsan_handle_invalid_builtin_abort',
    '__ubsan_handle_negate_overflow_abort', '__ubsan_handle_divrem_overflow_abort',
    '__ubsan_handle_shift_out_of_bounds_abort', '__assert2', 'abort', '_ZSt9terminatev',
    '_Unwind_Resume', '__cxa_throw', '_ZSt20__throw_length_errorPKc',
    '_ZNSt3__120__throw_length_errorEPKc',
}


def no_return(name):
    return (name in NORETURN or isinstance(name, str)
            and name.startswith('__ubsan_handle_') and name.endswith('_abort'))

# Only the low 64 bits of v8-v15 are callee saved; this domain does not
# represent partial-register preservation, so invalidate every vector value.
CALL_WRITES = {f'r{i}' for i in range(19)} | {'r30', 'nzcv'} | {
    f'v{i}' for i in range(32)}
CALL_READS = {f'r{i}' for i in range(9)} | {'sp'} | {f'v{i}' for i in range(8)}
ARITHMETIC = {
    'add', 'adds', 'sub', 'subs', 'and', 'ands', 'orr', 'orn', 'eor', 'eon',
    'bic', 'bics', 'lsl', 'lsr', 'asr', 'ror', 'mul', 'madd', 'msub', 'mneg',
    'smull', 'umull', 'smulh', 'umulh', 'sdiv', 'udiv', 'sxtw', 'uxtw', 'sxth',
    'uxth', 'sxtb', 'uxtb', 'neg', 'negs', 'mvn', 'extr', 'ubfx', 'sbfx',
    'bfi', 'bfxil', 'ubfiz', 'sbfiz', 'rev', 'rev16', 'rev32', 'clz', 'cls',
    'rbit', 'csel', 'csinc', 'csinv', 'csneg', 'cset', 'csetm', 'cinc', 'cinv',
    'cneg', 'adc', 'adcs', 'sbc', 'sbcs',
}
CONDITIONAL_VALUES = {'csel', 'csinc', 'csinv', 'csneg', 'cset', 'csetm', 'cinc', 'cinv', 'cneg'}


def canon(name):
    if name in ('xzr', 'wzr'):
        return 'zr'
    if name in ('sp', 'wsp'):
        return 'sp'
    if name == 'fp':
        return 'r29'
    if name == 'lr':
        return 'r30'
    if len(name) > 1 and name[0] in 'xw' and name[1:].isdigit():
        return 'r' + name[1:]
    if len(name) > 1 and name[0] in 'vqdshb' and name[1:].isdigit():
        return 'v' + name[1:]
    return name


def reg(ins, operand):
    return canon(ins.reg_name(operand.reg))


def bits(ins, operand):
    name = ins.reg_name(operand.reg)
    arrangement = int(getattr(operand, 'vas', 0))
    if arrangement:
        widths = {1: 128, 2: 64, 3: 32, 4: 8, 5: 128, 6: 64, 7: 32,
                  8: 16, 9: 128, 10: 64, 11: 32, 12: 128, 13: 64, 14: 128}
        require(arrangement in widths, 'unknown SIMD arrangement')
        return widths[arrangement]
    if name.startswith('w') or name.startswith('s') and name != 'sp':
        return 32
    if name.startswith(('q', 'v')):
        return 128
    if name.startswith('h'):
        return 16
    if name.startswith('b'):
        return 8
    return 64


def pointer(space, offset=0):
    return ('ptr', space, offset)


def is_pointer(value, space=None):
    return (isinstance(value, tuple) and len(value) == 3 and value[0] == 'ptr'
            and (space is None or value[1] == space))


def add(value, delta):
    if isinstance(value, int) and isinstance(delta, int):
        return (value + delta) & ((1 << 64) - 1)
    if is_pointer(value) and isinstance(delta, int):
        offset = value[2] + delta
        return pointer(value[1], offset) if abs(offset) <= (1 << 24) else None
    if isinstance(value, tuple) and isinstance(delta, int) and depth(value) < 5:
        if delta == 0:
            return value
        if value[0] == 'offset':
            return add(value[1], value[2] + delta)
        return ('offset', value, delta)
    if delta == 0:
        return value
    return None


def depth(value):
    return 0 if not isinstance(value, tuple) else 1 + max((depth(v) for v in value), default=0)


def narrow(value, width):
    if isinstance(value, int):
        return value & ((1 << width) - 1)
    if value is None or width >= 64:
        return value
    if is_pointer(value):
        return None
    if isinstance(value, tuple) and value[0] == 'load':
        return ('load', min(width, value[1]), value[2])
    if isinstance(value, tuple) and value[0] in ('ret', 'error', 'arg32', 'type'):
        return value if width == 32 else None
    if isinstance(value, tuple) and value[0] == 'low':
        return ('low', min(width, value[1]), value[2])
    return ('low', width, value) if depth(value) < 5 else None


def loaded(address, width):
    if address is None or depth(address) >= 5:
        return None
    return ('load', width, address)


def field(value, space='session', width=None):
    if (isinstance(value, tuple) and value[0] == 'load'
            and is_pointer(value[2], space) and (width is None or value[1] == width)):
        return value[2][2]
    return None


def contains_space(value, space):
    return is_pointer(value, space) or (isinstance(value, tuple)
                                      and any(contains_space(v, space) for v in value))


def is_stack_address(value):
    # A load's address is provenance of the *stored value*, not a materialized
    # stack pointer. A tracked stack-pointer spill/reload retains the ptr tag.
    if is_pointer(value, 'stack'):
        return True
    if isinstance(value, tuple) and value[0] in ('offset', 'low', 'signed'):
        return any(is_stack_address(part) for part in value[1:])
    return False


def access(ins):
    """Explicit effects: Capstone's compare/test regs_access is not reliable."""
    mnemonic, operands = ins.mnemonic, ins.operands
    reads, writes = set(), set()
    require(not any(op.type == ARM64_OP_REG and reg(ins, op).startswith('v')
                    and getattr(op, 'vector_index', -1) >= 0 for op in operands),
            f'SIMD lane instruction is unsupported at {ins.address:#x}')

    def read_operand(op):
        if op.type == ARM64_OP_REG:
            reads.add(reg(ins, op))
        elif op.type == ARM64_OP_MEM:
            reads.add(canon(ins.reg_name(op.mem.base)))
            if op.mem.index:
                reads.add(canon(ins.reg_name(op.mem.index)))

    if mnemonic == 'bl' or mnemonic == 'blr':
        reads |= CALL_READS
        writes |= CALL_WRITES
        if mnemonic == 'blr':
            read_operand(operands[0])
    elif mnemonic == 'b':
        pass
    elif mnemonic.startswith('b.'):
        reads.add('nzcv')
    elif mnemonic in ('cbz', 'cbnz', 'tbz', 'tbnz'):
        read_operand(operands[0])
    elif mnemonic == 'ret':
        reads |= {'r0', 'sp', 'r30'} | {f'r{i}' for i in range(19, 30)} | {
            f'v{i}' for i in range(8, 16)}
        for op in operands:
            read_operand(op)
    elif mnemonic == 'br':
        read_operand(operands[0])
    elif mnemonic in ('cmp', 'cmn', 'tst', 'ccmp', 'ccmn'):
        for op in operands:
            read_operand(op)
        writes.add('nzcv')
        if mnemonic in ('ccmp', 'ccmn'):
            reads.add('nzcv')
    elif mnemonic in ('paciasp', 'pacibsp', 'autiasp', 'autibsp'):
        reads |= {'sp', 'r30'}
        writes.add('r30')
    elif mnemonic == 'hint':
        require(len(operands) == 1 and operands[0].type == ARM64_OP_IMM
                and int(operands[0].imm) == 0,
                f'unknown HINT effects at {ins.address:#x}')
    elif mnemonic in ('bti', 'nop', 'dmb', 'dsb', 'isb'):
        pass
    elif mnemonic == 'mrs':
        writes.add(reg(ins, operands[0]))
        if (len(operands) == 2 and operands[1].sys == ARM64_SYSREG_NZCV
                or ins.op_str.rsplit(',', 1)[-1].strip().lower() == 'nzcv'):
            reads.add('nzcv')
    elif mnemonic in ('mov', 'movz', 'movn', 'movk', 'movi', 'fmov', 'adr', 'adrp'):
        writes.add(reg(ins, operands[0]))
        for op in operands[1:]:
            read_operand(op)
        if mnemonic == 'movk':
            reads.add(reg(ins, operands[0]))
    elif mnemonic in ('ldr', 'ldur', 'ldrb', 'ldurb', 'ldrh', 'ldurh',
                      'ldrsw', 'ldursw', 'ldrsb', 'ldursb', 'ldrsh', 'ldursh',
                      'ldp', 'ldnp', 'ldpsw', 'ldar', 'ldarb', 'ldarh'):
        memory_index = next((i for i, op in enumerate(operands)
                             if op.type in (ARM64_OP_MEM, ARM64_OP_IMM)), None)
        require(memory_index is not None, f'unsupported load at {ins.address:#x}')
        for op in operands[:memory_index]:
            require(op.type == ARM64_OP_REG, 'non-register load result')
            writes.add(reg(ins, op))
        read_operand(operands[memory_index])
        if ins.writeback:
            require(operands[memory_index].type == ARM64_OP_MEM, 'literal load writeback')
            writes.add(canon(ins.reg_name(operands[memory_index].mem.base)))
    elif mnemonic in ('str', 'stur', 'strb', 'sturb', 'strh', 'sturh',
                      'stp', 'stnp', 'stlr', 'stlrb', 'stlrh'):
        for op in operands:
            read_operand(op)
        if ins.writeback:
            mem = next(op.mem for op in operands if op.type == ARM64_OP_MEM)
            writes.add(canon(ins.reg_name(mem.base)))
    elif mnemonic in ARITHMETIC:
        writes.add(reg(ins, operands[0]))
        for op in operands[1:]:
            read_operand(op)
        if mnemonic in ('bfi', 'bfxil'):
            read_operand(operands[0])
        if mnemonic in CONDITIONAL_VALUES or mnemonic in ('adc', 'adcs', 'sbc', 'sbcs'):
            reads.add('nzcv')
        if mnemonic in ('adds', 'subs', 'ands', 'bics', 'adcs', 'sbcs', 'negs'):
            writes.add('nzcv')
    else:
        raise ValueError(f'unsupported instruction effects at {ins.address:#x}: {mnemonic} {ins.op_str}')
    return reads - {'zr'}, writes - {'zr'}


@dataclass
class State:
    regs: dict
    memory: dict
    flags: object = None

    @classmethod
    def initial(cls, inputs=None):
        regs = {f'r{i}': ('input', i) for i in range(31)}
        regs.update(sp=pointer('stack'), r0=pointer('session'), r1=pointer('stream'))
        if inputs:
            regs.update(inputs)
        return cls(regs, {})

    def copy(self):
        return State(dict(self.regs), dict(self.memory), self.flags)

    def join(self, other):
        regs = {key: value for key, value in self.regs.items()
                if value is not None and other.regs.get(key) == value}
        memory = {key: value for key, value in self.memory.items()
                  if other.memory.get(key) == value}
        flags = self.flags if self.flags == other.flags else None
        return State(regs, memory, flags)

    def get(self, key):
        return 0 if key == 'zr' else self.regs.get(key)

    def operand(self, ins, op):
        if op.type == ARM64_OP_IMM:
            value = int(op.imm)
        elif op.type == ARM64_OP_REG:
            value = narrow(self.get(reg(ins, op)), bits(ins, op))
        else:
            return None
        if op.ext:
            # ARM64_EXT_UXTB..UXTX=1..4; SXTB..SXTX=5..8.
            extension = int(op.ext)
            source_bits = (8, 16, 32, 64)[(extension - 1) % 4]
            if not 1 <= extension <= 8:
                return None
            value = narrow(value, source_bits)
            if extension >= 5:
                if isinstance(value, int):
                    if value & (1 << (source_bits - 1)):
                        value -= 1 << source_bits
                else:
                    return None
        if op.shift.value:
            # Relevant scalar address/calculation forms use LSL. Other shifts
            # deliberately lose the value; effects remain fully accounted for.
            if op.shift.type == 1 and isinstance(value, int):
                value <<= op.shift.value
            else:
                return None
        if op.type == ARM64_OP_REG and not op.ext and isinstance(value, int):
            value = narrow(value, bits(ins, op))
        return value

    def address(self, ins, op):
        if op.type == ARM64_OP_IMM:
            return int(op.imm)
        mem = op.mem
        base = self.get(canon(ins.reg_name(mem.base)))
        address = add(base, int(mem.disp))
        if mem.index:
            index_name = ins.reg_name(mem.index)
            index = narrow(self.get(canon(index_name)), 32 if index_name.startswith('w') else 64)
            if not isinstance(index, int):
                return None
            if op.ext:
                extension = int(op.ext)
                require(1 <= extension <= 8, 'unknown memory index extension')
                source_bits = (8, 16, 32, 64)[(extension - 1) % 4]
                index &= (1 << source_bits) - 1
                if extension >= 5 and index & (1 << (source_bits - 1)):
                    index -= 1 << source_bits
            require(op.shift.type in (0, 1), 'unsupported memory index shift')
            address = add(address, index << op.shift.value)
        return address

    def read(self, address, width):
        if is_pointer(address, 'stack'):
            start = address[2]
            for (offset, size), value in self.memory.items():
                if offset <= start and start + width // 8 <= offset + size:
                    shift = (start - offset) * 8
                    if isinstance(value, int):
                        return (value >> shift) & ((1 << width) - 1)
                    if shift == 0:
                        return loaded(address, width) if value is None else narrow(value, width)
                    return None
        return loaded(address, width)

    def store(self, address, width, value):
        if not is_pointer(address, 'stack'):
            require(not is_stack_address(value),
                    'stack pointer escapes through an untracked store')
            if not is_pointer(address):
                # An unresolved store may alias any tracked stack slot.
                self.memory.clear()
            return
        offset, size = address[2], width // 8
        for key in list(self.memory):
            old, count = key
            if old < offset + size and offset < old + count:
                previous = self.memory.pop(key)
                # Retain exact zero/constant portions of vector initialization.
                if isinstance(previous, int):
                    if old < offset:
                        n = offset - old
                        self.memory[(old, n)] = previous & ((1 << (n * 8)) - 1)
                    if offset + size < old + count:
                        n = old + count - offset - size
                        self.memory[(offset + size, n)] = previous >> ((offset + size - old) * 8)
        self.memory[(offset, size)] = narrow(value, width)

    def forget(self, address, size):
        if not is_pointer(address, 'stack'):
            return
        offset = address[2]
        for key in list(self.memory):
            start, count = key
            if start < offset + size and offset < start + count:
                self.memory.pop(key)


def flags_for(kind, left, right, width):
    if not isinstance(left, int) or not isinstance(right, int):
        return (kind, left, right, width)
    mask = (1 << width) - 1
    left &= mask
    right &= mask
    if kind == 'cmp':
        result = (left - right) & mask
        carry = left >= right
        overflow = bool(((left ^ right) & (left ^ result)) >> (width - 1) & 1)
    elif kind == 'cmn':
        result = (left + right) & mask
        carry = left + right > mask
        overflow = bool((~(left ^ right) & (left ^ result)) >> (width - 1) & 1)
    elif kind == 'tst':
        result, carry, overflow = left & right, False, False
    else:
        return None
    return ('nzcv', bool(result >> (width - 1) & 1), result == 0, carry, overflow)


def condition(flags, code):
    if not isinstance(flags, tuple) or flags[0] != 'nzcv':
        return None
    _, negative, zero, carry, overflow = flags
    return {'eq': zero, 'ne': not zero, 'hs': carry, 'cs': carry,
            'lo': not carry, 'cc': not carry, 'mi': negative, 'pl': not negative,
            'vs': overflow, 'vc': not overflow, 'hi': carry and not zero,
            'ls': not carry or zero, 'ge': negative == overflow,
            'lt': negative != overflow, 'gt': not zero and negative == overflow,
            'le': zero or negative != overflow, 'al': True}.get(code)


def store_effects(ins, state):
    if ins.mnemonic not in ('str', 'stur', 'strb', 'sturb', 'strh', 'sturh',
                            'stp', 'stnp', 'stlr', 'stlrb', 'stlrh'):
        return []
    index = next(i for i, op in enumerate(ins.operands) if op.type == ARM64_OP_MEM)
    address = state.address(ins, ins.operands[index])
    rows = []
    for op in ins.operands[:index]:
        width = (8 if ins.mnemonic in ('strb', 'sturb', 'stlrb')
                 else 16 if ins.mnemonic in ('strh', 'sturh', 'stlrh') else bits(ins, op))
        rows.append((address, width, state.operand(ins, op)))
        address = add(address, width // 8)
    return rows


class Flow:
    def __init__(self, image, code, attributes_size=None, indirect_edges=None):
        self.image = image
        self.code = code
        self.instructions = {i.address: i for i in code}
        self.entry = code[0].address
        self.end = code[-1].address + 4
        self.attributes_size = attributes_size
        self.indirect_edges = indirect_edges or {}
        self.effects = {i.address: access(i) for i in code}
        self.calls = {i.address: image.call(i) for i in code if i.mnemonic in ('bl', 'blr')}
        self.edges = {}
        self.external = {}
        for ins in code:
            pc = ins.address
            if ins.mnemonic == 'br':
                successors = list(self.indirect_edges.get(pc, ()))
            elif ins.mnemonic == 'ret':
                successors = []
            elif ins.mnemonic == 'b':
                successors = [int(ins.operands[0].imm)]
            elif ins.mnemonic.startswith('b.') or ins.mnemonic in ('cbz', 'cbnz', 'tbz', 'tbnz'):
                successors = [pc + 4, int(ins.operands[-1].imm)]
            elif pc in self.calls and no_return(self.calls[pc]['name']):
                successors = []
            else:
                successors = [pc + 4]
            self.external[pc] = [s for s in successors if s not in self.instructions]
            self.edges[pc] = [s for s in successors if s in self.instructions]
        self.predecessors = {pc: [] for pc in self.instructions}
        leaders = {self.entry}
        for pc, edges in self.edges.items():
            for target in edges:
                self.predecessors[target].append(pc)
            ins = self.instructions[pc]
            if ins.mnemonic == 'b' or len(edges) > 1:
                leaders.update(edges)
                if pc + 4 in self.instructions:
                    leaders.add(pc + 4)
        self.block_for = {}
        leader = self.entry
        for ins in code:
            if ins.address in leaders:
                leader = ins.address
            self.block_for[ins.address] = leader
        self.live = self.liveness()

    def liveness(self):
        live = {pc: set() for pc in self.instructions}
        queue = deque(reversed(list(self.instructions)))
        queued = set(queue)
        while queue:
            pc = queue.popleft()
            queued.discard(pc)
            reads, writes = self.effects[pc]
            out = set().union(*(live[s] for s in self.edges[pc]))
            value = reads | (out - writes)
            if value != live[pc]:
                live[pc] = value
                for parent in self.predecessors[pc]:
                    if parent not in queued:
                        queue.append(parent)
                        queued.add(parent)
        return live

    def step(self, pc, before, stream_type=None):
        ins = self.instructions[pc]
        state = before.copy()
        operands, mnemonic = ins.operands, ins.mnemonic
        _, writes = self.effects[pc]
        for key in writes:
            state.regs.pop(key, None)
        if 'nzcv' in writes:
            state.flags = None

        def put(op, value):
            key = reg(ins, op)
            if key != 'zr':
                state.regs[key] = narrow(value, bits(ins, op))

        if pc in self.calls:
            state.regs['r0'] = (pointer(('allocation', pc))
                                if self.calls[pc]['name'] in ('malloc', 'calloc')
                                else ('ret', pc))
            # Do not assume an arbitrary output pointer writes just one word.
            # Forget local storage at and above it up to the saved frame. The
            # named output ABI below can then provide its narrow known facts.
            for index in range(9):
                value = before.get(f'r{index}')
                if is_pointer(value, 'stack'):
                    frame = before.get('r29')
                    extent = frame[2] - value[2] if is_pointer(frame, 'stack') else 65536
                    state.forget(value, max(8, extent))
            if self.calls[pc]['name'] == ATTRIBUTES:
                out = before.get('r1')
                require(is_pointer(out, 'stack'), 'stream attributes output is not a stack object')
                require(self.attributes_size is not None, 'attribute output size has not been derived')
                state.forget(out, self.attributes_size)
                state.store(out, 32, stream_type)
            elif (self.calls[pc]['name'] or '').startswith('_ZN6Stream20getAssociatedDevicesER'):
                # libc++ vector<shared_ptr<Device>> is three pointer words.
                # The semantic verifier separately checks the cleanup layout.
                state.forget(before.get('r1'), 24)
            elif self.calls[pc]['name'] == '_ZN15ResourceManager11getInstanceEv':
                # AAPCS64 x8 is the indirect result pointer for shared_ptr.
                state.forget(before.get('r8'), 16)
        elif mnemonic == 'movi':
            # Other encodings replicate lanes or set implicit low bits (MSL).
            # Preserve only the all-zero form whose whole-register value is exact.
            op = operands[1]
            value = (0 if op.type == ARM64_OP_IMM and int(op.imm) == 0
                     and op.shift.type in (0, 1) and not op.ext else None)
            put(operands[0], value)
        elif mnemonic in ('mov', 'movz', 'movn', 'fmov'):
            value = before.operand(ins, operands[1])
            if mnemonic == 'movn' and isinstance(value, int):
                value = ~value
            put(operands[0], value)
        elif mnemonic == 'movk':
            original = before.operand(ins, operands[0])
            shift = operands[1].shift.value
            value = ((original & ~(0xffff << shift)) | (operands[1].imm << shift)
                     if isinstance(original, int) else None)
            put(operands[0], value)
        elif mnemonic in ('adr', 'adrp'):
            put(operands[0], int(operands[1].imm))
        elif mnemonic == 'mrs':
            put(operands[0], ('system', ins.op_str.split(',')[-1].strip()))
        elif mnemonic in ('cmp', 'cmn', 'tst'):
            state.flags = flags_for(mnemonic, before.operand(ins, operands[0]),
                                    before.operand(ins, operands[1]), bits(ins, operands[0]))
        elif mnemonic.startswith(('ldr', 'ldur')) or mnemonic in ('ldp', 'ldnp', 'ldpsw', 'ldar', 'ldarb', 'ldarh'):
            index = next(i for i, op in enumerate(operands) if op.type in (ARM64_OP_MEM, ARM64_OP_IMM))
            address = before.address(ins, operands[index])
            for op in operands[:index]:
                width = (8 if mnemonic in ('ldrb', 'ldurb', 'ldrsb', 'ldursb', 'ldarb') else
                         16 if mnemonic in ('ldrh', 'ldurh', 'ldrsh', 'ldursh', 'ldarh') else
                         32 if mnemonic in ('ldrsw', 'ldursw', 'ldpsw') else bits(ins, op))
                value = before.read(address, width)
                if mnemonic in ('ldrsb', 'ldursb', 'ldrsh', 'ldursh', 'ldrsw', 'ldursw', 'ldpsw'):
                    if isinstance(value, int):
                        if value & (1 << (width - 1)):
                            value -= 1 << width
                    else:
                        value = None  # Unknown signed values must never prune a branch.
                put(op, value)
                address = add(address, width // 8)
            if ins.writeback:
                mem = operands[index].mem
                # Post-index instructions have a trailing immediate operand.
                delta = int(operands[index + 1].imm) if index + 1 < len(operands) else int(mem.disp)
                key = canon(ins.reg_name(mem.base))
                state.regs[key] = add(before.get(key), delta)
        elif mnemonic in ('str', 'stur', 'strb', 'sturb', 'strh', 'sturh', 'stp', 'stnp', 'stlr', 'stlrb', 'stlrh'):
            for address, width, value in store_effects(ins, before):
                state.store(address, width, value)
            if ins.writeback:
                index = next(i for i, op in enumerate(operands) if op.type == ARM64_OP_MEM)
                mem = operands[index].mem
                delta = int(operands[index + 1].imm) if index + 1 < len(operands) else int(mem.disp)
                key = canon(ins.reg_name(mem.base))
                state.regs[key] = add(before.get(key), delta)
        elif mnemonic in ARITHMETIC:
            if any(op.type == ARM64_OP_REG and reg(ins, op).startswith('v')
                   for op in operands):
                # Scalar folding is not valid for SIMD lane arithmetic.
                return state
            values = [before.operand(ins, op) for op in operands[1:]]
            width = bits(ins, operands[0])
            result = None
            if mnemonic in ('add', 'adds', 'sub', 'subs') and len(values) == 2:
                left, right = values
                delta = -right if mnemonic in ('sub', 'subs') and isinstance(right, int) else right
                result = add(left, delta)
                if mnemonic in ('adds', 'subs'):
                    state.flags = flags_for('cmp' if mnemonic == 'subs' else 'cmn', left, right, width)
            elif mnemonic in ('sxtw', 'uxtw', 'sxth', 'uxth', 'sxtb', 'uxtb'):
                source_bits = {'w': 32, 'h': 16, 'b': 8}[mnemonic[-1]]
                result = narrow(values[0], source_bits)
                if mnemonic.startswith('s') and isinstance(result, int) and result & (1 << (source_bits - 1)):
                    result -= 1 << source_bits
                elif mnemonic.startswith('s') and result is not None and not isinstance(result, int):
                    result = ('signed', source_bits, result)
            elif mnemonic in ('orr', 'eor', 'and') and len(values) == 2:
                left, right = values
                if isinstance(left, int) and isinstance(right, int):
                    result = left | right if mnemonic == 'orr' else left ^ right if mnemonic == 'eor' else left & right
                elif mnemonic in ('orr', 'eor') and right == 0:
                    result = left
                elif mnemonic in ('orr', 'eor') and left == 0:
                    result = right
            elif mnemonic in ('lsl', 'lsr', 'asr', 'ror') and len(values) == 2:
                left, right = values
                if isinstance(left, int) and isinstance(right, int):
                    right %= width
                    left &= (1 << width) - 1
                    if mnemonic == 'lsl':
                        result = left << right
                    elif mnemonic == 'lsr':
                        result = left >> right
                    elif mnemonic == 'asr':
                        result = (left - (1 << width) if left >> (width - 1) else left) >> right
                    else:
                        result = (left >> right) | (left << (width - right))
            elif mnemonic in ('mul', 'umull', 'smull') and len(values) == 2:
                if all(isinstance(v, int) for v in values):
                    if mnemonic == 'smull':
                        values = [v - (1 << 32) if v & (1 << 31) else v for v in values]
                    result = values[0] * values[1]
            elif mnemonic in ('neg', 'negs') and len(values) == 1 and isinstance(values[0], int):
                result = -values[0]
            elif mnemonic == 'csel' and len(values) == 2 and values[0] == values[1]:
                result = values[0]
            put(operands[0], result)
        return state

    def successors(self, pc, state):
        ins = self.instructions[pc]
        edges = self.edges[pc]
        require(ins.mnemonic != 'br' or pc in self.indirect_edges,
                f'indirect branch is unsupported at {pc:#x}')
        require(not self.external[pc], f'control flow leaves bounded function at {pc:#x}')
        if len(edges) != 2:
            return edges
        taken = None
        if ins.mnemonic.startswith('b.'):
            taken = condition(state.flags, ins.mnemonic[2:])
        elif ins.mnemonic in ('cbz', 'cbnz'):
            value = state.operand(ins, ins.operands[0])
            if isinstance(value, int):
                taken = (value == 0) == (ins.mnemonic == 'cbz')
        elif ins.mnemonic in ('tbz', 'tbnz'):
            value = state.operand(ins, ins.operands[0])
            if isinstance(value, int):
                zero = not value & (1 << int(ins.operands[1].imm))
                taken = zero == (ins.mnemonic == 'tbz')
        return edges if taken is None else [edges[1] if taken else edges[0]]

    def run(self, initial=None, entry=None, stream_type=None, stops=(), limit=250000):
        entry = self.entry if entry is None else entry
        states = {entry: State.initial() if initial is None else initial.copy()}
        queue, queued = deque([entry]), {entry}
        steps = 0
        while queue:
            pc = queue.popleft()
            queued.discard(pc)
            steps += 1
            require(steps <= limit, 'abstract dataflow did not converge within its safety bound')
            if pc in stops:
                continue
            state = states[pc]
            after = self.step(pc, state, stream_type)
            for target in self.successors(pc, state):
                merged = after if target not in states else states[target].join(after)
                if target not in states or states[target] != merged:
                    states[target] = merged
                    if target not in queued:
                        queue.append(target)
                        queued.add(target)
        return Analysis(self, states, steps)

    def reachable(self, entry, stops=(), allowed=None):
        seen, queue = set(), [entry]
        while queue:
            pc = queue.pop()
            if pc in seen or allowed is not None and pc not in allowed:
                continue
            seen.add(pc)
            if pc not in stops:
                queue.extend(self.edges[pc])
        return seen


class Analysis:
    def __init__(self, flow, states, steps):
        self.flow, self.states, self.steps = flow, states, steps

    def calls_named(self, name):
        return [pc for pc, row in self.flow.calls.items()
                if row['name'] == name and pc in self.states]

    def call_arguments(self, pc):
        state = self.states[pc]
        return [state.get(f'r{i}') for i in range(9)]

    def stores(self):
        return [(pc, address, width, value)
                for pc, state in self.states.items()
                for address, width, value in store_effects(self.flow.instructions[pc], state)]

    def returns(self):
        return [(pc, narrow(state.get('r0'), 32)) for pc, state in self.states.items()
                if self.flow.instructions[pc].mnemonic == 'ret']

    def edge_map(self):
        return {pc: [target for target in self.flow.successors(pc, state) if target in self.states]
                for pc, state in self.states.items()}
