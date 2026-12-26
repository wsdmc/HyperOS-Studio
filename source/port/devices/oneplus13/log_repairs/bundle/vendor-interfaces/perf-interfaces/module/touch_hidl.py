#!/usr/bin/env python3
"""Use fresh HIDL capability evidence for the two optional TouchFeature probes."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import difflib
import json
from pathlib import Path
import re
import sys

TARGETS = ('Lmiui/util/ITouchFeature;', 'Lcom/miui/powerkeeper/utils/TouchFeatureUtil;')
HIDL_NAMES = ('vendor.xiaomi.hw.touchfeature@1.0::ITouchFeature',
              'vendor.xiaomi.hardware.touchfeature@1.0::ITouchFeature')
HW_CALL = 'Landroid/os/HwBinder;->getService(Ljava/lang/String;Ljava/lang/String;)Landroid/os/IHwBinder;'
HELPER = 'op13GetOptionalTouchHidl(Ljava/lang/String;Ljava/lang/String;)Landroid/os/IHwBinder;'
METHODS = re.compile(r'(?ms)^\.method[^\n]*\n.*?^\.end method[^\n]*(?:\n|$)')
DEBUG = ('.line ', '.local ', '.end local ', '.restart local ', '.param ', '.end param', '.prologue', '.epilogue')


def helper_source(owner):
    # EMPTY is also returned on ACL denial: never cache it. listByInterface() has no
    # tryStartService side effect, unlike get(), and preserves registered
    # legacy/test services. Unknown evidence always enters the original call.
    return f'''.method private static {HELPER}
    .locals 2
    :op13_try_start
    const-string v0, "android.hidl.manager@1.0::IServiceManager"
    const-string v1, "default"
    invoke-static {{v0, v1}}, {HW_CALL}
    move-result-object v0
    if-eqz v0, :op13_original
    invoke-static {{v0, p0, p1}}, {owner}->op13TouchTransport(Landroid/os/IHwBinder;Ljava/lang/String;Ljava/lang/String;)I
    move-result v1
    if-nez v1, :op13_original
    invoke-static {{v0, p0, p1}}, {owner}->op13TouchRegistered(Landroid/os/IHwBinder;Ljava/lang/String;Ljava/lang/String;)Z
    move-result v0
    if-nez v0, :op13_original
    :op13_try_end
    .catch Ljava/lang/Exception; {{:op13_try_start .. :op13_try_end}} :op13_catch
    const/4 v0, 0x0
    return-object v0
    :op13_catch
    move-exception v0
    :op13_original
    invoke-static {{p0, p1}}, {HW_CALL}
    move-result-object v0
    return-object v0
.end method

.method private static op13TouchTransport(Landroid/os/IHwBinder;Ljava/lang/String;Ljava/lang/String;)I
    .locals 5
    new-instance v0, Landroid/os/HwParcel;
    invoke-direct {{v0}}, Landroid/os/HwParcel;-><init>()V
    new-instance v1, Landroid/os/HwParcel;
    invoke-direct {{v1}}, Landroid/os/HwParcel;-><init>()V
    :op13_try_start
    const-string v2, "android.hidl.manager@1.0::IServiceManager"
    invoke-virtual {{v0, v2}}, Landroid/os/HwParcel;->writeInterfaceToken(Ljava/lang/String;)V
    invoke-virtual {{v0, p1}}, Landroid/os/HwParcel;->writeString(Ljava/lang/String;)V
    invoke-virtual {{v0, p2}}, Landroid/os/HwParcel;->writeString(Ljava/lang/String;)V
    const/4 v2, 0x3
    const/4 v3, 0x0
    invoke-interface {{p0, v2, v0, v1, v3}}, Landroid/os/IHwBinder;->transact(ILandroid/os/HwParcel;Landroid/os/HwParcel;I)V
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->verifySuccess()V
    invoke-virtual {{v0}}, Landroid/os/HwParcel;->releaseTemporaryStorage()V
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->readInt8()B
    move-result v4
    :op13_try_end
    .catchall {{:op13_try_start .. :op13_try_end}} :op13_finally
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->release()V
    return v4
    :op13_finally
    move-exception v4
    invoke-virtual {{v0}}, Landroid/os/HwParcel;->releaseTemporaryStorage()V
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->release()V
    throw v4
.end method

.method private static op13TouchRegistered(Landroid/os/IHwBinder;Ljava/lang/String;Ljava/lang/String;)Z
    .locals 5
    new-instance v0, Landroid/os/HwParcel;
    invoke-direct {{v0}}, Landroid/os/HwParcel;-><init>()V
    new-instance v1, Landroid/os/HwParcel;
    invoke-direct {{v1}}, Landroid/os/HwParcel;-><init>()V
    :op13_try_start
    const-string v2, "android.hidl.manager@1.0::IServiceManager"
    invoke-virtual {{v0, v2}}, Landroid/os/HwParcel;->writeInterfaceToken(Ljava/lang/String;)V
    invoke-virtual {{v0, p1}}, Landroid/os/HwParcel;->writeString(Ljava/lang/String;)V
    const/4 v2, 0x5
    const/4 v3, 0x0
    invoke-interface {{p0, v2, v0, v1, v3}}, Landroid/os/IHwBinder;->transact(ILandroid/os/HwParcel;Landroid/os/HwParcel;I)V
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->verifySuccess()V
    invoke-virtual {{v0}}, Landroid/os/HwParcel;->releaseTemporaryStorage()V
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->readStringVector()Ljava/util/ArrayList;
    move-result-object v2
    const/4 v4, 0x1
    if-eqz v2, :op13_return
    invoke-virtual {{v2, p2}}, Ljava/util/ArrayList;->contains(Ljava/lang/Object;)Z
    move-result v4
    :op13_return
    :op13_try_end
    .catchall {{:op13_try_start .. :op13_try_end}} :op13_finally
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->release()V
    return v4
    :op13_finally
    move-exception v4
    invoke-virtual {{v0}}, Landroid/os/HwParcel;->releaseTemporaryStorage()V
    invoke-virtual {{v1}}, Landroid/os/HwParcel;->release()V
    throw v4
.end method
'''


def clean(line):
    chunks = re.split(r'("(?:[^"\\]|\\.)*")', line)
    for i in range(0, len(chunks), 2):
        if '#' in chunks[i]:
            chunks[i] = chunks[i].split('#', 1)[0]
            chunks = chunks[:i + 1]
            break
        chunks[i] = re.sub(r'\s+', ' ', chunks[i])
        chunks[i] = re.sub(r'\s*,\s*', ', ', chunks[i])
    result = ''.join(chunks).strip()
    result = re.sub(r'^const-string/jumbo\b', 'const-string', result)
    result = re.sub(r'^const/(?:4|16)\b', 'const', result)
    result = re.sub(r'^goto/(?:16|32)\b', 'goto', result)
    return result


@dataclass(frozen=True)
class Code:
    rows: tuple
    offsets: tuple
    labels: dict
    catches: tuple


def code(method):
    rows, offsets, labels, catches = [], [], {}, []
    offset = 0
    for raw in method.splitlines(keepends=True):
        line = clean(raw)
        if not line or line.startswith(('.method ', '.end method', '.locals ', '.registers ', *DEBUG)):
            pass
        elif line.startswith(':'):
            if line in labels:
                raise ValueError('duplicate label')
            labels[line] = len(rows)
        elif line.startswith(('.catch ', '.catchall ')):
            catches.append(line)
        elif line.startswith('.'):
            raise ValueError('unknown method directive: ' + line)
        else:
            rows.append(line)
            offsets.append((offset, offset + len(raw)))
        offset += len(raw)
    for row in rows:
        if row.startswith(('if-', 'goto ')):
            target = row.split(', ')[-1] if row.startswith('if-') else row.split()[-1]
            if target not in labels or labels[target] >= len(rows):
                raise ValueError('undefined or terminal branch label: ' + target)
    for catch in catches:
        positions = re.findall(r':\w+', catch)
        if len(positions) != 3 or any(label not in labels for label in positions):
            raise ValueError('undefined exception label')
        start, end, handler = (labels[label] for label in positions)
        if start >= end or end > len(rows) or handler >= len(rows):
            raise ValueError('invalid exception range')
    return Code(tuple(rows), tuple(offsets), labels, tuple(catches))


def signature(method):
    parsed = code(method)
    def normalize(row):
        parts = re.split(r'("(?:[^"\\]|\\.)*")', row)
        for i in range(0, len(parts), 2):
            def replace(match):
                if match[0] not in parsed.labels:
                    raise ValueError('undefined label: ' + match[0])
                return '@' + str(parsed.labels[match[0]])
            parts[i] = re.sub(r'(?<![\w/;])(:[A-Za-z_][\w]*)', replace, parts[i])
        return ''.join(parts)
    # Baksmali may annotate newly assembled framework methods with hidden-API
    # whitelist; it changes no access, instructions or return semantics.
    declaration = ' '.join(token for token in clean(method.splitlines()[0]).split() if token != 'whitelist')
    registers = [clean(row) for row in method.splitlines() if clean(row).startswith(('.locals ', '.registers '))]
    return declaration, tuple(registers), tuple(map(normalize, parsed.rows)), tuple(map(normalize, parsed.catches))


def locate(source, owner):
    matches = [match for match in METHODS.finditer(source)
               if clean(match[0].splitlines()[0]).split()[-1] == 'getSupportTouchFeatureVersion()I']
    if len(matches) != 1:
        raise ValueError('expected one support method')
    match = matches[0]
    access = clean(match[0].splitlines()[0]).split()
    if 'public' not in access or 'static' in access or 'abstract' in access or 'native' in access:
        raise ValueError('support method must remain public instance ()I')
    parsed = code(match[0])
    marker = owner + '->' + HELPER
    calls = [(i, row) for i, row in enumerate(parsed.rows) if HW_CALL in row or marker in row]
    if len(calls) != 2:
        raise ValueError('expected exactly two optional HIDL probes')
    rows = parsed.rows
    if not all(any('"' + name + '"' in row for row in rows) for name in HIDL_NAMES):
        raise ValueError('optional HIDL names changed')
    if not any('"vendor.xiaomi.hw.touchfeature.ITouchFeature/default"' in row for row in rows):
        raise ValueError('AIDL priority changed')
    aidl = [i for i, row in enumerate(rows) if 'Landroid/os/ServiceManager;->getService(' in row]
    if len(aidl) != 1 or aidl[0] >= calls[0][0]:
        raise ValueError('expected AIDL before both HIDL probes')
    ai = aidl[0]
    if ai + 2 >= len(rows):
        raise ValueError('truncated AIDL result/null edge')
    aidl_result = re.fullmatch(r'move-result-object ([vp]\d+)', rows[ai + 1])
    aidl_branch = re.fullmatch(r'if-eqz ([vp]\d+), (:\w+)', rows[ai + 2])
    if not aidl_result or not aidl_branch or aidl_result[1] != aidl_branch[1] or parsed.labels.get(aidl_branch[2]) != calls[0][0] - 1:
        raise ValueError('AIDL null edge changed')
    def path_to(start, stop=None):
        # These recognized blocks are straight-line paths, with optional routing
        # gotos/nops. Do not infer execution from the next textual return.
        path, seen = [], set()
        at = start
        while at != stop:
            if at in seen or not 0 <= at < len(rows):
                raise ValueError('cyclic or truncated support path')
            seen.add(at)
            row = rows[at]
            if row.startswith('goto '):
                at = parsed.labels[row.split()[-1]]
                continue
            if row == 'nop':
                at += 1
                continue
            if row.startswith(('if-', 'throw ')):
                raise ValueError('unexpected support path branch')
            path.append(at)
            if row.startswith('return '):
                if stop is not None:
                    raise ValueError('support fallback returns before its destination')
                return path
            at += 1
        return path

    def successful_path(start, diagnostic, version):
        path = path_to(start)
        if len(path) != 4:
            raise ValueError('successful version path changed')
        message = re.fullmatch(r'const-string ([vp]\d+), "' + re.escape(diagnostic) + '"', rows[path[0]])
        log = re.fullmatch(r'invoke-static \{([vp]\d+), ([vp]\d+)\}, Landroid/util/Slog;->i\(Ljava/lang/String;Ljava/lang/String;\)I', rows[path[1]])
        result = re.fullmatch(r'return ([vp]\d+)', rows[path[3]])
        if not message or not log or log[2] != message[1] or not result or rows[path[2]] != f'const {result[1]}, 0x{version:x}':
            raise ValueError('successful version return changed')
        return path

    successful_path(ai + 3, 'current device and process support AIDL v1 service', 3)
    if len(rows) < 2 or not rows[-1].startswith('return ') or rows[-2] != 'const ' + rows[-1][7:] + ', 0x0':
        raise ValueError('unsupported zero return changed')
    declarations = [clean(row) for row in match[0].splitlines() if clean(row).startswith(('.locals ', '.registers '))]
    register_count = re.fullmatch(r'\.(locals|registers) (\d+)', declarations[0]) if len(declarations) == 1 else None
    if not register_count:
        raise ValueError('unknown support method register layout')
    parameter_at = int(register_count[2]) - (register_count[1] == 'registers')
    if parameter_at < 0:
        raise ValueError('invalid support method register layout')
    def physical(reg):
        return int(reg[1:]) + (parameter_at if reg.startswith('p') else 0)
    def writes(row, reg):
        if row.startswith(('invoke-', 'if-', 'return', 'goto', 'throw', 'monitor-', 'iput', 'sput')):
            return False
        destination = re.match(r'[\w/-]+ ([vp]\d+)(?:,|$)', row)
        return bool(destination and physical(destination[1]) == physical(reg))
    def defines_string(at, reg, value):
        definition = re.fullmatch(r'const-string ([vp]\d+), "' + re.escape(value) + '"', rows[at]) if at >= 0 else None
        return bool(definition and physical(definition[1]) == physical(reg))
    def reaching_definitions(reg, target):
        incoming = [set() for _ in rows]
        incoming[0].add(-1)
        pending = [0]
        while pending:
            at = pending.pop()
            row = rows[at]
            normal = {at} if writes(row, reg) else incoming[at]
            successors = []
            if row.startswith('goto '):
                successors.append((parsed.labels[row.split()[-1]], normal))
            elif not row.startswith(('return ', 'throw ')):
                if at + 1 < len(rows):
                    successors.append((at + 1, normal))
                if row.startswith('if-'):
                    successors.append((parsed.labels[row.split(', ')[-1]], normal))
            # Exception paths see the register state before a throwing op.
            if row.startswith(('invoke-', 'new-instance', 'const-string')):
                for catch in parsed.catches:
                    start, end, handler = re.findall(r':\w+', catch)
                    if parsed.labels[start] <= at < parsed.labels[end]:
                        successors.append((parsed.labels[handler], incoming[at]))
            for successor, definitions in successors:
                before = len(incoming[successor])
                incoming[successor].update(definitions)
                if len(incoming[successor]) != before:
                    pending.append(successor)
        return incoming[target]
    unsupported = [i for i, row in enumerate(rows) if re.fullmatch(r'const-string [vp]\d+, "current device and process not support, v1/v2 HIDL service and v1 AIDL service not found"', row)]
    if len(unsupported) != 1:
        raise ValueError('existing unsupported diagnostic changed')
    unsupported_at = unsupported[0]
    unsupported_path = path_to(unsupported_at)
    if unsupported_path != list(range(len(rows) - 4, len(rows))) or not re.fullmatch(r'invoke-static \{([vp]\d+), ' + rows[unsupported_at].split()[1].rstrip(',') + r'\}, Landroid/util/Slog;->e\(Ljava/lang/String;Ljava/lang/String;\)I', rows[unsupported_at + 1]):
        raise ValueError('unsupported diagnostic/zero path changed')

    # Require the original two typed exception edges per probe. Catchall or
    # broader/different handlers are an unknown structure, even on repeat runs.
    exception_edges = []
    for catch in parsed.catches:
        edge = re.fullmatch(r'\.catch (L[\w/$]+;) \{(:\w+) \.\. (:\w+)\} (:\w+)', catch)
        if not edge:
            raise ValueError('HIDL original exception type changed')
        exception_edges.append((edge[1], *(parsed.labels[edge[j]] for j in (2, 3, 4))))
    if len(exception_edges) != 4:
        raise ValueError('HIDL original exception edge count changed')
    handlers = {handler for _, _, _, handler in exception_edges}
    # A move-exception must only be entered by exception dispatch, never by a
    # normal branch or fallthrough from the method entry.
    pending, reachable = [0], set()
    while pending:
        at = pending.pop()
        if at in reachable:
            continue
        reachable.add(at)
        row = rows[at]
        if at in handlers or row.startswith('move-exception '):
            raise ValueError('normal support path enters exception handler')
        if row.startswith('goto '):
            pending.append(parsed.labels[row.split()[-1]])
        elif not row.startswith(('return ', 'throw ')):
            if at + 1 < len(rows):
                pending.append(at + 1)
            if row.startswith('if-'):
                pending.append(parsed.labels[row.split(', ')[-1]])

    for probe, ((i, row), name) in enumerate(zip(calls, HIDL_NAMES)):
        invoke = re.fullmatch(r'invoke-static \{([vp]\d+), ([vp]\d+)\}, (.+)', row)
        result = re.fullmatch(r'move-result-object ([vp]\d+)', rows[i + 1]) if i + 2 < len(rows) else None
        branch = re.fullmatch(r'if-eqz ([vp]\d+), (:\w+)', rows[i + 2]) if i + 2 < len(rows) else None
        if not invoke or not result or not branch or result[1] != branch[1] or branch[2] not in parsed.labels:
            raise ValueError('HIDL argument/result/null fallback changed')
        fallback = calls[1][0] - 1 if probe == 0 else unsupported_at
        if path_to(parsed.labels[branch[2]], fallback):
            raise ValueError('HIDL null fallback destination changed')
        definitions = reaching_definitions(invoke[1], i)
        if len(definitions) != 1 or any(not defines_string(at, invoke[1], name) for at in definitions):
            raise ValueError('HIDL input name provenance changed')
        # Reaching the support block consumes a previously loaded "default".
        definitions = reaching_definitions(invoke[2], i)
        if len(definitions) != 1 or any(not defines_string(at, invoke[2], 'default') for at in definitions):
            raise ValueError('HIDL instance provenance changed')
        expected_version = 2 if name == HIDL_NAMES[0] else 1
        success = successful_path(i + 3, f'current device and process support v{expected_version} service', expected_version)
        edges = [(kind, start, end, handler) for kind, start, end, handler in exception_edges if start <= i < end]
        if len(edges) != 2 or {kind for kind, _, _, _ in edges} != {'Landroid/os/RemoteException;', 'Ljava/util/NoSuchElementException;'} or any(start != i - 1 or end != success[2] for _, start, end, _ in edges):
            raise ValueError('HIDL original exception edge changed')
        for kind, _, _, handler in edges:
            path = path_to(handler, fallback)
            exception = re.fullmatch(r'move-exception ([vp]\d+)', rows[path[0]]) if path else None
            if not exception:
                raise ValueError('HIDL exception handler entry changed')
            if kind == 'Landroid/os/RemoteException;':
                if len(path) != 2 or rows[path[1]] != f'invoke-virtual {{{exception[1]}}}, Landroid/os/RemoteException;->printStackTrace()V':
                    raise ValueError('HIDL RemoteException diagnostic/fallback changed')
            else:
                message = re.fullmatch(r'move-result-object ([vp]\d+)', rows[path[2]]) if len(path) == 4 else None
                if not message or rows[path[1]] != f'invoke-virtual {{{exception[1]}}}, Ljava/lang/Object;->toString()Ljava/lang/String;' or not re.fullmatch(r'invoke-static \{[vp]\d+, ' + message[1] + r'\}, Landroid/util/Slog;->e\(Ljava/lang/String;Ljava/lang/String;\)I', rows[path[3]]):
                    raise ValueError('HIDL NoSuchElementException diagnostic/fallback changed')
    return match, parsed, calls


def transform(source, owner):
    declarations = [clean(row) for row in source.splitlines() if row.startswith('.class ')]
    if len(declarations) != 1 or declarations[0].split()[-1] != owner:
        raise ValueError('current class identity changed')
    match, parsed, calls = locate(source, owner)
    expected_helpers = helper_source(owner)
    has_marker = 'op13GetOptionalTouchHidl' in source or 'op13TouchTransport' in source or 'op13TouchRegistered' in source
    if has_marker:
        expected = list(METHODS.finditer(expected_helpers))
        for template in expected:
            name = clean(template[0].splitlines()[0]).split()[-1]
            candidates = [m for m in METHODS.finditer(source) if clean(m[0].splitlines()[0]).split()[-1] == name]
            if len(candidates) != 1 or signature(candidates[0][0]) != signature(template[0]):
                raise ValueError('partial or conflicting helper: ' + name)
        if any(owner + '->' + HELPER not in row for _, row in calls):
            raise ValueError('partial HIDL call replacement')
        if source.count('->' + HELPER) != 2:
            raise ValueError('unexpected helper users')
        if source.count('->op13TouchTransport(') != 1 or source.count('->op13TouchRegistered(') != 1:
            raise ValueError('unexpected capability helper users')
        return source, 'already_applied'
    changed = match[0]
    for i, _ in reversed(calls):
        start, end = parsed.offsets[i]
        raw = changed[start:end]
        changed = changed[:start] + raw.replace(HW_CALL, owner + '->' + HELPER) + changed[end:]
    restored = changed.replace(owner + '->' + HELPER, HW_CALL)
    if restored != match[0]:
        raise ValueError('unexpected change outside exact call targets')
    out = source[:match.start()] + changed + source[match.end():]
    out = out.rstrip('\n') + '\n\n' + expected_helpers
    transform(out, owner)  # Verify complete idempotent state before caller writes.
    return out, 'applied'


def patch_decoded(decoded, record, entries):
    decoded, record, entries = map(Path, (decoded, record, entries))
    if decoded.is_symlink() or not decoded.is_dir():
        raise ValueError('decoded input must be a real directory')
    planned, changes = [], []
    previous = entries.read_text().splitlines() if entries.exists() else []
    if any(not re.fullmatch(r'classes(?:[2-9]|[1-9][0-9]+)?\.dex', row) for row in previous):
        raise ValueError('unknown changed entry')
    for owner in TARGETS:
        matches = list(decoded.glob('smali*/' + owner[1:-1] + '.smali'))
        if len(matches) > 1:
            raise ValueError('multiple class candidates across DEX: ' + owner)
        if not matches:
            continue
        target = matches[0]
        if any(item.is_symlink() for item in (target, *target.parents)):
            raise ValueError('symlink input')
        before = target.read_text(encoding='utf-8')
        after, state = transform(before, owner)
        prefix = target.relative_to(decoded).parts[0]
        if not re.fullmatch(r'smali(?:_classes(?:[2-9]|[1-9][0-9]+))?', prefix):
            raise ValueError('unknown DEX folder')
        dex = 'classes.dex' if prefix == 'smali' else prefix[6:] + '.dex'
        if before != after:
            changes.append(dex)
        planned.append((target, before, after, state))
    if len(planned) != 1:
        raise ValueError(f'Current carrier requires one TouchFeature target, found {len(planned)}; no decoded writes')
    cumulative = list(dict.fromkeys(previous + changes))
    result = {'states': {str(target.relative_to(decoded)): state for target, _, _, state in planned},
              'state': 'missing_target_skipped' if not planned else 'ok',
              'changed_dex': list(dict.fromkeys(changes)), 'previous_entries': previous,
              'cumulative_entries': cumulative, 'device_tested': False,
              'behavior': 'fresh transport/listByInterface; EMPTY may mean ACL denial; no cache; unknown and registered legacy use original call; AIDL preserved'}
    record.mkdir(parents=True, exist_ok=True)
    entries.parent.mkdir(parents=True, exist_ok=True)
    patch = ''
    for target, before, after, _ in planned:
        relative = target.relative_to(decoded)
        for stage, text in (('before', before), ('after', after)):
            evidence = record / 'smali' / stage / relative
            evidence.parent.mkdir(parents=True, exist_ok=True)
            evidence.write_text(text, encoding='utf-8', newline='\n')
        patch += ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), fromfile='a/' + target.relative_to(decoded).as_posix(), tofile='b/' + target.relative_to(decoded).as_posix()))
        if before != after:
            target.write_text(after, encoding='utf-8', newline='\n')
    entries.write_text(''.join(row + '\n' for row in cumulative), encoding='utf-8')
    (record / 'touch-hidl.patch').write_text(patch, encoding='utf-8')
    (record / 'touch-hidl.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('decoded', type=Path)
    parser.add_argument('record', type=Path)
    parser.add_argument('entries', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(patch_decoded(args.decoded, args.record, args.entries)))
    except (OSError, ValueError) as error:
        print('TouchFeature: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
