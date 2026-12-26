"""Guard the sidebar's stale-view cleanup using the real WindowManager registry."""
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

METHOD = re.compile(r'^\.method[^\n]*\n.*?^\.end method', re.M | re.S)
ANCHOR = '"removeSidebarViews: failed to remove view"'
GLOBAL = 'Landroid/view/WindowManagerGlobal;'
GET = GLOBAL + '->getInstance()' + GLOBAL
VIEWS = GLOBAL + '->getWindowViews()Ljava/util/ArrayList;'
REMOVE = 'Landroid/view/WindowManager;->removeViewImmediate(Landroid/view/View;)V'
REMOVE_CALL = re.compile(
    r'(?m)^    (?:invoke-interface \{(v\d+), (v\d+)\}, ' + re.escape(REMOVE) +
    r'|invoke-static \{(v\d+), (v\d+)\}, (L[^;\s]+;)->([^\s(]+)\(Landroid/view/WindowManager;Landroid/view/View;\)V)$'
)
HELPER_LOG = re.compile(
    r'Landroid/util/Log;->(?:v|d|i|w|e|wtf)\(Ljava/lang/String;Ljava/lang/String;(?:Ljava/lang/Throwable;)?\)I'
)


def _resolve_class_text(descriptor, owner_text, decoded):
    owner_match = bool(re.search(r'(?m)^\.class\b[^\n]* ' + re.escape(descriptor) + r'$', owner_text))
    if decoded is None:
        if owner_match:
            return owner_text
        raise ValueError('Decoded tree required to verify static removal helper: ' + descriptor)
    decoded = Path(decoded)
    if not re.fullmatch(r'L[A-Za-z0-9_$]+(?:/[A-Za-z0-9_$]+)*;', descriptor):
        raise ValueError('Invalid helper class descriptor: ' + descriptor)
    parts = descriptor[1:-1].split('/')
    dir_parts, stem = parts[:-1], parts[-1]
    class_header = re.compile(r'(?m)^\.class\b[^\n]* ' + re.escape(descriptor) + r'$')
    smali_dirs = sorted(
        entry.path
        for entry in os.scandir(decoded)
        if entry.name.startswith('smali') and entry.is_dir(follow_symlinks=False)
    )
    matches = []
    for root in smali_dirs:
        current_dirs = [root]
        for seg in dir_parts:
            seg_re = re.compile(re.escape(seg) + r'(?:\.\d+)?\Z', re.I)
            next_dirs = []
            for d in current_dirs:
                for entry in os.scandir(d):
                    if entry.is_dir(follow_symlinks=False) and seg_re.fullmatch(entry.name):
                        next_dirs.append(entry.path)
            current_dirs = sorted(next_dirs)
            if not current_dirs:
                break
        stem_re = re.compile(re.escape(stem) + r'(?:\.\d+)?\.smali\Z', re.I)
        for d in current_dirs:
            for entry in os.scandir(d):
                if entry.is_symlink():
                    raise ValueError('Symlink inside decoded tree: ' + entry.path)
                if entry.is_file(follow_symlinks=False) and stem_re.fullmatch(entry.name):
                    text = Path(entry.path).read_text(encoding='utf-8')
                    if class_header.search(text):
                        matches.append(text)
    return one(matches, 'removal helper class ' + descriptor)


def verify_remove_helper(helper_class, helper_method, owner_text, decoded):
    """Prove a static (WindowManager, View)V helper delegates solely to removeViewImmediate."""
    helper_text = _resolve_class_text(helper_class, owner_text, decoded)
    sig = helper_method + '(Landroid/view/WindowManager;Landroid/view/View;)V'
    helper = one(
        (m for m in METHOD.finditer(helper_text)
         if re.search(r'(?:^|\s)' + re.escape(sig) + r'$', m.group().splitlines()[0])),
        'removal helper method ' + helper_class + '->' + sig,
    )
    body = helper.group()
    header_flags = body.splitlines()[0].split()[1:-1]
    if 'static' not in header_flags or {'native', 'abstract'} & set(header_flags):
        raise ValueError('Invalid removal helper declaration: ' + helper_class + '->' + sig)
    declaration = one(re.finditer(r'(?m)^\s*\.(locals|registers) (\d+)\s*$', body), 'helper register declaration')
    parameter_words = 2
    local_count = int(declaration[2]) - (parameter_words if declaration[1] == 'registers' else 0)
    total_count = local_count + parameter_words
    if local_count < 0 or total_count > 65535:
        raise ValueError('Invalid removal helper register frame')

    def physical(register):
        match = re.fullmatch(r'([vp])(\d+)', register.strip())
        if not match:
            raise ValueError('Invalid removal helper register: ' + register)
        number = int(match[2])
        if match[1] == 'p':
            if number >= parameter_words:
                raise ValueError('Helper parameter register outside frame: ' + register)
            number += local_count
        elif number >= total_count:
            raise ValueError('Helper register outside frame: ' + register)
        return number

    def call_args(raw_args, is_range):
        if is_range:
            extent = re.fullmatch(r'([vp]\d+)\s*\.\.\s*([vp]\d+)', raw_args.strip())
            if not extent:
                raise ValueError('Invalid helper invoke range')
            start, end = physical(extent[1]), physical(extent[2])
            if start > end:
                raise ValueError('Reversed helper invoke range')
            return list(range(start, end + 1))
        if not raw_args.strip():
            return []
        result = [physical(part) for part in raw_args.split(',')]
        if len(result) > 5 or any(idx > 15 for idx in result):
            raise ValueError('Invalid helper invoke encoding')
        return result

    code, labels, catches = [], {}, []
    in_annotation = 0
    for raw in body.splitlines()[1:-1]:
        line = raw.strip()
        if line.startswith(('.annotation', '.subannotation')):
            in_annotation += 1
            continue
        if in_annotation:
            if line.startswith(('.end annotation', '.end subannotation')):
                in_annotation -= 1
            continue
        line = re.sub(r'("(?:\\.|[^"\\])*")|#.*$', lambda m: m[1] or '', line).strip()
        if not line or re.fullmatch(r'\.(?:locals|registers) \d+|\.line \d+|\.(?:prologue|epilogue)|\.param\b.*|\.end param', line):
            continue
        if line.startswith(':'):
            if not re.fullmatch(r':[\w.$-]+', line) or line in labels:
                raise ValueError('Invalid or duplicate helper label: ' + line)
            labels[line] = len(code)
        elif line.startswith('.catch'):
            match = re.fullmatch(r'\.catch(?:all| (L[^;]+;)) \{(:\S+) \.\. (:\S+)\} (:\S+)', line)
            if not match:
                raise ValueError('Unknown helper catch directive: ' + line)
            catches.append((match[2], match[3], match[4], match[1] or 'all'))
        elif line.startswith('.'):
            raise ValueError('Unsupported helper directive: ' + line)
        elif line != 'nop':
            code.append(line)
    if not code:
        raise ValueError('Empty removal helper body')
    resolved_catches = []
    for begin, end, handler, kind in catches:
        if any(lbl not in labels for lbl in (begin, end, handler)):
            raise ValueError('Undefined helper catch label')
        b_idx, e_idx, h_idx = labels[begin], labels[end], labels[handler]
        if not (0 <= b_idx < e_idx <= len(code) and 0 <= h_idx < len(code)) or b_idx <= h_idx < e_idx:
            raise ValueError('Malformed helper catch range')
        resolved_catches.append((b_idx, e_idx, h_idx, kind))

    def explore(active_only):
        initial_regs = {local_count: 'WM', local_count + 1: 'VIEW'}
        initial_nonnull = frozenset({'WM', 'VIEW', 'ATTACHED', 'TOKEN', 'PARENT'}) if active_only else frozenset()
        initial_null = frozenset()
        work = [(0, initial_regs, initial_nonnull, initial_null, None, None, 0, frozenset())]
        reached = set()
        returns = []
        steps = 0
        while work:
            pc, regs, nonnull, is_null, pending, exc, calls, history = work.pop()
            steps += 1
            if steps > 2048 or pc in history or not 0 <= pc < len(code):
                raise ValueError('Cyclic or out-of-bounds removal helper control flow')
            history = history | {pc}
            reached.add(pc)
            row = code[pc]
            if exc is not None and not row.startswith('move-exception '):
                raise ValueError('Helper catch block must consume exception')
            if pending is not None and not row.startswith('move-result'):
                if pending[1] in ('ATTACHED', 'TOKEN', 'PARENT'):
                    raise ValueError('Helper discards view state query result')
                pending = None

            def read(name):
                slot = physical(name)
                if slot not in regs:
                    raise ValueError('Helper reads uninitialized register: ' + name)
                return regs[slot]

            if match := re.fullmatch(r'const-string(?:/jumbo)? ([vp]\d+), "(?:\\.|[^"\\])*"', row):
                regs = {**regs, physical(match[1]): 'STR'}
            elif match := re.fullmatch(r'const(?:/4|/16|/high16)? ([vp]\d+), (-?(?:0x[0-9a-fA-F]+|\d+))', row):
                val = int(match[2], 0)
                regs = {**regs, physical(match[1]): 'ZERO' if val == 0 else 'INT'}
            elif match := re.fullmatch(r'move(?:-object)?(?:/from16|/16)? ([vp]\d+), ([vp]\d+)', row):
                regs = {**regs, physical(match[1]): read(match[2])}
            elif match := re.fullmatch(r'move-result(-object)? ([vp]\d+)', row):
                if pending is None or bool(match[1]) != (pending[0] == 'object'):
                    raise ValueError('Helper malformed move-result: ' + row)
                regs = {**regs, physical(match[2]): pending[1]}
                pending = None
            elif match := re.fullmatch(r'move-exception ([vp]\d+)', row):
                if exc is None:
                    raise ValueError('Helper unexpected move-exception')
                regs = {**regs, physical(match[1]): exc}
                exc = None
            elif match := re.fullmatch(r'new-instance ([vp]\d+), Ljava/lang/StringBuilder;', row):
                regs = {**regs, physical(match[1]): 'BUILDER'}
            elif match := re.fullmatch(r'goto(?:/16|/32)? (:\S+)', row):
                if match[1] not in labels:
                    raise ValueError('Undefined helper goto target: ' + match[1])
                work.append((labels[match[1]], regs, nonnull, is_null, pending, exc, calls, history))
                continue
            elif match := re.fullmatch(r'if-(eqz|nez) ([vp]\d+), (:\S+)', row):
                if match[3] not in labels:
                    raise ValueError('Undefined helper branch target: ' + match[3])
                target = labels[match[3]]
                sym = read(match[2])
                known_zero = sym == 'ZERO' or sym in is_null
                known_nonzero = sym in ('STR', 'BUILDER', 'EXCEPTION') or sym in nonnull
                take_on_zero = match[1] == 'eqz'
                if known_zero:
                    dest = target if take_on_zero else pc + 1
                    work.append((dest, regs, nonnull, is_null, pending, exc, calls, history))
                elif known_nonzero:
                    dest = pc + 1 if take_on_zero else target
                    work.append((dest, regs, nonnull, is_null, pending, exc, calls, history))
                elif sym in ('WM', 'VIEW', 'ATTACHED', 'TOKEN', 'PARENT'):
                    zero_dest = target if take_on_zero else pc + 1
                    nonzero_dest = pc + 1 if take_on_zero else target
                    work.append((zero_dest, regs, nonnull, is_null | {sym}, pending, exc, calls, history))
                    work.append((nonzero_dest, regs, nonnull | {sym}, is_null, pending, exc, calls, history))
                else:
                    raise ValueError('Unsupported helper branch value: ' + row)
                continue
            elif match := re.fullmatch(r'invoke-(interface|virtual|direct|static)(/range)? \{([^}]*)\}, (\S+)', row):
                kind, is_range, raw_args, member = match.groups()
                indices = call_args(raw_args, is_range)
                if any(idx not in regs for idx in indices):
                    raise ValueError('Helper call reads uninitialized register: ' + row)
                args = [regs[idx] for idx in indices]
                if member == REMOVE and kind == 'interface':
                    if args != ['WM', 'VIEW'] or 'WM' in is_null or 'VIEW' in is_null or calls != 0:
                        raise ValueError('Helper removeViewImmediate arguments/multiplicity invalid')
                    if not active_only:
                        for b_idx, e_idx, h_idx, c_kind in resolved_catches:
                            if b_idx <= pc < e_idx and c_kind in (
                                    'all', 'Ljava/lang/Exception;', 'Ljava/lang/RuntimeException;',
                                    'Ljava/lang/IllegalArgumentException;', 'Ljava/lang/Throwable;'):
                                work.append((h_idx, regs, nonnull, is_null, None, 'EXCEPTION', calls + 1, history))
                    calls += 1
                elif member == 'Landroid/view/View;->isAttachedToWindow()Z' and kind == 'virtual':
                    if args != ['VIEW'] or 'VIEW' in is_null:
                        raise ValueError('Invalid helper isAttachedToWindow receiver')
                    pending = ('scalar', 'ATTACHED')
                elif member == 'Landroid/view/View;->getWindowToken()Landroid/os/IBinder;' and kind == 'virtual':
                    if args != ['VIEW'] or 'VIEW' in is_null:
                        raise ValueError('Invalid helper getWindowToken receiver')
                    pending = ('object', 'TOKEN')
                elif member == 'Landroid/view/View;->getParent()Landroid/view/ViewParent;' and kind == 'virtual':
                    if args != ['VIEW'] or 'VIEW' in is_null:
                        raise ValueError('Invalid helper getParent receiver')
                    pending = ('object', 'PARENT')
                elif HELPER_LOG.fullmatch(member) and kind == 'static':
                    pending = ('scalar', 'INT')
                elif member in ('Ljava/lang/StringBuilder;-><init>()V',
                                'Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V') and kind == 'direct':
                    if not args or args[0] != 'BUILDER':
                        raise ValueError('Invalid helper StringBuilder constructor')
                elif re.fullmatch(r'Ljava/lang/StringBuilder;->append\([^)]+\)Ljava/lang/StringBuilder;', member) and kind == 'virtual':
                    if len(args) != 2 or args[0] != 'BUILDER':
                        raise ValueError('Invalid helper StringBuilder append')
                    pending = ('object', 'BUILDER')
                elif member == 'Ljava/lang/StringBuilder;->toString()Ljava/lang/String;' and kind == 'virtual':
                    if args != ['BUILDER']:
                        raise ValueError('Invalid helper StringBuilder toString')
                    pending = ('object', 'STR')
                elif member in ('Ljava/lang/Throwable;->getMessage()Ljava/lang/String;',
                                'Ljava/lang/Object;->toString()Ljava/lang/String;') and kind == 'virtual':
                    if len(args) != 1:
                        raise ValueError('Invalid helper formatting call')
                    pending = ('object', 'STR')
                else:
                    raise ValueError('Unsupported invocation in removal helper: ' + member)
            elif row == 'return-void':
                returns.append(calls)
                continue
            elif match := re.fullmatch(r'throw ([vp]\d+)', row):
                if active_only or read(match[1]) != 'EXCEPTION':
                    raise ValueError('Unexpected throw in removal helper')
                continue
            else:
                raise ValueError('Unsupported instruction in removal helper: ' + row)
            work.append((pc + 1, regs, nonnull, is_null, pending, exc, calls, history))
        if not active_only and reached != set(range(len(code))):
            raise ValueError('Unreachable or dead instructions in removal helper')
        return returns

    active_returns = explore(True)
    if not active_returns or any(count != 1 for count in active_returns):
        raise ValueError('Removal helper does not unconditionally delegate valid view to removeViewImmediate')
    explore(False)


def one(items, what):
    items = list(items)
    if len(items) != 1:
        raise ValueError(f'{what}: expected one, got {len(items)}')
    return items[0]


def instructions(text):
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith(('.', ':', '#'))]


def require_dead_scratch(body, loop, scratch):
    """Reject any normal or exception edge reading scratch before an overwrite.

    This deliberately supports a small instruction/control-flow subset. Unknown
    control flow is refused, rather than assuming the current loop shape.
    """
    declaration = one(re.finditer(r'(?m)^\s*\.(locals|registers) (\d+)\s*$', body), 'register declaration')
    if re.search(r'\bstatic\b', body.splitlines()[0]):
        raise ValueError('Sidebar cleanup must be an instance method')
    # The verified descriptor is (Ljava/util/List;)V: p0=this, p1=list.
    parameter_words = 2
    local_count = int(declaration[2]) - (parameter_words if declaration[1] == 'registers' else 0)
    total_count = local_count + parameter_words
    if local_count < 0 or total_count > 65535:
        raise ValueError('Invalid cleanup register frame')

    def physical(register):
        number = int(register[1:])
        if register[0] == 'p':
            if number >= parameter_words:
                raise ValueError('Parameter register outside cleanup frame: ' + register)
            number += local_count
        elif number >= total_count:
            raise ValueError('Local register outside cleanup frame: ' + register)
        return number

    if int(scratch[1:]) >= local_count:
        raise ValueError('Scratch aliases a parameter')
    code, labels, catches = [], {}, []
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith(':'):
            labels[line] = len(code)
        elif line.startswith('.catch'):
            match = re.fullmatch(r'\.catch(?:all| L[^;]+;) \{(:\w+) \.\. (:\w+)\} (:\w+)', line)
            if not match:
                raise ValueError('Unknown exception range')
            catches.append(match.groups())
        elif line and not line.startswith(('.', '#')):
            code.append(line)
    pending = [labels[loop]]
    visited = set()
    while pending:
        index = pending.pop()
        if index in visited:
            continue
        if not 0 <= index < len(code):
            raise ValueError('Scratch analysis reached invalid code boundary')
        visited.add(index)
        line = re.sub(r'"(?:\\.|[^"\\])*"', '""', code[index]).split('#', 1)[0].strip()
        opcode = line.split()[0]
        if any(word in opcode for word in ('wide', 'double', 'long')):
            raise ValueError('Unsupported wide scratch-flow instruction: ' + code[index])
        registers = [f'v{physical(register)}' for register in re.findall(r'(?<![\w/$])\b[vp]\d+\b', line)]
        interval = re.search(r'\{([vp]\d+)\s*\.\.\s*([vp]\d+)\}', line)
        if interval:
            if not opcode.endswith('/range'):
                raise ValueError('Register interval requires a range instruction')
            start, end = physical(interval[1]), physical(interval[2])
            if start > end:
                raise ValueError('Reversed physical register interval')
            registers = [f'v{number}' for number in range(start, end + 1)]
        elif '..' in line or (opcode.endswith('/range') and '{}' not in line):
            raise ValueError('Unsupported register interval syntax')
        writes_first = bool(re.fullmatch(
            r'move(?:-object)?(?:/from16|/16)?|move-result(?:-object)?|move-exception|'
            r'const(?:/4|/16|/high16)?|const-string(?:/jumbo)?|const-class|'
            r'[is]get(?:-object|-boolean|-byte|-char|-short)?|'
            r'new-instance|new-array|array-length|instance-of', opcode))
        killed = writes_first and registers and registers[0] == scratch
        reads = registers[1:] if writes_first else registers
        if scratch in reads:
            raise ValueError('Scratch read before overwrite at loop successor: ' + code[index])
        for begin, end, handler in catches:
            if labels[begin] <= index < labels[end]:
                pending.append(labels[handler])
        if killed:
            continue
        if opcode in ('return', 'return-object', 'return-void', 'throw'):
            continue
        if opcode in ('goto', 'goto/16', 'goto/32'):
            pending.append(labels[line.split()[-1]])
            continue
        if re.fullmatch(r'if-(?:eq|ne|lt|ge|gt|le)z?', opcode):
            pending.append(labels[line.rsplit(', ', 1)[1]])
        elif not (writes_first or re.fullmatch(r'invoke-(?:virtual|super|direct|static|interface)(?:/range)?|[isa]put(?:-object|-boolean|-byte|-char|-short)?', opcode)
                  or opcode in ('check-cast', 'nop')):
            raise ValueError('Unsupported scratch-flow instruction: ' + code[index])
        pending.append(index + 1)


def transform(text, decoded=None):
    method = one((m for m in METHOD.finditer(text) if ANCHOR in m.group()), 'sidebar cleanup method')
    body = method.group()
    if not re.search(r'\(Ljava/util/List;\)V$', body.splitlines()[0]):
        raise ValueError('Sidebar cleanup descriptor changed')
    for token in ('Ljava/util/List;->iterator()', 'Ljava/util/Iterator;->hasNext()',
                  'Ljava/util/Iterator;->next()', 'Ljava/util/List;->clear()V',
                  'Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I'):
        if token not in body:
            raise ValueError('Sidebar cleanup contract missing: ' + token)
    remove = one(REMOVE_CALL.finditer(body), 'remove call')
    if remove[1] is not None:
        manager, view = remove[1], remove[2]
    else:
        manager, view, helper_class, helper_method = remove[3], remove[4], remove[5], remove[6]
        verify_remove_helper(helper_class, helper_method, text, decoded)
    if manager == view:
        raise ValueError('Manager/view registers alias')
    load = one(re.finditer(r'(?m)^    iget-object ' + manager + r', p0, L[^;]+;->[^:]+:Landroid/view/WindowManager;$', body[:remove.start()]), 'manager load')
    if instructions(body[load.end():remove.start()]):
        raise ValueError('Unexpected instructions between manager load and removal')
    cast = one(re.finditer(r'(?m)^    check-cast ' + view + r', Landroid/view/View;$', body[:load.start()]), 'view cast')
    loop_match = one(re.finditer(r'(?m)^((?:    :\w+\n)+)    invoke-interface \{v\d+\}, Ljava/util/Iterator;->hasNext\(\)Z$', body), 'loop head')
    loop_aliases = re.findall(r':\w+', loop_match[1])
    loop = loop_aliases[-1]
    require_dead_scratch(body, loop, manager)
    middle = body[cast.end():load.start()]
    guard = [f'if-eqz {view}, :sidebar_registered_remove',
             f'invoke-static {{}}, {GET}', f'move-result-object {manager}',
             f'invoke-virtual {{{manager}}}, {VIEWS}', f'move-result-object {manager}',
             f'invoke-virtual {{{manager}, {view}}}, Ljava/util/ArrayList;->contains(Ljava/lang/Object;)Z',
             f'move-result {manager}', f'if-eqz {manager}, {loop}']
    existing = instructions(middle)
    if GET in body:
        # Apktool renames labels on a real decode; verify control flow, not label names.
        if len(existing) != len(guard):
            raise ValueError('Partial or changed sidebar registry guard')
        first = re.fullmatch(r'if-eqz ' + view + r', (:\w+)', existing[0])
        if not first:
            raise ValueError('Missing original null-view failure route')
        guard[0] = existing[0]
        branch = re.fullmatch(r'if-eqz ' + manager + r', (:\w+)', existing[-1])
        if not branch or branch[1] not in loop_aliases:
            raise ValueError('Unregistered-view branch no longer reaches loop head')
        guard[-1] = existing[-1]
        if existing != guard or not re.search(re.escape(first[1]) + r'\s*$', middle):
            raise ValueError('Sidebar guard control flow changed')
        return text, {'state': 'already_patched', 'method': body.splitlines()[0]}
    if existing:
        raise ValueError('Unexpected operations between cast and manager load')
    if ':sidebar_registered_remove' in body:
        raise ValueError('Guard label collision')
    # manager is overwritten by the following original iget; no new locals or
    # parameter/register relocation. A null list element keeps its original error.
    code = ''.join('    ' + line + '\n\n' for line in guard)
    code += '    :sidebar_registered_remove\n'
    updated = body[:load.start()] + code + body[load.start():]
    return text[:method.start()] + updated + text[method.end():], {
        'state': 'patched', 'method': body.splitlines()[0],
        'view_register': view, 'scratch_overwritten_by_original_load': manager,
        'original_loop': loop, 'original_removal': remove.group().strip()}


def _find_rg():
    runtime_root = os.environ.get('OP13_RUNTIME_ROOT')
    if runtime_root:
        candidate = Path(runtime_root) / 'tools' / 'bin' / ('rg.exe' if os.name == 'nt' else 'rg')
        if candidate.is_file():
            return str(candidate)
    return shutil.which('rg')


def patch(session, report):
    session, report = Path(session), Path(report)
    decoded = session / 'decoded'
    smali_dirs = sorted(
        entry.path
        for entry in os.scandir(decoded)
        if entry.name.startswith('smali') and entry.is_dir(follow_symlinks=False)
    )
    candidates = []
    rg = _find_rg()
    used_rg = False
    if rg and smali_dirs:
        proc = subprocess.run(
            [rg, '-l', '--fixed-strings', '--no-ignore', '--hidden', '-g', '*.smali', '--', ANCHOR, *smali_dirs],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
        )
        if proc.returncode in (0, 1):
            used_rg = True
            for raw_line in sorted(line for line in proc.stdout.splitlines() if line):
                path = Path(raw_line)
                text = path.read_text(encoding='utf-8')
                if ANCHOR in text:
                    candidates.append((path, text))
    if not used_rg and smali_dirs:
        anchor_bytes = ANCHOR.encode('utf-8')
        stack = list(reversed(smali_dirs))
        while stack:
            current = stack.pop()
            sub_dirs = []
            for entry in os.scandir(current):
                if entry.is_dir(follow_symlinks=False):
                    sub_dirs.append(entry.path)
                elif entry.name.endswith('.smali') and entry.is_file(follow_symlinks=False):
                    with open(entry.path, 'rb') as stream:
                        raw = stream.read()
                    if anchor_bytes in raw:
                        candidates.append((Path(entry.path), raw.decode('utf-8')))
            sub_dirs.sort(reverse=True)
            stack.extend(sub_dirs)
        candidates.sort(key=lambda item: item[0])
    path, before = one(candidates, 'sidebar owner')
    after, result = transform(before, decoded)
    entry_root = path.relative_to(decoded).parts[0]
    if not re.fullmatch(r'smali(?:_classes(?:[2-9]|[1-9]\d+))?', entry_root):
        raise ValueError('Unrecognized DEX root: ' + entry_root)
    entry = 'classes.dex' if entry_root == 'smali' else entry_root[6:] + '.dex'
    result.update(path=str(path.relative_to(decoded)), entry=entry)
    report.mkdir(parents=True, exist_ok=True)
    if after != before:
        path.write_text(after, encoding='utf-8', newline='\n')
        entries = session / 'changed.entries'
        previous = set(entries.read_text().splitlines()) if entries.exists() else set()
        entries.write_text('\n'.join(sorted(previous | {entry})) + '\n', encoding='utf-8', newline='\n')
        (report / 'sidebar.diff').write_text(''.join(difflib.unified_diff(
            before.splitlines(True), after.splitlines(True), fromfile=result['path'], tofile=result['path'])), encoding='utf-8', newline='\n')
    (report / 'patch.json').write_text(json.dumps(result, indent=2), encoding='utf-8', newline='\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('session', type=Path)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(patch(args.session, args.report), indent=2))
    except (OSError, ValueError) as error:
        print('Sidebar patch: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
