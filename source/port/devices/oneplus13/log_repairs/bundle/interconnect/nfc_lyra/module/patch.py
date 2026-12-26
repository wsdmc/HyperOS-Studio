"""Gate only MiShare's optional MiTouch start/cancel calls on NFC's real flag."""
from pathlib import Path
import argparse
import importlib.util
import json
import re

FLAG = 'ro.vendor.nfc.mitouch'
GET = 'get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;'
REFLECT = 'Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;'
EQUALS = 'Ljava/lang/String;->equals(Ljava/lang/Object;)Z'


def helpers(port):
    spec = importlib.util.spec_from_file_location('interconnect_native_smali', Path(port) / 'tools/native_smali.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def owner(text, h):
    return h.one(re.findall(r'^\.class[^\n]* (L[^;]+;)$', text, re.M), 'class descriptor')


def validate_getter(body, class_owner, h):
    spec = importlib.util.spec_from_file_location('interconnect_getter_flow', Path(__file__).with_name('getter_flow.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.validate(body, class_owner, h)


def discover(decoded, h):
    adapters = []
    getters = []
    classes = {}
    for path in sorted(Path(decoded).glob('smali*/**/*.smali')):
        text = path.read_text(encoding='utf-8')
        if '\x00' in text:
            raise RuntimeError('NUL in current DEX decode: ' + str(path))
        classes.setdefault(owner(text, h), []).append((path, text))
        if all('"' + verb + 'MtaIntent called successfully"' in text for verb in ('start', 'cancel')):
            adapters.append((path, text))
        if not ('Landroid/os/SystemProperties;->' + GET in text or REFLECT in text) or '->isSupportGet:Z' not in text:
            continue
        for method in h.METHOD.finditer(text):
            body = method.group()
            if not re.search(r'\bstatic\b.*\(Ljava/lang/String;Ljava/lang/String;\)Ljava/lang/String;$', body.splitlines()[0]):
                continue
            rows = [row[2] for row in h.semantic_rows(body)]
            if any('Landroid/os/SystemProperties;->' + GET in row or REFLECT in row for row in rows) and any('->isSupportGet:Z' in row for row in rows):
                class_owner = owner(text, h)
                validate_getter(body, class_owner, h)
                getters.append(class_owner + '->' + body.splitlines()[0].split()[-1])
    path, text = h.one(adapters, 'MiUnionNfcAdapter start/cancel owner')
    getter = h.one(getters, 'existing String SystemProperties forwarding getter')
    methods = {}
    for verb in ('start', 'cancel'):
        matches = []
        for method in h.METHOD.finditer(text):
            body = method.group()
            rows = [row[2] for row in h.semantic_rows(body)]
            semantic = '\n'.join(rows)
            if all('"' + item + '"' in semantic for item in (
                    'MiUnionNfcAdapter', verb + 'MtaIntent called successfully', 'Failed to call ' + verb + 'MtaIntent: ')):
                if not body.splitlines()[0].endswith('()V') or ' static ' in body.splitlines()[0]:
                    raise RuntimeError('Unknown MiTouch wrapper prototype')
                if sum(REFLECT in row for row in rows) != 1 or not any('.catch Ljava/lang/Exception;' in row for row in rows):
                    raise RuntimeError('Unknown MiTouch reflection/error flow')
                if not any('Ljava/lang/reflect/Method;' in row and row.startswith('iget-object ') for row in rows):
                    raise RuntimeError('Missing reflected MiTouch method field')
                if h.register_layout(body)['locals'] < 2:
                    raise RuntimeError('MiTouch wrapper needs two initial scratch locals')
                matches.append(method)
        methods[verb] = h.one(matches, verb + ' MiTouch wrapper')
    if methods['start'].start() == methods['cancel'].start():
        raise RuntimeError('MiTouch wrappers alias unexpectedly')
    spec = importlib.util.spec_from_file_location('interconnect_wrapper_flow', Path(__file__).with_name('wrapper_flow.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.validate(text, methods, getter, h, guard_present, classes)
    return path, text, getter, methods


def guard_present(body, getter, h):
    """Validate the property/result/return edges independently of DEX formatting.

    Register aliases are resolved against this method's current frame. Every
    guard destination must be a local, so no spelling can hide a receiver write.
    canonical_code resolves labels to executable indices, including try edges.
    """
    layout = h.register_layout(body)
    labels = [row[2] for row in h.semantic_rows(body) if row[2].startswith(':')]
    if len(labels) != len(set(labels)):
        raise RuntimeError('Duplicate labels in MiTouch wrapper')
    rows = h.canonical_code(body)
    if not any('"' + FLAG + '"' in row for row in rows):
        return False
    if sum('"' + FLAG + '"' in row for row in rows) != 1 or len(rows) < 10:
        raise RuntimeError('Duplicate/incomplete MiTouch capability guard')

    def physical(register):
        match = re.fullmatch(r'([vp])(\d+)', register)
        if not match:
            raise RuntimeError('Unknown MiTouch guard register')
        value = int(match[2]) + (layout['locals'] if match[1] == 'p' else 0)
        if value >= layout['total']:
            raise RuntimeError('MiTouch guard register outside method frame')
        return value

    def destination(row, opcode):
        match = re.fullmatch(re.escape(opcode) + r' ([vp]\d+)', row)
        if not match or physical(match[1]) >= layout['locals']:
            raise RuntimeError('MiTouch guard would overwrite incoming receiver')
        if physical(match[1]) > 255:
            raise RuntimeError('MiTouch guard destination exceeds instruction encoding')
        return physical(match[1])

    def string(row, value):
        match = re.fullmatch(r'const-string ([vp]\d+), "' + re.escape(value) + '"', row)
        if not match:
            raise RuntimeError('Corrupt/partial MiTouch capability guard')
        return destination('const-string ' + match[1], 'const-string')

    def invocation(row, opcode, target):
        match = re.fullmatch(re.escape(opcode) + r'(/range)? \{([^}]*)\}, ' + re.escape(target), row)
        if not match:
            raise RuntimeError('MiTouch guard forwarding call changed')
        if match[1]:
            extent = re.fullmatch(r'([vp]\d+) \.\. ([vp]\d+)', match[2])
            if not extent:
                raise RuntimeError('Unknown MiTouch guard invoke range')
            registers = list(range(physical(extent[1]), physical(extent[2]) + 1))
        else:
            registers = [physical(value.strip()) for value in match[2].split(',')]
            if any(value > 15 for value in registers):
                raise RuntimeError('MiTouch guard invoke exceeds instruction encoding')
        if len(registers) != 2:
            raise RuntimeError('MiTouch guard call arguments changed')
        return registers

    key = string(rows[0], FLAG)
    default = string(rows[1], '0')
    if key == default or invocation(rows[2], 'invoke-static', getter) != [key, default]:
        raise RuntimeError('MiTouch guard property arguments changed')
    value = destination(rows[3], 'move-result-object')
    supported = string(rows[4], '1')
    if value == supported or invocation(rows[5], 'invoke-virtual', EQUALS) != [value, supported]:
        raise RuntimeError('MiTouch guard capability comparison changed')
    condition = destination(rows[6], 'move-result')
    jump = re.fullmatch(r'if-nez ([vp]\d+), @i9', rows[7])
    if not jump or physical(jump[1]) != condition or rows[8] != 'return-void':
        raise RuntimeError('MiTouch guard no longer dominates original wrapper')
    if not re.fullmatch(r'const-string [vp]\d+, "MiUnionNfcAdapter"', rows[9]):
        raise RuntimeError('MiTouch guard continuation changed')
    # External branch/catch edges into the prologue can bypass the comparison
    # or absorb a property-getter failure. They are not an equivalent guard.
    if any(any(int(index) < 9 for index in re.findall(r'@i(\d+)', row)) for row in rows[9:]):
        raise RuntimeError('MiTouch guard has external branch/catch entry')
    return True


def gate(body, getter, h):
    """Initial locals are dead; preserve all incoming arguments and original code."""
    if guard_present(body, getter, h):
        return body, False
    rows = h.canonical_code(body)
    layout = h.register_layout(body)
    tag = re.fullmatch(r'const-string (v\d+), "MiUnionNfcAdapter"', rows[0]) if rows else None
    load = re.fullmatch(r'iget-object (v\d+), ([vp]\d+), L[^;]+;->[^:]+:Ljava/lang/Object;', rows[1]) if len(rows) > 1 else None
    if not tag or not load or tag[1] == load[1]:
        raise RuntimeError('Unknown initial wrapper flow or corrupted capability guard')
    receiver = int(load[2][1:]) + (layout['locals'] if load[2][0] == 'p' else 0)
    scratch = [int(register[1:]) for register in (tag[1], load[1])]
    if receiver != layout['locals'] or any(value >= layout['locals'] or value > 15 for value in scratch):
        raise RuntimeError('MiTouch initial scratch locals/receiver not supported')
    # These locals are overwritten by the first two stock instructions before
    # stock code reads either one. Reusing them does not change the method frame,
    # incoming p0, original invoke operands, or catch register allocation.
    key, value = tag[1], load[1]
    expected = [
        'const-string ' + key + ', "' + FLAG + '"',
        'const-string ' + value + ', "0"',
        'invoke-static {' + key + ', ' + value + '}, ' + getter,
        'move-result-object ' + key,
        'const-string ' + value + ', "1"',
        'invoke-virtual {' + key + ', ' + value + '}, ' + EQUALS,
        'move-result ' + key,
    ]
    code = '\n'.join('    ' + row for row in expected) + '\n'
    label = h.unique_label(body, 'interconnect_mitouch_available')
    code += '    if-nez ' + key + ', ' + label + '\n\n    return-void\n\n    ' + label + '\n'
    at = h.code_start(body)
    updated = body[:at] + code + '\n' + body[at:]
    guard_present(updated, getter, h)
    return updated, True


def patch(session, report, port):
    session = Path(session)
    report = Path(report)
    h = helpers(port)
    path, before, getter, methods = discover(session / 'decoded', h)
    after = before
    changes = []
    for verb, method in sorted(methods.items(), key=lambda item: item[1].start(), reverse=True):
        body, changed = gate(method.group(), getter, h)
        after = after[:method.start()] + body + after[method.end():]
        changes.append({'operation': verb, 'signature': method.group().splitlines()[0].split()[-1], 'changed': changed})
    # Complete both semantic validations before modifying any session file.
    h.record(session, path, before, after, report / 'diffs')
    report.mkdir(parents=True, exist_ok=True)
    result = {'target_class': owner(before, h), 'file': path.relative_to(session / 'decoded').as_posix(),
              'capability': FLAG + ' == "1"', 'property_getter': getter,
              'operations': sorted(changes, key=lambda item: item['operation']),
              'standard_nfc_changed': False, 'wallet_changed': False,
              'unsupported_behavior': 'return before optional reflection/Binder call',
              'supported_behavior': 'original method body, arguments, errors and results preserved'}
    (report / 'contract.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--session', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(patch(args.session, args.report, args.port), ensure_ascii=False))
