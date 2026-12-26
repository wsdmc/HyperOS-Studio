"""Patch only the proven Bluetooth JNI lifecycle edge in the current APK."""
from pathlib import Path
import argparse
import json
import os
import re
import sys

CLASS = 'com/android/bluetooth/btservice/AdapterService'
HELPER = 'com/android/bluetooth/btservice/RomLhdcBridge'
MARKER = 'L' + HELPER + ';->install()V'
LOAD = 'Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V'
FIELD = 'SOURCE_CODEC_TYPE_LHDCV5:I'
METHOD = re.compile(r'(?ms)^\s*\.method\s+([^\n]+)\n(.*?)^\s*\.end method\s*$')
REGISTER = re.compile(r'[vp]\d+$')
DEBUG = re.compile(r'^\.(?:line\b|local\b|end local\b|restart local\b|prologue\b|epilogue\b)')


def helper_source(codec):
    return '''.class public final Lcom/android/bluetooth/btservice/RomLhdcBridge;
.super Ljava/lang/Object;

.method private static native nativeInstall(I)I
.end method

.method public static synchronized install()V
    .locals 3
    :try_start
    const-string v0, "rom_lhdc"
    invoke-static {v0}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V
    const/16 v0, CODEC
    invoke-static {v0}, Lcom/android/bluetooth/btservice/RomLhdcBridge;->nativeInstall(I)I
    move-result v0
    if-gtz v0, :done
    const-string v1, "RomLhdcBridge"
    const-string v2, "LHDC encoder interface unavailable; inspect native status"
    invoke-static {v1, v2}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I
    :try_end
    .catch Ljava/lang/LinkageError; {:try_start .. :try_end} :error
    :done
    return-void
    :error
    move-exception v0
    const-string v1, "RomLhdcBridge"
    const-string v2, "Cannot load ROM LHDC encoder"
    invoke-static {v1, v2, v0}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
    return-void
.end method
'''.replace('CODEC', hex(codec))


def clean(line):
    """Remove comments without changing quoted strings."""
    quoted = escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif char == '\\' and quoted:
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == '#' and not quoted:
            return line[:index].strip()
    return line.strip()


def rows(text):
    result = []
    offset = 0
    for raw in text.splitlines(keepends=True):
        line = clean(raw)
        if line and not DEBUG.match(line):
            result.append((line, offset, offset + len(raw.rstrip('\r\n'))))
        offset += len(raw)
    return result


def normalize(line):
    parts = re.split(r'("(?:[^"\\]|\\.)*")', line)
    for index in range(0, len(parts), 2):
        part = re.sub(r'\s+', ' ', parts[index]).strip()
        part = re.sub(r'\s*,\s*', ',', part)
        part = re.sub(r'\{\s*', '{', part)
        part = re.sub(r'\s*\}', '}', part)
        parts[index] = part
    normalized = ''.join(parts)
    # DEX string-table growth can make apktool emit the equivalent jumbo form.
    normalized = re.sub(r'^const-string/jumbo ', 'const-string ', normalized)
    constant = re.fullmatch(r'const(?:/4|/16)? ([vp]\d+),(-?(?:0x[0-9a-fA-F]+|\d+))', normalized)
    if constant:
        normalized = 'const ' + constant[1] + ',' + str(int(constant[2], 0))
    return normalized


def safe(path, *, directory=False, file=False):
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError('Symlink input/output path rejected: ' + str(item))
    if directory and not path.is_dir():
        raise ValueError('Decoded directory missing: ' + str(path))
    if file and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError('Expected an independent smali file: ' + str(path))
    return path


def dex_for(path, decoded):
    root = path.relative_to(decoded).parts[0]
    if root == 'smali':
        return 'classes.dex'
    match = re.fullmatch(r'smali_classes([2-9]|[1-9]\d+)', root)
    if not match:
        raise ValueError('Unknown decoded DEX directory: ' + root)
    return 'classes' + match[1] + '.dex'


def class_targets(decoded):
    found = {CLASS: [], HELPER: []}
    roots = sorted(path for path in decoded.iterdir() if path.name.startswith('smali'))
    if not roots:
        raise ValueError('Decoded APK has no smali roots')
    for root in roots:
        safe(root, directory=True)
        dex_for(root / 'placeholder.smali', decoded)
        for path in sorted(root.rglob('*.smali')):
            safe(path, file=True)
            # Class definitions, not file names, determine DEX ownership.
            with path.open(encoding='utf-8') as stream:
                declaration = None
                for raw in stream:
                    line = clean(raw)
                    if line.startswith('.class '):
                        declaration = line.split()[-1]
                        break
            if declaration in ('L' + CLASS + ';', 'L' + HELPER + ';'):
                name = declaration[1:-1]
                if path.relative_to(root).as_posix() != name + '.smali':
                    raise ValueError('Target class path disagrees with declaration: ' + str(path))
                found[name].append(path)
    if len(found[CLASS]) != 1 or len(found[HELPER]) > 1:
        raise ValueError('AdapterService/helper class definitions must be unique')
    return found


def reachable_rows(body):
    """Prove ordinary entry flow; do not infer reachability through handlers/data."""
    labels = {}
    payload = False
    data = set()
    for index, (line, _, _) in enumerate(body):
        if line.startswith(('.packed-switch ', '.sparse-switch', '.array-data ')):
            payload = True
        if payload:
            data.add(index)
        if line.startswith(('.end packed-switch', '.end sparse-switch', '.end array-data')):
            payload = False
        if not payload and line.startswith(':'):
            if line in labels:
                raise ValueError('Method has duplicate control-flow labels')
            labels[line] = index
    reached = set()
    pending = [0] if body else []
    while pending:
        index = pending.pop()
        if index in reached or index >= len(body) or index in data:
            continue
        reached.add(index)
        line = body[index][0]
        opcode = line.split(' ', 1)[0]
        if opcode.startswith('return') or opcode == 'throw':
            continue
        if opcode.startswith(('packed-switch', 'sparse-switch')):
            # Unknown switch inputs are outside the proven lifecycle contract.
            continue
        if opcode.startswith(('goto', 'if-')):
            target = re.search(r'\s(:[A-Za-z0-9_]+)$', line)
            if target is None or target[1] not in labels:
                raise ValueError('Method branch target is not a unique current label')
            pending.append(labels[target[1]])
            if opcode.startswith('goto'):
                continue
        pending.append(index + 1)
    return reached


def load_edge(text):
    meaningful = rows(text)
    candidates = []
    for index, (line, _, _) in enumerate(meaningful[:-1]):
        constant = re.fullmatch(r'const-string(?:/jumbo)?\s+([vp]\d+),\s*"bluetooth_jni"', line)
        if not constant:
            continue
        invoke = normalize(meaningful[index + 1][0])
        if invoke == 'invoke-static {' + constant[1] + '},' + LOAD:
            candidates.append(index + 1)
    if len(candidates) != 1:
        raise ValueError('Expected one proven System.loadLibrary(bluetooth_jni) edge')
    index = candidates[0]
    start, end = meaningful[index][1:]
    methods = [method for method in METHOD.finditer(text)
               if method.start(2) <= start < method.end(2)]
    if len(methods) != 1:
        raise ValueError('JNI load edge is outside one concrete method')
    header = methods[0][1].split()
    if 'native' in header or 'abstract' in header:
        raise ValueError('JNI load method has unsupported flags')
    body = rows(methods[0][2])
    load_row = next(i for i, (_, begin, _) in enumerate(body)
                    if begin + methods[0].start(2) == start)
    if load_row not in reachable_rows(body):
        raise ValueError('JNI load edge is not reachable from the current method entry')
    references = [i for i, (line, _, _) in enumerate(meaningful) if 'L' + HELPER + ';' in line]
    installed = bool(references)
    if installed and (references != [index + 1] or
                      normalize(meaningful[index + 1][0]) != 'invoke-static {},' + MARKER):
        raise ValueError('Existing bridge call is not the unique adjacent JNI lifecycle edge')
    return end, installed


def parameter_words(signature):
    descriptor = signature[signature.index('(') + 1:signature.index(')')]
    words = 0
    while descriptor:
        char, descriptor = descriptor[0], descriptor[1:]
        if char == '[':
            while descriptor.startswith('['):
                descriptor = descriptor[1:]
            if descriptor.startswith('L'):
                end = descriptor.find(';')
                if end < 0:
                    raise ValueError('Malformed constructor descriptor')
                descriptor = descriptor[end + 1:]
            elif descriptor and descriptor[0] in 'ZBSCIFJD':
                descriptor = descriptor[1:]
            else:
                raise ValueError('Malformed constructor array descriptor')
            words += 1
        elif char == 'L':
            end = descriptor.find(';')
            if end < 0:
                raise ValueError('Malformed constructor descriptor')
            descriptor = descriptor[end + 1:]
            words += 1
        elif char in 'ZBSCIFJD':
            words += 2 if char in 'JD' else 1
        else:
            raise ValueError('Malformed constructor descriptor')
    return words


def codec_id(decoded):
    assignments = []
    for path in sorted(decoded.glob('smali*/com/android/bluetooth/a2dp/*.smali')):
        safe(path, file=True)
        text = path.read_text(encoding='utf-8')
        if FIELD not in text:
            continue
        declaration = [line for line, _, _ in rows(text) if line.startswith('.class ')]
        if len(declaration) != 1:
            raise ValueError('Codec field owner has ambiguous class declaration')
        owner = declaration[0].split()[-1]
        for method in METHOD.finditer(text):
            signature = method[1].split()[-1]
            if not signature.startswith('<init>('):
                continue
            body = rows(method[2])
            reached = reachable_rows(body)
            known = {'p0': ('this', owner)}
            allocation = [line for line, _, _ in body if line.startswith(('.locals ', '.registers '))]
            if len(allocation) != 1:
                raise ValueError('Codec constructor register allocation is ambiguous')
            allocation_kind, allocation_count = allocation[0].split()
            count = int(allocation_count, 0)
            params = parameter_words(signature) + 1
            local_count = count if allocation_kind == '.locals' else count - params
            if local_count < 0:
                raise ValueError('Codec constructor register allocation is invalid')
            # p/v names can refer to the same physical word. Kill both aliases.
            aliases = {}
            for index in range(params):
                parameter, physical = 'p' + str(index), 'v' + str(local_count + index)
                aliases[parameter], aliases[physical] = physical, parameter
            known[aliases['p0']] = known['p0']
            def assign(register, value=None):
                for item in (register, aliases.get(register)):
                    if item:
                        known.pop(item, None)
                        if value is not None:
                            known[item] = value
            for index, (line, _, _) in enumerate(body):
                if line.startswith(':'):
                    known.clear()
                    continue
                if line.startswith('.'):
                    continue
                store = re.fullmatch(r'iput\s+([vp]\d+),\s*([vp]\d+),\s*(L[^;]+;)->' + FIELD, line)
                if store:
                    if index not in reached:
                        raise ValueError('LHDC codec ID store is not reachable from the current constructor entry')
                    value = known.get(store[1])
                    receiver = known.get(store[2])
                    if store[3] != owner or receiver != ('this', owner) or value is None or value[0] != 'integer':
                        raise ValueError('LHDC codec ID store lacks proven current integer/this provenance')
                    assignments.append(value[1])
                    continue
                if index not in reached:
                    continue
                opcode, _, operands = line.partition(' ')
                if opcode.startswith(('if-', 'goto', 'packed-switch', 'sparse-switch')):
                    known.clear()
                    continue
                if opcode.startswith(('invoke-', 'return', 'iput', 'sput', 'aput', 'monitor-', 'filled-new-array', 'fill-array-data', 'throw')) or opcode == 'nop':
                    continue
                destination = operands.split(',', 1)[0].strip()
                if not REGISTER.fullmatch(destination):
                    raise ValueError('Unsupported codec constructor instruction: ' + opcode)
                constant = re.fullmatch(r'const(?:/4|/16)?\s+([vp]\d+),\s*(-?(?:0x[0-9a-fA-F]+|\d+))', line)
                move = re.fullmatch(r'move(?:/from16|/16|-object(?:/from16|/16)?)?\s+([vp]\d+),\s*([vp]\d+)', line)
                value = ('integer', int(constant[2], 0)) if constant else known.get(move[2]) if move else None
                if move and value is not None and (('object' in opcode) != (value[0] == 'this')):
                    value = None
                assign(destination, value)
                if 'wide' in opcode:
                    assign(destination[0] + str(int(destination[1:]) + 1))
    if not assignments or len(set(assignments)) != 1 or not 0 < assignments[0] <= 32767:
        raise ValueError('Cannot derive one supported LHDC V5 codec ID from current named field stores')
    return assignments[0]


def helper_semantics(text):
    methods = list(METHOD.finditer(text))
    result = {}
    for method in methods:
        header = method[1].split()
        name = header[-1]
        if name in result:
            raise ValueError('Helper method is duplicated')
        normalized = []
        labels = {}
        for line, _, _ in rows(method[2]):
            if line.startswith('.registers ') and name == 'install()V':
                line = '.locals ' + line.split()[-1]
            value = normalize(line)
            value = re.sub(r':[A-Za-z0-9_]+', lambda match: labels.setdefault(match[0], ':label' + str(len(labels))), value)
            normalized.append(value)
        result[name] = (frozenset(header[:-1]), normalized)
    outside = text
    for method in reversed(methods):
        outside = outside[:method.start()] + outside[method.end():]
    declarations = [normalize(line) for line, _, _ in rows(outside) if not line.startswith('.source ')]
    # Debug/source decoration and method ordering are immaterial; instructions,
    # registers, linkage declarations and catch topology must match the owner.
    return declarations, result


def patch(decoded, report):
    decoded = safe(decoded, directory=True)
    report = safe(report)
    if report.is_relative_to(decoded) or not report.parent.is_dir() or (report.exists() and
            (not report.is_file() or report.stat().st_nlink != 1)):
        raise ValueError('Report must be an independent file outside decoded APK')
    targets = class_targets(decoded)
    adapter = targets[CLASS][0]
    text = adapter.read_text(encoding='utf-8')
    end, installed = load_edge(text)
    codec = codec_id(decoded)
    expected_helper = helper_source(codec)
    helper = targets[HELPER][0] if targets[HELPER] else adapter.parents[len(CLASS.split('/')) - 1] / (HELPER + '.smali')
    if bool(targets[HELPER]) != installed:
        raise ValueError('Partial lifecycle bridge state: call/helper must both exist or both be absent')
    if targets[HELPER] and helper_semantics(helper.read_text(encoding='utf-8')) != helper_semantics(expected_helper):
        raise ValueError('Existing lifecycle helper differs from the current owned semantic contract')
    safe(helper)
    if not targets[HELPER] and helper.exists():
        raise ValueError('Reserved helper path contains an unknown class/file')
    if helper.exists():
        safe(helper, file=True)
    dex = dex_for(adapter, decoded)
    helper_dex = dex_for(helper, decoded)
    changed = []
    # Every source, anchor, helper and output contract has passed before writes.
    if not installed:
        new_text = text[:end] + '\n\n    invoke-static {}, ' + MARKER + text[end:]
        helper.parent.mkdir(parents=True, exist_ok=True)
        adapter.write_text(new_text, encoding='utf-8', newline='\n')
        helper.write_text(expected_helper, encoding='utf-8', newline='\n')
        changed = sorted({dex, helper_dex})
    result = {'schema': 2, 'status': 'already_patched' if installed else 'patched',
              'class': CLASS, 'anchor': 'System.loadLibrary(bluetooth_jni)',
              'codec_id': codec, 'dex': dex, 'helper': HELPER, 'helper_dex': helper_dex,
              'changed_entries': changed, 'current_input': True,
              'unknown_helper_overwritten': False}
    report.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8', newline='\n')
    return dex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('decoded', type=Path)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    try:
        print(patch(args.decoded, args.report))
    except (ValueError, OSError, UnicodeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()

