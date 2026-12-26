#!/usr/bin/env python3
"""Patch both slider conversions in ROM-owned, current-input APK sessions.

Only known gamma implementations or this exact affine implementation are
accepted. No system_server policy, cap, HBM, color, CWB or resource is edited.
The runtime GAMMA_SPACE_MAX field remains the single slider-domain owner.
"""
from pathlib import Path
import importlib.util
import json
import re
import sys

sys.dont_write_bytecode = True
TARGETS = {
    'SystemUI': ('com/android/systemui/controlcenter/policy/BrightnessUtils.smali',),
    'Settings': ('com/android/settingslib/display/BrightnessUtils.smali',),
    'SystemUIPlugin': (
        'com/android/systemui/controlcenter/policy/BrightnessUtils.smali',
        'com/android/settingslib/display/BrightnessUtils.smali'),
}

def load_native(port):
    path = Path(port) / 'tools/native_smali.py'
    spec = importlib.util.spec_from_file_location('linear_current_smali', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def canonical(native, body, owner):
    rows = native.canonical_code(body)
    layout = native.register_layout(body) if body.startswith('.method') else None
    locals_seen = {}
    def register(match):
        kind, number = match[1], int(match[2])
        if layout:
            if (kind == 'p' and number >= layout['parameter_words']) or (kind == 'v' and number >= layout['total']):
                raise RuntimeError('Slider operand outside declared registers')
            if kind == 'v' and number >= layout['locals']:
                kind, number = 'p', number - layout['locals']
        if kind == 'p':
            return 'p' + str(number)
        return locals_seen.setdefault(number, 'v' + str(len(locals_seen)))
    result = []
    for row in rows:
        parts = native._code_segments(row)
        for index in range(0, len(parts), 2):
            parts[index] = native._REGISTER.sub(register, parts[index])
        result.append(''.join(parts).replace(owner, 'Lslider/Owner;'))
    return result

FORWARD_STOCK = '''
    sget v0, Lslider/Owner;->GAMMA_SPACE_MAX:I
    int-to-float v0, v0
    int-to-float p0, p0
    const/4 v1, 0x0
    invoke-static {v1, v0, p0}, Landroid/util/MathUtils;->norm(FFF)F
    move-result p0
    sget v0, Lslider/Owner;->R:F
    cmpg-float v2, p0, v0
    if-gtz v2, :high
    div-float/2addr p0, v0
    invoke-static {p0}, Landroid/util/MathUtils;->sq(F)F
    move-result p0
    goto :end
    :high
    sget v0, Lslider/Owner;->C:F
    sub-float/2addr p0, v0
    sget v0, Lslider/Owner;->A:F
    div-float/2addr p0, v0
    invoke-static {p0}, Landroid/util/MathUtils;->exp(F)F
    move-result p0
    sget v0, Lslider/Owner;->B:F
    add-float/2addr p0, v0
    :end
    const/high16 v0, 0x41400000
    invoke-static {p0, v1, v0}, Landroid/util/MathUtils;->constrain(FFF)F
    move-result p0
    div-float/2addr p0, v0
    invoke-static {p1, p2, p0}, Landroid/util/MathUtils;->lerp(FFF)F
    move-result p0
    return p0
'''
INVERSE_PREFIX = '''
    invoke-static {p1, p2, p0}, Landroid/util/MathUtils;->norm(FFF)F
    move-result p0
    const/high16 p1, 0x41400000
    mul-float/2addr p0, p1
    const/high16 p1, 0x3f800000
    cmpg-float p1, p0, p1
    if-gtz p1, :high
    invoke-static {p0}, Landroid/util/MathUtils;->sqrt(F)F
    move-result p0
    sget p1, Lslider/Owner;->R:F
    mul-float/2addr p0, p1
    goto :end
    :high
'''
INVERSE_HIGH = [
'''    sget p1, Lslider/Owner;->B:F
    sub-float/2addr p0, p1
    invoke-static {p0}, Landroid/util/MathUtils;->log(F)F
    move-result p0
    sget p1, Lslider/Owner;->A:F
    mul-float/2addr p0, p1
    sget p1, Lslider/Owner;->C:F
    add-float/2addr p0, p1
''',
'''    sget p1, Lslider/Owner;->A:F
    sget p2, Lslider/Owner;->B:F
    sub-float/2addr p0, p2
    invoke-static {p0}, Landroid/util/MathUtils;->log(F)F
    move-result p0
    mul-float/2addr p1, p0
    sget p0, Lslider/Owner;->C:F
    add-float/2addr p0, p1
''']
INVERSE_SUFFIX = '''
    :end
    const/4 p1, 0x0
    sget p2, Lslider/Owner;->GAMMA_SPACE_MAX:I
    invoke-static {p1, p2, p0}, Landroid/util/MathUtils;->lerp(IIF)F
    move-result p0
    invoke-static {p0}, Ljava/lang/Math;->round(F)I
    move-result p0
    return p0
'''

def affine_forward(owner, proto='IFF'):
    if proto not in ('IFF', 'FFI'):
        raise ValueError('Unknown forward parameter order')
    gamma, low, high = ('p0', 'p1', 'p2') if proto == 'IFF' else ('p2', 'p0', 'p1')
    return f'''    .locals 3

    sget v0, {owner}->GAMMA_SPACE_MAX:I
    if-lez v0, :linear_minimum
    int-to-float v0, v0
    int-to-float v1, {gamma}
    div-float/2addr v1, v0
    const/high16 v0, 0x3f800000
    invoke-static {{v0, v1}}, Ljava/lang/Math;->min(FF)F
    move-result v1
    const/4 v0, 0x0
    invoke-static {{v0, v1}}, Ljava/lang/Math;->max(FF)F
    move-result v1
    sub-float v2, {high}, {low}
    mul-float/2addr v2, v1
    add-float/2addr v2, {low}
    return v2

    :linear_minimum
    return {low}
'''

def affine_inverse(owner):
    return f'''    .locals 3

    sub-float v0, p2, p1
    const/4 v1, 0x0
    cmpl-float v2, v0, v1
    if-eqz v2, :linear_zero_span
    sub-float v2, p0, p1
    div-float v0, v2, v0
    goto :linear_clamp

    :linear_zero_span
    const/4 v0, 0x0

    :linear_clamp
    const/high16 v1, 0x3f800000
    invoke-static {{v1, v0}}, Ljava/lang/Math;->min(FF)F
    move-result v0
    const/4 v1, 0x0
    invoke-static {{v1, v0}}, Ljava/lang/Math;->max(FF)F
    move-result v0
    sget v1, {owner}->GAMMA_SPACE_MAX:I
    int-to-float v1, v1
    mul-float/2addr v0, v1
    invoke-static {{v0}}, Ljava/lang/Math;->round(F)I
    move-result v0
    return v0
'''

def replace_method(native, text, signature, owner, code, known):
    match = native.one(native.methods(text, signature), signature)
    body = match.group()
    header = body.splitlines()[0]
    if not re.search(r'\bstatic\b', header) or '.annotation' in body:
        raise RuntimeError('Unknown static method metadata: ' + signature)
    layout = native.register_layout(body)
    if layout['parameter_words'] != 3 or layout['total'] > 16:
        raise RuntimeError('Unsupported slider register layout')
    actual = canonical(native, body, owner)
    expected = canonical(native, code, owner)
    if actual == expected:
        return text, False
    if actual not in [canonical(native, candidate, 'Lslider/Owner;') for candidate in known]:
        raise RuntimeError('Unreviewed slider conversion body: ' + owner + '->' + signature)
    updated = header + '\n' + code + '.end method'
    return text[:match.start()] + updated + text[match.end():], True

def patch_class(native, text):
    owner = native.one(re.findall(r'(?m)^\.class[^\n]* (L[^;]+;)$', text), 'class owner')
    if len(re.findall(r'(?m)^\.field[^\n]*\bstatic\b[^\n]* GAMMA_SPACE_MAX:I(?: = [^\n]*)?$', text)) != 1:
        raise RuntimeError('Slider maximum field contract changed')
    found = re.findall(r'(?m)^\.method[^\n]* convertGammaToLinearFloat\(([^)]*)\)F$', text)
    if not found or any(proto not in ('IFF', 'FFI') for proto in found) or len(found) != len(set(found)):
        raise RuntimeError('Unknown or missing forward mapping signature')
    updated = text
    changed = []
    for proto in found:
        # Review FFI only when its code is a direct register-order adaptation.
        stock = FORWARD_STOCK
        if proto == 'FFI':
            stock = re.sub(r'\bp([012])\b', lambda m: {'0':'p2','1':'p0','2':'p1'}[m[1]], stock)
        signature = f'convertGammaToLinearFloat({proto})F'
        updated, edited = replace_method(native, updated, signature, owner, affine_forward(owner, proto), [stock])
        if edited:
            changed.append(signature)
    signature = 'convertLinearToGammaFloat(FFF)I'
    known = [INVERSE_PREFIX + high + INVERSE_SUFFIX for high in INVERSE_HIGH]
    updated, edited = replace_method(native, updated, signature, owner, affine_inverse(owner), known)
    if edited:
        changed.append(signature)
    old_methods = {m.group().splitlines()[0].split()[-1]:m.group() for m in native.METHOD.finditer(text)}
    if len(old_methods) != len(list(native.METHOD.finditer(text))):
        raise RuntimeError('Duplicate class method signature')
    new_methods = {m.group().splitlines()[0].split()[-1]:m.group() for m in native.METHOD.finditer(updated)}
    if old_methods.keys() != new_methods.keys() or any(old_methods[k] != new_methods[k] for k in old_methods if k not in changed):
        raise RuntimeError('Unplanned method changed')
    if native.METHOD.sub('', text) != native.METHOD.sub('', updated):
        raise RuntimeError('Class metadata changed')
    return updated, {'class':owner, 'changed_methods':changed, 'signatures':found,
                     'domain':'runtime GAMMA_SPACE_MAX:I', 'other_methods_preserved':True,
                     'class_metadata_preserved':True}

def patch_session(session, carrier, port, report_dir):
    session = Path(session)
    native = load_native(port)
    rows, plans = [], []
    for suffix in TARGETS[carrier]:
        matches = list((session / 'decoded').glob('smali*/' + suffix))
        if len(matches) > 1:
            raise RuntimeError('Duplicate slider mapping class: ' + suffix)
        if not matches:
            continue
        path = matches[0]
        if path.is_symlink():
            raise RuntimeError('Symlink slider target')
        before = path.read_text(encoding='utf-8')
        after, row = patch_class(native, before)
        if row['class'] != 'L' + suffix[:-6] + ';':
            raise RuntimeError('Slider class descriptor/path conflict')
        plans.append((path, before, after))
        row.update(path=str(path), entry=native.entry_for(path, session/'decoded'))
        rows.append(row)
    if carrier != 'SystemUIPlugin' and not rows:
        raise RuntimeError('Required slider class absent in current ' + carrier)
    for path, before, after in plans:
        native.record(session, path, before, after, Path(report_dir))
    report = {'carrier':carrier, 'classes':rows, 'status':'patched' if any(r['changed_methods'] for r in rows) else 'already-linear' if rows else 'no-mapping-class',
              'system_server_changed':False, 'resources_changed':False, 'color_changed':False}
    Path(report_dir).mkdir(parents=True, exist_ok=True)
    (Path(report_dir)/'linear-slider.json').write_text(json.dumps(report, indent=2)+'\n')
    return report

if __name__ == '__main__':
    if len(sys.argv) != 5 or sys.argv[2] not in TARGETS:
        raise SystemExit('Usage: linear_patch.py SESSION CARRIER PORT REPORT_DIR')
    print(json.dumps(patch_session(sys.argv[1],sys.argv[2],sys.argv[3],sys.argv[4]), indent=2))
