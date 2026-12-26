"""Validate the diagnostic logger call/runnable graph dynamically from call sites.

Starting from the current ($oklog, $errorlog) entry points, every transitively
reachable app/facade/SDK logger method, class initializer, Handler/Executor
Runnable, field declaration/access, and reflective Facade threshold lookup is
verified against the declarative diagnostic contract without hardcoded R8 names.
"""
from pathlib import Path
import json
import re

REGISTER = re.compile(r'(?<![\w$/;>:])([vp]\d+)(?![\w/:;])')
DECLARATION_FLAGS = {
    'class': {'public', 'final', 'interface', 'abstract', 'synthetic', 'annotation', 'enum'},
    'method': {'public', 'private', 'protected', 'static', 'final', 'synchronized', 'bridge',
               'varargs', 'native', 'abstract', 'strictfp', 'synthetic', 'constructor', 'declared-synchronized'},
    'field': {'public', 'private', 'protected', 'static', 'final', 'volatile', 'transient', 'synthetic', 'enum'},
}


def declaration_flags(line, kind):
    """Exact semantic declaration flags; token ordering is immaterial."""
    pieces = line.strip().split()
    if len(pieces) < 2 or pieces[0] != '.' + kind:
        raise RuntimeError('MiTouch logger invalid ' + kind + ' declaration')
    flags = pieces[1:-1]
    if len(flags) != len(set(flags)) or any(flag not in DECLARATION_FLAGS[kind] for flag in flags):
        raise RuntimeError('MiTouch logger unknown/duplicate ' + kind + ' declaration flags')
    if kind == 'method' and {'native', 'abstract'} & set(flags):
        raise RuntimeError('MiTouch logger diagnostic method must have executable code')
    return sorted(flags)


def _interface_method_flags(line):
    pieces = line.strip().split()
    if len(pieces) < 2 or pieces[0] != '.method':
        raise RuntimeError('MiTouch logger invalid interface method declaration')
    flags = pieces[1:-1]
    if len(flags) != len(set(flags)) or any(flag not in DECLARATION_FLAGS['method'] for flag in flags):
        raise RuntimeError('MiTouch logger unknown/duplicate interface method flags')
    if 'native' in flags or 'static' in flags or 'abstract' not in flags:
        raise RuntimeError('MiTouch logger SDK boundary interface method must be abstract')
    return sorted(flags)


def normalized_rows(body, h):
    """Normalize encoding aliases, preserving all executable and catch edges."""
    layout = h.register_layout(body)

    def physical(name):
        number = int(name[1:])
        if name[0] == 'p':
            if number >= layout['parameter_words']:
                raise RuntimeError('MiTouch logger invalid parameter alias')
            number += layout['locals']
        if number >= layout['total']:
            raise RuntimeError('MiTouch logger register outside method frame')
        return number

    labels = []
    in_payload = False
    for _, _, s_row in h.semantic_rows(body):
        if s_row.startswith(('.packed-switch ', '.sparse-switch ', '.array-data ')):
            in_payload = True
        elif s_row.startswith(('.end packed-switch', '.end sparse-switch', '.end array-data')):
            in_payload = False
        elif not in_payload and s_row.startswith(':'):
            labels.append(s_row)
    if len(labels) != len(set(labels)):
        raise RuntimeError('MiTouch logger duplicate label')
    rows = []
    for row in h.canonical_code(body):
        code = re.sub(r'"(?:\\.|[^"\\])*"', '', row)
        if re.search(r'(?<![\w/;]):[\w.$-]+', code):
            # All branch/catch labels must have resolved canonical destinations.
            raise RuntimeError('MiTouch logger undefined branch/catch edge')
        invoke = re.fullmatch(r'(invoke-[\w-]+|filled-new-array)(/range)? \{([^}]*)\}, (.+)', row)
        if invoke:
            if invoke[2]:
                extent = re.fullmatch(r'([vp]\d+) \.\. ([vp]\d+)', invoke[3])
                if not extent:
                    raise RuntimeError('MiTouch logger invalid invoke range')
                start, end = physical(extent[1]), physical(extent[2])
                if end < start or end - start >= 255:
                    raise RuntimeError('MiTouch logger invalid invoke extent')
                numbers = list(range(start, end + 1))
            else:
                numbers = [physical(value.strip()) for value in invoke[3].split(',') if value.strip()]
                if len(numbers) > 5 or any(value > 15 for value in numbers):
                    raise RuntimeError('MiTouch logger invalid invoke encoding')
            names = [('v' + str(number)) if number < layout['locals'] else
                     ('p' + str(number - layout['locals'])) for number in numbers]
            row = invoke[1] + ' {' + ', '.join(names) + '}, ' + invoke[4]
        else:
            parts = re.split(r'("(?:\\.|[^"\\])*"|\[*L[^;]+;->[^\s,{}]+)', row)
            for index in range(0, len(parts), 2):
                def alias(found):
                    number = physical(found[1])
                    return ('v' + str(number)) if number < layout['locals'] else ('p' + str(number - layout['locals']))
                parts[index] = REGISTER.sub(alias, parts[index])
            row = ''.join(parts)
        row = re.sub(r'^(move(?:-object|-wide)?)/(?:from16|16) ', r'\1 ', row)
        rows.append(row)
    return rows, layout


def _parameter_descriptors(header):
    sig = re.findall(r'\(([^)]*)\)(\S+)$', header)
    if len(sig) != 1:
        raise RuntimeError('Invalid method descriptor in logger graph: ' + header)
    params_raw, ret_type = sig[0]
    params = []
    idx = 0
    while idx < len(params_raw):
        start = idx
        while idx < len(params_raw) and params_raw[idx] == '[':
            idx += 1
        if params_raw[idx] == 'L':
            end = params_raw.index(';', idx) + 1
            params.append(params_raw[start:end])
            idx = end
        else:
            params.append(params_raw[start:idx + 1])
            idx += 1
    return params, ret_type


def _enum_constant_names(class_owner, text, h):
    clinits = h.methods(text, '<clinit>()V')
    if len(clinits) != 1:
        return []
    rows, _ = normalized_rows(clinits[0].group(), h)
    names = []
    last_str = None
    for row in rows:
        if m := re.fullmatch(r'const-string [vp]\d+, "((?:\\.|[^"\\])*)"', row):
            last_str = m[1]
        elif re.fullmatch(r'invoke-direct \{[^}]+\}, ' + re.escape(class_owner) + r'-><init>\(Ljava/lang/String;I\)V', row):
            if last_str is not None:
                names.append(last_str)
                last_str = None
    return names


def validate(roots, classes, h):
    contract = json.loads(Path(__file__).with_name('logger_contract.json').read_text(encoding='utf-8'))
    if set(roots) != {'$oklog', '$errorlog'}:
        raise RuntimeError('MiTouch logger roots incomplete')
    if roots['$oklog'] == roots['$errorlog']:
        raise RuntimeError('MiTouch logger diagnostic member roles alias unexpectedly')

    allowed_instances = set(contract['allowed_framework_instances'])
    allowed_static_fields = set(contract['allowed_framework_static_fields'])
    allowed_catches = set(contract['allowed_catch_exceptions'])
    allowed_fw_methods = dict(contract['allowed_framework_methods'])
    expected_sdk_levels = list(contract['sdk_level_names'])
    factory_markers = tuple(contract['sdk_factory_markers'])
    tag_prefix = contract['tag_prefix']
    thread_name = contract['handler_thread_name']

    class_meta = {}
    work = []
    checked_methods = []
    seen_methods = set()

    sdk_roles = {
        'facade': None,
        'sdk_logger': None,
        'sdk_level': None,
        'sdk_factory': None,
        'print_runnable': None,
        'sdk_appender': None,
        'sdk_message': None,
    }
    reflected_lookups = []
    handler_posts_from_logger = set()
    call_edges = {}
    handler_post_callers = set()
    logger_thread_started = False

    def bind_sdk_role(role, cls_desc):
        current = sdk_roles[role]
        if current is not None and current != cls_desc:
            raise RuntimeError(f'Ambiguous MiTouch logger SDK role {role}: {current} vs {cls_desc}')
        for other_role, other_cls in sdk_roles.items():
            if other_role != role and other_cls == cls_desc:
                raise RuntimeError(f'MiTouch logger SDK roles alias unexpectedly: {role} and {other_role}')
        sdk_roles[role] = cls_desc

    def is_framework_type(desc):
        core = desc.lstrip('[')
        return core.startswith(('Ljava/', 'Landroid/', 'Ldalvik/'))

    def is_sdk_factory(cls_desc, text, flags):
        return ('interface' not in flags and 'abstract' in flags
                and all('"' + marker + '"' in text for marker in factory_markers))

    def is_print_runnable(cls_desc):
        return cls_desc.endswith('$PrintLogRunnable;')

    def inspect_class(cls_desc):
        if cls_desc in class_meta:
            return class_meta[cls_desc]
        _, text = h.one(classes.get(cls_desc, []), 'MiTouch logger current class ' + cls_desc)
        class_header = h.one(re.findall(r'^\.class[^\n]*$', text, re.M), 'MiTouch logger class declaration')
        flags = declaration_flags(class_header, 'class')
        super_owner = h.one(re.findall(r'^\.super (L[^;]+;)$', text, re.M), 'MiTouch logger superclass')
        pr_boundary = is_print_runnable(cls_desc)
        if pr_boundary:
            if super_owner != 'Ljava/lang/Object;' and super_owner not in classes:
                raise RuntimeError('Missing PrintLogRunnable superclass: ' + super_owner)
        elif super_owner not in ('Ljava/lang/Object;', 'Ljava/lang/Enum;'):
            raise RuntimeError('Unexpected MiTouch logger superclass: ' + super_owner)
        if ('enum' in flags) != (super_owner == 'Ljava/lang/Enum;'):
            raise RuntimeError('MiTouch logger enum/superclass mismatch: ' + cls_desc)
        interfaces = re.findall(r'^\.implements (L[^;]+;)$', text, re.M)
        for iface in interfaces:
            if iface != 'Ljava/lang/Runnable;':
                raise RuntimeError('Unexpected MiTouch logger implemented interface: ' + iface)
        fields = {}
        for line in text.splitlines():
            if line.startswith('.field '):
                if ' = ' in line:
                    raise RuntimeError('MiTouch logger diagnostic encoded field initial value changed')
                f_sig = line.split()[-1]
                if f_sig in fields:
                    raise RuntimeError('Duplicate field declaration in ' + cls_desc)
                fields[f_sig] = declaration_flags(line, 'field')
        has_clinit = bool(h.methods(text, '<clinit>()V'))
        meta = {
            'text': text,
            'flags': flags,
            'super': super_owner,
            'interfaces': interfaces,
            'fields': fields,
            'has_clinit': has_clinit,
            'is_factory': is_sdk_factory(cls_desc, text, flags),
            'is_print_runnable': is_print_runnable(cls_desc),
        }
        class_meta[cls_desc] = meta
        if 'interface' not in flags and not meta['is_factory'] and not meta['is_print_runnable'] and has_clinit:
            enqueue_method(cls_desc + '-><clinit>()V')
        return meta

    def enqueue_method(member_ref):
        if member_ref not in seen_methods:
            seen_methods.add(member_ref)
            work.append(member_ref)

    # Validate roots upfront
    root_owners = set()
    root_dispatch_tokens = {}
    for role, member_ref in roots.items():
        if '->' not in member_ref:
            raise RuntimeError('Malformed MiTouch logger root: ' + member_ref)
        r_owner, r_sig = member_ref.split('->', 1)
        spec = contract['roots'][role]
        if not r_sig.endswith(spec['descriptor']):
            raise RuntimeError('MiTouch logger root descriptor changed: ' + member_ref)
        root_owners.add(r_owner)
        meta = inspect_class(r_owner)
        if 'interface' in meta['flags'] or 'abstract' in meta['flags'] or 'public' not in meta['flags']:
            raise RuntimeError('MiTouch logger owner class declaration flags changed')
        if meta['super'] != 'Ljava/lang/Object;' or meta['interfaces'] or not meta['has_clinit']:
            raise RuntimeError('MiTouch logger owner class metadata changed')
        body = h.one(h.methods(meta['text'], r_sig), 'MiTouch logger current callee ' + member_ref).group()
        header = body.splitlines()[0]
        m_flags = declaration_flags(header, 'method')
        if m_flags != sorted(spec['flags']):
            raise RuntimeError('MiTouch logger diagnostic method declaration flags changed')
        rows, _ = normalized_rows(body, h)
        if not any(f'"{tag_prefix}"' in r for r in rows):
            raise RuntimeError('MiTouch logger root missing MiShare tag prefix: ' + member_ref)
        if not any(spec['android_log'] in r for r in rows):
            raise RuntimeError('MiTouch logger root missing expected Android Log call: ' + member_ref)
        if any(any(forbidden in r for forbidden in spec['forbidden_android_logs']) for r in rows):
            raise RuntimeError('MiTouch logger root calls mismatched Android Log level: ' + member_ref)
        # Collect distinguishing file-log dispatch token (Runnable class or enum constant + helper)
        tokens = set()
        for r in rows:
            if m := re.fullmatch(r'new-instance [vp]\d+, (L[^;]+;)', r):
                if m[1] != 'Ljava/lang/StringBuilder;':
                    tokens.add(('runnable', m[1]))
            elif m := re.fullmatch(r'sget-object [vp]\d+, (L[^;]+;->\S+)', r):
                tokens.add(('level', m[1]))
            elif m := re.fullmatch(r'invoke-static \{[^}]*\}, (' + re.escape(r_owner) + r'->\S+\)V)', r):
                tokens.add(('helper', m[1]))
        if not tokens:
            raise RuntimeError('MiTouch logger root does not forward to file logger: ' + member_ref)
        root_dispatch_tokens[role] = frozenset(tokens)
        enqueue_method(member_ref)

    logger_owner = h.one(root_owners, 'MiTouch logger owner class')
    if root_dispatch_tokens['$oklog'] == root_dispatch_tokens['$errorlog']:
        raise RuntimeError('MiTouch logger $oklog and $errorlog file-log severities alias')

    def verify_method(member_ref):
        nonlocal logger_thread_started
        cls_owner, sig = member_ref.split('->', 1)
        meta = inspect_class(cls_owner)
        if 'interface' in meta['flags']:
            raise RuntimeError('MiTouch logger concrete call targets interface: ' + member_ref)
        body = h.one(h.methods(meta['text'], sig), 'MiTouch logger current callee ' + member_ref).group()
        header = body.splitlines()[0]
        m_flags = declaration_flags(header, 'method')
        is_static = 'static' in m_flags
        is_ctor = sig.startswith(('<init>(', '<clinit>('))
        if ('constructor' in m_flags) != is_ctor:
            raise RuntimeError('MiTouch logger constructor flag mismatch: ' + member_ref)
        if sig == '<clinit>()V' and m_flags != ['constructor', 'static']:
            raise RuntimeError('MiTouch logger <clinit> flags changed: ' + member_ref)
        rows, layout = normalized_rows(body, h)
        if not rows:
            raise RuntimeError('MiTouch logger empty method body: ' + member_ref)

        def phys(reg_name, wide=False):
            num = int(reg_name[1:])
            if reg_name[0] == 'p':
                num += layout['locals']
            if num >= layout['total'] or (wide and num + 1 >= layout['total']):
                raise RuntimeError('MiTouch logger register outside method frame: ' + member_ref)
            return num

        # Pre-scan directives (.catch, .catchall, .packed-switch, .sparse-switch)
        catch_edges = []
        switch_targets = {}
        payload_indices = set()
        idx = 0
        while idx < len(rows):
            r = rows[idx]
            if r.startswith('.catch '):
                m = re.fullmatch(r'\.catch (L[^;]+;) \{@i(\d+) \.\. @i(\d+)\} @i(\d+)', r)
                if not m or m[1] not in allowed_catches:
                    raise RuntimeError('Unknown MiTouch logger catch directive: ' + r)
                s_i, e_i, h_i = int(m[2]), int(m[3]), int(m[4])
                if not (0 <= s_i < e_i <= len(rows) and 0 <= h_i < len(rows)):
                    raise RuntimeError('Malformed MiTouch logger catch range: ' + r)
                catch_edges.append((s_i, e_i, h_i))
            elif r.startswith('.catchall '):
                m = re.fullmatch(r'\.catchall \{@i(\d+) \.\. @i(\d+)\} @i(\d+)', r)
                if not m:
                    raise RuntimeError('Unknown MiTouch logger catchall directive: ' + r)
                s_i, e_i, h_i = int(m[1]), int(m[2]), int(m[3])
                if not (0 <= s_i < e_i <= len(rows) and 0 <= h_i < len(rows)):
                    raise RuntimeError('Malformed MiTouch logger catchall range: ' + r)
                catch_edges.append((s_i, e_i, h_i))
            elif r.startswith('.packed-switch '):
                if not re.fullmatch(r'\.packed-switch -?(?:0x[0-9a-fA-F]+|\d+)', r):
                    raise RuntimeError('Invalid packed-switch header: ' + r)
                p_start = idx
                targets = []
                idx += 1
                while idx < len(rows) and rows[idx] != '.end packed-switch':
                    m = re.fullmatch(r'@i(\d+)', rows[idx])
                    if not m or not 0 <= int(m[1]) < len(rows):
                        raise RuntimeError('Invalid packed-switch target: ' + rows[idx])
                    targets.append(int(m[1]))
                    payload_indices.add(idx)
                    idx += 1
                if idx >= len(rows) or not targets:
                    raise RuntimeError('Unterminated packed-switch in ' + member_ref)
                payload_indices.update({p_start, idx})
                switch_targets[p_start] = tuple(targets)
            elif r.startswith('.sparse-switch'):
                if r != '.sparse-switch':
                    raise RuntimeError('Invalid sparse-switch header: ' + r)
                p_start = idx
                targets = []
                idx += 1
                while idx < len(rows) and rows[idx] != '.end sparse-switch':
                    m = re.fullmatch(r'-?(?:0x[0-9a-fA-F]+|\d+) -> @i(\d+)', rows[idx])
                    if not m or not 0 <= int(m[1]) < len(rows):
                        raise RuntimeError('Invalid sparse-switch entry: ' + rows[idx])
                    targets.append(int(m[1]))
                    payload_indices.add(idx)
                    idx += 1
                if idx >= len(rows) or not targets:
                    raise RuntimeError('Unterminated sparse-switch in ' + member_ref)
                payload_indices.update({p_start, idx})
                switch_targets[p_start] = tuple(targets)
            elif r.startswith('.'):
                raise RuntimeError('Unknown MiTouch logger directive: ' + r)
            idx += 1

        # Build initial parameter abstract state
        param_descs, _ = _parameter_descriptors(header)
        init_state = {}
        slot = layout['locals']
        if not is_static:
            init_state[slot] = frozenset({('this', cls_owner)})
            slot += 1
        for p_desc in param_descs:
            tag = ('instance', p_desc) if p_desc.startswith(('L', '[')) else ('prim',)
            init_state[slot] = frozenset({tag})
            slot += 2 if p_desc in ('J', 'D') else 1

        # Fixed-point forward dataflow over CFG
        in_states = {0: init_state}
        in_pending = {0: frozenset()}
        queue = [0]

        def propagate(dest_pc, state_map, pend_tags=frozenset()):
            if not 0 <= dest_pc < len(rows):
                raise RuntimeError('MiTouch logger branch outside method: ' + member_ref)
            changed = False
            cur = in_states.get(dest_pc)
            if cur is None:
                in_states[dest_pc] = {k: v for k, v in state_map.items()}
                changed = True
            else:
                for k, v in state_map.items():
                    merged = cur.get(k, frozenset()) | v
                    if merged != cur.get(k):
                        cur[k] = merged
                        changed = True
            cur_p = in_pending.get(dest_pc, frozenset())
            if pend_tags - cur_p:
                in_pending[dest_pc] = cur_p | pend_tags
                changed = True
            if changed:
                queue.append(dest_pc)

        def read_tags(state_map, reg_name, wide=False):
            idx_r = phys(reg_name, wide=wide)
            if idx_r not in state_map or not state_map[idx_r]:
                raise RuntimeError(f'MiTouch logger reads uninitialized register {reg_name} in {member_ref}')
            return state_map[idx_r]

        while queue:
            pc = queue.pop(0)
            if pc in payload_indices:
                continue
            row = rows[pc]
            state = dict(in_states[pc])
            pend = in_pending.get(pc, frozenset())

            if row.startswith(('.catch ', '.catchall ')):
                propagate(pc + 1, state, pend)
                continue

            # Propagate to covering catch handlers conservatively before state mutation
            for s_i, e_i, h_i in catch_edges:
                if s_i <= pc < e_i:
                    propagate(h_i, state, frozenset())

            next_pend = frozenset()
            if m := re.fullmatch(r'const-string ([vp]\d+), "((?:\\.|[^"\\])*)"', row):
                state[phys(m[1])] = frozenset({('str', m[2])})
            elif m := re.fullmatch(r'const(?:/4|/16|/high16)? ([vp]\d+), (-?(?:0x[0-9a-fA-F]+|\d+))', row):
                val = int(m[2], 0)
                state[phys(m[1])] = frozenset({('null',) if val == 0 else ('prim',)})
            elif m := re.fullmatch(r'const-wide(?:/16|/32|/high16)? ([vp]\d+), (-?(?:0x[0-9a-fA-F]+|\d+))L?', row):
                dst = phys(m[1], wide=True)
                state[dst] = frozenset({('wide',)})
                state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'const-class ([vp]\d+), (\[*L[^;]+;)', row):
                target_cls = m[2]
                if not is_framework_type(target_cls):
                    inspect_class(target_cls.lstrip('['))
                state[phys(m[1])] = frozenset({('class', target_cls)})
            elif m := re.fullmatch(r'move(-object|-wide)? ([vp]\d+), ([vp]\d+)', row):
                is_w = m[1] == '-wide'
                tags = read_tags(state, m[3], wide=is_w)
                dst = phys(m[2], wide=is_w)
                state[dst] = tags
                if is_w:
                    state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'move-result(-object|-wide)? ([vp]\d+)', row):
                if not pend:
                    raise RuntimeError('MiTouch logger unexpected move-result in ' + member_ref)
                is_w = m[1] == '-wide'
                dst = phys(m[2], wide=is_w)
                state[dst] = pend
                if is_w:
                    state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'move-exception ([vp]\d+)', row):
                state[phys(m[1])] = frozenset({('instance', 'Ljava/lang/Throwable;')})
            elif m := re.fullmatch(r'new-instance ([vp]\d+), (L[^;]+;)', row):
                inst_cls = m[2]
                if is_framework_type(inst_cls):
                    if inst_cls not in allowed_instances:
                        raise RuntimeError('Disallowed framework instantiation in logger: ' + inst_cls)
                    if inst_cls == 'Landroid/os/HandlerThread;':
                        state[phys(m[1])] = frozenset({('ht_raw', pc)})
                    else:
                        state[phys(m[1])] = frozenset({('instance', inst_cls)})
                else:
                    inst_meta = inspect_class(inst_cls)
                    if {'abstract', 'interface', 'annotation'} & set(inst_meta['flags']):
                        raise RuntimeError('MiTouch logger instantiates non-concrete class: ' + inst_cls)
                    state[phys(m[1])] = frozenset({('instance', inst_cls)})
            elif m := re.fullmatch(r'check-cast ([vp]\d+), (\[*L[^;]+;)', row):
                src_tags = read_tags(state, m[1])
                cast_type = m[2]
                elem_cls = cast_type.lstrip('[')
                if not is_framework_type(elem_cls):
                    c_meta = inspect_class(elem_cls)
                    if 'interface' in c_meta['flags'] and elem_cls == cls_owner:
                        raise RuntimeError('Unexpected self interface cast')
                for t in src_tags:
                    if t[0] == 'reflected_val':
                        reflected_lookups.append((t[1], t[2], cast_type))
                state[phys(m[1])] = frozenset({('instance', cast_type)})
            elif m := re.fullmatch(r'instance-of ([vp]\d+), ([vp]\d+), (\[*L[^;]+;)', row):
                read_tags(state, m[2])
                if not is_framework_type(m[3]):
                    inspect_class(m[3].lstrip('['))
                state[phys(m[1])] = frozenset({('prim',)})
            elif m := re.fullmatch(r'new-array ([vp]\d+), ([vp]\d+), \[I', row):
                read_tags(state, m[2])
                state[phys(m[1])] = frozenset({('instance', '[I')})
            elif m := re.fullmatch(r'filled-new-array \{([^}]*)\}, (\[L[^;]+;)', row):
                elem_cls = m[2][1:]
                elem_meta = inspect_class(elem_cls)
                if 'enum' not in elem_meta['flags'] or elem_cls != cls_owner:
                    raise RuntimeError('Disallowed filled-new-array in logger: ' + row)
                for arg_r in (x.strip() for x in m[1].split(',') if x.strip()):
                    read_tags(state, arg_r)
                next_pend = frozenset({('instance', m[2])})
            elif m := re.fullmatch(r'array-length ([vp]\d+), ([vp]\d+)', row):
                read_tags(state, m[2])
                state[phys(m[1])] = frozenset({('prim',)})
            elif m := re.fullmatch(r'aget ([vp]\d+), ([vp]\d+), ([vp]\d+)', row):
                read_tags(state, m[2])
                read_tags(state, m[3])
                state[phys(m[1])] = frozenset({('prim',)})
            elif m := re.fullmatch(r'aput ([vp]\d+), ([vp]\d+), ([vp]\d+)', row):
                if sig != '<clinit>()V':
                    raise RuntimeError('Unexpected array mutation outside <clinit>: ' + member_ref)
                read_tags(state, m[1])
                arr_tags = read_tags(state, m[2])
                read_tags(state, m[3])
                if any(t != ('instance', '[I') for t in arr_tags):
                    raise RuntimeError('Unexpected aput target type in ' + member_ref)
            elif m := re.fullmatch(r'int-to-long ([vp]\d+), ([vp]\d+)', row):
                read_tags(state, m[2])
                dst = phys(m[1], wide=True)
                state[dst] = frozenset({('wide',)})
                state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'(?:add|sub)-long/2addr ([vp]\d+), ([vp]\d+)', row):
                read_tags(state, m[1], wide=True)
                read_tags(state, m[2], wide=True)
                dst = phys(m[1], wide=True)
                state[dst] = frozenset({('wide',)})
                state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'(?:add|sub)-long ([vp]\d+), ([vp]\d+), ([vp]\d+)', row):
                read_tags(state, m[2], wide=True)
                read_tags(state, m[3], wide=True)
                dst = phys(m[1], wide=True)
                state[dst] = frozenset({('wide',)})
                state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'cmp-long ([vp]\d+), ([vp]\d+), ([vp]\d+)', row):
                read_tags(state, m[2], wide=True)
                read_tags(state, m[3], wide=True)
                state[phys(m[1])] = frozenset({('prim',)})
            elif m := re.fullmatch(r'monitor-(?:enter|exit) ([vp]\d+)', row):
                read_tags(state, m[1])
            elif m := re.fullmatch(r'goto @i(\d+)', row):
                propagate(int(m[1]), state)
                continue
            elif m := re.fullmatch(r'if-(?:eq|ne|lt|ge|gt|le) ([vp]\d+), ([vp]\d+), @i(\d+)', row):
                read_tags(state, m[1])
                read_tags(state, m[2])
                propagate(int(m[3]), state)
            elif m := re.fullmatch(r'if-(?:eq|ne|lt|ge|gt|le)z ([vp]\d+), @i(\d+)', row):
                read_tags(state, m[1])
                propagate(int(m[2]), state)
            elif m := re.fullmatch(r'(?:packed|sparse)-switch ([vp]\d+), @i(\d+)', row):
                read_tags(state, m[1])
                payload_at = int(m[2])
                if payload_at not in switch_targets:
                    raise RuntimeError('Missing switch payload in ' + member_ref)
                for sw_dest in switch_targets[payload_at]:
                    propagate(sw_dest, state)
            elif row == 'return-void':
                continue
            elif m := re.fullmatch(r'return(?:-object)? ([vp]\d+)', row):
                read_tags(state, m[1])
                continue
            elif m := re.fullmatch(r'throw ([vp]\d+)', row):
                read_tags(state, m[1])
                continue
            elif m := re.fullmatch(r'(iget|iput)(-(?:object|boolean|byte|char|short|wide))? ([vp]\d+), ([vp]\d+), (L[^;]+;)->(\S+)', row):
                op_kind, suffix, val_r, recv_r, f_owner, f_sig = m.groups()
                is_w = suffix == '-wide'
                read_tags(state, recv_r)
                f_meta = inspect_class(f_owner)
                if f_sig not in f_meta['fields'] or 'static' in f_meta['fields'][f_sig]:
                    raise RuntimeError('MiTouch logger instance field missing or static: ' + f_owner + '->' + f_sig)
                f_type = f_sig.split(':', 1)[1]
                if not is_framework_type(f_type) and f_type.lstrip('[').startswith('L'):
                    inspect_class(f_type.lstrip('['))
                if op_kind == 'iput':
                    if f_owner != cls_owner:
                        raise RuntimeError('MiTouch logger cross-class instance field write: ' + row)
                    read_tags(state, val_r, wide=is_w)
                else:
                    dst = phys(val_r, wide=is_w)
                    tag = ('wide',) if is_w else (('instance', f_type) if f_type.startswith(('L', '[')) else ('prim',))
                    state[dst] = frozenset({tag})
                    if is_w:
                        state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'(sget|sput)(-(?:object|boolean|byte|char|short|wide))? ([vp]\d+), (L[^;]+;)->(\S+)', row):
                op_kind, suffix, val_r, f_owner, f_sig = m.groups()
                is_w = suffix == '-wide'
                full_field = f_owner + '->' + f_sig
                f_type = f_sig.split(':', 1)[1]
                if is_framework_type(f_owner):
                    if op_kind != 'sget' or full_field not in allowed_static_fields:
                        raise RuntimeError('Disallowed framework static field access: ' + full_field)
                else:
                    f_meta = inspect_class(f_owner)
                    if f_sig not in f_meta['fields'] or 'static' not in f_meta['fields'][f_sig]:
                        raise RuntimeError('MiTouch logger static field missing or non-static: ' + full_field)
                    if not is_framework_type(f_type) and f_type.lstrip('[').startswith('L'):
                        inspect_class(f_type.lstrip('['))
                if op_kind == 'sput':
                    if f_owner != cls_owner:
                        raise RuntimeError('MiTouch logger cross-class static field write: ' + row)
                    read_tags(state, val_r, wide=is_w)
                else:
                    dst = phys(val_r, wide=is_w)
                    tag = ('wide',) if is_w else (('instance', f_type) if f_type.startswith(('L', '[')) else ('prim',))
                    state[dst] = frozenset({tag})
                    if is_w:
                        state[dst + 1] = frozenset({('wide_hi',)})
            elif m := re.fullmatch(r'invoke-(static|direct|virtual|super|interface) \{([^}]*)\}, (\[*L[^;]+;)->(\S+)', row):
                inv_kind, raw_args, target_cls, target_sig = m.groups()
                arg_names = [a.strip() for a in raw_args.split(',') if a.strip()]
                # Validate all argument registers are initialized (accounting for wide pairs)
                t_params, t_ret = _parameter_descriptors('.method ' + target_sig)
                expected_words = (0 if inv_kind == 'static' else 1) + sum(2 if p in ('J', 'D') else 1 for p in t_params)
                if len(arg_names) != expected_words:
                    raise RuntimeError('MiTouch logger invoke argument count mismatch: ' + row)
                cursor = 0
                if inv_kind != 'static':
                    recv_tags = read_tags(state, arg_names[0])
                    cursor = 1
                else:
                    recv_tags = frozenset()
                param_arg_tags = []
                for p_desc in t_params:
                    is_w = p_desc in ('J', 'D')
                    param_arg_tags.append(read_tags(state, arg_names[cursor], wide=is_w))
                    cursor += 2 if is_w else 1

                full_target = target_cls + '->' + target_sig
                # Case 1: Array clone() on verified enum array
                if target_cls.startswith('['):
                    elem = target_cls[1:]
                    if inv_kind != 'virtual' or target_sig != 'clone()Ljava/lang/Object;' or is_framework_type(elem):
                        raise RuntimeError('Disallowed array invocation in logger: ' + row)
                    elem_meta = inspect_class(elem)
                    if 'enum' not in elem_meta['flags']:
                        raise RuntimeError('Array clone allowed only on logger enum: ' + row)
                    next_pend = frozenset({('instance', 'Ljava/lang/Object;')})
                # Case 2: Allowed framework primitive/diagnostic method
                elif full_target in allowed_fw_methods:
                    if allowed_fw_methods[full_target] != inv_kind:
                        raise RuntimeError('MiTouch logger framework invoke kind mismatch: ' + row)
                    if full_target == 'Landroid/os/HandlerThread;-><init>(Ljava/lang/String;)V':
                        if (any(t[0] != 'ht_raw' for t in recv_tags)
                                or param_arg_tags[0] != frozenset({('str', thread_name)})):
                            raise RuntimeError('MiTouch logger HandlerThread must be named ' + thread_name)
                        for r_slot, r_val in list(state.items()):
                            if r_val & recv_tags:
                                state[r_slot] = (r_val - recv_tags) | {('ht_named', thread_name)}
                    elif full_target == 'Ljava/lang/Thread;->start()V':
                        if recv_tags != frozenset({('ht_named', thread_name)}) or cls_owner != logger_owner or sig != '<init>()V':
                            raise RuntimeError('Disallowed Thread.start() in MiTouch logger: ' + member_ref)
                        logger_thread_started = True
                    elif full_target == 'Landroid/os/Handler;->post(Ljava/lang/Runnable;)Z':
                        if any(t != ('instance', 'Landroid/os/Handler;') for t in recv_tags):
                            raise RuntimeError('Unexpected Handler.post receiver in ' + member_ref)
                        run_tags = param_arg_tags[0]
                        if not run_tags:
                            raise RuntimeError('Empty Runnable provenance in ' + member_ref)
                        for rt in run_tags:
                            if rt[0] != 'instance' or is_framework_type(rt[1]):
                                raise RuntimeError('Unverified Runnable posted to Handler in ' + member_ref)
                            r_meta = inspect_class(rt[1])
                            if ('abstract' in r_meta['flags'] or 'interface' in r_meta['flags']
                                    or 'Ljava/lang/Runnable;' not in r_meta['interfaces']):
                                raise RuntimeError('Invalid Handler Runnable class: ' + rt[1])
                            enqueue_method(rt[1] + '->run()V')
                            call_edges.setdefault(member_ref, set()).add(rt[1] + '->run()V')
                            handler_post_callers.add(member_ref)
                            if cls_owner == logger_owner and sig != '<init>()V':
                                handler_posts_from_logger.add(rt[1])
                        next_pend = frozenset({('prim',)})
                    elif full_target == 'Ljava/util/concurrent/Executor;->execute(Ljava/lang/Runnable;)V':
                        run_tags = param_arg_tags[0]
                        if not run_tags:
                            raise RuntimeError('Empty Executor Runnable provenance in ' + member_ref)
                        for rt in run_tags:
                            if rt[0] != 'instance':
                                raise RuntimeError('Unverified Runnable passed to Executor in ' + member_ref)
                            r_meta = inspect_class(rt[1])
                            if r_meta['is_print_runnable']:
                                bind_sdk_role('print_runnable', rt[1])
                            else:
                                if ('abstract' in r_meta['flags'] or 'interface' in r_meta['flags']
                                        or 'Ljava/lang/Runnable;' not in r_meta['interfaces']):
                                    raise RuntimeError('Invalid Executor Runnable class: ' + rt[1])
                                enqueue_method(rt[1] + '->run()V')
                    elif full_target == 'Ljava/lang/Class;->getDeclaredField(Ljava/lang/String;)Ljava/lang/reflect/Field;':
                        if any(t[0] != 'class' for t in recv_tags) or any(t[0] != 'str' for t in param_arg_tags[0]):
                            raise RuntimeError('Unresolved reflective getDeclaredField target in ' + member_ref)
                        next_pend = frozenset(
                            ('reflected_field', ct[1], ft[1])
                            for ct in recv_tags for ft in param_arg_tags[0]
                        )
                    elif full_target == 'Ljava/lang/reflect/AccessibleObject;->setAccessible(Z)V':
                        if any(t[0] != 'reflected_field' for t in recv_tags):
                            raise RuntimeError('Disallowed setAccessible receiver in ' + member_ref)
                    elif full_target == 'Ljava/lang/reflect/Field;->get(Ljava/lang/Object;)Ljava/lang/Object;':
                        if any(t[0] != 'reflected_field' for t in recv_tags):
                            raise RuntimeError('Disallowed Field.get receiver in ' + member_ref)
                        target_objs = param_arg_tags[0]
                        expected_owners = {t[1] for t in recv_tags}
                        if any(ot[0] != 'instance' or ot[1] not in expected_owners for ot in target_objs):
                            raise RuntimeError('Reflective Field.get object mismatch in ' + member_ref)
                        next_pend = frozenset(('reflected_val', t[1], t[2]) for t in recv_tags)
                    elif full_target == 'Landroid/os/Process;->myTid()I':
                        bind_sdk_role('facade', cls_owner)
                        next_pend = frozenset({('prim',)})
                    elif t_ret != 'V':
                        if t_ret in ('J', 'D'):
                            next_pend = frozenset({('wide',)})
                        elif t_ret.startswith(('L', '[')):
                            next_pend = frozenset({('instance', t_ret)})
                        else:
                            next_pend = frozenset({('prim',)})
                # Case 3: App / Facade / SDK class in decoded APK
                elif not is_framework_type(target_cls):
                    t_meta = inspect_class(target_cls)
                    # Subcase 3a: SDK boundary interface (Appender or LogMessage)
                    if 'interface' in t_meta['flags']:
                        if inv_kind != 'interface':
                            raise RuntimeError('Interface invoked with non-interface opcode: ' + row)
                        i_body = h.one(h.methods(t_meta['text'], target_sig), 'SDK interface method ' + full_target).group()
                        _interface_method_flags(i_body.splitlines()[0])
                        if target_sig == 'b()V' and not t_params:
                            bind_sdk_role('sdk_message', target_cls)
                        elif (len(t_params) in (6, 7)
                              and t_params[:4] == ['Ljava/lang/String;', 'J', 'Ljava/lang/String;', 'J']
                              and t_ret == 'V'):
                            bind_sdk_role('sdk_appender', target_cls)
                            bind_sdk_role('sdk_level', t_params[4])
                            bind_sdk_role('sdk_logger', cls_owner)
                            if len(t_params) == 6:
                                bind_sdk_role('sdk_message', t_params[5])
                            elif t_params[5:] != ['Ljava/lang/String;', 'Ljava/lang/Throwable;']:
                                raise RuntimeError('Unknown SDK appender overload: ' + full_target)
                        else:
                            raise RuntimeError('Unknown MiTouch logger interface call: ' + full_target)
                    # Subcase 3b: SDK LoggerFactory boundary
                    elif t_meta['is_factory']:
                        if inv_kind != 'static' or t_params not in (['Landroid/content/Context;'], []) or not t_ret.startswith('L'):
                            raise RuntimeError('Unknown SDK LoggerFactory call: ' + full_target)
                        bind_sdk_role('sdk_factory', target_cls)
                        bind_sdk_role('sdk_logger', t_ret)
                        inspect_class(t_ret)
                        enqueue_method(t_ret + '-><init>(Ljava/lang/String;)V')
                        next_pend = frozenset({('instance', t_ret)})
                    # Subcase 3c: SDK PrintLogRunnable pool boundary
                    elif t_meta['is_print_runnable']:
                        bind_sdk_role('print_runnable', target_cls)
                        if inv_kind == 'static' and not t_params and t_ret == target_cls:
                            next_pend = frozenset({('instance', target_cls)})
                        elif inv_kind == 'virtual' and len(t_params) == 6 and t_ret == 'V':
                            bind_sdk_role('sdk_logger', t_params[0])
                            bind_sdk_role('sdk_level', t_params[1])
                            bind_sdk_role('sdk_message', t_params[5])
                        else:
                            raise RuntimeError('Unknown PrintLogRunnable call: ' + full_target)
                    # Subcase 3d: Regular concrete internal logger / Runnable / Facade / SDKLogger method
                    else:
                        if inv_kind in ('interface', 'super'):
                            raise RuntimeError('Unexpected invoke-' + inv_kind + ' in logger graph: ' + row)
                        callee_body = h.one(h.methods(t_meta['text'], target_sig), 'MiTouch logger current callee ' + full_target).group()
                        callee_flags = declaration_flags(callee_body.splitlines()[0], 'method')
                        if ('static' in callee_flags) != (inv_kind == 'static'):
                            raise RuntimeError('MiTouch logger diagnostic callee static/receiver role changed: ' + full_target)
                        enqueue_method(full_target)
                        call_edges.setdefault(member_ref, set()).add(full_target)
                        if t_ret != 'V':
                            if t_ret in ('J', 'D'):
                                next_pend = frozenset({('wide',)})
                            elif t_ret.startswith(('L', '[')):
                                next_pend = frozenset({('instance', t_ret)})
                            else:
                                next_pend = frozenset({('prim',)})
                else:
                    raise RuntimeError('Unknown MiTouch logger diagnostic invocation: ' + full_target)
            else:
                raise RuntimeError('Unknown MiTouch logger diagnostic instruction/edge: ' + row)

            propagate(pc + 1, state, next_pend)

        if (set(in_states) | payload_indices) != set(range(len(rows))):
            raise RuntimeError('MiTouch logger unreachable/dead instructions in ' + member_ref)
        checked_methods.append(member_ref)

    while work:
        verify_method(work.pop(0))

    # Post-graph structural verification of bound roles
    if not logger_thread_started or not handler_posts_from_logger:
        raise RuntimeError('MiTouch logger missing LogWrite HandlerThread or async Handler Runnable')
    for required_role in ('facade', 'sdk_logger', 'sdk_level', 'sdk_factory', 'sdk_appender', 'sdk_message'):
        if sdk_roles[required_role] is None:
            raise RuntimeError('MiTouch logger failed to reach expected SDK role: ' + required_role)

    facade_cls = sdk_roles['facade']
    for role, root_ref in roots.items():
        reachable = set()
        stack = [root_ref]
        while stack:
            cur_m = stack.pop()
            if cur_m in reachable:
                continue
            reachable.add(cur_m)
            stack.extend(call_edges.get(cur_m, ()))
        if not (reachable & handler_post_callers) or not any(m.startswith(facade_cls + '->') for m in reachable):
            raise RuntimeError('MiTouch logger root does not reach async Facade pipeline: ' + role)

    level_cls = sdk_roles['sdk_level']
    level_meta = inspect_class(level_cls)
    if level_meta['flags'] != ['enum', 'final', 'public']:
        raise RuntimeError('MiTouch logger SDK level enum flags changed')
    if _enum_constant_names(level_cls, level_meta['text'], h) != expected_sdk_levels:
        raise RuntimeError('MiTouch logger SDK level enum constants changed')

    sdk_logger_cls = sdk_roles['sdk_logger']
    facade_meta = inspect_class(facade_cls)
    logger_fields_on_facade = [
        f_sig.split(':', 1)[0]
        for f_sig, f_flags in facade_meta['fields'].items()
        if f_sig.endswith(':' + sdk_logger_cls) and 'static' not in f_flags
    ]
    expected_logger_field = h.one(logger_fields_on_facade, 'Facade SDK logger instance field')
    if not reflected_lookups:
        raise RuntimeError('MiTouch logger missing expected reflective Facade level initialization')
    for r_cls, r_field, r_cast in reflected_lookups:
        if r_cls != facade_cls or r_field != expected_logger_field or r_cast != sdk_logger_cls:
            raise RuntimeError('MiTouch logger reflected level field no longer names the diagnostic logger')

    return {
        'roots': roots,
        'methods_checked': checked_methods,
        'classes_checked': sorted(class_meta),
        'sdk_roles': sdk_roles,
        'boundary': contract['boundary'],
    }
