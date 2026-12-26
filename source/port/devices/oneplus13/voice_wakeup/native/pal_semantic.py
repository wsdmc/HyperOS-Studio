"""Derive the PAL guard contract from this ROM's instructions and dataflow."""
from __future__ import annotations

from collections import deque

from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG

from pal_elf import require
from pal_flow import (ATTRIBUTES, MIXER, VOTE, VOICE_UI, Flow, State, add, bits,
                      canon, contains_space, field, is_pointer, loaded, narrow,
                      no_return, pointer, reg, store_effects)

START = '_ZN14SessionAlsaPcm5startEP6Stream'
STOP = '_ZN14SessionAlsaPcm4stopEP6Stream'
CLOSE = '_ZN14SessionAlsaPcm5closeEP6Stream'
SET_PARAMETERS = '_ZN14SessionAlsaPcm13setParametersEP6StreamijPv'
RELEASE_WEAK = '_ZNSt3__119__shared_weak_count14__release_weakEv'
DEVICES = '_ZN6Stream20getAssociatedDevicesERNSt3__16vectorINS0_10shared_ptrI6DeviceEENS0_9allocatorIS4_EEEE'


def unique(values, message):
    require(len(values) == 1, message + f' (found {len(values)})')
    return values[0]


def allocation_call(value):
    if (is_pointer(value) and isinstance(value[1], tuple) and len(value[1]) == 2
            and value[1][0] == 'allocation' and value[2] == 0):
        return value[1][1]
    return None


def bounded_noreturn(image, target, active=()):
    """Resolve small local C++ throw wrappers instead of invented fallthrough."""
    if target in active or len(active) >= 4:
        return False
    size = image.fdes.get(target)
    if size is None or size > 512:
        return False
    code = image.disasm(target, size)
    instructions = {i.address: i for i in code}
    seen, visiting = set(), set()

    def visit(pc):
        if pc in seen:
            return True
        if pc in visiting or pc not in instructions:
            return False
        visiting.add(pc)
        ins = instructions[pc]
        if ins.mnemonic == 'ret' or ins.mnemonic == 'br':
            return False
        if ins.mnemonic == 'bl':
            call = image.call(ins)
            if no_return(call['name']) or call['kind'] == 'local' and bounded_noreturn(
                    image, call['target'], active + (target,)):
                visiting.remove(pc)
                seen.add(pc)
                return True
        if ins.mnemonic == 'b':
            edges = [int(ins.operands[0].imm)]
        elif ins.mnemonic.startswith('b.') or ins.mnemonic in ('cbz', 'cbnz', 'tbz', 'tbnz'):
            edges = [pc + 4, int(ins.operands[-1].imm)]
        else:
            edges = [pc + 4]
        if not all(visit(next_pc) for next_pc in edges):
            return False
        visiting.remove(pc)
        seen.add(pc)
        return True

    proven = visit(target)
    if proven:
        image.used_functions[f'local_noreturn_{target:x}'] = {
            'symbol': None, 'export_va': target, 'body_va': target, 'size': size,
            'bounds': 'eh_frame', 'thunks': [], 'role': 'proved_local_noreturn'}
    return proven


def semantic_flow(image, code, attributes_size=None, indirect_edges=None):
    flow = Flow(image, code, attributes_size, indirect_edges=indirect_edges)
    for pc, row in flow.calls.items():
        if row['kind'] == 'local' and bounded_noreturn(image, row['target']):
            row['name'] = '__proved_local_noreturn'
            row['proved_no_return'] = True
            for target in flow.edges[pc]:
                flow.predecessors[target].remove(pc)
            flow.edges[pc] = []
            flow.external[pc] = []
    flow.live = flow.liveness()
    return flow


def reachable(edges, entry, stop=(), removed_edges=()):
    seen, queue = set(), [entry]
    stop, removed_edges = set(stop), set(removed_edges)
    while queue:
        pc = queue.pop()
        if pc in seen or pc in stop:
            continue
        seen.add(pc)
        queue.extend(target for target in edges.get(pc, ())
                     if (pc, target) not in removed_edges)
    return seen


def dominates(flow, dominator, target):
    return target not in reachable(flow.edges, flow.entry, {dominator})


def preceding_definitions(flow, pc, register, budget=512):
    """First reaching definitions along all predecessor paths, across blocks."""
    seen, queue, definitions = set(), list(flow.predecessors[pc]), set()
    while queue:
        here = queue.pop()
        if here in seen:
            continue
        seen.add(here)
        require(len(seen) <= budget, 'register definition slice exceeds its analysis bound')
        if register in flow.effects[here][1]:
            definitions.add(here)
        else:
            require(flow.predecessors[here], 'register definition escapes the bounded function')
            queue.extend(flow.predecessors[here])
    require(definitions, 'register has no reaching definition')
    return sorted(definitions)


def ownership_prefix(flow, analysis, entry, targets):
    """Every normal path reaches the cache check before any side effect/call."""
    visiting, done = set(), set()

    def visit(pc):
        if pc in targets or pc in done:
            return
        require(pc not in visiting, 'cached submit ownership prefix has a cycle')
        require(len(done) + len(visiting) <= 512, 'ownership prefix exceeds its analysis bound')
        visiting.add(pc)
        ins = flow.instructions[pc]
        if pc in flow.calls:
            name = flow.calls[pc]['name']
            require(name in ('__cfi_slowpath', '__android_log_print') or no_return(name),
                    f'cached payload can reach another call before disposal at {pc:#x}')
        if pc in analysis.states:
            require(not store_effects(ins, analysis.states[pc]),
                    f'cached submit has an intervening memory write at {pc:#x}')
        edges = flow.edges[pc]
        require(edges or pc in flow.calls and no_return(flow.calls[pc]['name']),
                'cached submit has a normal exit before the ownership check')
        for successor in edges:
            visit(successor)
        visiting.remove(pc)
        done.add(pc)

    visit(entry)
    return sorted(done)


def linear(flow, entry, stop=None, limit=128):
    result = []
    pc = entry
    seen = set()
    while len(result) < limit and pc not in seen:
        seen.add(pc)
        ins = flow.instructions[pc]
        if stop is not None and stop(ins):
            return result, ins
        result.append(ins)
        edges = flow.edges[pc]
        if len(edges) != 1:
            return result, None
        pc = edges[0]
    return result, None


def derive_attributes(image):
    flow = Flow(image, image.function(ATTRIBUTES))
    analysis = flow.run(State.initial({'r0': pointer('stream'), 'r1': pointer('attributes')}))
    copies = []
    for pc in analysis.calls_named('ar_mem_cpy'):
        dst, size, source, count = analysis.call_arguments(pc)[:4]
        if (dst == pointer('attributes') and field(source, 'stream', 64) is not None
                and isinstance(size, int) and size == count and 4 <= size <= 4096):
            copies.append((pc, size, source))
    for pc in analysis.calls_named('memcpy'):
        dst, source, size = analysis.call_arguments(pc)[:3]
        if (dst == pointer('attributes') and field(source, 'stream', 64) is not None
                and isinstance(size, int) and 4 <= size <= 4096):
            copies.append((pc, size, source))
    pc, size, source = unique(copies, 'cannot derive the stream attribute copy ABI')
    for store_pc, address, width, value in analysis.stores():
        require(not contains_space(address, 'attributes'),
                f'attribute structure has extra writes at {store_pc:#x}')
    return size, {'copy_call': pc, 'bytes': size, 'stream_field': field(source, 'stream', 64),
                  'type_member_offset': 0, 'type_abi': VOICE_UI}


def equality_edge(flow, pc, state, expected):
    ins = flow.instructions[pc]
    if ins.mnemonic in ('b.eq', 'b.ne'):
        flags = state.flags
        if isinstance(flags, tuple) and len(flags) == 4 and flags[0] == 'cmp':
            _, left, right, width = flags
            if width == 32 and ((left == expected and right == VOICE_UI)
                               or (right == expected and left == VOICE_UI)):
                return flow.edges[pc][1 if ins.mnemonic == 'b.eq' else 0]
    if ins.mnemonic in ('cbz', 'cbnz'):
        value = state.operand(ins, ins.operands[0])
        if value == ('low', 32, ('offset', expected, -VOICE_UI)):
            return flow.edges[pc][1 if ins.mnemonic == 'cbz' else 0]
    return None


def select_submit(flow, analysis):
    attributes_calls = analysis.calls_named(ATTRIBUTES)
    attr_call = unique(attributes_calls, 'ambiguous getStreamAttributes in PAL start')
    args = analysis.call_arguments(attr_call)
    require(args[0] == pointer('stream') and is_pointer(args[1], 'stack'),
            'stream attribute provenance is not the start Stream argument')
    attributes_address = args[1]
    expected = loaded(attributes_address, 32)
    candidates = []
    for pc, state in analysis.states.items():
        target = equality_edge(flow, pc, state, expected)
        if target is None:
            continue
        seq, call = linear(flow, target, lambda i: i.mnemonic in ('bl', 'blr'), 128)
        if call is None or flow.calls[call.address]['name'] != MIXER:
            continue
        call_args = analysis.call_arguments(call.address)
        mixer, frontend, payload, size = call_args[:4]
        offsets = field(mixer, width=64), field(payload, width=64), field(size, width=32)
        if any(offset is None for offset in offsets):
            continue
        require(field(frontend, width=32) is None and isinstance(frontend, tuple)
                and frontend[0] == 'load' and frontend[1] == 32
                and field(frontend[2], width=64) is not None,
                'cached submit frontend is not derived from the session frontend vector')
        candidates.append({'call': call.address, 'type_branch': pc, 'type_edge': target,
                           'attributes_call': attr_call, 'attributes_address': attributes_address,
                           'mixer_offset': offsets[0], 'payload_offset': offsets[1],
                           'size_offset': offsets[2], 'frontend_offset': field(frontend[2], width=64),
                           'dispatch_instructions': [i.address for i in seq]})
    # Multiple tests may converge to exactly one submission; the submission
    # itself still must be unique. Preserve all evidence in that case.
    by_call = {}
    for row in candidates:
        by_call.setdefault(row['call'], []).append(row)
    group = unique(list(by_call.values()), 'VOICE_UI cached mixer submit is not unique')
    result = group[0]
    result['other_type_branches'] = [r['type_branch'] for r in group[1:]]
    require(dominates(flow, attr_call, result['call']),
            'stream attributes are not initialized on every path to the hook')
    type_live = check_type_lifetime(flow, analysis, result, expected)
    require(result['payload_offset'] != result['size_offset']
            and result['payload_offset'] % 8 == 0 and result['size_offset'] % 8 == 0,
            'ambiguous cached payload and size fields')
    hook = result['call'] + 4
    require(hook in flow.instructions and flow.predecessors[hook] == [result['call']],
            'post-call instruction has other incoming control flow')
    after = flow.step(result['call'], analysis.states[result['call']])
    require(is_pointer(after.get('sp'), 'stack'), 'unknown hook stack frame')
    aliases = [(key, value[2]) for key, value in after.regs.items()
               if key.startswith('r') and is_pointer(value, 'session')
               and 19 <= int(key[1:]) <= 28]
    require(aliases, 'no preserved session alias at the post-call hook')
    aliases.sort(key=lambda pair: (pair[1] != 0, abs(pair[1]), int(pair[0][1:])))
    session_register, session_bias = aliases[0]
    result.update(hook=hook, resume=hook + 4,
                  session_register=session_register, session_bias=session_bias,
                  type_sp_offset=attributes_address[2] - after.get('sp')[2],
                  stack_delta=after.get('sp')[2], type_lifetime=type_live)
    return result, after


def check_type_lifetime(flow, analysis, submit, expected):
    """The guard reload must read the same type as the dominating dispatch load.

    Earlier configuration methods can receive the attribute object. Their
    unrelated behavior is outside this hook: the value actually dispatched on
    must remain unchanged from its last dominating load through the hook.
    """
    address = submit['attributes_address']
    loads = []
    for pc, state in analysis.states.items():
        ins = flow.instructions[pc]
        if (ins.mnemonic in ('ldr', 'ldur') and len(ins.operands) == 2
                and ins.operands[1].type == ARM64_OP_MEM
                and bits(ins, ins.operands[0]) == 32
                and state.address(ins, ins.operands[1]) == address
                and dominates(flow, pc, submit['call'])):
            loads.append(pc)
    last = unique([pc for pc in loads if all(dominates(flow, earlier, pc)
                                            for earlier in loads if earlier != pc)],
                  'no unique final dominating stream-type load')
    backwards = reachable(flow.predecessors, submit['call'])
    forwards = reachable(flow.edges, last + 4, {submit['call']})
    region = backwards & forwards
    require(submit['type_branch'] in region, 'VOICE_UI comparison does not follow the dispatch type load')
    for pc in sorted(region):
        if pc not in analysis.states:
            continue
        state = analysis.states[pc]
        for target, width, value in store_effects(flow.instructions[pc], state):
            require(target is not None, f'unknown-address store may reuse stream-type storage at {pc:#x}')
            if is_pointer(target, 'stack'):
                require(not (target[2] < address[2] + 4 and address[2] < target[2] + width // 8),
                        f'stream-type output is overwritten before hook at {pc:#x}')
        require(pc not in flow.calls,
                f'unknown call may change stream type between dispatch and hook at {pc:#x}')
    require(analysis.states[submit['call']].read(address, 32) == expected,
            'stream type cannot be read from its original getter slot at hook')
    return {'attribute_slot': address[2], 'dominating_type_load': last,
            'checked_instruction_count': len(region), 'type_word_preserved': True}


def payload_disposal(flow, analysis, submit):
    payload_offset, size_offset = submit['payload_offset'], submit['size_offset']
    frees = [pc for pc in analysis.calls_named('free')
             if field(analysis.call_arguments(pc)[0], width=64) == payload_offset]
    candidates = []
    for free in frees:
        # A null check guards the free, and both sides reconverge after the
        # success-only pointer/uint64-size clear. Derive fields from store widths.
        start = free + 4
        stores = []
        pc = start
        visited = set()
        while pc not in visited and len(visited) < 32:
            visited.add(pc)
            ins = flow.instructions[pc]
            if pc in flow.calls or len(flow.edges[pc]) != 1:
                break
            for address, width, value in store_effects(ins, analysis.states[pc]):
                if is_pointer(address, 'session'):
                    stores.append((pc, address[2], width, value))
            if ins.mnemonic == 'b':
                break
            pc = flow.edges[pc][0]
        if not all(any(offset == wanted and width == 64 and value == 0
                       for _, offset, width, value in stores)
                   for wanted in (payload_offset, size_offset)):
            continue
        join = flow.edges[pc][0] if flow.instructions[pc].mnemonic == 'b' else pc
        null_checks = []
        for check, state in analysis.states.items():
            ins = flow.instructions[check]
            if ins.mnemonic not in ('cbz', 'cbnz'):
                continue
            if field(state.operand(ins, ins.operands[0]), width=64) != payload_offset:
                continue
            zero_edge = flow.edges[check][1 if ins.mnemonic == 'cbz' else 0]
            nonzero_edge = flow.edges[check][0 if ins.mnemonic == 'cbz' else 1]
            seq, found = linear(flow, nonzero_edge, lambda i: i.mnemonic in ('bl', 'blr'), 24)
            zero_seq, _ = linear(flow, zero_edge, lambda i: i.address == join, 16)
            zero_reaches_join = (zero_edge == join or zero_seq
                                 and flow.edges[zero_seq[-1].address] == [join]
                                 and all(i.mnemonic in ('b', 'nop', 'bti') for i in zero_seq))
            if found is not None and found.address == free and zero_reaches_join:
                null_checks.append(check)
        reachable_checks = []
        for check in null_checks:
            # Reach the ownership check without crossing an unrelated call,
            # session store, return, or second mixer submission.
            seen, queue = set(), [submit['hook']]
            while queue and len(seen) <= 512:
                here = queue.pop()
                if here in seen:
                    continue
                seen.add(here)
                if here == check:
                    continue
                if here in flow.calls:
                    name = flow.calls[here]['name']
                    if name not in ('__cfi_slowpath', '__android_log_print'):
                        continue
                if here in analysis.states and any(is_pointer(addr, 'session')
                        for addr, _, _ in store_effects(flow.instructions[here], analysis.states[here])):
                    continue
                queue.extend(flow.edges[here])
            if check in seen:
                reachable_checks.append(check)
        if reachable_checks:
            candidates.append({'free': free, 'null_checks': sorted(reachable_checks), 'join': join,
                               'clear_stores': stores})
    disposal = unique(candidates, 'cannot establish the cached submit success ownership clear')
    disposal['checked_prefix'] = ownership_prefix(flow, analysis, submit['hook'], disposal['null_checks'])
    return disposal


def atomic_add_helper(image, target):
    """Recognize the AArch64 outline ldadd8 acquire/release implementation.

    Memory writes must be x1-only; the fast and exclusive-loop forms both add
    the original x0 and return the prior value. Scratch registers are derived.
    """
    queue, code = [target], {}
    while queue:
        pc = queue.pop()
        if pc in code:
            continue
        require(target <= pc < target + 256, 'atomic helper branch leaves its bounded body')
        ins = image.one(pc)
        code[pc] = ins
        require(ins.mnemonic in {'bti', 'adrp', 'ldrb', 'cbz', 'cbnz', 'ldaddal',
                                 'ldaxr', 'stlxr', 'mov', 'add', 'ret'},
                f'unknown local cleanup helper at {target:#x}')
        if ins.mnemonic in ('cbz', 'cbnz'):
            queue.extend((pc + 4, int(ins.operands[-1].imm)))
        elif ins.mnemonic != 'ret':
            queue.append(pc + 4)
    fast = unique([i for i in code.values() if i.mnemonic == 'ldaddal'],
                  'atomic helper missing its LSE add')
    require([reg(fast, o) for o in fast.operands[:2]] == ['r0', 'r0']
            and all(bits(fast, o) == 64 for o in fast.operands[:2])
            and canon(fast.reg_name(fast.operands[2].mem.base)) == 'r1'
            and not fast.operands[2].mem.disp and not fast.operands[2].mem.index,
            'atomic helper LSE add ABI mismatch')
    load = unique([i for i in code.values() if i.mnemonic == 'ldaxr'], 'atomic helper load is ambiguous')
    store = unique([i for i in code.values() if i.mnemonic == 'stlxr'], 'atomic helper store is ambiguous')
    require(reg(load, load.operands[0]) == 'r0'
            and bits(load, load.operands[0]) == 64
            and bits(store, store.operands[0]) == 32 and bits(store, store.operands[1]) == 64
            and canon(load.reg_name(load.operands[1].mem.base)) == 'r1'
            and canon(store.reg_name(store.operands[2].mem.base)) == 'r1'
            and not load.operands[1].mem.disp and not load.operands[1].mem.index
            and not store.operands[2].mem.disp and not store.operands[2].mem.index
            and not load.writeback and not store.writeback,
            'atomic helper accesses a different object')
    calc = image.one(load.address + 4)
    require(calc.mnemonic == 'add' and len(calc.operands) == 3
            and all(op.type == ARM64_OP_REG and bits(calc, op) == 64 for op in calc.operands)
            and not any(op.shift.value or op.ext for op in calc.operands)
            and reg(calc, calc.operands[1]) == 'r0'
            and reg(calc, calc.operands[0]) == reg(store, store.operands[1]),
            'exclusive atomic store is not old + addend')
    copy = image.one(load.address - 4)
    require(copy.mnemonic == 'mov' and reg(copy, copy.operands[1]) == 'r0'
            and all(bits(copy, op) == 64 for op in copy.operands)
            and reg(copy, copy.operands[0]) == reg(calc, calc.operands[2]),
            'exclusive atomic addend provenance is unknown')
    addend_register = reg(copy, copy.operands[0])
    sum_register = reg(calc, calc.operands[0])
    status_register = reg(store, store.operands[0])
    require(not any(op.ext or op.shift.value for op in copy.operands)
            and addend_register not in ('r0', 'r1')
            and sum_register not in ('r0', 'r1', addend_register)
            and status_register not in ('r0', 'r1', addend_register),
            'exclusive atomic scratch aliases old value, pointer or preserved addend')
    require(load.address == copy.address + 4 and store.address == calc.address + 4,
            'exclusive atomic operation order is not established')
    retry = image.one(store.address + 4)
    require(retry.mnemonic == 'cbnz'
            and bits(retry, retry.operands[0]) == 32
            and reg(retry, retry.operands[0]) == reg(store, store.operands[0])
            and int(retry.operands[-1].imm) == load.address,
            'exclusive atomic retry branch mismatch')
    require(image.one(fast.address + 4).mnemonic == 'ret'
            and image.one(retry.address + 4).mnemonic == 'ret', 'atomic helper return mismatch')
    from collections import Counter
    counts = Counter(i.mnemonic for i in code.values())
    require(counts == Counter({'bti': 1, 'adrp': 1, 'ldrb': 1, 'cbz': 1,
                              'ldaddal': 1, 'ret': 2, 'mov': 1, 'ldaxr': 1,
                              'add': 1, 'stlxr': 1, 'cbnz': 1})
            or counts == Counter({'adrp': 1, 'ldrb': 1, 'cbz': 1,
                                  'ldaddal': 1, 'ret': 2, 'mov': 1, 'ldaxr': 1,
                                  'add': 1, 'stlxr': 1, 'cbnz': 1}),
            'atomic helper has extra effects outside the two proven add paths')
    feature = unique([i for i in code.values() if i.mnemonic == 'cbz'], 'atomic feature branch ambiguous')
    require(int(feature.operands[-1].imm) == copy.address and feature.address + 4 == fast.address,
            'atomic dispatch can bypass or reorder its operation')
    feature_load = unique([i for i in code.values() if i.mnemonic == 'ldrb'],
                          'atomic feature load is ambiguous')
    feature_page = unique([i for i in code.values() if i.mnemonic == 'adrp'],
                          'atomic feature address is ambiguous')
    feature_register = reg(feature_load, feature_load.operands[0])
    require(feature_load.address == feature_page.address + 4
            and feature.address == feature_load.address + 4
            and bits(feature_page, feature_page.operands[0]) == 64
            and feature_register == reg(feature_page, feature_page.operands[0])
            and feature_register == reg(feature, feature.operands[0])
            and bits(feature, feature.operands[0]) == 32
            and feature_register not in ('r0', 'r1')
            and feature_load.operands[1].type == ARM64_OP_MEM
            and canon(feature_load.reg_name(feature_load.operands[1].mem.base)) == feature_register
            and not feature_load.operands[1].mem.index
            and not feature_load.writeback
            and not any(op.ext or op.shift.value for op in feature_load.operands),
            'atomic feature dispatch clobbers arguments or has unknown provenance')
    for ins in code.values():
        if ins.mnemonic in ('adrp', 'ldrb', 'mov', 'ldaxr', 'add', 'stlxr', 'ldaddal'):
            destinations = [ins.operands[0]]
            if ins.mnemonic == 'ldaddal':
                destinations = [ins.operands[1]]
            for operand in destinations:
                destination = reg(ins, operand)
                require(destination.startswith('r') and 0 <= int(destination[1:]) <= 17
                        and destination != 'r1', 'atomic helper changes its pointer or a preserved register')
    return {'va': target, 'size': max(code) + 4 - target, 'kind': 'outline_atomic_ldadd8_acq_rel'}


def shared_cleanup(flow, analysis, call, hook_state, start_analysis):
    """Recognize libc++ shared_ptr<Device> destruction in a stack-local vector."""
    block = flow.block_for[call]
    seed = State.initial({f'r{i}': ('owner_input', i) for i in range(31)})
    seed.regs['sp'] = hook_state.get('sp')
    seed.regs['r29'] = hook_state.get('r29')
    local = seed
    for pc in range(block, call, 4):
        require(pc not in flow.calls, 'extra call inside shared-owner dispatch setup')
        local = flow.step(pc, local)
    ins = flow.instructions[call]
    target = local.get(reg(ins, ins.operands[0]))
    owner = local.get('r0')
    require(isinstance(owner, tuple) and owner[0] == 'owner_input'
            and target == loaded(add(loaded(owner, 64), 16), 64),
            'unknown indirect error-cleanup call')
    owner_register = f'r{owner[1]}'
    seq, weak = linear(flow, call + 4, lambda i: i.mnemonic in ('bl', 'blr'), 16)
    require(weak is not None and flow.calls[weak.address]['name'] == RELEASE_WEAK,
            'shared-owner virtual dispatch is not followed by release_weak')
    after = flow.step(call, local)
    for item in seq:
        after = flow.step(item.address, after)
    require(after.get('r0') == owner, 'release_weak ownership differs from virtual dispatch')
    # Derive the shared_ptr control-block load, iterator stride and vector slots.
    owner_loads = []
    for pc in preceding_definitions(flow, call, owner_register):
        item = flow.instructions[pc]
        if item.mnemonic not in ('ldr', 'ldur') or len(item.operands) != 2:
            continue
        if reg(item, item.operands[0]) == owner_register and item.operands[1].type == ARM64_OP_MEM:
            mem = item.operands[1].mem
            if int(mem.disp) == -8 and not mem.index and bits(item, item.operands[0]) == 64:
                owner_loads.append(item)
    owner_load = unique(owner_loads, 'shared_ptr control-block iterator load is ambiguous')
    iterator = canon(owner_load.reg_name(owner_load.operands[1].mem.base))
    end_loads = []
    for pc, state in analysis.states.items():
        item = flow.instructions[pc]
        if item.mnemonic not in ('ldr', 'ldur') or len(item.operands) != 2:
            continue
        if reg(item, item.operands[0]) != iterator or item.operands[1].type != ARM64_OP_MEM:
            continue
        address = state.address(item, item.operands[1])
        if is_pointer(address, 'stack') and bits(item, item.operands[0]) == 64:
            end_loads.append((pc, address))
    end_load, end_address = unique(end_loads, 'shared_ptr vector end is not stack-local')
    vector = add(end_address, -8)
    stride = [i for i in flow.code if i.address in analysis.states and i.mnemonic == 'sub'
              and len(i.operands) == 3 and reg(i, i.operands[0]) == iterator
              and reg(i, i.operands[1]) == iterator and i.operands[2].type == ARM64_OP_IMM
              and i.operands[2].imm == 16]
    unique(stride, 'shared_ptr vector iterator stride is not the libc++ pair size')
    sources = [pc for pc in start_analysis.calls_named(DEVICES)
               if start_analysis.call_arguments(pc)[1] == vector]
    require(sources, 'cleanup vector has no getAssociatedDevices provenance')
    for offset in (0, 8, 16):
        word_address = add(vector, offset)
        initializers = [pc for pc, address, width, value in start_analysis.stores()
                        if address == word_address and width == 64 and value == 0
                        and dominates(flow, pc, end_load)]
        require(initializers, 'cleanup vector is not initialized before every use')
    # Prove the local atomic's actual pointer comes from this vector element,
    # not from another Session/PCM field. Limit interpretation to one iteration.
    latch = stride[0].address
    iteration_seed = hook_state.copy()
    iteration_seed.regs[iterator] = pointer('device_shared_iterator')
    iteration = flow.run(iteration_seed, entry=owner_load.address, stops={latch})
    expected_owner = loaded(pointer('device_shared_iterator', -8), 64)
    require(iteration.call_arguments(call)[0] == expected_owner,
            'shared-owner virtual call does not use the loaded vector control block')
    dispatch_target = iteration.states[call].get(reg(ins, ins.operands[0]))
    require(dispatch_target == loaded(add(loaded(expected_owner, 64), 16), 64),
            'shared-owner virtual target has different ownership provenance')
    require(iteration.call_arguments(weak.address)[0] == expected_owner,
            'release_weak uses a different control block')
    local_calls = [pc for pc, row in flow.calls.items()
                   if pc in iteration.states and row['kind'] == 'local']
    atomic_call = unique(local_calls, 'shared-owner decrement helper is ambiguous')
    require(iteration.call_arguments(atomic_call)[:2]
            == [(1 << 64) - 1, add(expected_owner, 8)],
            'atomic decrement pointer is not this vector control block owners field')
    check = flow.instructions[atomic_call + 4]
    require(check.mnemonic in ('cbnz', 'cbz') and bits(check, check.operands[0]) == 64
            and iteration.states[check.address].operand(check, check.operands[0]) == ('ret', atomic_call),
            'shared-owner old count is not tested before virtual destruction')
    zero = flow.edges[check.address][1 if check.mnemonic == 'cbz' else 0]
    nonzero = flow.edges[check.address][0 if check.mnemonic == 'cbz' else 1]
    require(call in reachable(flow.edges, zero, {latch})
            and call not in reachable(flow.edges, nonzero, {latch}),
            'shared-owner release does not follow the zero previous count branch')
    return {'virtual_call': call, 'release_weak': weak.address,
            'owner_register': owner_register, 'vector_stack_address': vector[2],
            'iterator_register': iterator, 'get_devices_calls': sources,
            'atomic_call': atomic_call, 'atomic_owner_count_offset': 8,
            'owner_load': owner_load.address, 'iteration_latch': latch}


def find_error_tail(flow, analysis, submit, hook_state):
    acquisitions = []
    for pc in analysis.calls_named(VOTE):
        args = analysis.call_arguments(pc)
        if args[1] == pointer('stream') and args[2:4] == [1, 0] and dominates(flow, pc, submit['call']):
            acquisitions.append((pc, args[0]))
    acquisition, manager = unique(acquisitions, 'start sleep-vote acquisition is ambiguous')
    candidates = []
    errors = []
    for call in analysis.calls_named(VOTE):
        args = analysis.call_arguments(call)
        if args[2:4] != [0, 0]:
            continue
        entry = flow.block_for[call]
        try:
            # Derive the return carrier using symbolic incoming registers and
            # the actual original epilogue, independent of register numbering.
            seed = State.initial({f'r{i}': ('tail_input', i) for i in range(31)})
            seed.regs['sp'] = hook_state.get('sp')
            seed.regs['r29'] = hook_state.get('r29')
            signature = flow.run(seed, entry=entry)
            returns = {repr(value): value for _, value in signature.returns()}
            carrier = unique(list(returns.values()), 'error tail has inconsistent return carriers')
            if isinstance(carrier, tuple) and carrier[0] == 'low' and carrier[1] == 32:
                carrier = carrier[2]
            error_location = None
            if isinstance(carrier, tuple) and carrier[0] == 'tail_input' and 19 <= carrier[1] <= 28:
                error_location = {'kind': 'register', 'register': f'r{carrier[1]}'}
            elif field(carrier, 'stack', 32) is not None:
                error_location = {'kind': 'stack', 'offset': field(carrier, 'stack', 32) - submit['stack_delta']}
            require(error_location is not None, 'cannot derive preserved start error storage')
            incoming = hook_state.copy()
            if error_location['kind'] == 'register':
                require(error_location['register'] not in (submit['session_register'],
                        next((k for k, v in incoming.regs.items() if v == pointer('stream')), '')),
                        'error storage overlaps a required session or stream pointer')
                incoming.regs[error_location['register']] = ('error',)
            else:
                incoming.store(add(incoming.get('sp'), error_location['offset']), 32, ('error',))
            tail = flow.run(incoming, entry=entry)
            require(tail.returns() and all(value == ('error',) for _, value in tail.returns()),
                    'error tail does not preserve the exact mixer result')
            votes = tail.calls_named(VOTE)
            require(votes == [call], 'error tail does not perform exactly one sleep-vote release')
            require(tail.call_arguments(call)[:4] == [manager, pointer('stream'), 0, 0],
                    'sleep-vote release uses a different manager or stream')
            require(all(pc not in reachable(tail.edge_map(), call + 4)
                        for pc in (call, entry)), 'error release can execute repeatedly')
            for return_pc, _ in tail.returns():
                require(return_pc not in reachable(tail.edge_map(), entry, {call}),
                        'error tail can return without releasing the sleep vote')
                final = tail.states[return_pc]
                require(final.get('sp') == pointer('stack'), 'error tail stack restore differs from entry')
                for index in range(19, 30):
                    require(final.get(f'r{index}') == ('input', index),
                            f'error tail does not restore saved x{index}')
            for pc, address, width, value in tail.stores():
                require(is_pointer(address, 'stack'),
                        f'error tail writes nonlocal/unknown storage at {pc:#x}')
            shared, atomics = [], []
            for pc, row in flow.calls.items():
                if pc not in tail.states:
                    continue
                name = row['name']
                if name in (VOTE, '__android_log_print') or no_return(name):
                    continue
                if name == '_ZdlPv':
                    argument = tail.call_arguments(pc)[0]
                    require(field(argument, 'stack', 64) is not None,
                            'error tail delete is not a stack-local allocation')
                elif name == RELEASE_WEAK:
                    continue  # Checked together with its virtual release.
                elif row['kind'] == 'indirect':
                    shared.append(shared_cleanup(flow, tail, pc, hook_state, analysis))
                elif row['kind'] == 'local':
                    atomics.append(atomic_add_helper(flow.image, row['target']))
                    require(tail.call_arguments(pc)[0] == (1 << 64) - 1,
                            'shared-owner atomic operation is not a decrement')
                else:
                    raise ValueError(f'unsupported error-cleanup call at {pc:#x}: {name}')
            weak_calls = tail.calls_named(RELEASE_WEAK)
            require(set(weak_calls) == {r['release_weak'] for r in shared},
                    'unpaired shared-owner cleanup')
            local_calls = {pc for pc, row in flow.calls.items()
                           if pc in tail.states and row['kind'] == 'local'}
            require(local_calls == {r['atomic_call'] for r in shared},
                    'local cleanup helper is not bound to a proven shared-owner decrement')
            for pc in tail.calls_named('_ZdlPv'):
                allocation = tail.call_arguments(pc)[0]
                begin = field(allocation, 'stack', 64)
                require(begin in {r['vector_stack_address'] for r in shared},
                        'tail delete is not the begin pointer of a proven local shared_ptr vector')
            candidates.append({'entry': entry, 'vote_release': call,
                               'vote_acquire': acquisition, 'manager': manager,
                               'error_location': error_location, 'shared_cleanup': shared,
                               'atomic_helpers': atomics, 'instructions': sorted(tail.states),
                               'return_sites': [pc for pc, _ in tail.returns()]})
        except ValueError as exc:
            errors.append(f'{entry:#x}: {exc}')
    require(len(candidates) == 1, 'safe start error tail not unique: ' + '; '.join(errors))
    return candidates[0]


def read_constant_string(image, address, limit=1024):
    require(isinstance(address, int), 'format string address is unknown')
    result = bytearray()
    for index in range(limit):
        byte = image.read(address + index, 1)[0]
        if byte == 0:
            return bytes(result)
        result.append(byte)
    raise ValueError('unterminated constant format string')


def formatter_helper(image, target):
    size = image.fdes.get(target)
    require(size is not None and size <= 4096, 'cannot bound local mixer format helper')
    code = image.disasm(target, size)
    flow = semantic_flow(image, code)
    initial = State.initial({'r0': pointer('format_output'), 'r1': ('format_arg', 1),
                             'r2': ('format_arg', 2), 'r3': ('format_arg', 3)})
    analysis = flow.run(initial)
    call = unique(analysis.calls_named('__vsnprintf_chk'), 'unknown local mixer formatter')
    args = analysis.call_arguments(call)
    require(args[0] == pointer('format_output') and is_pointer(args[5], 'stack'),
            'mixer formatter writes an unrelated destination')
    require(read_constant_string(image, args[4]) == b'%s %s',
            'mixer formatter is not the supported two-string control-name builder')
    for pc, address, _, _ in analysis.stores():
        require(is_pointer(address, 'stack'), f'mixer formatter writes outside local stack at {pc:#x}')
    for pc, row in flow.calls.items():
        if pc in analysis.states:
            require(pc == call or no_return(row['name']), 'mixer formatter invokes an unknown helper')
    return {'va': target, 'size': size, 'kind': 'checked_local_vsnprintf', 'format_call': call}


def check_helper_shared_manager(flow, analysis):
    instance = unique(analysis.calls_named('_ZN15ResourceManager11getInstanceEv'),
                      'mixer helper manager acquisition is ambiguous')
    slot = analysis.call_arguments(instance)[8]
    require(is_pointer(slot, 'stack'), 'manager shared_ptr is not a local indirect return object')
    owner = loaded(add(slot, 8), 64)
    virtual = [pc for pc, row in flow.calls.items()
               if pc in analysis.states and row['kind'] == 'indirect']
    require(len(virtual) <= 1, 'mixer helper has extra unknown virtual calls')
    if not virtual:
        require(not analysis.calls_named(RELEASE_WEAK), 'mixer manager cleanup is only partial')
        return {'instance_call': instance, 'slot': slot[2], 'calls': [], 'atomic_helpers': []}
    virtual = virtual[0]
    ins = flow.instructions[virtual]
    require(analysis.call_arguments(virtual)[0] == owner
            and analysis.states[virtual].get(reg(ins, ins.operands[0]))
            == loaded(add(loaded(owner, 64), 16), 64),
            'mixer cleanup virtual call is not the local ResourceManager shared-owner destructor')
    weak = unique(analysis.calls_named(RELEASE_WEAK), 'mixer shared-owner weak release ambiguous')
    require(analysis.call_arguments(weak)[0] == owner,
            'mixer shared-owner destructor and weak release use different owners')
    atoms = [pc for pc, row in flow.calls.items()
             if pc in analysis.states and row['kind'] == 'local'
             and analysis.call_arguments(pc)[:2] == [(1 << 64) - 1, add(owner, 8)]]
    atomic = unique(atoms, 'mixer ResourceManager owners decrement is ambiguous')
    desc = atomic_add_helper(flow.image, flow.calls[atomic]['target'])
    branch = flow.instructions[atomic + 4]
    require(branch.mnemonic in ('cbz', 'cbnz') and bits(branch, branch.operands[0]) == 64
            and analysis.states[branch.address].operand(branch, branch.operands[0]) == ('ret', atomic),
            'mixer shared-owner old count is not checked')
    zero = flow.edges[branch.address][1 if branch.mnemonic == 'cbz' else 0]
    nonzero = flow.edges[branch.address][0 if branch.mnemonic == 'cbz' else 1]
    require(virtual in reachable(flow.edges, zero) and virtual not in reachable(flow.edges, nonzero),
            'mixer shared-owner destructor does not follow its zero previous count path')
    require(weak not in reachable(flow.edges, zero, {virtual}),
            'mixer manager weak release can bypass destruction')
    return {'instance_call': instance, 'slot': slot[2],
            'calls': [atomic, virtual, weak], 'atomic_helpers': [desc]}


def check_mixer_helper(image):
    flow = semantic_flow(image, image.function(MIXER))
    initial = State.initial({'r0': pointer('mixer'), 'r1': ('arg32', 1),
                             'r2': pointer('payload'), 'r3': ('arg32', 3)})
    analysis = flow.run(initial)
    arrays = []
    for pc in analysis.calls_named('mixer_ctl_set_array'):
        args = analysis.call_arguments(pc)
        if args[1] == pointer('payload') and args[2] in (('arg32', 3), ('signed', 32, ('arg32', 3))):
            arrays.append(pc)
    array_call = unique(arrays, 'mixer helper does not forward the original payload and int size')
    control = analysis.call_arguments(array_call)[0]
    require(isinstance(control, tuple) and control[0] == 'ret'
            and control[1] in analysis.calls_named('mixer_get_ctl_by_name')
            and analysis.call_arguments(control[1])[0] == pointer('mixer'),
            'mixer helper uses an unrecognized control source')
    for pc, address, width, value in analysis.stores():
        require(is_pointer(address, 'stack'), f'mixer helper writes caller storage at {pc:#x}')
    for pc in analysis.calls_named('free'):
        argument = analysis.call_arguments(pc)[0]
        require(allocation_call(argument) in analysis.calls_named('calloc'),
                'mixer helper may free the input payload')
    shared = check_helper_shared_manager(flow, analysis)
    local_formats = []
    allowed = {'__android_log_print', '__strlen_chk', 'strlen', 'calloc', 'free',
               'mixer_get_ctl_by_name', 'mixer_ctl_set_array',
               '_ZN15ResourceManager11getInstanceEv'}
    for pc, row in flow.calls.items():
        if pc not in analysis.states:
            continue
        name = row['name']
        if no_return(name) or row.get('proved_no_return') or pc in shared['calls']:
            continue
        args = analysis.call_arguments(pc)
        if name in allowed:
            if name == '__android_log_print':
                require(b'%n' not in read_constant_string(image, args[2]),
                        'mixer logging format writes through an argument')
            if name in ('__strlen_chk', 'strlen'):
                require(args[0] != pointer('payload'), 'mixer helper reads payload as a string')
            continue
        require(row['kind'] == 'local', f'unapproved mixer helper call at {pc:#x}: {name}')
        dst = args[0]
        require(allocation_call(dst) in analysis.calls_named('calloc'),
                'local mixer helper does not write an owned format allocation')
        require(not any(is_pointer(value, 'payload') for value in args),
                'local mixer helper receives the model payload')
        local_formats.append(formatter_helper(image, row['target']))
    incoming = flow.step(array_call, analysis.states[array_call])
    incoming.regs['r0'] = ('error',)
    tail = flow.run(incoming, entry=array_call + 4)
    require(tail.returns() and all(value == ('error',) for _, value in tail.returns()),
            'mixer helper does not preserve the array submission result')
    require(not tail.calls_named('mixer_ctl_set_array'), 'mixer helper resubmits on its return path')
    return {'array_call': array_call, 'control_lookup': control[1],
            'payload_argument': 2, 'size_argument': 3, 'size_width': 32,
            'return_propagation': True, 'input_payload_free': False,
            'manager_cleanup': shared, 'format_helpers': local_formats}


def check_lifecycle(image, attributes_size, submit):
    result = {}
    analyses = {}
    for name, key in ((STOP, 'stop'), (CLOSE, 'close')):
        flow = semantic_flow(image, image.function(name), attributes_size)
        analysis = flow.run()
        analyses[key] = analysis
        payload_frees = [pc for pc in analysis.calls_named('free')
                         if field(analysis.call_arguments(pc)[0], width=64) == submit['payload_offset']]
        stores = [(pc, address[2], width, value) for pc, address, width, value in analysis.stores()
                  if is_pointer(address, 'session')]
        if key == 'stop':
            require(not payload_frees and not analysis.calls_named(MIXER),
                    'stop now frees/reloads the cached model; restart policy must be reviewed')
            require(not any(offset in (submit['payload_offset'], submit['size_offset'])
                            for _, offset, _, _ in stores), 'stop changes cached model ownership')
            require(analysis.calls_named('pcm_stop'), 'stop has no PCM stop path')
        else:
            unique(payload_frees, 'close does not free the cached payload exactly once in code')
            for offset in (submit['payload_offset'], submit['size_offset']):
                require(any(off == offset and width == 64 and value == 0
                            for _, off, width, value in stores), 'close cache clear width/layout mismatch')
            require(analysis.calls_named('pcm_close'), 'close has no PCM ownership cleanup')
        result[key] = {'payload_free_calls': payload_frees,
                       'cache_stores': [row for row in stores if row[1] in
                                        (submit['payload_offset'], submit['size_offset'])],
                       'pcm_calls': analysis.calls_named('pcm_stop' if key == 'stop' else 'pcm_close')}
    return result


def read_relative_switches(image, code, attributes_size):
    """Recognize a bounded scalar relative switch table, never infer BR targets.

    The table address, code base, load width, scale, index provenance and upper
    bound all come from instructions. The allowed bound edges must cut every
    path to BR. Unknown indexed/indirect forms are rejected.
    """
    initial = semantic_flow(image, code, attributes_size)
    indirects = [i.address for i in code if i.mnemonic == 'br']
    if not indirects:
        return {}, []
    prefix = initial.run(stops=set(indirects))
    result, records = {}, []
    for pc in indirects:
        require(pc in prefix.states, 'nested or unreachable switch form cannot be established')
        ins = initial.instructions[pc]
        destination = reg(ins, ins.operands[0])
        definition = unique(preceding_definitions(initial, pc, destination),
                            'relative switch target has multiple definitions')
        calculation = initial.instructions[definition]
        require(calculation.mnemonic == 'add' and len(calculation.operands) == 3
                and all(o.type == ARM64_OP_REG for o in calculation.operands)
                and all(bits(calculation, o) == 64 for o in calculation.operands)
                and calculation.operands[2].shift.type in (0, 1)
                and not calculation.operands[2].ext,
                'unsupported relative switch target calculation')
        table_value_reg = reg(calculation, calculation.operands[2])
        table_load_pc = unique(preceding_definitions(initial, definition, table_value_reg),
                               'relative switch table load is ambiguous')
        table_load = initial.instructions[table_load_pc]
        require(table_load.mnemonic in ('ldrb', 'ldrh', 'ldr', 'ldrsw')
                and len(table_load.operands) == 2 and table_load.operands[1].type == ARM64_OP_MEM
                and not table_load.writeback, 'unknown relative switch table width')
        width = 1 if table_load.mnemonic == 'ldrb' else 2 if table_load.mnemonic == 'ldrh' else 4
        require(table_load.mnemonic in ('ldrb', 'ldrh', 'ldrsw')
                or bits(table_load, table_load.operands[0]) == 32,
                'relative switch table entry is not a bounded scalar')
        mem_op = table_load.operands[1]
        mem = mem_op.mem
        require(mem.index and mem_op.shift.type in (0, 1) and mem_op.shift.value == {1: 0, 2: 1, 4: 2}[width]
                and not mem_op.ext, 'unsupported relative switch index scaling')
        load_state = prefix.states[table_load_pc]
        table_address = add(load_state.get(canon(table_load.reg_name(mem.base))), int(mem.disp))
        code_base = prefix.states[definition].operand(calculation, calculation.operands[1])
        require(isinstance(table_address, int) and isinstance(code_base, int),
                'relative switch base addresses are not constant ELF locations')
        index = narrow(load_state.get(canon(table_load.reg_name(mem.index))), 32)
        require(index is not None, 'relative switch index provenance is unknown')
        upper_edges = []
        for branch_pc, state in prefix.states.items():
            branch_ins = initial.instructions[branch_pc]
            if branch_ins.mnemonic not in ('b.hi', 'b.ls'):
                continue
            flags = state.flags
            if (isinstance(flags, tuple) and len(flags) == 4 and flags[0] == 'cmp'
                    and flags[1] == index and flags[3] == 32
                    and isinstance(flags[2], int) and 0 <= flags[2] <= 4095):
                allowed_edge = initial.edges[branch_pc][0 if branch_ins.mnemonic == 'b.hi' else 1]
                upper_edges.append((branch_pc, allowed_edge, flags[2]))
        count = unique(list({limit for _, _, limit in upper_edges}), 'switch upper bound is not unique') + 1
        require(pc not in reachable(initial.edges, initial.entry,
                removed_edges={(branch_pc, edge) for branch_pc, edge, _ in upper_edges}),
                'switch can execute without its proven unsigned index bound')
        table_segments = [seg for seg in image.loads if seg['p_vaddr'] <= table_address
                          and table_address + count * width <= seg['p_vaddr'] + seg['p_filesz']]
        segment = unique(table_segments, 'relative switch table has an invalid extent')
        require(not segment['p_flags'] & 2, 'relative switch table is writable')
        raw = image.read(table_address, count * width)
        shift = calculation.operands[2].shift.value
        require(0 <= shift <= 3, 'unsupported relative code entry scaling')
        targets = []
        for index_value in range(count):
            value = int.from_bytes(raw[index_value * width:(index_value + 1) * width], 'little',
                                   signed=table_load.mnemonic == 'ldrsw')
            target = code_base + (value << shift)
            require(target in initial.instructions, 'relative switch target leaves bounded implementation')
            targets.append(target)
        result[pc] = sorted(set(targets))
        records.append({'branch': pc, 'table_va': table_address, 'entries': count,
                        'entry_bytes': width, 'code_base': code_base, 'code_shift': shift,
                        'targets': result[pc], 'upper_bound_edges': upper_edges})
    return result, records


def check_cache_producer(image, attributes_size, submit):
    code = image.function(SET_PARAMETERS)
    indirects, tables = read_relative_switches(image, code, attributes_size)
    flow = semantic_flow(image, code, attributes_size, indirect_edges=indirects)
    analysis = flow.run()
    payload_offset, size_offset = submit['payload_offset'], submit['size_offset']
    reallocs = [pc for pc in analysis.calls_named('realloc')
                if field(analysis.call_arguments(pc)[0], width=64) == payload_offset]
    allocation = unique(reallocs, 'cached model producer does not reallocate the inferred payload')
    payload_stores = [pc for pc, address, width, value in analysis.stores()
                      if address == pointer('session', payload_offset) and width == 64
                      and value == ('ret', allocation)]
    unique(payload_stores, 'reallocated model pointer is not stored back to its inferred field')
    size_reads = []
    for pc, state in analysis.states.items():
        ins = flow.instructions[pc]
        if (ins.mnemonic in ('ldr', 'ldur') and len(ins.operands) == 2
                and ins.operands[1].type == ARM64_OP_MEM and bits(ins, ins.operands[0]) == 64
                and state.address(ins, ins.operands[1]) == pointer('session', size_offset)):
            size_reads.append(pc)
    require(size_reads, 'cached size has no uint64 read in its producer')
    updates = []
    for pc, address, width, value in analysis.stores():
        if address != pointer('session', size_offset) or width != 64:
            continue
        store = flow.instructions[pc]
        source_register = reg(store, store.operands[0])
        definitions = preceding_definitions(flow, pc, source_register)
        for definition in definitions:
            ins = flow.instructions[definition]
            if (definition in analysis.states and ins.mnemonic in ('add', 'adds')
                    and len(ins.operands) == 3 and bits(ins, ins.operands[0]) == 64
                    and any(field(analysis.states[definition].operand(ins, op), width=64) == size_offset
                            for op in ins.operands[1:])):
                updates.append({'store': pc, 'add': definition})
    require(updates, 'cached size producer does not maintain the inferred uint64 field')
    return {'symbol': SET_PARAMETERS, 'realloc_call': allocation,
            'payload_store': payload_stores[0], 'uint64_size_reads': size_reads,
            'uint64_size_updates': updates, 'relative_switch_tables': tables}


def derive(image):
    attribute_size, attributes = derive_attributes(image)
    flow = semantic_flow(image, image.function(START), attribute_size)
    analysis = flow.run()
    submit, incoming = select_submit(flow, analysis)
    disposal = payload_disposal(flow, analysis, submit)
    error_tail = find_error_tail(flow, analysis, submit, incoming)
    helper = check_mixer_helper(image)
    lifecycle = check_lifecycle(image, attribute_size, submit)
    producer = check_cache_producer(image, attribute_size, submit)
    # The guard's flags and scratch registers must be dead on both paths. The
    # displaced instruction is executed before the original continuation.
    live = flow.live[submit['hook']] | flow.live[error_tail['entry']]
    require('nzcv' not in live, 'condition flags are live across the proposed guard')
    excluded = {submit['session_register']}
    if error_tail['error_location']['kind'] == 'register':
        excluded.add(error_tail['error_location']['register'])
    order = list(range(8, 16)) + list(range(1, 8)) + [16, 17]
    scratch = [f'r{index}' for index in order if f'r{index}' not in live | excluded]
    require(len(scratch) >= 2, 'two dead caller-saved registers are not available')
    submit['scratch_registers'] = scratch[:2]
    instruction = flow.instructions[submit['hook']]
    require(instruction.mnemonic in ('ldr', 'ldur', 'ldp', 'mov', 'add', 'sub', 'nop')
            and not instruction.writeback and submit['hook'] not in flow.calls,
            'the post-call instruction cannot be displaced without extra proof')
    require(not any(op.type == ARM64_OP_IMM for op in instruction.operands[1:])
            or instruction.mnemonic in ('mov', 'add', 'sub'),
            'PC-relative displaced instruction is unsupported')
    require('sp' not in flow.effects[submit['hook']][1], 'displaced instruction changes the stack')
    submit['displaced_bytes'] = bytes(instruction.bytes).hex()
    submit['displaced_assembly'] = instruction.mnemonic + ' ' + instruction.op_str
    return {'submit': submit, 'attributes': attributes, 'success_disposal': disposal,
            'error_tail': error_tail, 'mixer_helper': helper, 'lifecycle': lifecycle,
            'cache_producer': producer,
            'analysed_start_instructions': len(analysis.states),
            'live_registers_at_guard': sorted(live)}
