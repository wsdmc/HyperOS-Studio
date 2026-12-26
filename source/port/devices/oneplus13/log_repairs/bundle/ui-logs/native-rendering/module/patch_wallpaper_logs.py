#!/usr/bin/env python3
"""Remove two proven wallpaper frame-debug calls from the current AArch64 ELF.

Uses the repository's existing ELF/PLT decoder. No stored binary offsets, old
ELF payload, signature material, global log setting, or renderer replacement.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
FORMATS = (
    'drawWallpaperAnim name=%s, enableWallPaperAnim=%d process=%f',
    'Wallpaper-Anim: progress=%f shaderName=%s',
)
NOP = bytes.fromhex('1f2003d5')
MAKE_SHADER = '_ZNK15SkRuntimeEffect10makeShaderE5sk_spIK6SkDataE6SkSpanIKNS_8ChildPtrEEPK8SkMatrix'


def load_decoder(port: Path):
    source = port / 'devices/oneplus13/voice_wakeup/native'
    if not (source / 'pal_elf.py').is_file():
        raise ValueError('existing port ELF decoder not found: ' + str(source))
    sys.path.insert(0, str(source))
    from pal_elf import Image, require
    return Image, require


def canonical(name):
    if name in ('fp', 'lr'):
        return {'fp': 'x29', 'lr': 'x30'}[name]
    if name in ('sp', 'wsp'):
        return 'sp'
    if name in ('xzr', 'wzr'):
        return 'zr'
    return 'x' + name[1:] if name.startswith('w') and name[1:].isdigit() else name


def control_kind(ins):
    """Recognize only the control-flow instructions whose effects we model.

    In particular, Capstone regs_access does not describe ABI argument reads.
    Unknown/authenticated calls must not be treated as linear LR writes.
    """
    from capstone import (CS_GRP_JUMP, CS_GRP_CALL, CS_GRP_RET, CS_GRP_INT,
                          CS_GRP_IRET, CS_GRP_BRANCH_RELATIVE)
    mnemonic = ins.mnemonic
    if mnemonic in ('bl', 'blr'):
        return 'call'
    if mnemonic == 'b':
        return 'branch'
    if mnemonic in ('cbz', 'cbnz', 'tbz', 'tbnz') or mnemonic in {
            'b.eq', 'b.ne', 'b.hs', 'b.lo', 'b.mi', 'b.pl', 'b.vs', 'b.vc',
            'b.hi', 'b.ls', 'b.ge', 'b.lt', 'b.gt', 'b.le', 'b.al', 'b.nv'}:
        return 'conditional'
    if mnemonic in ('br', 'ret'):
        return 'indirect'
    groups = {CS_GRP_JUMP, CS_GRP_CALL, CS_GRP_RET, CS_GRP_INT,
              CS_GRP_IRET, CS_GRP_BRANCH_RELATIVE}
    if groups.intersection(ins.groups) or mnemonic.startswith(
            ('blra', 'braa', 'brab', 'retaa', 'retab', 'eret', 'drps')):
        raise ValueError(f'unsupported control flow at {ins.address:#x}: {mnemonic}')
    return None


def exact_string(image, value):
    needle = value.encode() + b'\0'
    offsets = []
    at = 0
    while (at := image.data.find(needle, at)) >= 0:
        offsets.append(at)
        at += 1
    if len(offsets) != 1:
        raise ValueError(f'exact format string requires one candidate: {value}: {len(offsets)}')
    at = offsets[0]
    segments = [s for s in image.loads if s['p_offset'] <= at
                and at + len(needle) <= s['p_offset'] + s['p_filesz']]
    if len(segments) != 1 or segments[0]['p_flags'] & 2:
        raise ValueError('format string is not uniquely read-only mapped')
    seg = segments[0]
    return int(seg['p_vaddr']) + at - int(seg['p_offset'])


def address_refs(image, target):
    """Decode current ADR/ADRP+ADD address materializations into x2."""
    hits = set()
    for seg in image.loads:
        if seg['p_flags'] != 5:
            continue
        raw, base = seg.data(), int(seg['p_vaddr'])
        for offset in range(0, len(raw) - 4, 4):
            word = struct.unpack_from('<I', raw, offset)[0]
            va = base + offset
            if word & 0x9f00001f == 0x10000002:  # ADR x2
                ins = image.one(va)
                if ins.operands[1].imm == target:
                    hits.add(va)
            if word & 0x9f00001f != 0x90000002:  # ADRP x2
                continue
            imm = ((word >> 29) & 3) | (((word >> 5) & 0x7ffff) << 2)
            if imm & (1 << 20):
                imm -= 1 << 21
            if (va & ~4095) + (imm << 12) != target & ~4095:
                continue
            for ins in image.disasm(va + 4, min(20, len(raw) - offset - 4) & ~3):
                if ins.mnemonic == 'add' and ins.op_str.startswith('x2, x2, #'):
                    if ((va & ~4095) + (imm << 12) + ins.operands[2].imm) == target:
                        hits.add(ins.address)
                    break
                _, writes = ins.regs_access()
                if any(canonical(ins.reg_name(r)) == 'x2' for r in writes) or control_kind(ins):
                    break
    return sorted(hits)


def args_at(image, start, call):
    regs = {}
    defined_at = {}
    for ins in image.disasm(start, call - start):
        flow = control_kind(ins)
        reads, writes = ins.regs_access()
        name = canonical(ins.reg_name(ins.operands[0].reg)) if ins.operands and ins.operands[0].type == 1 else ''
        value = None
        origin = ins.address
        ops = ins.operands
        if ins.mnemonic in ('adr', 'adrp'):
            value = ops[1].imm
        elif (ins.mnemonic == 'mov' and len(ops) == 2
              and all(not op.ext and not op.shift.value for op in ops)):
            value = ops[1].imm if ops[1].type == 2 else regs.get(canonical(ins.reg_name(ops[1].reg)))
            if ops[1].type == 1:
                origin = defined_at.get(canonical(ins.reg_name(ops[1].reg)), ins.address)
                if value is not None and ins.reg_name(ops[1].reg).startswith('w'):
                    value &= 0xffffffff
        elif (ins.mnemonic == 'add' and len(ops) == 3 and ops[2].type == 2
              and not ops[1].ext and not ops[2].ext
              and ops[2].shift.value in (0, 12)):
            src = regs.get(canonical(ins.reg_name(ops[1].reg)))
            if src is not None:
                if ins.reg_name(ops[1].reg).startswith('w'):
                    src &= 0xffffffff
                value = src + (ops[2].imm << ops[2].shift.value)
                origin = defined_at.get(canonical(ins.reg_name(ops[1].reg)), ins.address)
        for r in writes:
            regs.pop(canonical(ins.reg_name(r)), None)
        if name and value is not None:
            width = 32 if ins.reg_name(ops[0].reg).startswith('w') else 64
            regs[name] = value & ((1 << width) - 1)
            defined_at[name] = origin
        if flow:
            regs.clear()
            defined_at.clear()
    return regs, defined_at


def check_dead_return(image, call, function_end, function_begin=None):
    """Prove the log return register and link register are killed on every path."""
    pending = [(call + 4, frozenset(('x0', 'x30')))]
    seen = set()
    while pending:
        pc, live = pending.pop()
        if not live or (pc, live) in seen:
            continue
        if len(seen) > 300 or pc >= function_end or (function_begin is not None and pc < function_begin):
            raise ValueError('cannot prove unused log return/link registers')
        seen.add((pc, live))
        ins = image.one(pc)
        flow = control_kind(ins)
        reads, writes = ins.regs_access()
        read = {canonical(ins.reg_name(r)) for r in reads}
        if flow == 'call':
            read.update('x' + str(i) for i in range(9))
        if read & live:
            raise ValueError(f'log result/link consumed at {pc:#x}: {ins.mnemonic} {ins.op_str}')
        live = live - {canonical(ins.reg_name(r)) for r in writes}
        if flow == 'call':
            live -= {'x0', 'x30'}
        if not live:
            continue
        if flow == 'indirect':
            raise ValueError('indirect successor before log registers are dead')
        if flow == 'branch':
            pending.append((ins.operands[0].imm, live))
        elif flow == 'conditional':
            pending.append((ins.operands[-1].imm, live))
            pending.append((pc + 4, live))
        else:
            pending.append((pc + 4, live))


def reject_incoming_edges(image, regions):
    """Reject B/BL/conditional incoming edges from any executable LOAD."""
    for seg in image.loads:
        if seg['p_flags'] != 5:
            continue
        base = int(seg['p_vaddr'])
        for index, (word,) in enumerate(struct.iter_unpack('<I', seg.data())):
            if word & 0x7c000000 == 0x14000000:  # B and BL
                bits, encoded = 26, word & 0x3ffffff
            elif word & 0xff000010 == 0x54000000 or word & 0x7e000000 == 0x34000000:
                bits, encoded = 19, (word >> 5) & 0x7ffff
            elif word & 0x7e000000 == 0x36000000:
                bits, encoded = 14, (word >> 5) & 0x3fff
            else:
                continue
            if encoded & (1 << (bits - 1)):
                encoded -= 1 << bits
            source = base + index * 4
            target = source + encoded * 4
            if any(start < target <= end for start, end in regions):
                raise ValueError(f'direct branch/call enters log argument region: {source:#x}->{target:#x}')


ATOMIC_HELPER_WRITES = frozenset(('x0', 'x15', 'x16', 'x17', 'nzcv'))
CALLER_SAVED = frozenset('x' + str(i) for i in range(19))
YEHI_LOW = 0x6179
YEHI_HIGH = 0x6568


def is_x1_base_mem(ins, op):
    return (op.type == 3 and canonical(ins.reg_name(op.mem.base)) == 'x1'
            and not op.mem.index and op.mem.disp == 0 and not ins.writeback
            and not op.ext and not op.shift.value)


def check_atomic_add_helper(image, target):
    """Accept a bounded leaf atomic-add helper operating on [x1], at any address.

    Its paths have no nested calls, preserve callee-saved/frame registers, and
    return after an atomic add or exclusive store through x1.
    """
    size = image.fdes.get(target)
    if (size is None or not 8 <= size <= 128 or size % 4 != 0 or any(
            begin != target and begin < target + size and target < begin + other
            for begin, other in image.fdes.items())):
        raise ValueError('NOP successor has an unrecognized local helper extent')
    code = image.disasm(target, size)
    by_pc = {ins.address: ins for ins in code}
    has_atomic = False
    for ins in code:
        flow = control_kind(ins)
        if flow == 'call':
            raise ValueError('atomic helper must not make nested calls')
        if flow == 'indirect' and ins.mnemonic != 'ret':
            raise ValueError('atomic helper has non-return indirect branch')
        if flow in ('branch', 'conditional'):
            dest_op = ins.operands[-1]
            if dest_op.type != 2 or dest_op.imm not in by_pc:
                raise ValueError('atomic-helper branch leaves its FDE extent')
        _, writes = ins.regs_access()
        written = {canonical(ins.reg_name(r)) for r in writes}
        if (not flow and ins.operands and ins.operands[0].type == 1
                and not ins.mnemonic.startswith(('st', 'cmp', 'cmn', 'tst', 'prfm'))):
            written.add(canonical(ins.reg_name(ins.operands[0].reg)))
        if not written <= ATOMIC_HELPER_WRITES:
            raise ValueError('atomic helper clobbers unexpected register: ' + ', '.join(sorted(written)))
        if ins.mnemonic.startswith(('ldadd', 'stadd')) and len(ins.operands) >= 2 and is_x1_base_mem(ins, ins.operands[-1]):
            has_atomic = True
        elif ins.mnemonic.startswith('st') and 'xr' in ins.mnemonic and len(ins.operands) >= 3 and is_x1_base_mem(ins, ins.operands[-1]):
            has_atomic = True
    if not has_atomic:
        raise ValueError('NOP successor helper has no atomic update on [x1]')
    pending = [target]
    visited = set()
    has_ret = False
    while pending:
        pc = pending.pop()
        if pc in visited:
            continue
        if pc not in by_pc:
            raise ValueError('atomic helper falls off its FDE extent')
        visited.add(pc)
        ins = by_pc[pc]
        flow = control_kind(ins)
        if flow == 'indirect':
            has_ret = True
        elif flow == 'branch':
            pending.append(ins.operands[0].imm)
        elif flow == 'conditional':
            pending.append(ins.operands[-1].imm)
            pending.append(pc + 4)
        else:
            pending.append(pc + 4)
    if not has_ret:
        raise ValueError('atomic helper has no reachable return')


def yehi_step(ins, half_state, seen_yehi):
    """Track materialization of the 'yehi' (0x6179 / 0x6568<<16) uniform constants."""
    state = dict(half_state)
    _, writes = ins.regs_access()
    written = {canonical(ins.reg_name(r)) for r in writes}
    ops = ins.operands
    if (ops and ops[0].type == 1
            and not ins.mnemonic.startswith(('st', 'cmp', 'cmn', 'tst', 'fcmp', 'ccmp', 'ccmn', 'prfm'))):
        written.add(canonical(ins.reg_name(ops[0].reg)))
    dest = canonical(ins.reg_name(ops[0].reg)) if ops and ops[0].type == 1 else ''
    if ins.mnemonic in ('mov', 'movz') and len(ops) == 2 and ops[0].type == 1 and ops[1].type == 2:
        imm = ops[1].imm & 0xffffffff
        shift = ops[1].shift.value
        val = (imm << shift) & 0xffffffff
        for r in written:
            state.pop(r, None)
        if val == ((YEHI_HIGH << 16) | YEHI_LOW):
            seen_yehi = True
        elif val == YEHI_LOW:
            state[dest] = 'lo'
        elif val == (YEHI_HIGH << 16):
            state[dest] = 'hi'
        return tuple(sorted(state.items())), seen_yehi
    if ins.mnemonic == 'movk' and len(ops) == 2 and ops[0].type == 1 and ops[1].type == 2:
        prev = state.get(dest)
        imm = ops[1].imm & 0xffff
        shift = ops[1].shift.value
        for r in written:
            state.pop(r, None)
        if prev == 'lo' and imm == YEHI_HIGH and shift == 16:
            seen_yehi = True
        elif prev == 'hi' and imm == YEHI_LOW and shift == 0:
            seen_yehi = True
        return tuple(sorted(state.items())), seen_yehi
    for r in written:
        state.pop(r, None)
    return tuple(sorted(state.items())), seen_yehi


def check_log_successors(image, row, second_function):
    """Prove every post-log CFG path reaches its semantic consumer call.

    Site 0 must materialize the 'yehi' (0x6179 / 0x6568) uniform constants and
    call second_function (the FDE owning Site 1). Site 1 must call
    SkRuntimeEffect::makeShader. Intermediate calls on any path are restricted
    to verified bounded atomic-add helpers; indirect branches, returns, or
    backward loops before the consumer fail closed.
    """
    first = row['format'] == FORMATS[0]
    call = row['call_va']
    function_end = row['function_va'] + row['function_size']
    pending = [(call + 4, (), False)]
    seen = set()
    reached_consumer = False
    while pending:
        pc, half_state, seen_yehi = pending.pop()
        key = (pc, half_state, seen_yehi)
        if key in seen:
            continue
        if len(seen) > 256 or not (call < pc < function_end):
            raise ValueError('NOP successor leaves bounded post-call region before consumer')
        seen.add(key)
        ins = image.one(pc)
        flow = control_kind(ins)
        if flow == 'indirect':
            raise ValueError(f'NOP successor hits indirect flow before consumer at {pc:#x}: {ins.mnemonic}')
        if flow == 'call':
            if ins.mnemonic != 'bl' or ins.operands[0].type != 2:
                raise ValueError(f'NOP successor requires direct call at {pc:#x}: {ins.mnemonic} {ins.op_str}')
            target = ins.operands[0].imm
            info = image.call(ins)
            is_consumer = (target == second_function if first else
                           info.get('kind') in ('plt', 'symbol') and info.get('name') == MAKE_SHADER)
            if is_consumer:
                if first and not seen_yehi:
                    raise ValueError('Site 0 reached second_function without yehi uniform constants')
                reached_consumer = True
                continue
            check_atomic_add_helper(image, target)
            retained = tuple((r, v) for r, v in half_state if r not in CALLER_SAVED)
            pending.append((pc + 4, retained, seen_yehi))
        elif flow == 'branch':
            dest = ins.operands[0].imm
            if dest <= pc or dest >= function_end:
                raise ValueError(f'NOP successor non-forward branch at {pc:#x}->{dest:#x}')
            pending.append((dest, half_state, seen_yehi))
        elif flow == 'conditional':
            dest = ins.operands[-1].imm
            if dest <= pc or dest >= function_end:
                raise ValueError(f'NOP successor non-forward conditional branch at {pc:#x}->{dest:#x}')
            pending.append((dest, half_state, seen_yehi))
            pending.append((pc + 4, half_state, seen_yehi))
        else:
            next_half, next_yehi = yehi_step(ins, half_state, seen_yehi) if first else ((), False)
            pending.append((pc + 4, next_half, next_yehi))
    if not reached_consumer:
        raise ValueError('NOP successor did not reach its consumer')


def plan(image):
    tag = exact_string(image, 'SurfaceFlinger')
    rows = []
    regions = []
    for text in FORMATS:
        string = exact_string(image, text)
        refs = address_refs(image, string)
        if len(refs) != 1:
            raise ValueError(f'format address requires one reference: {text}: {len(refs)}')
        ref = refs[0]
        bounds = [(a, s) for a, s in image.fdes.items() if a <= ref < a + s]
        if len(bounds) != 1:
            raise ValueError('unique current EH function extent required')
        begin, size = bounds[0]
        candidates = []
        for ins in image.disasm(ref + 4, min(64, begin + size - ref - 4)):
            flow = control_kind(ins)
            if ins.mnemonic in ('bl', 'nop'):
                regs, definitions = args_at(image, max(begin, ref - 64), ins.address)
                if (regs.get('x0'), regs.get('x1'), regs.get('x2')) == (3, tag, string):
                    candidates.append((ins, definitions))
                    break
            if flow:
                break
        if len(candidates) != 1:
            raise ValueError('one straight-line DEBUG log call required: ' + text)
        ins, definitions = candidates[0]
        if ins.mnemonic == 'bl' and image.call(ins).get('name') != '__android_log_print':
            raise ValueError('target call is not the imported Android logger')
        check_dead_return(image, ins.address, begin + size, begin)
        # No control-flow edge may bypass the proven constant argument setup.
        start = min(definitions[k] for k in ('x0', 'x1', 'x2'))
        regions.append((start, ins.address))
        rows.append({'format': text, 'string_va': string, 'reference_va': ref,
                     'call_va': ins.address, 'offset': image.offset(ins.address),
                     'before': bytes(ins.bytes).hex(), 'after': NOP.hex(),
                     'state': 'patch' if ins.mnemonic == 'bl' else 'already_patched',
                     'function_va': begin, 'function_size': size})
    # Resolve both target FDEs before proving the first site's consuming call.
    for row in rows:
        check_log_successors(image, row, rows[1]['function_va'])
    reject_incoming_edges(image, regions)
    return rows


def transform(data, Image):
    rows = plan(Image(data))
    out = bytearray(data)
    for row in rows:
        at = row['offset']
        out[at:at + 4] = NOP
    return bytes(out), rows


def checked_path(raw):
    if not str(raw).strip():
        raise ValueError('input, output and report paths must not be empty')
    path = Path(raw)
    if '..' in path.parts:
        raise ValueError('parent traversal is unsupported in artifact paths')
    return path.absolute()


def path_status(path, must_exist=False):
    """Validate all existing ancestors with lstat, including dangling links."""
    leaf = None
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            if part == path and must_exist:
                raise ValueError('input must be a regular existing file') from None
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('symlink/reparse artifact path or ancestor: ' + str(part))
        if part != path:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError('artifact parent is not a directory: ' + str(part))
        else:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('existing artifacts must be regular files with one link: ' + str(path))
            leaf = info
    return leaf


def checked_open(path, expected):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0))
    try:
        actual = os.fstat(fd)
        if (not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1
                or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino)):
            raise ValueError('artifact identity changed while opening: ' + str(path))
        return fd
    except BaseException:
        os.close(fd)
        raise


def preflight(paths):
    """Check the complete write set before any mkdir, temporary file or write."""
    statuses = [path_status(path, index == 0) for index, path in enumerate(paths)]
    for index, left in enumerate(paths):
        for right_index in range(index + 1, len(paths)):
            right = paths[right_index]
            if (left.resolve() == right.resolve() or left in right.parents or right in left.parents
                    or statuses[index] is not None and statuses[right_index] is not None
                    and os.path.samefile(left, right)):
                raise ValueError('input, output and report must be separate non-ancestor paths')
    # Allow a precreated mktemp output, but never open it for truncation.
    for path, info in zip(paths, statuses):
        if info is not None:
            os.close(checked_open(path, info))
    return statuses


def atomic_artifact(path, payload, mode, paths):
    preflight(paths)
    path.parent.mkdir(parents=True, exist_ok=True)
    preflight(paths)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fchmod(stream.fileno(), mode) if hasattr(os, 'fchmod') else os.chmod(temporary, mode)
        preflight(paths)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--report', required=True)
    args = parser.parse_args()
    try:
        paths = tuple(checked_path(raw) for raw in (args.input, args.output, args.report))
        source, output, report = paths
        input_info = preflight(paths)[0]
        Image, _ = load_decoder(args.port)
        with os.fdopen(checked_open(source, input_info), 'rb') as stream:
            data = stream.read()
        patched, rows = transform(data, Image)
        report_bytes = (json.dumps({'input': str(source), 'output': str(output),
            'bytes': len(data), 'sites': rows, 'runtime_verified': False}, indent=2) + '\n').encode('utf-8')
        atomic_artifact(output, patched, input_info.st_mode & 0o7777, paths)
        atomic_artifact(report, report_bytes, 0o600, paths)
        print('wallpaper DEBUG sites: ' + ', '.join(row['state'] for row in rows))
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
