"""Move slider interception ahead of the current ROM policy's early-return gates."""
from pathlib import Path
import json
import re
import sys

from semantic_index import ClassInfo, SemanticIndex

SIGNATURE = 'interceptKeyBeforeQueueing(Landroid/view/KeyEvent;I)I'
READY = 'systemReady()V'
POLICY = 'Lcom/android/internal/tristate/TristatePolicy;'
INTERCEPT = POLICY + '->intercept(Landroid/view/KeyEvent;)Z'
INITIALIZE = POLICY + '->initialize(Ljava/lang/Object;)V'


def _native(port):
    sys.path.insert(0, str(Path(port) / 'tools'))
    import native_smali
    return native_smali


def _base(services, native, policy):
    if policy is not None:
        path, _, context = policy
        return ClassInfo(path, path.read_text()), context
    interface = 'Lcom/android/server/policy/WindowManagerPolicy;'
    index = SemanticIndex(services, interfaces=(interface,))
    cls = native.one((cls for cls in index.classes.values()
                      if interface in cls.interfaces
                      and {SIGNATURE, READY} <= {m.signature for m in cls.methods}),
                     'AOSP input policy owner')
    context = native.one(re.findall(
        r'^\.field(?![^\n]*\bstatic\b)[^\n]* ([\w$]+):Landroid/content/Context;$',
        cls.text, re.M), 'policy context field')
    return cls, context


def discover(miui, services, native, policy=None):
    """Resolve the outer override by hierarchy/API contracts, independent of DEX/name."""
    miui, services = Path(miui), Path(services)
    base, context = _base(services, native, policy)
    index = SemanticIndex(miui, prototypes=('(Landroid/view/KeyEvent;I)I',))
    cache = {base.owner: base, **index.classes}

    def lookup(owner):
        if owner not in cache:
            matches = [p for root in (miui, services)
                       for p in root.glob('smali*/' + owner[1:-1] + '.smali')]
            if not matches:
                return None
            path = native.one(matches, 'policy ancestor ' + owner)
            cache[owner] = ClassInfo(path, path.read_text())
        return cache[owner]

    def ancestors(cls):
        result, visited = [cls], {cls.owner}
        while result[-1].owner != base.owner:
            parent = lookup(result[-1].parent)
            if parent is None:
                return []
            if parent.owner in visited:
                raise RuntimeError('Cyclic policy inheritance')
            visited.add(parent.owner)
            result.append(parent)
        return result

    candidates = []
    for cls in list(index.classes.values()):
        flags = cls.text.splitlines()[0].split()
        if 'abstract' in flags or 'interface' in flags:
            continue
        if not any(m.signature == SIGNATURE and 'public' in m.flags
                   and not {'static', 'abstract'} & m.flags for m in cls.methods):
            continue
        chain = ancestors(cls)
        if chain:
            candidates.append((cls, chain))
    # A lower override wins over its parent; independent policy branches are ambiguous.
    leaves = [(cls, chain) for cls, chain in candidates
              if not any(cls.owner in {a.owner for a in other_chain[1:]}
                         for other, other_chain in candidates if other.owner != cls.owner)]
    target, chain = native.one(leaves, 'outer concrete input policy override')

    ready_chain = []
    for cls in chain[:-1]:
        methods = [m for m in cls.methods if m.signature == READY]
        if not methods:
            continue  # The JVM resolves inherited methods through the next ancestor.
        method = native.one(methods, 'policy systemReady override')
        rows = native.semantic_rows(method.body)
        first = rows[0][2] if rows else ''
        expected = cls.parent + '->' + READY
        # A first, unconditional super call proves initialization cannot be skipped
        # by later ROM conditionals. A changed lifecycle needs an explicit adapter.
        if not re.fullmatch(r'invoke-super(?:/range)? \{p0(?: \.\. p0)?\}, '
                            + re.escape(expected), first):
            raise RuntimeError('Policy systemReady no longer begins with superclass call: ' + cls.owner)
        ready_chain.append(method.ref + ' => ' + expected)
    assignments = [m.ref for m in base.methods if m.name == 'init'
                   and re.search(r'\biput-object [^\n]*, ' + re.escape(base.owner + '->' + context)
                                 + r':Landroid/content/Context;', m.body)]
    if not assignments:
        raise RuntimeError('Policy Context initialization was not found in init')
    return {'owner': target.owner, 'path': str(target.path.relative_to(miui)),
            'method': SIGNATURE, 'hierarchy': [cls.owner for cls in chain],
            'services_owner': base.owner, 'services_path': str(base.path.relative_to(services)),
            'context_field': context, 'context_initialized_in': assignments,
            'system_ready_chain': ready_chain,
            'initialization': base.owner + '->' + READY, 'index': index.summary()}


def _guard(body, native):
    """Recognize only our entry guard, including after a DEX round trip."""
    rows = native.semantic_rows(body)
    matches = [(i, row) for i, row in enumerate(rows)
               if row[2].startswith('invoke-') and row[2].endswith(', ' + INTERCEPT)]
    if not matches:
        return None
    index, call = native.one(matches, 'slider entry guard')
    tail = rows[index + 1:index + 6]
    if len(tail) != 5:
        raise RuntimeError('Incomplete slider input guard')
    result = re.fullmatch(r'move-result ([vp]\d+)', tail[0][2])
    branch = re.fullmatch(r'if-eqz ([vp]\d+), (:[\w.$-]+)', tail[1][2])
    zero = re.fullmatch(r'const(?:/4|/16)? ([vp]\d+), 0x0', tail[2][2])
    if (not result or not branch or not zero or result[1] != branch[1] or result[1] != zero[1]
            or tail[3][2] != 'return ' + result[1] or tail[4][2] != branch[2]):
        raise RuntimeError('Slider input guard result or continuation changed')
    references = sum(len(re.findall(re.escape(branch[2]) + r'(?![\w.$-])', row[2])) for row in rows)
    if references != 2:
        raise RuntimeError('Slider guard continuation has outside references')

    layout = native.register_layout(body)
    def physical(reg):
        return layout['locals'] + int(reg[1:]) if reg.startswith('p') else int(reg[1:])
    origins = {layout['locals'] + i: i for i in range(layout['parameter_words'])}
    # Before the helper, only register allocator copies are permitted. Tracking
    # their origins also validates p1 when apktool replaces pN by physical vN.
    for _, _, row in rows[:index]:
        move = re.fullmatch(r'move(?:-object|-wide)?(?:/from16|/16)? ([vp]\d+), ([vp]\d+)', row)
        if not move:
            raise RuntimeError('Slider guard is behind executable ROM policy logic')
        dest, source = physical(move[1]), physical(move[2])
        origin = origins.get(source)
        origins.pop(dest, None)
        if origin is not None:
            origins[dest] = origin
    invocation = re.fullmatch(r'invoke-static(?:/range)? \{([vp]\d+)(?: \.\. ([vp]\d+))?\}, '
                              + re.escape(INTERCEPT), call[2])
    if (not invocation or invocation[2] and physical(invocation[1]) != physical(invocation[2])
            or origins.get(physical(invocation[1])) != 1):
        raise RuntimeError('Slider guard no longer receives original KeyEvent')
    return call[0], tail[-1][1]


def remove_base_intercept(body, native):
    guard = _guard(body, native)
    return body if guard is None else body[:guard[0]] + body[guard[1]:]


def add_outer_intercept(body, native):
    if _guard(body, native) is not None:
        return body
    body, registers = native.reserve_locals(body, 1)
    result = registers[0]
    if int(result[1:]) > 255:
        raise RuntimeError('Policy input result register exceeds DEX encoding')
    label = native.unique_label(body, 'tristate_continue')
    code = ('    invoke-static/range {p1 .. p1}, ' + INTERCEPT
            + '\n    move-result ' + result
            + '\n    if-eqz ' + result + ', ' + label
            + '\n    const/16 ' + result + ', 0x0\n    return ' + result
            + '\n    ' + label)
    updated = native.prepend(body, code)
    _guard(updated, native)
    return updated


def patch_miui_services(port, miui, services, report, policy=None, contract=None):
    """Call after patch_services; pack/finalize both JAR sessions with the framework."""
    miui, services, report = Path(miui), Path(services), Path(report)
    native = _native(port)
    contract = contract or discover(miui / 'decoded', services / 'decoded', native, policy)
    outer_path = miui / 'decoded' / contract['path']
    base_path = services / 'decoded' / contract['services_path']
    outer_before, base_before = outer_path.read_text(), base_path.read_text()
    ready = native.one(native.methods(base_before, READY), 'base systemReady').group()
    if ready.count(INITIALIZE) != 1:
        raise RuntimeError('patch_services must install one systemReady initialization first')
    outer_after = native.edit_method(outer_before, SIGNATURE,
                                    lambda body: add_outer_intercept(body, native))
    base_after = native.edit_method(base_before, SIGNATURE,
                                   lambda body: remove_base_intercept(body, native))
    # Finish all transformations before touching the shared sessions.
    native.record(miui, outer_path, outer_before, outer_after, report / 'miui')
    native.record(services, base_path, base_before, base_after, report / 'services')
    report.mkdir(parents=True, exist_ok=True)
    (report / 'policy-entry.json').write_text(json.dumps({
        'contract': contract, 'interceptor': contract['owner'] + '->' + SIGNATURE,
        'base_interceptor': 'removed', 'initialization': 'existing base systemReady',
        'helper_location': 'services.jar only', 'required_finalize': ['services', 'miui'],
        'new_signature': False, 'runtime_verified': False}, indent=2))
    return contract
