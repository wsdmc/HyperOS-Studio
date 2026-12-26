"""Prove the complete optional NFC MiTouch business flow with current identities.

Every executable instruction, register, field role, reflective target/argument,
and exception handler in INIT, START, and CANCEL is symbolically verified.
Extra business calls/side effects, dead instructions, or changed parameter/result
paths fail closed before any session file is written.
"""
from pathlib import Path
import importlib.util
import re

REFLECT_INVOKE = 'Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;'


def _checked_rows_and_catches(body, h):
    labels = [row[2] for row in h.semantic_rows(body) if row[2].startswith(':')]
    if len(labels) != len(set(labels)):
        raise RuntimeError('MiTouch full business flow duplicate labels')
    return h.canonical_code(body)


def _parse_catches(rows):
    catches = []
    for idx, row in enumerate(rows):
        if row.startswith('.'):
            match = re.fullmatch(r'\.catch Ljava/lang/Exception; \{@i(\d+) \.\. @i(\d+)\} @i(\d+)', row)
            if not match:
                raise RuntimeError('Unknown MiTouch business directive/catch: ' + row)
            start, end, handler = map(int, match.groups())
            if not (0 <= start < end <= len(rows) and 0 <= handler < len(rows)):
                raise RuntimeError('Malformed MiTouch business catch range')
            catches.append((start, end, handler))
    return catches


def _register_helper(layout):
    def physical(name):
        match = re.fullmatch(r'([vp])(\d+)', name.strip())
        if not match:
            raise RuntimeError('Unknown MiTouch business register: ' + name)
        offset = int(match[2])
        if match[1] == 'p':
            if offset >= layout['parameter_words']:
                raise RuntimeError('MiTouch business flow parameter alias changed')
            offset += layout['locals']
        elif offset >= layout['total']:
            raise RuntimeError('MiTouch business flow register frame changed')
        return offset

    def operands(raw, is_range):
        if is_range:
            match = re.fullmatch(r'([vp]\d+) \.\. ([vp]\d+)', raw.strip())
            if not match:
                raise RuntimeError('Invalid MiTouch invoke range')
            start, end = physical(match[1]), physical(match[2])
            if end < start or end - start > 5:
                raise RuntimeError('Invalid MiTouch invoke extent')
            return list(range(start, end + 1))
        if not raw.strip():
            return []
        result = [physical(part) for part in raw.split(',')]
        if len(result) > 5 or any(val > 15 for val in result):
            raise RuntimeError('Invalid MiTouch invoke encoding')
        return result

    return physical, operands


def validate(text, methods, getter, h, is_guarded, classes):
    spec = importlib.util.spec_from_file_location('interconnect_wrapper_contract', Path(__file__).with_name('wrapper_contract.py'))
    contracts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(contracts)

    candidates = [
        method for method in h.METHOD.finditer(text)
        if all('"' + marker + '"' in method.group() for marker in contracts.INIT_MARKERS)
    ]
    init = h.one(candidates, 'MiTouch initializer full contract')
    init_header = init.group().splitlines()[0]
    if (not init_header.endswith(contracts.OPERATIONS['init']['descriptor'])
            or re.search(r'\b(?:static|native|abstract)\b', init_header)):
        raise RuntimeError('MiTouch initializer prototype changed')
    class_owner = h.one(re.findall(r'^\.class[^\n]* (L[^;]+;)$', text, re.M), 'MiTouch initializer owner')

    declared_instance_fields = set()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('.field '):
            if ' = ' in stripped:
                continue
            tokens = stripped.split()
            if 'static' not in tokens[1:-1]:
                declared_instance_fields.add(class_owner + '->' + tokens[-1])

    roles = {}

    def bind_role(role, member):
        expected_suffix = contracts.ROLE_SUFFIXES[role]
        if not member.endswith(expected_suffix):
            raise RuntimeError('MiTouch business member descriptor changed: ' + role)
        if role in ('$object', '$start', '$cancel', '$context', '$init'):
            if not member.startswith(class_owner + '->'):
                raise RuntimeError('MiTouch business field/init role points outside adapter')
            if role != '$init' and member not in declared_instance_fields:
                raise RuntimeError('MiTouch adapter field is missing or static: ' + member)
        if role in roles and roles[role] != member:
            raise RuntimeError('MiTouch business member role changed: ' + role)
        if role not in roles and member in roles.values():
            raise RuntimeError('MiTouch business member roles alias')
        roles[role] = member

    bind_role('$init', class_owner + '->' + init_header.split()[-1])

    def validate_init(body):
        layout = h.register_layout(body)
        if layout['parameter_types'] != ['L', 'L'] or layout['parameter_words'] != 2:
            raise RuntimeError('MiTouch initializer frame changed')
        physical, operands = _register_helper(layout)
        rows = _checked_rows_and_catches(body, h)
        catches = _parse_catches(rows)
        if not rows or not catches:
            raise RuntimeError('MiTouch initializer missing body/catch')
        init_regs = {layout['locals']: ('this',), layout['locals'] + 1: ('param_context',)}
        work = [(0, init_regs, {}, None, None, 'try', frozenset(), False, False, frozenset())]
        reached = set()
        seen_try_return = False
        seen_catch_return = False
        steps = 0
        while work:
            pc, regs, heap, pending, exc, phase, stored, ok_logged, err_logged, history = work.pop()
            steps += 1
            if steps > 4096 or pc in history or not 0 <= pc < len(rows):
                raise RuntimeError('MiTouch initializer cyclic/out-of-bounds flow')
            history = history | {pc}
            reached.add(pc)
            row = rows[pc]
            if row.startswith('.catch '):
                work.append((pc + 1, regs, heap, pending, exc, phase, stored, ok_logged, err_logged, history))
                continue
            if exc is not None and not row.startswith('move-exception '):
                raise RuntimeError('MiTouch initializer catch must consume exception')
            if pending is not None and not row.startswith('move-result'):
                if pending[1][0] not in ('builder', 'int'):
                    raise RuntimeError('MiTouch initializer drops reflective result: ' + row)
                pending = None

            def read(name):
                idx = physical(name)
                if idx not in regs:
                    raise RuntimeError('MiTouch initializer reads uninitialized register')
                return regs[idx]

            def read_args(indices):
                if any(idx not in regs for idx in indices):
                    raise RuntimeError('MiTouch initializer call reads uninitialized argument')
                return [regs[idx] for idx in indices]

            def get_array(val, expected_type):
                if not val or val[0] != 'array' or val[1] not in heap or heap[val[1]][0] != expected_type:
                    raise RuntimeError('MiTouch initializer unknown array provenance')
                return heap[val[1]][1]

            def throwing():
                covered = False
                for start, end, handler in catches:
                    if start <= pc < end:
                        covered = True
                        work.append((handler, dict(regs), dict(heap), None, ('exception',),
                                     'catch', stored, ok_logged, err_logged, history))
                if not covered:
                    raise RuntimeError('MiTouch initializer reflective operation lacks Exception catch')

            if match := re.fullmatch(r'const-string ([vp]\d+), "((?:\\.|[^"\\])*)"', row):
                regs = {**regs, physical(match[1]): ('str', match[2])}
            elif match := re.fullmatch(r'const(?:/4|/16|/high16)? ([vp]\d+), (-?(?:0x[0-9a-fA-F]+|\d+))', row):
                regs = {**regs, physical(match[1]): ('int', int(match[2], 0))}
            elif match := re.fullmatch(r'const-class ([vp]\d+), (L[^;]+;)', row):
                regs = {**regs, physical(match[1]): ('class', match[2])}
            elif match := re.fullmatch(r'sget-object ([vp]\d+), Ljava/lang/Integer;->TYPE:Ljava/lang/Class;', row):
                regs = {**regs, physical(match[1]): ('class', 'I')}
            elif match := re.fullmatch(r'move-object(?:/from16|/16)? ([vp]\d+), ([vp]\d+)', row):
                regs = {**regs, physical(match[1]): read(match[2])}
            elif match := re.fullmatch(r'move-result(-object)? ([vp]\d+)', row):
                if pending is None or bool(match[1]) != (pending[0] == 'object'):
                    raise RuntimeError('MiTouch initializer malformed move-result')
                regs = {**regs, physical(match[2]): pending[1]}
                pending = None
            elif match := re.fullmatch(r'move-exception ([vp]\d+)', row):
                if exc is None:
                    raise RuntimeError('MiTouch initializer unexpected move-exception')
                regs = {**regs, physical(match[1]): exc}
                exc = None
            elif match := re.fullmatch(r'new-instance ([vp]\d+), Ldalvik/system/PathClassLoader;', row):
                regs = {**regs, physical(match[1]): ('loader_raw', pc)}
            elif match := re.fullmatch(r'new-instance ([vp]\d+), Ljava/lang/StringBuilder;', row):
                if phase != 'catch':
                    raise RuntimeError('MiTouch initializer unexpected StringBuilder')
                regs = {**regs, physical(match[1]): ('builder', '')}
            elif match := re.fullmatch(r'new-array ([vp]\d+), ([vp]\d+), (\[Ljava/lang/(?:Class|Object);)', row):
                size = read(match[2])
                if size[0] != 'int' or not 0 <= size[1] <= 4:
                    raise RuntimeError('MiTouch initializer invalid array size')
                heap = {**heap, pc: (match[3], (('int', 0),) * size[1])}
                regs = {**regs, physical(match[1]): ('array', pc)}
            elif match := re.fullmatch(r'aput-object ([vp]\d+), ([vp]\d+), ([vp]\d+)', row):
                val, arr_ref, pos = read(match[1]), read(match[2]), read(match[3])
                if arr_ref[0] != 'array' or arr_ref[1] not in heap or pos[0] != 'int':
                    raise RuntimeError('MiTouch initializer invalid aput-object')
                arr_kind, items = heap[arr_ref[1]]
                if not 0 <= pos[1] < len(items):
                    raise RuntimeError('MiTouch initializer array index out of bounds')
                updated_items = list(items)
                updated_items[pos[1]] = val
                heap = {**heap, arr_ref[1]: (arr_kind, tuple(updated_items))}
            elif match := re.fullmatch(r'filled-new-array(/range)? \{([^}]*)\}, (\[Ljava/lang/(?:Class|Object);)', row):
                items = tuple(read_args(operands(match[2], match[1])))
                heap = {**heap, pc: (match[3], items)}
                pending = ('object', ('array', pc))
            elif match := re.fullmatch(r'iput-object ([vp]\d+), ([vp]\d+), (\S+)', row):
                val, recv, field = read(match[1]), read(match[2]), match[3]
                if phase != 'try' or recv != ('this',):
                    raise RuntimeError('MiTouch initializer invalid field receiver/phase')
                if val == ('adapter_instance',):
                    role = '$object'
                elif val == ('method', contracts.START_METHOD):
                    role = '$start'
                elif val == ('method', contracts.CANCEL_METHOD):
                    role = '$cancel'
                else:
                    raise RuntimeError('MiTouch initializer unknown stored value: ' + row)
                if role in stored:
                    raise RuntimeError('MiTouch initializer duplicate field store: ' + role)
                bind_role(role, field)
                stored = stored | {role}
            elif match := re.fullmatch(r'goto (\S+)', row):
                dest = re.fullmatch(r'@i(\d+)', match[1])
                if not dest:
                    raise RuntimeError('MiTouch initializer unresolved goto')
                work.append((int(dest[1]), regs, heap, pending, exc, phase, stored, ok_logged, err_logged, history))
                continue
            elif match := re.fullmatch(r'invoke-(static|virtual|direct)(/range)? \{([^}]*)\}, (\S+)', row):
                kind, is_range, raw_args, member = match.groups()
                args = read_args(operands(raw_args, is_range))
                if member == 'Ljava/lang/ClassLoader;->getSystemClassLoader()Ljava/lang/ClassLoader;' and kind == 'static':
                    if args:
                        raise RuntimeError('Unexpected getSystemClassLoader args')
                    pending = ('object', ('sys_loader',))
                elif member == 'Ldalvik/system/PathClassLoader;-><init>(Ljava/lang/String;Ljava/lang/ClassLoader;)V' and kind == 'direct':
                    if (len(args) != 3 or args[0][0] != 'loader_raw'
                            or args[1] != ('str', contracts.NFC_JAR) or args[2] != ('sys_loader',)):
                        raise RuntimeError('MiTouch PathClassLoader arguments changed')
                    raw_tag = args[0]
                    regs = {k: (('nfc_loader',) if v == raw_tag else v) for k, v in regs.items()}
                elif member == 'Ljava/lang/ClassLoader;->loadClass(Ljava/lang/String;)Ljava/lang/Class;' and kind == 'virtual':
                    if args != [('nfc_loader',), ('str', contracts.NFC_ADAPTER)]:
                        raise RuntimeError('MiTouch loadClass target changed')
                    throwing()
                    pending = ('object', ('nfc_class',))
                elif member in ('Ljava/lang/Class;->getDeclaredConstructor([Ljava/lang/Class;)Ljava/lang/reflect/Constructor;',
                                'Ljava/lang/Class;->getConstructor([Ljava/lang/Class;)Ljava/lang/reflect/Constructor;') and kind == 'virtual':
                    if len(args) != 2 or args[0] != ('nfc_class',) or get_array(args[1], '[Ljava/lang/Class;') != (('class', 'Landroid/content/Context;'),):
                        raise RuntimeError('MiTouch constructor signature changed')
                    throwing()
                    pending = ('object', ('nfc_ctor',))
                elif member == 'Ljava/lang/reflect/AccessibleObject;->setAccessible(Z)V' and kind == 'virtual':
                    if (len(args) != 2 or args[1] != ('int', 1)
                            or args[0] not in (('nfc_ctor',), ('method', contracts.START_METHOD), ('method', contracts.CANCEL_METHOD))):
                        raise RuntimeError('MiTouch setAccessible target changed')
                    throwing()
                elif member == 'Ljava/lang/reflect/Constructor;->newInstance([Ljava/lang/Object;)Ljava/lang/Object;' and kind == 'virtual':
                    if len(args) != 2 or args[0] != ('nfc_ctor',) or get_array(args[1], '[Ljava/lang/Object;') != (('param_context',),):
                        raise RuntimeError('MiTouch newInstance arguments changed')
                    throwing()
                    pending = ('object', ('adapter_instance',))
                elif member in ('Ljava/lang/Class;->getDeclaredMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;',
                                'Ljava/lang/Class;->getMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;') and kind == 'virtual':
                    if len(args) != 3 or args[0] != ('nfc_class',):
                        raise RuntimeError('MiTouch getDeclaredMethod receiver changed')
                    sig_types = get_array(args[2], '[Ljava/lang/Class;')
                    if args[1] == ('str', contracts.START_METHOD) and sig_types == (('class', 'I'),):
                        method_tag = contracts.START_METHOD
                    elif args[1] == ('str', contracts.CANCEL_METHOD) and sig_types == ():
                        method_tag = contracts.CANCEL_METHOD
                    else:
                        raise RuntimeError('MiTouch reflected method signature changed')
                    throwing()
                    pending = ('object', ('method', method_tag))
                elif member == 'Ljava/lang/StringBuilder;-><init>()V' and kind == 'direct':
                    if phase != 'catch' or len(args) != 1 or args[0][0] != 'builder':
                        raise RuntimeError('MiTouch initializer invalid StringBuilder.<init>')
                elif member in ('Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;',
                                'Ljava/lang/StringBuilder;->append(Ljava/lang/Object;)Ljava/lang/StringBuilder;') and kind == 'virtual':
                    if phase != 'catch' or len(args) != 2 or args[0][0] != 'builder':
                        raise RuntimeError('MiTouch initializer invalid StringBuilder.append')
                    prefix = args[0][1]
                    if args[1][0] == 'str' and not prefix:
                        prefix = args[1][1]
                    elif args[1] not in (('exception',), ('exc_str',)):
                        raise RuntimeError('MiTouch initializer unknown diagnostic append operand')
                    updated = ('builder', prefix)
                    regs = {k: (updated if v == args[0] else v) for k, v in regs.items()}
                    pending = ('object', updated)
                elif member in ('Ljava/lang/Throwable;->getMessage()Ljava/lang/String;',
                                'Ljava/lang/Object;->toString()Ljava/lang/String;') and kind == 'virtual':
                    if phase != 'catch' or args != [('exception',)]:
                        raise RuntimeError('MiTouch initializer unknown exception formatting')
                    pending = ('object', ('exc_str',))
                elif member == 'Ljava/lang/StringBuilder;->toString()Ljava/lang/String;' and kind == 'virtual':
                    if phase != 'catch' or len(args) != 1 or args[0][0] != 'builder':
                        raise RuntimeError('MiTouch initializer invalid StringBuilder.toString')
                    pending = ('object', ('diag_msg', args[0][1]))
                elif kind == 'static' and member.endswith('(Ljava/lang/String;Ljava/lang/String;)V'):
                    if phase == 'try':
                        if (ok_logged or stored != frozenset({'$object', '$start', '$cancel'})
                                or args != [('str', contracts.TAG), ('str', contracts.OPERATIONS['init']['ok_message'])]):
                            raise RuntimeError('MiTouch initializer success log contract changed')
                        bind_role('$oklog', member)
                        ok_logged = True
                    else:
                        if err_logged or args != [('str', contracts.TAG), ('diag_msg', contracts.OPERATIONS['init']['error_prefix'])]:
                            raise RuntimeError('MiTouch initializer error log contract changed')
                        bind_role('$errorlog', member)
                        err_logged = True
                else:
                    raise RuntimeError('Unknown MiTouch full business flow instruction: ' + row)
            elif row == 'return-void':
                if phase == 'try':
                    if stored != frozenset({'$object', '$start', '$cancel'}) or not ok_logged:
                        raise RuntimeError('MiTouch initializer returns before completing reflection/log')
                    seen_try_return = True
                else:
                    if not err_logged:
                        raise RuntimeError('MiTouch initializer catch returns without logging')
                    seen_catch_return = True
                continue
            else:
                raise RuntimeError('Unknown MiTouch full business flow instruction: ' + row)
            work.append((pc + 1, regs, heap, pending, exc, phase, stored, ok_logged, err_logged, history))
        if reached != set(range(len(rows))) or not (seen_try_return and seen_catch_return):
            raise RuntimeError('MiTouch initializer dead or incomplete business flow')

    def validate_wrapper(verb, body):
        op = contracts.OPERATIONS[verb]
        header = body.splitlines()[0]
        if not header.endswith(op['descriptor']) or re.search(r'\b(?:static|native|abstract)\b', header):
            raise RuntimeError('MiTouch wrapper prototype changed: ' + verb)
        layout = h.register_layout(body)
        if layout['parameter_types'] != ['L'] or layout['parameter_words'] != 1:
            raise RuntimeError('MiTouch wrapper frame changed: ' + verb)
        physical, operands = _register_helper(layout)
        rows = _checked_rows_and_catches(body, h)
        if is_guarded(body, getter, h):
            rows = rows[9:]
            normalized = []
            for row in rows:
                def shift_edge(found):
                    destination = int(found[1])
                    if destination < 9:
                        raise RuntimeError('MiTouch business flow enters guard')
                    return '@i' + str(destination - 9)
                normalized.append(re.sub(r'@i(\d+)', shift_edge, row))
            rows = normalized
        catches = _parse_catches(rows)
        if not rows or not catches:
            raise RuntimeError('MiTouch wrapper missing body/catch: ' + verb)

        init_regs = {layout['locals']: ('this',)}
        # state tuple: (pc, regs, heap, pending, exc, phase, obj_state, init_called, invoked, ok_logged, err_logged, history)
        work = [(0, init_regs, {}, None, None, 'try', 'unknown', False, False, False, False, frozenset())]
        reached = set()
        seen_active_invoke = False
        seen_catch_return = False
        steps = 0
        while work:
            pc, regs, heap, pending, exc, phase, obj_state, init_called, invoked, ok_logged, err_logged, history = work.pop()
            steps += 1
            if steps > 4096 or pc in history or not 0 <= pc < len(rows):
                raise RuntimeError('MiTouch wrapper cyclic/out-of-bounds flow: ' + verb)
            history = history | {pc}
            reached.add(pc)
            row = rows[pc]
            if row.startswith('.catch '):
                work.append((pc + 1, regs, heap, pending, exc, phase, obj_state, init_called, invoked, ok_logged, err_logged, history))
                continue
            if exc is not None and not row.startswith('move-exception '):
                raise RuntimeError('MiTouch wrapper catch must consume exception: ' + verb)
            if pending is not None and not row.startswith('move-result'):
                if pending[1][0] not in ('builder', 'invoke_res'):
                    raise RuntimeError('MiTouch wrapper drops value result: ' + row)
                pending = None

            def read(name):
                idx = physical(name)
                if idx not in regs:
                    raise RuntimeError('MiTouch wrapper reads uninitialized register: ' + verb)
                return regs[idx]

            def read_args(indices):
                if any(idx not in regs for idx in indices):
                    raise RuntimeError('MiTouch wrapper call reads uninitialized argument: ' + verb)
                return [regs[idx] for idx in indices]

            def get_array(val, expected_type):
                if not val or val[0] != 'array' or val[1] not in heap or heap[val[1]][0] != expected_type:
                    raise RuntimeError('MiTouch wrapper unknown array provenance: ' + verb)
                return heap[val[1]][1]

            def throwing(new_invoked=invoked):
                covered = False
                for start, end, handler in catches:
                    if start <= pc < end:
                        covered = True
                        work.append((handler, dict(regs), dict(heap), None, ('exception',),
                                     'catch', obj_state, init_called, new_invoked, ok_logged, err_logged, history))
                if not covered:
                    raise RuntimeError('MiTouch wrapper reflective call lacks Exception catch: ' + verb)

            if match := re.fullmatch(r'const-string ([vp]\d+), "((?:\\.|[^"\\])*)"', row):
                regs = {**regs, physical(match[1]): ('str', match[2])}
            elif match := re.fullmatch(r'const(?:/4|/16|/high16)? ([vp]\d+), (-?(?:0x[0-9a-fA-F]+|\d+))', row):
                regs = {**regs, physical(match[1]): ('int', int(match[2], 0))}
            elif match := re.fullmatch(r'move-object(?:/from16|/16)? ([vp]\d+), ([vp]\d+)', row):
                regs = {**regs, physical(match[1]): read(match[2])}
            elif match := re.fullmatch(r'move-result(-object)? ([vp]\d+)', row):
                if pending is None or bool(match[1]) != (pending[0] == 'object'):
                    raise RuntimeError('MiTouch wrapper malformed move-result: ' + verb)
                regs = {**regs, physical(match[2]): pending[1]}
                pending = None
            elif match := re.fullmatch(r'move-exception ([vp]\d+)', row):
                if exc is None:
                    raise RuntimeError('MiTouch wrapper unexpected move-exception: ' + verb)
                regs = {**regs, physical(match[1]): exc}
                exc = None
            elif match := re.fullmatch(r'iget-object ([vp]\d+), ([vp]\d+), (\S+)', row):
                if phase != 'try' or read(match[2]) != ('this',):
                    raise RuntimeError('MiTouch wrapper invalid field read receiver/phase: ' + row)
                dest_slot = physical(match[1])
                field = match[3]
                if field == roles['$object']:
                    if obj_state == 'unknown':
                        val = ('sym_object',)
                    elif obj_state in ('nonnull', 'post_init'):
                        val = ('adapter_nonnull',)
                    else:
                        raise RuntimeError('MiTouch wrapper reloads null adapter without init: ' + verb)
                elif field == roles[op['method_role']]:
                    if obj_state not in ('nonnull', 'post_init'):
                        raise RuntimeError('MiTouch wrapper loads method before checking/initializing adapter: ' + verb)
                    val = ('sym_method', op['method_role'])
                elif field.endswith(':Landroid/content/Context;'):
                    if not op['allow_lazy_init'] or obj_state != 'null' or init_called:
                        raise RuntimeError('MiTouch wrapper unexpected Context field load: ' + verb)
                    bind_role('$context', field)
                    val = ('field_context',)
                else:
                    raise RuntimeError('Unknown MiTouch wrapper field read: ' + row)
                regs = {**regs, dest_slot: val}
            elif match := re.fullmatch(r'if-(eqz|nez) ([vp]\d+), @i(\d+)', row):
                slot = physical(match[2])
                sym = read(match[2])
                target = int(match[3])
                take_on_null = match[1] == 'eqz'
                null_dest = target if take_on_null else pc + 1
                nonnull_dest = pc + 1 if take_on_null else target
                if sym == ('sym_object',) and obj_state == 'unknown':
                    regs_null = {k: (('null',) if v == ('sym_object',) else v) for k, v in regs.items()}
                    regs_nonnull = {k: (('adapter_nonnull',) if v == ('sym_object',) else v) for k, v in regs.items()}
                    work.append((null_dest, regs_null, dict(heap), pending, exc, phase,
                                 'null', init_called, invoked, ok_logged, err_logged, history))
                    work.append((nonnull_dest, regs_nonnull, dict(heap), pending, exc, phase,
                                 'nonnull', init_called, invoked, ok_logged, err_logged, history))
                elif sym == ('sym_method', op['method_role']):
                    regs_null = {k: (('null',) if v == sym else v) for k, v in regs.items()}
                    regs_nonnull = {k: (('method_nonnull', op['method_role']) if v == sym else v) for k, v in regs.items()}
                    work.append((null_dest, regs_null, dict(heap), pending, exc, phase,
                                 obj_state, init_called, invoked, ok_logged, err_logged, history))
                    work.append((nonnull_dest, regs_nonnull, dict(heap), pending, exc, phase,
                                 obj_state, init_called, invoked, ok_logged, err_logged, history))
                else:
                    raise RuntimeError('Unknown MiTouch wrapper branch condition: ' + row)
                continue
            elif match := re.fullmatch(r'goto @i(\d+)', row):
                work.append((int(match[1]), regs, heap, pending, exc, phase,
                             obj_state, init_called, invoked, ok_logged, err_logged, history))
                continue
            elif match := re.fullmatch(r'new-instance ([vp]\d+), Ljava/lang/StringBuilder;', row):
                if phase != 'catch':
                    raise RuntimeError('MiTouch wrapper unexpected StringBuilder: ' + verb)
                regs = {**regs, physical(match[1]): ('builder', '')}
            elif match := re.fullmatch(r'new-array ([vp]\d+), ([vp]\d+), (\[Ljava/lang/Object;)', row):
                size = read(match[2])
                if size[0] != 'int' or not 0 <= size[1] <= 4:
                    raise RuntimeError('MiTouch wrapper invalid array size: ' + verb)
                heap = {**heap, pc: (match[3], (('int', 0),) * size[1])}
                regs = {**regs, physical(match[1]): ('array', pc)}
            elif match := re.fullmatch(r'aput-object ([vp]\d+), ([vp]\d+), ([vp]\d+)', row):
                val, arr_ref, pos = read(match[1]), read(match[2]), read(match[3])
                if arr_ref[0] != 'array' or arr_ref[1] not in heap or pos[0] != 'int':
                    raise RuntimeError('MiTouch wrapper invalid aput-object: ' + verb)
                arr_kind, items = heap[arr_ref[1]]
                if not 0 <= pos[1] < len(items):
                    raise RuntimeError('MiTouch wrapper array index out of bounds: ' + verb)
                updated_items = list(items)
                updated_items[pos[1]] = val
                heap = {**heap, arr_ref[1]: (arr_kind, tuple(updated_items))}
            elif match := re.fullmatch(r'filled-new-array(/range)? \{([^}]*)\}, (\[Ljava/lang/Object;)', row):
                items = tuple(read_args(operands(match[2], match[1])))
                heap = {**heap, pc: (match[3], items)}
                pending = ('object', ('array', pc))
            elif match := re.fullmatch(r'invoke-(static|virtual|direct)(/range)? \{([^}]*)\}, (\S+)', row):
                kind, is_range, raw_args, member = match.groups()
                args = read_args(operands(raw_args, is_range))
                if member == roles['$init'] and kind == 'direct':
                    if (phase != 'try' or not op['allow_lazy_init'] or obj_state != 'null'
                            or init_called or args != [('this',), ('field_context',)]):
                        raise RuntimeError('MiTouch wrapper lazy init call invalid: ' + verb)
                    init_called = True
                    obj_state = 'post_init'
                elif member == 'Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;' and kind == 'static':
                    if len(args) != 1 or args[0][0] != 'int':
                        raise RuntimeError('MiTouch wrapper Integer.valueOf argument invalid')
                    pending = ('object', ('boxed_int', args[0][1]))
                elif member == REFLECT_INVOKE and kind == 'virtual':
                    if (phase != 'try' or invoked or len(args) != 3
                            or args[0] != ('method_nonnull', op['method_role'])
                            or args[1] != ('adapter_nonnull',)
                            or get_array(args[2], '[Ljava/lang/Object;') != op['reflective_args']):
                        raise RuntimeError('MiTouch wrapper reflective invoke contract changed: ' + verb)
                    throwing(new_invoked=True)
                    invoked = True
                    pending = ('object', ('invoke_res',))
                elif member == 'Ljava/lang/StringBuilder;-><init>()V' and kind == 'direct':
                    if phase != 'catch' or len(args) != 1 or args[0][0] != 'builder':
                        raise RuntimeError('MiTouch wrapper invalid StringBuilder.<init>')
                elif member in ('Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;',
                                'Ljava/lang/StringBuilder;->append(Ljava/lang/Object;)Ljava/lang/StringBuilder;') and kind == 'virtual':
                    if phase != 'catch' or len(args) != 2 or args[0][0] != 'builder':
                        raise RuntimeError('MiTouch wrapper invalid StringBuilder.append')
                    prefix = args[0][1]
                    if args[1][0] == 'str' and not prefix:
                        prefix = args[1][1]
                    elif args[1] not in (('exception',), ('exc_str',)):
                        raise RuntimeError('MiTouch wrapper unknown diagnostic append operand')
                    updated = ('builder', prefix)
                    regs = {k: (updated if v == args[0] else v) for k, v in regs.items()}
                    pending = ('object', updated)
                elif member in ('Ljava/lang/Throwable;->getMessage()Ljava/lang/String;',
                                'Ljava/lang/Object;->toString()Ljava/lang/String;') and kind == 'virtual':
                    if phase != 'catch' or args != [('exception',)]:
                        raise RuntimeError('MiTouch wrapper unknown exception formatting')
                    pending = ('object', ('exc_str',))
                elif member == 'Ljava/lang/StringBuilder;->toString()Ljava/lang/String;' and kind == 'virtual':
                    if phase != 'catch' or len(args) != 1 or args[0][0] != 'builder':
                        raise RuntimeError('MiTouch wrapper invalid StringBuilder.toString')
                    pending = ('object', ('diag_msg', args[0][1]))
                elif kind == 'static' and member == roles['$oklog']:
                    if (phase != 'try' or not invoked or ok_logged
                            or args != [('str', contracts.TAG), ('str', op['ok_message'])]):
                        raise RuntimeError('MiTouch wrapper success log contract changed: ' + verb)
                    ok_logged = True
                elif kind == 'static' and member == roles['$errorlog']:
                    if phase != 'catch' or err_logged or args != [('str', contracts.TAG), ('diag_msg', op['error_prefix'])]:
                        raise RuntimeError('MiTouch wrapper error log contract changed: ' + verb)
                    err_logged = True
                else:
                    raise RuntimeError('Unknown MiTouch full business flow instruction: ' + row)
            elif row == 'return-void':
                if phase == 'try':
                    if invoked != ok_logged:
                        raise RuntimeError('MiTouch wrapper inconsistent invoke/log return: ' + verb)
                    if not invoked and obj_state == 'null' and not op['allow_null_object_noop']:
                        raise RuntimeError('MiTouch wrapper skips required initialization on null adapter: ' + verb)
                    if not invoked and obj_state == 'unknown':
                        raise RuntimeError('MiTouch wrapper returns unconditionally without checking adapter: ' + verb)
                    if invoked and ok_logged:
                        seen_active_invoke = True
                else:
                    if not err_logged:
                        raise RuntimeError('MiTouch wrapper catch returns without logging: ' + verb)
                    seen_catch_return = True
                continue
            else:
                raise RuntimeError('Unknown MiTouch full business flow instruction: ' + row)
            work.append((pc + 1, regs, heap, pending, exc, phase,
                         obj_state, init_called, invoked, ok_logged, err_logged, history))
        if reached != set(range(len(rows))) or not (seen_active_invoke and seen_catch_return):
            raise RuntimeError('MiTouch wrapper dead or incomplete business flow: ' + verb)

    validate_init(init.group())
    for verb in ('start', 'cancel'):
        validate_wrapper(verb, methods[verb].group())
    required_roles = {'$object', '$start', '$cancel', '$context', '$init', '$oklog', '$errorlog'}
    if not required_roles.issubset(roles):
        raise RuntimeError('MiTouch business roles incomplete')

    spec = importlib.util.spec_from_file_location('interconnect_logger_flow', Path(__file__).with_name('logger_flow.py'))
    logger = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(logger)
    return logger.validate({role: roles[role] for role in ('$oklog', '$errorlog')}, classes, h)
