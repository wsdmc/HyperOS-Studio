"""Audit this invocation's HAL input before enabling native Fusion light.

The finite, symbol-relative instruction contract describes the reviewed QSH
payload producer and non-compensating alias wrapper. It is not a whole-file
identity or a promise that an arbitrary future sensor HAL is compatible.
Only a proven retired owned seam permits repairing a missing wrapper entry.
"""
from __future__ import annotations

import io
import json
import lzma
import re
from pathlib import Path, PurePosixPath
from elftools.elf.elffile import ELFFile
from native_preflight import Image

CONTRACT = Path(__file__).with_name('hardware_input_contract.json')
WRAPPER = 'sensors.qsh_wrapper.so'
RAW = 'sensors.qsh.so'
ENTRY = 'sensorsHalGetSubHal_2_1'
OWNED_MARKERS = (b'libop13_cwb_runtime', b'op13_cwb_runtime_', b'op13_cwb_begin_',
                 b'op13_cwb_end_', b'op13_cwb_apply_', b'libop13_sensor',
                 b'libop13_qsh', b'research/cwb')


def require(value, why):
    if not value:
        raise ValueError(why)


def current(stage, relative):
    path = stage.target(relative)
    return Path(stage.files[relative]['candidate']) if relative in stage.files else path


def mini_symbols(im):
    rows = list(im.syms)
    sec = im.elf.get_section_by_name('.gnu_debugdata')
    if sec:
        extra = ELFFile(io.BytesIO(lzma.decompress(sec.data()))).get_section_by_name('.symtab')
        if extra:
            rows += list(extra.iter_symbols())
    return rows


def symbol(im, name):
    rows = [s for s in mini_symbols(im) if s.name == name and s['st_shndx'] != 'SHN_UNDEF']
    seen = {(s['st_value'], s['st_size']): s for s in rows}
    require(len(seen) == 1, 'Missing/ambiguous hardware input method: ' + name)
    return next(iter(seen.values()))


def plt_targets(im):
    sec = im.elf.get_section_by_name('.plt')
    result = {}
    if sec:
        for va in range(sec['sh_addr'], sec['sh_addr'] + sec['sh_size'] - 15, 4):
            ins = list(im.cs.disasm(im.read(va, 16), va))
            if ins and ins[0].mnemonic == 'adrp':
                refs = im.got_references(ins)
                if refs:
                    result[va] = refs[0]['symbol']
    return result


def instructions(im, name):
    """Normalize only linked addresses, keeping every reviewed instruction."""
    s = symbol(im, name)
    start, size = s['st_value'], s['st_size']
    ins = list(im.cs.disasm(im.read(start, size), start))
    require(sum(i.size for i in ins) == size, 'Incomplete hardware input disassembly')
    aliases = {}
    for item in mini_symbols(im):
        if item['st_shndx'] != 'SHN_UNDEF' and item['st_info']['type'] == 'STT_FUNC':
            aliases.setdefault(item['st_value'], []).append(item.name)
    plt = plt_targets(im)
    output = []
    for i in ins:
        op = i.op_str
        if i.mnemonic in ('adrp', 'adr'):
            op = i.reg_name(i.operands[0].reg) + ', <linked-address>'
        elif i.mnemonic == 'bl' or i.mnemonic in ('b', 'cbz', 'cbnz', 'tbz', 'tbnz') or i.mnemonic.startswith('b.'):
            target = i.operands[-1].imm
            if start <= target < start + size:
                value = 'local+' + str(target - start)
            elif target in plt:
                value = 'plt:' + str(plt[target])
            elif target in aliases:
                value = 'function:' + '|'.join(sorted(set(aliases[target])))
            else:
                raise ValueError('Unresolved hardware input direct branch: ' + name)
            op = ', '.join(op.split(', ')[:-1] + [value])
        output.append([i.mnemonic, op])
    return output


_MEMORY_OPS = frozenset((
    'ldr', 'ldur', 'ldp', 'ldnp', 'ldrb', 'ldrh', 'ldrsb', 'ldrsh', 'ldrsw',
    'str', 'stur', 'stp', 'stnp', 'strb', 'strh',
))
_STORE_OPS = frozenset(('str', 'stur', 'stp', 'stnp', 'strb', 'strh'))
_READ_ONLY_OPS = frozenset((
    'cmp', 'cmn', 'tst', 'teq', 'cbz', 'cbnz', 'tbz', 'tbnz', 'b', 'bl',
    'br', 'blr', 'ret', 'nop', 'yield', 'wfe', 'wfi', 'sev', 'sevl',
    'dmb', 'dsb', 'isb',
))
_REGISTER = re.compile(r'^(?:[xwsvdqhb][0-9]+|sp|wsp|xzr|wzr)$')


def _written_registers(mnemonic, operands):
    if mnemonic in _READ_ONLY_OPS or mnemonic in _STORE_OPS or mnemonic.startswith('b.'):
        return set()
    parts = [part.strip() for part in operands.split(',')]
    written = {parts[0]} if parts and _REGISTER.fullmatch(parts[0]) else set()
    if mnemonic in ('ldp', 'ldnp') and len(parts) > 1 and _REGISTER.fullmatch(parts[1]):
        written.add(parts[1])
    return written


def _linked_registers_before(rows, end):
    """Track ADR/ADRP-derived pointers used to normalize relocation deltas."""
    linked = set()
    for mnemonic, operands in rows[:end]:
        parts = [part.strip() for part in operands.split(',')]
        if mnemonic in ('adr', 'adrp') and parts:
            linked.add(parts[0])
            continue
        if (mnemonic == 'add' and len(parts) == 3 and parts[1] in linked
                and parts[2].startswith('#')):
            if parts[0] != parts[1]:
                linked.discard(parts[1])
            linked.add(parts[0])
            continue
        if mnemonic == 'bl':
            linked.difference_update(
                {f'{prefix}{number}' for prefix in ('x', 'w') for number in range(19)})
        linked.difference_update(_written_registers(mnemonic, operands))
    return linked


def _is_libcxx_tagged_string_check(rows, index):
    """Recognize libc++'s inline/long string discriminator, not arbitrary CMPs."""
    mnemonic, operands = rows[index]
    parts = [part.strip() for part in operands.split(',')]
    if mnemonic != 'cmp' or len(parts) != 2 or not parts[1].startswith('#'):
        return False
    register = parts[0]

    rotate = None
    for position in range(index - 1, max(-1, index - 7), -1):
        prior_mnemonic, prior_operands = rows[position]
        prior = [part.strip() for part in prior_operands.split(',')]
        if (prior_mnemonic == 'ror' and len(prior) == 3 and prior[0] == register
                and prior[1] == register and prior[2] == '#5'):
            rotate = position
            break
        if register in _written_registers(prior_mnemonic, prior_operands):
            break
    if rotate is None:
        return False

    has_tag_subtract = any(
        rows[position][0] == 'sub'
        and [part.strip() for part in rows[position][1].split(',')]
        == [register, register, '#0x10']
        for position in range(max(0, rotate - 2), rotate)
    )
    if not has_tag_subtract:
        return False

    # The long-string path reads its first byte and branches on the tag bit.
    for branch in range(index + 1, min(len(rows), index + 7)):
        branch_mnemonic, branch_operands = rows[branch]
        if branch_mnemonic != 'b.hi':
            continue
        target = branch_operands.rsplit(', ', 1)[-1]
        for bit_test in range(branch + 1, min(len(rows), branch + 8)):
            test_mnemonic, test_operands = rows[bit_test]
            if test_mnemonic != 'tbz':
                continue
            test = [part.strip() for part in test_operands.split(',')]
            if len(test) != 3 or test[1] not in ('#0', '#2') or test[2] != target:
                continue
            if any(rows[pos][0] == 'ldrb' for pos in range(branch + 1, bit_test)):
                return True
    return False


def _canonical_call(operands):
    if not operands.startswith('function:'):
        return operands
    aliases = operands[len('function:'):].split('|')
    # LTO may add a vector specialization at the same shared length-error body.
    if aliases and all(alias.startswith('_ZNKSt3__16vector')
                       and '20__throw_length_error' in alias for alias in aliases):
        return 'function:std-vector-throw-length-error'
    return 'function:' + '|'.join(sorted(aliases))


def _semantic_instruction(rows, index, normalize_layout_offsets=True):
    mnemonic, operands = rows[index]
    parts = [part.strip() for part in operands.split(',')]
    if mnemonic in ('adr', 'adrp') and parts:
        operands = parts[0] + ', <linked-address>'
    elif mnemonic == 'bl':
        operands = _canonical_call(operands)
    elif mnemonic in _MEMORY_OPS:
        match = re.search(r'\[\s*([^,\]]+)', operands)
        linked_base = bool(match and match.group(1) in _linked_registers_before(rows, index))
        if normalize_layout_offsets or linked_base:
            replacement = '<linked-address-offset>' if linked_base else '<layout-offset>'
            operands = re.sub(r'(\[[^\]]*),\s*#(?:-?0x[0-9a-fA-F]+|-?[0-9]+)',
                              r'\1,' + replacement, operands)
    elif mnemonic == 'cmp' and _is_libcxx_tagged_string_check(rows, index):
        operands = parts[0] + ', <libcxx-tagged-string-capacity>'
    elif (mnemonic == 'add' and len(parts) == 3
          and parts[1] in _linked_registers_before(rows, index)
          and parts[2].startswith('#')):
        operands = ', '.join((parts[0], parts[1], '<linked-address-offset>'))
    return mnemonic, operands


def instruction_contract_mismatch(expected, actual, normalize_layout_offsets=True):
    """Return the first meaningful drift; normalize only OTA layout/linker variation."""
    if len(expected) != len(actual):
        return min(len(expected), len(actual)), 'instruction count', str(len(expected)), str(len(actual))
    for index, (left, right) in enumerate(zip(expected, actual)):
        normalized_left = _semantic_instruction(expected, index, normalize_layout_offsets)
        normalized_right = _semantic_instruction(actual, index, normalize_layout_offsets)
        if normalized_left != normalized_right:
            return index, left[0], left[1], right[1]
    return None


def verify_method_contracts(path, kind, names, contract=None, additional_methods=None):
    im = Image(path)
    spec = (contract or json.loads(CONTRACT.read_text(encoding='utf-8')))[kind]
    abi(im)
    strict_memory_methods = set(spec.get('strict_memory_methods', []))
    expected_methods = dict(spec['methods'])
    expected_methods.update(additional_methods or {})
    require(strict_memory_methods <= set(expected_methods),
            'Unknown strict-memory hardware input method: ' + kind)
    require(set(names) <= set(expected_methods),
            'Missing hardware input method contract: ' + kind)
    checked = []
    for name in names:
        mismatch = instruction_contract_mismatch(
            expected_methods[name], instructions(im, name),
            normalize_layout_offsets=name not in strict_memory_methods)
        require(mismatch is None,
                'Hardware input semantic event/control drift: ' + name
                + ('' if mismatch is None else ' at instruction ' + str(mismatch[0])))
        checked.append(name)
    return {'path': str(path), 'status': 'passed-finite-' + kind + '-method-contract',
            'checked_methods': checked}


def abi(im):
    needed = [t.needed for t in im.elf.get_section_by_name('.dynamic').iter_tags()
              if t.entry.d_tag == 'DT_NEEDED']
    strong = sorted(s.name for s in im.syms if s.name and s['st_shndx'] == 'SHN_UNDEF'
                    and s['st_info']['bind'] != 'STB_WEAK')
    require(not any(x in im.bytes for x in OWNED_MARKERS),
            'Hardware input has an additional owned compensation/hook owner')
    require(not any('/' in x or '\\' in x for x in needed), 'Unsafe hardware input dependency')
    return {'class': 64, 'machine': 'AArch64', 'needed': needed, 'strong_imports': strong}


def verify_contract(path, kind, contract=None):
    im = Image(path)
    spec = (contract or json.loads(CONTRACT.read_text(encoding='utf-8')))[kind]
    actual_abi = abi(im)
    require(actual_abi == spec['abi'], 'Hardware input imports/ABI drift: ' + kind)
    checked = []
    strict_memory_methods = set(spec.get('strict_memory_methods', []))
    require(strict_memory_methods <= set(spec['methods']),
            'Unknown strict-memory hardware input method: ' + kind)
    for name, expected in spec['methods'].items():
        mismatch = instruction_contract_mismatch(
            expected, instructions(im, name), normalize_layout_offsets=name not in strict_memory_methods)
        require(mismatch is None,
                'Hardware input semantic event/control drift: ' + name
                + ('' if mismatch is None else ' at instruction ' + str(mismatch[0])))
        checked.append(name)
    for literal in spec.get('literals', []):
        require(literal.encode('utf-8') + b'\0' in im.bytes, 'Hardware input literal drift: ' + literal)
    if kind == 'wrapper':
        prefix = '_ZN7android8hardware7sensors4V2_16subhal14implementation11qsh_wrapper13SensorsSubHal'
        for suffix in ('C1Ev', 'C2Ev'):
            method = symbol(im, prefix + suffix)
            regs, found = {}, []
            for ins in im.cs.disasm(im.read(method['st_value'], method['st_size']), method['st_value']):
                if ins.mnemonic in ('adr', 'adrp'):
                    regs[ins.reg_name(ins.operands[0].reg)] = ins.operands[1].imm
                elif ins.mnemonic == 'add' and len(ins.operands) == 3 and ins.operands[2].type == 2:
                    src = ins.reg_name(ins.operands[1].reg)
                    if src in regs:
                        regs[ins.reg_name(ins.operands[0].reg)] = regs[src] + ins.operands[2].imm
                elif ins.mnemonic == 'bl':
                    target = plt_targets(im).get(ins.operands[0].imm)
                    if target in ('dlopen', 'dlsym'):
                        arg = regs.get('x0' if target == 'dlopen' else 'x1')
                        require(arg is not None, 'Unresolved wrapper loader argument')
                        expected = b'sensors.qsh.so\0' if target == 'dlopen' else b'sensorsHalGetSubHal_2_1\0'
                        require(im.read(arg, len(expected)) == expected, 'Wrapper dynamic target drift')
                        found.append(target)
            require(found == ['dlopen', 'dlsym'], 'Unexpected wrapper dynamic load sequence')
    return {'path': str(path), 'status': 'passed-finite-' + kind + '-contract',
            'machine': actual_abi['machine'], 'class': actual_abi['class'],
            'needed': actual_abi['needed'], 'checked_methods': checked,
            'method_contract': 'finite control-flow/call/event-constant contract; linked addresses and reviewed libc++ tagged-string capacities are normalized; selected methods preserve object field offsets',
            'compensation_owner': 'none-added-on-private-33171070',
            'payload': spec.get('payload'), 'all_linked_addresses_derived_from_current_input': True}


def safe_entry(value):
    require(value and not any(c.isspace() for c in value) and '\\' not in value,
            'Malformed sensors HAL entry')
    p = PurePosixPath(value)
    require('..' not in p.parts and p.suffix == '.so', 'Unsafe sensors HAL entry')
    if p.is_absolute():
        require(value.startswith(('/vendor/lib64/', '/odm/lib64/')), 'Unknown sensors HAL absolute prefix')
        return [value[1:]]
    require(len(p.parts) == 1, 'Unknown relative sensors HAL loading convention')
    # The AIDL multi-HAL explicitly supports hw roots; namespace search also
    # supplies lib64. Reject multiple existing candidates rather than guessing.
    return [part + '/' + sub + value for part in ('vendor', 'odm')
            for sub in ('lib64/', 'lib64/hw/')]


def resolve_entry(stage, value):
    paths = [(rel, current(stage, rel)) for rel in safe_entry(value)]
    live = [(rel, path) for rel, path in paths if path.is_file()]
    require(len(live) <= 1, 'Ambiguous sensors HAL resolution: ' + value)
    return (live[0] if live else None), [rel for rel, _ in paths]


def subhal(path):
    im = Image(path)
    exported = [s.name for s in im.syms if s.name in ('sensorsHalGetSubHal', ENTRY)
                and s['st_shndx'] != 'SHN_UNDEF' and s['st_info']['type'] == 'STT_FUNC']
    require(len(exported) == 1 and exported[0] == ENTRY, 'Unsupported sensors sub-HAL interface')
    summary = abi(im)
    return {'path': str(path), 'entry': exported[0], 'class': summary['class'],
            'machine': summary['machine'], 'needed': summary['needed']}


def migration_proven(report):
    return bool(report and report.get('status') == 'restored-original-sensor'
                and report.get('complete_old_seam_checked') is True
                and report.get('unrelated_bytes_preserved') is True
                and report.get('regeneration_matches_checked_backend') is True
                and report.get('qsh_wrapper_owned_and_retired') is True)


def stage_hardware_inputs(stage, payload=None, migration_report=None):
    """Preserve active HAL selection; repair one proven orphaned owned seam."""
    stage.observe_external(CONTRACT)
    output = {'status': 'passed-static-input-chain', 'device_operations': False,
              'qsh_elf_mutated': False, 'hals': [], 'mutations': [],
              'limitations': ['Static payload producer/ABI checks do not establish runtime raw delivery.',
                              'Dynamic and unrelated sub-HALs are retained; their algorithm internals are not modified.',
                              'Native Fusion handle 1001 must be selected by exact DDC name/type.',
                              'Unknown wrapper/payload ABI requires a new audit before integration.']}
    rows = []
    for rel in ('vendor/etc/sensors/hals.conf', 'odm/etc/sensors/hals.conf'):
        path = current(stage, rel)
        if not path.exists():
            continue
        before = path.read_bytes()
        require(b'\0' not in before, 'NUL in sensors HAL configuration')
        text = before.decode('utf-8')
        item = {'path': rel, 'entries': [], 'changed': False}
        output['hals'].append(item)
        for n, line in enumerate(text.splitlines(keepends=True)):
            body = line.partition('#')[0].strip()
            if not body:
                continue
            resolved, searched = resolve_entry(stage, body)
            record = {'line': n + 1, 'entry': body, 'searched_paths': searched}
            item['entries'].append(record)
            rows.append((rel, before, text, n, line, body, resolved, record, item))
    require(rows, 'No active sensors HAL configuration found')
    owners = [r for r in rows if PurePosixPath(r[5]).name in (WRAPPER, RAW)]
    require(len(owners) == 1, 'Missing/ambiguous QSH producer selection across HAL configurations')
    owner = owners[0]
    raw_result, searched = resolve_entry(stage, RAW)
    require(raw_result, 'Current QSH raw producer missing')
    output['raw_input'] = verify_contract(raw_result[1], 'qsh')
    output['raw_input']['target'] = raw_result[0]
    patches = {}
    for rel, before, text, n, line, body, resolved, record, item in rows:
        basename = PurePosixPath(body).name
        if not resolved:
            require(basename == WRAPPER and migration_proven(migration_report),
                    'Missing sensors HAL library without proven retired owned seam: ' + body)
            require(body == WRAPPER, 'Unknown missing wrapper declaration; refusing path rewrite')
            require(not any(marker in Path(raw_result[1]).read_bytes() for marker in OWNED_MARKERS),
                    'QSH raw producer still has an owned hook')
            # Retain comments, whitespace, order, dynamic HAL and line endings.
            replaced = re.sub(r'(?<!\S)' + re.escape(WRAPPER) + r'(?=\s|#|$)', RAW, line, count=1)
            require(replaced != line, 'Wrapper declaration replacement failed')
            changes = patches.setdefault(rel, list(text.splitlines(keepends=True)))
            changes[n] = replaced
            record.update(status='retired-owned-orphan-restored', target=raw_result[0])
            item['changed'] = True
            output['mutations'].append({'target': rel, 'line': n + 1,
                                       'old': WRAPPER, 'new': RAW,
                                       'complete_old_seam_checked': True,
                                       'remaining_lines_preserved': True})
            continue
        record['target'] = resolved[0]
        if basename == WRAPPER:
            record['audit'] = verify_contract(resolved[1], 'wrapper')
            record['status'] = 'preserved-reviewed-noncompensating-alias-wrapper'
        else:
            record['audit'] = subhal(resolved[1])
            record['status'] = 'preserved-current-subhal'
    for rel, lines in patches.items():
        stage.file(rel, ''.join(lines).encode('utf-8'),
                   'Repair one proven retired owned QSH wrapper declaration; retain current raw HAL and all other entries')
    output['single_private_raw_cwb_owner'] = 'official-NextGen-after-retirement-preflight'
    return output
