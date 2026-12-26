"""Build-time, DexKit-style queries over the framework's current smali sessions.

No runtime library or archived DEX. A seed query scans every DEX; retained classes
are indexed once by strings, prototypes, invokes and field/resource references.
Register provenance is a conservative control-flow analysis, not debug metadata.
"""
from collections import deque
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

METHOD = re.compile(r'^\.method[^\n]*\n.*?^\.end method[^\n]*', re.M | re.S)
INVOKE = re.compile(r'\binvoke-[\w/-]+\s+\{([^}]*)\},\s*(L[^;]+;)->([^\s(]+)(\([^)]*\)\S+)')
FIELD = re.compile(r'(L[^;]+;)->([^\s:]+):([^\s,]+)')
STRING = re.compile(r'\bconst-string(?:/jumbo)?\s+[vp]\d+,\s*"((?:\\.|[^"\\])*)"')


def _find_rg():
    rg = shutil.which('rg')
    if rg:
        return rg
    rt = os.environ.get('OP13_RUNTIME_ROOT')
    if rt:
        cand = Path(rt) / ('tools/bin/rg.exe' if os.name == 'nt' else 'tools/bin/rg')
        if cand.is_file():
            return str(cand)
    return None


def _raw_open():
    compat = sys.modules.get('win_native_compat')
    orig = getattr(compat, '_ORIG_OPEN', None) if compat is not None else None
    return orig if callable(orig) else open


def _raw_scandir():
    compat = sys.modules.get('win_native_compat')
    orig = getattr(compat, '_ORIG_SCANDIR', None) if compat is not None else None
    return orig if callable(orig) else os.scandir


def _smali_roots(root):
    scandir = _raw_scandir()
    roots = []
    try:
        with scandir(root) as it:
            for entry in it:
                if entry.name.startswith('smali') and entry.is_dir(follow_symlinks=False):
                    roots.append(Path(entry.path))
    except OSError:
        return []
    roots.sort()
    return roots


def _iter_smali_files(roots):
    scandir = _raw_scandir()
    result = []
    for root in roots:
        stack = [os.fspath(root)]
        while stack:
            cur = stack.pop()
            try:
                it = scandir(cur)
            except OSError:
                continue
            with it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.name.endswith('.smali'):
                            result.append(Path(entry.path))
                    except OSError:
                        continue
    result.sort()
    return result


def resolve_class_paths(root, owner):
    """Locate smali files defining exact descriptor `owner`, including baksmali case/reserved suffixes."""
    if not (owner.startswith('L') and owner.endswith(';') and len(owner) >= 3):
        raise RuntimeError('Invalid class descriptor: ' + owner)
    roots = _smali_roots(root)
    if not roots:
        return []
    parts = owner[1:-1].split('/')
    scandir = _raw_scandir()
    raw_open = _raw_open()
    dirs = [os.fspath(r) for r in roots]
    for seg in parts[:-1]:
        pat = re.compile(re.escape(seg) + r'#?(?:\.\d+)?', re.I)
        next_dirs = []
        for d in dirs:
            try:
                it = scandir(d)
            except OSError:
                continue
            with it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False) and pat.fullmatch(entry.name):
                            next_dirs.append(entry.path)
                    except OSError:
                        continue
        dirs = next_dirs
        if not dirs:
            break
    file_pat = re.compile(re.escape(parts[-1]) + r'#?(?:\.\d+)?\.smali', re.I)
    decl_pat = re.compile(r'^\.class\b[^\n]* ' + re.escape(owner) + r'\r?$', re.M)
    matched = []
    for d in dirs:
        try:
            it = scandir(d)
        except OSError:
            continue
        with it:
            for entry in it:
                try:
                    if not entry.is_file(follow_symlinks=False) or not file_pat.fullmatch(entry.name):
                        continue
                except OSError:
                    continue
                try:
                    with raw_open(entry.path, 'r', encoding='utf-8') as fh:
                        head = fh.read(4096)
                except OSError:
                    continue
                if decl_pat.search(head):
                    matched.append(Path(entry.path))
    matched.sort()
    return matched


def _candidate_smali(root, *, strings=(), prototypes=(), interfaces=()):
    roots = _smali_roots(root)
    if not roots or not (strings or prototypes or interfaces):
        return []
    rg = _find_rg()
    if rg:
        cmd = [rg, '-l', '--no-ignore', '--hidden']
        if not prototypes:
            cmd.append('-F')
            for s in strings:
                cmd.extend(['-e', '"' + s + '"'])
            for i in interfaces:
                cmd.extend(['-e', '.implements ' + i])
        else:
            for s in strings:
                cmd.extend(['-e', re.escape('"' + s + '"')])
            for i in interfaces:
                cmd.extend(['-e', re.escape('.implements ' + i)])
            for p in prototypes:
                cmd.extend(['-e', r'^\.method .*' + re.escape(p) + r'\r?$'])
        cmd.extend(['-g', '*.smali', '--', *map(str, roots)])
        proc = subprocess.run(cmd, text=True, encoding='utf-8', errors='replace', capture_output=True)
        if proc.returncode in (0, 1):
            return sorted(Path(line) for line in proc.stdout.splitlines() if line)
    return _iter_smali_files(roots)


def one(items, description):
    items = list(items)
    if len(items) != 1:
        examples = [str(getattr(item, 'ref', item)) for item in items[:4]]
        raise RuntimeError(f'{description}: expected one, got {len(items)}; {examples}')
    return items[0]


class Method:
    def __init__(self, owner, body):
        self.owner, self.body = owner, body
        header = body.splitlines()[0].split()
        self.signature = header[-1]
        self.name, self.proto = self.signature.split('(', 1)
        self.proto = '(' + self.proto
        self.flags = frozenset(header[1:-1])
        self.ref = owner + '->' + self.signature
        self.strings = frozenset(STRING.findall(body))
        self.calls = frozenset(m[2] + '->' + m[3] + m[4] for m in INVOKE.finditer(body))
        self.fields = frozenset(FIELD.findall(body))


class ClassInfo:
    def __init__(self, path, text):
        self.path, self.text = path, text
        self.owner = one(re.findall(r'^\.class[^\n]* (L[^;]+;)$', text, re.M), 'class descriptor')
        self.parent = one(re.findall(r'^\.super (L[^;]+;)$', text, re.M), 'superclass')
        self.interfaces = frozenset(re.findall(r'^\.implements (L[^;]+;)$', text, re.M))
        self.methods = [Method(self.owner, m.group()) for m in METHOD.finditer(text)]
        self.strings = frozenset(s for m in self.methods for s in m.strings)

    def method(self, signature):
        return one((m for m in self.methods if m.signature == signature), signature)


class SemanticIndex:
    def __init__(self, root, *, strings=(), prototypes=(), interfaces=()):
        self.root = Path(root)
        self.classes = {}
        self.scanned = 0
        raw_open = _raw_open()
        proto_tuple = tuple(prototypes)
        # Seed filtering limits memory; query candidates still span every smali DEX.
        for path in _candidate_smali(self.root, strings=strings, prototypes=prototypes, interfaces=interfaces):
            with raw_open(path, 'r', encoding='utf-8') as fh:
                text = fh.read()
            self.scanned += 1
            if not (any('"' + s + '"' in text for s in strings)
                    or any('.implements ' + i in text for i in interfaces)
                    or any(line.endswith(proto_tuple) for line in text.splitlines()
                           if proto_tuple and line.startswith('.method '))):
                continue
            self._add(ClassInfo(path, text))
        self.methods = [m for cls in self.classes.values() for m in cls.methods]
        self.callers = {}
        for method in self.methods:
            for target in method.calls:
                self.callers.setdefault(target, []).append(method)

    def _add(self, cls):
        if cls.owner in self.classes:
            raise RuntimeError('Duplicate class descriptor across DEX: ' + cls.owner)
        self.classes[cls.owner] = cls
        return cls

    def get_class(self, owner):
        if owner in self.classes:
            return self.classes[owner]
        path = one(resolve_class_paths(self.root, owner), owner)
        return self._add(ClassInfo(path, path.read_text()))

    def summary(self):
        return {'engine': 'smali-semantic-index-v1', 'scanned_classes': self.scanned,
                'indexed_classes': len(self.classes), 'indexed_methods': len(self.methods),
                'anchors': ['strings', 'prototypes', 'call_edges', 'field_resource_refs', 'register_flow'],
                'debug_metadata_required': False, 'fixed_dex_number': False}


def flow_calls(method, native):
    """Return each reachable invoke with must-proven argument origins.

    Joins retain only equal facts from every incoming path. Unmodelled producers
    erase facts; exception handlers start with no facts. Unsupported switch payloads
    explicitly stop the patch instead of accepting a guessed control-flow graph.
    """
    if re.search(r'^\s*\.(?:packed|sparse)-switch', method.body, re.M):
        raise RuntimeError('Switch register-flow needs an explicit adapter: ' + method.ref)
    layout = native.register_layout(method.body)
    def reg(value):
        return 'v' + str(layout['locals'] + int(value[1:])) if value.startswith('p') else value
    code, labels = [], {}
    depth = 0
    for line in method.body.splitlines()[1:]:
        line = line.strip()
        if line.startswith(('.annotation', '.subannotation', '.array-data')):
            depth += 1
        elif line.startswith(('.end annotation', '.end subannotation', '.end array-data')):
            depth -= 1
        elif not depth and line.startswith(':'):
            labels[line.split()[0]] = len(code)
        elif not depth and line and not line.startswith(('.', '#')):
            code.append(line)
    if not code:
        raise RuntimeError('Empty method: ' + method.ref)
    initial = {reg('p' + str(i)): ('parameter', i) for i in range(layout['parameter_words'])}
    states = {0: initial}
    work = deque([0])
    # Exception paths cannot inherit unproven facts from protected instructions.
    for label in re.findall(r'^\s*\.catch[^\n]*\}\s*(:\S+)', method.body, re.M):
        target = labels[label]
        states[target] = {}
        work.append(target)

    def args(raw):
        if '..' in raw:
            start, end = [reg(v.strip()) for v in raw.split('..')]
            return ['v' + str(i) for i in range(int(start[1:]), int(end[1:]) + 1)]
        return [reg(v.strip()) for v in raw.split(',') if v.strip()]

    def transfer(line, state):
        result = dict(state)
        opcode = line.split()[0]
        operands = re.match(r'\S+\s+([vp]\d+)(?:,\s*([vp]\d+))?', line)
        if opcode.startswith('move') and not opcode.startswith(('move-result', 'move-exception')):
            if operands:
                dest, src = reg(operands[1]), reg(operands[2])
                result.pop(dest, None)
                if opcode.startswith('move-wide'):
                    result.pop('v' + str(int(dest[1:]) + 1), None)
                if src in state: result[dest] = state[src]
        elif opcode.startswith('const-string'):
            result[reg(operands[1])] = ('string', one(STRING.findall(line), 'string literal'))
        elif operands and not opcode.startswith(('if-', 'return', 'throw', 'monitor-', 'check-cast', 'iput', 'sput', 'aput')):
            dest = reg(operands[1])
            result.pop(dest, None)
            if '-wide' in opcode:
                result.pop('v' + str(int(dest[1:]) + 1), None)
        return result

    while work:
        i = work.popleft()
        if i >= len(code): raise RuntimeError('Invalid flow target: ' + method.ref)
        line = code[i]
        after = transfer(line, states[i])
        if line.startswith(('return', 'throw')):
            successors = []
        elif line.startswith('goto'):
            successors = [labels[line.split()[-1]]]
        elif line.startswith('if-'):
            successors = [i + 1, labels[line.split()[-1]]]
        else:
            successors = [i + 1]
        for target in successors:
            if target >= len(code): raise RuntimeError('Method falls through: ' + method.ref)
            joined = after if target not in states else {k: v for k, v in states[target].items() if after.get(k) == v}
            if target not in states or joined != states[target]:
                states[target] = dict(joined)
                work.append(target)
    return [(i, m[2] + '->' + m[3] + m[4], [states[i].get(r) for r in args(m[1])])
            for i, line in enumerate(code) if i in states for m in [INVOKE.search(line)] if m]


def prove_dispatch(core, overload, tokens, native):
    comparisons = {}
    sources = set()
    for _, target, arguments in flow_calls(core, native):
        if target not in ('Ljava/lang/Object;->equals(Ljava/lang/Object;)Z',
                          'Ljava/lang/String;->equals(Ljava/lang/Object;)Z'):
            continue
        if len(arguments) != 2: continue
        for left, right in (arguments, arguments[::-1]):
            if left and left[0] == 'string' and left[1] in tokens and right == ('parameter', 1):
                comparisons[left[1]] = 'parameter 1 compared via equals'
            if left and left[0] == 'string' and left[1] in {'back_double_tap', 'back_triple_tap', 'long_press_power_key'} and right == ('parameter', 2):
                sources.add(left[1])
    missing = sorted(set(tokens) - comparisons.keys())
    if missing:
        raise RuntimeError('Cannot prove function parameter comparisons: ' + ', '.join(missing))
    if not sources:
        raise RuntimeError('Cannot prove shortcut source parameter comparisons')
    call = one((args for _, target, args in flow_calls(overload, native) if target == core.ref),
               'public overload to token dispatcher call edge')
    if call[:5] != [('parameter', i) for i in range(5)]:
        raise RuntimeError('Public overload reorders or changes shortcut arguments')
    # The public descriptor supplies exactly two String arguments. Core p1 is the
    # action token; p2 is preserved as the stock source argument, independent of names.
    return {'function_parameter': 1, 'source_parameter': 2,
            'source_comparisons': sorted(sources),
            'token_comparisons': comparisons, 'delegation': overload.ref + ' => ' + core.ref,
            'argument_order': 'receiver,p1,p2,p3,p4 preserved on all incoming paths'}
