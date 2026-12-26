"""Dynamic semantic linear brightness slider patch for MIUISecurityCenter (GameBooster & AutoTask).

Locates Xiaomi's R8-obfuscated BrightnessUtils class across all DEX roots using
framework resource string anchors (config_GammaLinearConvert*), dynamically
derives the slider domain (compile-time IEEE-754 float constant such as 65535.0f
or 16383.0f, or runtime static :I field), and replaces HLG gamma<->linear
conversions with clamped [0..1] affine interpolation without hardcoding any
obfuscated class, method, or field names.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import struct

GAMMA_KEYS = (
    'config_GammaLinearConvertRValue',
    'config_GammaLinearConvertAValue',
    'config_GammaLinearConvertBValue',
    'config_GammaLinearConvertCValue',
)
CLASS_RE = re.compile(r'(?m)^\.class\b[^\n]* (L[^;\s]+;)\s*$')
METHOD_RE = re.compile(r'(?ms)^\.method (?P<head>[^\n]+)\n(?P<body>.*?)^\.end method[^\n]*')
ANNOTATION_RE = re.compile(r'(?ms)^\s*\.annotation\b.*?^\s*\.end annotation[^\n]*')
REG_RE = re.compile(r'\b([vp])(\d+)\b')
CONST_FLOAT_RE = re.compile(r'(?m)^\s*const(?:/high16)?\s+[vp]\d+,\s*(-?0x[0-9a-fA-F]+)\b')


def _strip_comment(line: str) -> str:
    quoted = False
    escaped = False
    for idx, ch in enumerate(line):
        if ch == '"' and not escaped:
            quoted = not quoted
        elif ch == '#' and not quoted:
            return line[:idx].rstrip()
        escaped = (ch == '\\') and not escaped
    return line.rstrip()


def _exec_lines(method_text: str) -> tuple[int, list[str]]:
    clean = ANNOTATION_RE.sub('', method_text)
    locals_count = None
    rows: list[str] = []
    for raw in clean.splitlines()[1:]:
        line = _strip_comment(raw).strip()
        if not line or line == '.end method':
            continue
        if line.startswith('.locals '):
            locals_count = int(line.split()[1])
            continue
        if line.startswith(('.registers ',)):
            raise ValueError('Unsupported .registers directive in BrightnessUtils')
        if line.startswith(('.line ', '.local ', '.end local ', '.restart local ',
                            '.param ', '.end param', '.prologue', '.epilogue', '.source ')):
            continue
        rows.append(line)
    if locals_count is None:
        raise ValueError('Missing .locals in BrightnessUtils method: ' + method_text.splitlines()[0])
    return locals_count, rows


def canonical_exec(method_text: str, param_words: int = 3) -> list[str]:
    locals_count, rows = _exec_lines(method_text)
    labels: dict[str, str] = {}
    locals_map: dict[int, str] = {}

    def norm_reg(match: re.Match[str]) -> str:
        kind, num = match[1], int(match[2])
        if kind == 'v' and num >= locals_count:
            kind, num = 'p', num - locals_count
        if kind == 'p':
            if num >= param_words:
                raise ValueError(f'Parameter register p{num} out of bounds ({param_words})')
            return f'p{num}'
        return locals_map.setdefault(num, f'v{len(locals_map)}')

    out: list[str] = []
    for row in rows:
        parts = re.split(r'("(?:\\.|[^"\\])*")', row)
        for idx in range(0, len(parts), 2):
            seg = REG_RE.sub(norm_reg, parts[idx])
            seg = re.sub(
                r':[A-Za-z_][A-Za-z0-9_$]*',
                lambda m: labels.setdefault(m[0], f':L{len(labels)}'),
                seg,
            )
            parts[idx] = seg
        out.append(''.join(parts))
    return out


def _parse_methods(text: str) -> list[dict]:
    items = []
    for m in METHOD_RE.finditer(text):
        head = m.group('head').strip()
        sig = head.split()[-1]
        proto_match = re.fullmatch(r'([^()]+)\(([^)]*)\)(\S+)', sig)
        if not proto_match:
            raise ValueError('Malformed method signature: ' + sig)
        name, params, ret = proto_match.groups()
        items.append({
            'match': m,
            'head': head,
            'sig': sig,
            'name': name,
            'params': params,
            'ret': ret,
            'static': 'static' in head.split(),
            'text': m.group(0),
            'body': m.group('body'),
        })
    return items


def _extract_domain(method_text: str, owner: str) -> tuple:
    _, rows = _exec_lines(method_text)
    joined = '\n'.join(rows)
    int_fields = sorted(set(re.findall(r'\bsget\s+[vp]\d+,\s*(' + re.escape(owner) + r'->[^\s:]+:I)\b', joined)))
    float_consts: set[tuple[int, int]] = set()
    for m in CONST_FLOAT_RE.finditer(joined):
        raw = int(m[1], 16) & 0xFFFFFFFF
        val = struct.unpack('<f', struct.pack('<I', raw))[0]
        if math.isfinite(val) and 255.0 <= val <= 1048575.0 and float(int(val)) == val:
            float_consts.add((raw, int(val)))
    if int_fields and not float_consts:
        if len(int_fields) != 1:
            raise ValueError('Ambiguous static int slider domain fields: ' + ', '.join(int_fields))
        return ('field', int_fields[0])
    if float_consts and not int_fields:
        if len(float_consts) != 1:
            raise ValueError('Ambiguous float slider domain constants: ' + str(sorted(float_consts)))
        raw, int_val = next(iter(float_consts))
        return ('const', raw, int_val)
    raise ValueError('Could not uniquely extract slider domain max from ' + method_text.splitlines()[0])


def _float_const_insn(reg: str, bits: int) -> str:
    opcode = 'const/high16' if (bits & 0xFFFF) == 0 else 'const'
    return f'{opcode} {reg}, 0x{bits:08x}'


def build_forward_float(head: str, proto: str, domain: tuple) -> str:
    if proto not in ('IFF', 'FFI'):
        raise ValueError('Unsupported forward float prototype: ' + proto)
    gamma, low, high = ('p0', 'p1', 'p2') if proto == 'IFF' else ('p2', 'p0', 'p1')
    if domain[0] == 'const':
        load = _float_const_insn('v0', domain[1])
        return (
            f'.method {head}\n'
            f'    .locals 3\n\n'
            f'    {load}\n'
            f'    int-to-float v1, {gamma}\n'
            f'    div-float/2addr v1, v0\n'
            f'    const/high16 v0, 0x3f800000\n'
            f'    invoke-static {{v0, v1}}, Ljava/lang/Math;->min(FF)F\n'
            f'    move-result v1\n'
            f'    const/4 v0, 0x0\n'
            f'    invoke-static {{v0, v1}}, Ljava/lang/Math;->max(FF)F\n'
            f'    move-result v1\n'
            f'    sub-float v2, {high}, {low}\n'
            f'    mul-float/2addr v2, v1\n'
            f'    add-float/2addr v2, {low}\n'
            f'    return v2\n'
            f'.end method'
        )
    field_ref = domain[1]
    return (
        f'.method {head}\n'
        f'    .locals 3\n\n'
        f'    sget v0, {field_ref}\n'
        f'    if-lez v0, :linear_minimum\n'
        f'    int-to-float v0, v0\n'
        f'    int-to-float v1, {gamma}\n'
        f'    div-float/2addr v1, v0\n'
        f'    const/high16 v0, 0x3f800000\n'
        f'    invoke-static {{v0, v1}}, Ljava/lang/Math;->min(FF)F\n'
        f'    move-result v1\n'
        f'    const/4 v0, 0x0\n'
        f'    invoke-static {{v0, v1}}, Ljava/lang/Math;->max(FF)F\n'
        f'    move-result v1\n'
        f'    sub-float v2, {high}, {low}\n'
        f'    mul-float/2addr v2, v1\n'
        f'    add-float/2addr v2, {low}\n'
        f'    return v2\n\n'
        f'    :linear_minimum\n'
        f'    return {low}\n'
        f'.end method'
    )


def build_inverse_float(head: str, domain: tuple) -> str:
    if domain[0] == 'const':
        scale = f'    {_float_const_insn("v1", domain[1])}\n    mul-float/2addr v0, v1'
    else:
        scale = f'    sget v1, {domain[1]}\n    int-to-float v1, v1\n    mul-float/2addr v0, v1'
    return (
        f'.method {head}\n'
        f'    .locals 3\n\n'
        f'    sub-float v0, p2, p1\n'
        f'    const/4 v1, 0x0\n'
        f'    cmpg-float v2, v0, v1\n'
        f'    if-gtz v2, :linear_zero_span\n'
        f'    sub-float v2, p0, p1\n'
        f'    div-float v0, v2, v0\n'
        f'    goto :linear_clamp\n\n'
        f'    :linear_zero_span\n'
        f'    const/4 v0, 0x0\n\n'
        f'    :linear_clamp\n'
        f'    const/high16 v1, 0x3f800000\n'
        f'    invoke-static {{v1, v0}}, Ljava/lang/Math;->min(FF)F\n'
        f'    move-result v0\n'
        f'    const/4 v1, 0x0\n'
        f'    invoke-static {{v1, v0}}, Ljava/lang/Math;->max(FF)F\n'
        f'    move-result v0\n'
        f'{scale}\n'
        f'    invoke-static {{v0}}, Ljava/lang/Math;->round(F)I\n'
        f'    move-result v0\n'
        f'    return v0\n'
        f'.end method'
    )


def build_forward_int(head: str, owner: str, fwd_sig: str, fwd_proto: str) -> str:
    args = 'p0, v0, v1' if fwd_proto == 'IFF' else 'v0, v1, p0'
    return (
        f'.method {head}\n'
        f'    .locals 2\n\n'
        f'    int-to-float v0, p1\n'
        f'    int-to-float v1, p2\n'
        f'    invoke-static {{{args}}}, {owner}->{fwd_sig}\n'
        f'    move-result v0\n'
        f'    invoke-static {{v0}}, Ljava/lang/Math;->round(F)I\n'
        f'    move-result v0\n'
        f'    return v0\n'
        f'.end method'
    )


def build_inverse_int(head: str, owner: str, inv_sig: str) -> str:
    return (
        f'.method {head}\n'
        f'    .locals 0\n\n'
        f'    int-to-float p0, p0\n'
        f'    int-to-float p1, p1\n'
        f'    int-to-float p2, p2\n'
        f'    invoke-static {{p0, p1, p2}}, {owner}->{inv_sig}\n'
        f'    move-result p0\n'
        f'    return p0\n'
        f'.end method'
    )


def _calls_math_op(method_text: str, owner: str, by_sig: dict[str, dict], math_op: str) -> bool:
    needle = f'Ljava/lang/Math;->{math_op}('
    util_needle = f'Landroid/util/MathUtils;->{math_op}('
    if needle in method_text or util_needle in method_text:
        return True
    for callee in re.findall(re.escape(owner) + r'->([^\s,]+)', method_text):
        helper = by_sig.get(callee)
        if helper and (needle in helper['text'] or util_needle in helper['text']):
            return True
    return False


def _verify_stock_hlg(method: dict, owner: str, gamma_fields: set[str], by_sig: dict[str, dict],
                      kind: str, expected_domain: tuple) -> None:
    text = method['text']
    if '.annotation' in method['body']:
        raise ValueError('Unexpected annotation on BrightnessUtils conversion: ' + method['sig'])
    domain = _extract_domain(text, owner)
    if domain != expected_domain:
        raise ValueError(f'Slider domain mismatch in {method["sig"]}: {domain} != {expected_domain}')
    used_fields = set(re.findall(r'\bsget\s+[vp]\d+,\s*(' + re.escape(owner) + r'->[^\s:]+:F)\b', text))
    if len(used_fields & gamma_fields) < 3:
        raise ValueError('Missing HLG gamma float coefficients in ' + method['sig'])
    if '0x41400000' not in text:
        raise ValueError('Missing HLG 12.0f scale constant in ' + method['sig'])
    if not re.search(r'\bif-(?:gtz|gez|ltz|lez)\b', text):
        raise ValueError('Missing HLG piecewise branch in ' + method['sig'])
    if kind in ('forward_float', 'forward_int'):
        if not _calls_math_op(text, owner, by_sig, 'exp'):
            raise ValueError('Forward HLG method does not invoke exp: ' + method['sig'])
        gamma_reg = 'p2' if method['params'] == 'FFI' else 'p0'
        _, rows = _exec_lines(text)
        canon = '\n'.join(canonical_exec(text, 3))
        if f'int-to-float ' not in canon or not re.search(rf'\bint-to-float\s+[vp]\d+,\s*{gamma_reg}\b', canon):
            raise ValueError('Forward HLG method does not convert expected gamma int parameter: ' + method['sig'])
        if kind == 'forward_int' and 'Ljava/lang/Math;->round(F)I' not in text:
            raise ValueError('Forward int HLG method missing Math.round: ' + method['sig'])
    elif kind in ('inverse_float', 'inverse_int'):
        if '0x3f800000' not in text:
            raise ValueError('Inverse HLG method missing 1.0f knee constant: ' + method['sig'])
        if not _calls_math_op(text, owner, by_sig, 'log'):
            raise ValueError('Inverse HLG method does not invoke log: ' + method['sig'])
        if 'Ljava/lang/Math;->round(F)I' not in text:
            raise ValueError('Inverse HLG method missing Math.round: ' + method['sig'])
    else:
        raise ValueError('Unknown HLG conversion kind: ' + kind)


def _is_pure_int_delegator(method_text: str, owner: str, target_sig: str) -> bool:
    canon = canonical_exec(method_text, 3)
    expected = canonical_exec(
        f'.method public static d(III)I\n'
        f'    .locals 0\n'
        f'    int-to-float p0, p0\n'
        f'    int-to-float p1, p1\n'
        f'    int-to-float p2, p2\n'
        f'    invoke-static {{p0, p1, p2}}, {owner}->{target_sig}\n'
        f'    move-result p0\n'
        f'    return p0\n'
        f'.end method',
        3,
    )
    return canon == expected


def present(decoded: Path) -> bool:
    decoded = Path(decoded)
    if any(decoded.glob('smali*/com/miui/gamebooster/**/*.smali')):
        return True
    for path in decoded.glob('smali*/**/*.smali'):
        text = path.read_text(encoding='utf-8')
        if 'config_GammaLinearConvert' in text:
            return True
    return False


def identify_and_patch(text: str) -> tuple[str, dict]:
    owner_match = CLASS_RE.search(text)
    if not owner_match:
        raise ValueError('Missing .class header in BrightnessUtils candidate')
    owner = owner_match[1]
    methods = _parse_methods(text)
    by_sig = {m['sig']: m for m in methods}
    if len(by_sig) != len(methods):
        raise ValueError('Duplicate method signature in ' + owner)

    clinit = by_sig.get('<clinit>()V')
    gamma_fields = set()
    if clinit:
        gamma_fields = set(re.findall(r'\bsput\s+[vp]\d+,\s*(' + re.escape(owner) + r'->[^\s:]+:F)\b', clinit['text']))
    if not gamma_fields:
        gamma_fields = {
            f'{owner}->{m[1]}'
            for m in re.finditer(r'(?m)^\.field\b[^\n]*\bstatic\b[^\n]* ([^\s:]+:F)(?: = [^\n]+)?$', text)
        }

    fwd_floats = [m for m in methods if m['static'] and m['ret'] == 'F' and m['params'] in ('IFF', 'FFI')]
    inv_floats = [m for m in methods if m['static'] and m['ret'] == 'I' and m['params'] == 'FFF']
    if not fwd_floats or len({m['params'] for m in fwd_floats}) != len(fwd_floats):
        raise ValueError(f'Expected unique static (IFF)F/(FFI)F forward method(s) in {owner}, found {[m["sig"] for m in fwd_floats]}')
    if len(inv_floats) != 1:
        raise ValueError(f'Expected one static (FFF)I inverse method in {owner}, found {[m["sig"] for m in inv_floats]}')

    inv_float = inv_floats[0]
    domain = _extract_domain(fwd_floats[0]['text'], owner)
    if _extract_domain(inv_float['text'], owner) != domain:
        raise ValueError('Forward and inverse float methods disagree on slider domain max')

    planned: list[tuple[dict, str, bool]] = []
    for fwd in fwd_floats:
        target_code = build_forward_float(fwd['head'], fwd['params'], domain)
        is_already = canonical_exec(fwd['text'], 3) == canonical_exec(target_code, 3)
        if not is_already:
            _verify_stock_hlg(fwd, owner, gamma_fields, by_sig, 'forward_float', domain)
        planned.append((fwd, target_code, is_already))

    inv_target_code = build_inverse_float(inv_float['head'], domain)
    inv_already = canonical_exec(inv_float['text'], 3) == canonical_exec(inv_target_code, 3)
    if not inv_already:
        _verify_stock_hlg(inv_float, owner, gamma_fields, by_sig, 'inverse_float', domain)
    planned.append((inv_float, inv_target_code, inv_already))

    primary_fwd = next((m for m in fwd_floats if m['params'] == 'IFF'), fwd_floats[0])
    int_methods = [m for m in methods if m['static'] and m['params'] == 'III' and m['ret'] == 'I']
    preserved_delegators: list[str] = []
    for im in int_methods:
        if _is_pure_int_delegator(im['text'], owner, inv_float['sig']):
            preserved_delegators.append(im['sig'])
            continue
        fwd_int_code = build_forward_int(im['head'], owner, primary_fwd['sig'], primary_fwd['params'])
        if canonical_exec(im['text'], 3) == canonical_exec(fwd_int_code, 3):
            planned.append((im, fwd_int_code, True))
            continue
        if _calls_math_op(im['text'], owner, by_sig, 'exp'):
            _verify_stock_hlg(im, owner, gamma_fields, by_sig, 'forward_int', domain)
            planned.append((im, fwd_int_code, False))
        elif _calls_math_op(im['text'], owner, by_sig, 'log'):
            _verify_stock_hlg(im, owner, gamma_fields, by_sig, 'inverse_int', domain)
            planned.append((im, build_inverse_int(im['head'], owner, inv_float['sig']), False))
        else:
            raise ValueError(f'Unrecognized static (III)I method in {owner}: {im["sig"]}')

    states = {already for _, _, already in planned}
    if states == {True, False}:
        raise ValueError('Partial GameBooster brightness slider patch detected in ' + owner)
    all_already = states == {True}

    after = text
    changed_sigs: list[str] = []
    if not all_already:
        for method_dict, replacement, _ in sorted(planned, key=lambda item: item[0]['match'].start(), reverse=True):
            m = method_dict['match']
            after = after[:m.start()] + replacement + after[m.end():]
            changed_sigs.append(method_dict['sig'])
        changed_sigs.reverse()

    new_methods = {m['sig']: m['text'] for m in _parse_methods(after)}
    old_methods = {m['sig']: m['text'] for m in methods}
    if old_methods.keys() != new_methods.keys():
        raise ValueError('BrightnessUtils method set changed unexpectedly')
    touched_set = {m['sig'] for m, _, _ in planned}
    if any(old_methods[k] != new_methods[k] for k in old_methods if k not in touched_set):
        raise ValueError('Unrelated method in BrightnessUtils changed')
    if METHOD_RE.sub('', text) != METHOD_RE.sub('', after):
        raise ValueError('BrightnessUtils class metadata or fields changed')

    domain_desc = (
        f'const float {domain[2]}.0f (0x{domain[1]:08x})'
        if domain[0] == 'const'
        else f'static int field {domain[1]}'
    )
    info = {
        'status': 'already-patched' if all_already else 'patched',
        'class': owner,
        'methods': [m['sig'] for m, _, _ in planned],
        'changed_methods': changed_sigs,
        'preserved_int_delegators': preserved_delegators,
        'slider_domain': domain_desc,
        'hardcoded_obfuscated_names': False,
    }
    return after, info


def analyze(decoded: Path, *, override: dict[Path, str] | None = None) -> tuple[Path, str, dict]:
    decoded = Path(decoded)
    override = override or {}
    candidates: list[tuple[Path, str]] = []
    for path in sorted(decoded.glob('smali*/**/*.smali')):
        text = override[path] if path in override else path.read_text(encoding='utf-8')
        if all(f'"{key}"' in text for key in GAMMA_KEYS):
            candidates.append((path, text))
    if len(candidates) != 1:
        raise ValueError(f'GameBooster BrightnessUtils class not uniquely located (found {len(candidates)})')
    path, before = candidates[0]
    after, info = identify_and_patch(before)
    return path, after, info
