"""Current-input miui-services brightness fix, ported from tested r6 smali."""
from pathlib import Path
import re

OWNER = 'Lcom/android/server/display/DisplayPowerControllerImpl;'
METHOD = re.compile(r'(?ms)^\.method [^\n]+\n.*?^\.end method')
TARGETS = ('adjustBrightnessByPowerSaveMode', 'adjustBrightnessByThermal',
           'adjustBrightnessByBattery', 'adjustBrightnessToPeak',
           'getCurrentHdrMaxBrightness', 'adjustBrightnessByOpr',
           'applyWhitelistBrightnessCapForManual')
HELPERS = ('schedulerValidBrightnessCap', 'schedulerCapBrightness', 'schedulerMergeBrightnessCaps')
_DEBUG_LOCALS_RE = r'(?P<dbg>(?:\.(?:local|end local|restart local)\b[^\n]*\n)*)'


def compact(text):
    # Apktool debug line numbers change across builds; they are not semantics.
    return '\n'.join(line.strip() for line in text.splitlines()
                     if line.strip() and not line.lstrip().startswith(('#', '.line ')))


def method_name(text):
    return text.splitlines()[0].split()[-1].split('(', 1)[0]


def sub_pattern(text, pattern, repl_fn, count=1, description='Brightness anchor'):
    matches = list(re.finditer(pattern, text, re.M))
    if len(matches) != count:
        raise ValueError(f'{description} changed (expected {count}, got {len(matches)})')
    out = text
    for m in reversed(matches):
        replacement = repl_fn(m)
        out = out[:m.start()] + replacement + out[m.end():]
    return out


def change(name, body):
    s = compact(body)
    esc_owner = re.escape(OWNER)
    if name == 'adjustBrightnessByPowerSaveMode':
        if '->mMaxPowerSaveModeBrightness:F' not in s or 'Landroid/util/MathUtils;->min(FF)F' not in s:
            raise ValueError('Additional power-save brightness ceiling changed')
        return s.splitlines()[0] + '\n.locals 0\nreturn p1\n.end method'

    if name == 'adjustBrightnessByThermal':
        pat = (
            rf'iget (?P<v1>[vp]\d+), p0, {esc_owner}->mThermalMaxBrightness:F\n'
            r'const/high16 (?P<vneg>[vp]\d+), -0x40800000(?:\s*#[^\n]*)?\n'
            r'cmpl-float (?P<vcmp>[vp]\d+), (?P=v1), (?P=vneg)\n'
            r'if-eqz (?P=vcmp), (?P<lbl>:[A-Za-z_]\w*)\n'
            rf'(?:iget (?P<v2>[vp]\d+), p0, {esc_owner}->mThermalMaxBrightness:F\n)?'
            r'invoke-static(?:/range)? \{(?P<varg>[vp]\d+)(?: \.\. (?P=varg))?\}, Ljava/lang/Float;->isNaN\(F\)Z\n'
            r'move-result (?P<vnan>[vp]\d+)\n'
            r'if-nez (?P=vnan), (?P=lbl)'
        )

        def _repl_thermal(m):
            expected_arg = m.group('v2') or m.group('v1')
            if m.group('varg') != expected_arg:
                raise ValueError('Thermal mThermalMaxBrightness register flow changed')
            v1, vnan, lbl = m.group('v1'), m.group('vnan'), m.group('lbl')
            return (
                f'iget {v1}, p0, {OWNER}->mThermalMaxBrightness:F\n'
                f'invoke-static {{{v1}}}, {OWNER}->schedulerValidBrightnessCap(F)Z\n'
                f'move-result {vnan}\n'
                f'if-eqz {vnan}, {lbl}'
            )

        return sub_pattern(s, pat, _repl_thermal, 1, 'Thermal brightness cap guard')

    if name == 'adjustBrightnessByBattery':
        if '->mLowBatteryLimitBrightness:F' not in s or '->mBatteryThermalLimitBrightness:F' not in s:
            raise ValueError('Battery brightness limit fields changed')
        pat = (
            r'invoke-static \{(?P<a>[vp]\d+), (?P<b>[vp]\d+), (?P<c>[vp]\d+)\}, Landroid/util/MathUtils;->min\(FFF\)F\n'
            r'move-result (?P<dst>[vp]\d+)'
        )
        return sub_pattern(
            s,
            pat,
            lambda m: (
                f'invoke-static {{{m["a"]}, {m["b"]}}}, {OWNER}->schedulerCapBrightness(FF)F\n'
                f'move-result {m["dst"]}\n'
                f'invoke-static {{{m["dst"]}, {m["c"]}}}, {OWNER}->schedulerCapBrightness(FF)F\n'
                f'move-result {m["dst"]}'
            ),
            1,
            'Battery three-way MathUtils.min',
        )

    if name == 'adjustBrightnessToPeak':
        if '->getCurrentHdrMaxBrightness()F' not in s or '->mLastMaxBrightness:F' not in s:
            raise ValueError('Peak brightness anchors changed')
        pat = r'invoke-static(?:/range)? \{[vp]\d+(?:, [vp]\d+| \.\. [vp]\d+)\}, Landroid/util/MathUtils;->min\(FF\)F'
        return sub_pattern(
            s,
            pat,
            lambda m: m.group(0).replace('Landroid/util/MathUtils;->min(FF)F', OWNER + '->schedulerCapBrightness(FF)F'),
            2,
            'Peak MathUtils.min cap',
        )

    if name == 'getCurrentHdrMaxBrightness':
        lux_m = re.findall(
            rf'invoke-direct(?:/range)? \{{[^}}]+\}}, {esc_owner}->getRestrictedLuxHdrBrightness\(F\)F\nmove-result ([vp]\d+)',
            s,
        )
        if len(lux_m) != 1:
            raise ValueError('HDR lux limit brightness producer changed')
        r_lux = re.escape(lux_m[0])
        pat = (
            rf'(invoke-direct(?:/range)? \{{[^}}]+\}}, {esc_owner}->getRestrictedOprHdrBrightness\(F\)F\n'
            rf'move-result (?P<ropr>[vp]\d+)\n'
            rf'{_DEBUG_LOCALS_RE})'
            rf'invoke-static \{{(?P<a>[vp]\d+), (?P<b>[vp]\d+)\}}, Landroid/util/MathUtils;->min\(FF\)F'
        )

        def _repl_hdr(m):
            ropr = m.group('ropr')
            if {m.group('a'), m.group('b')} != {ropr, lux_m[0]}:
                raise ValueError('HDR merge MathUtils.min operands changed')
            return f'{m.group(1)}invoke-static {{{m.group("a")}, {m.group("b")}}}, {OWNER}->schedulerMergeBrightnessCaps(FF)F'

        return sub_pattern(s, pat, _repl_hdr, 1, 'HDR max brightness merge')

    if name == 'adjustBrightnessByOpr':
        pat1 = (
            r'(?P<prefix>invoke-virtual(?:/range)? \{[^}]+\}, Lcom/android/server/display/DisplayDeviceConfig;->getBrightnessFromNit\(F\)F\n'
            r'move-result (?P<rmax>[vp]\d+)\n'
            rf'{_DEBUG_LOCALS_RE})'
            r'const/high16 (?P<rneg>[vp]\d+), -0x40800000(?:\s*#[^\n]*)?\n'
            r'cmpl-float (?P<rres>[vp]\d+), (?P=rmax), (?P=rneg)\n'
            r'(?P<tail>if-nez (?P=rres), :[A-Za-z_]\w*\nreturn [vp]\d+)'
        )
        s = sub_pattern(
            s,
            pat1,
            lambda m: (
                f'{m["prefix"]}'
                f'invoke-static {{{m["rmax"]}}}, {OWNER}->schedulerValidBrightnessCap(F)Z\n'
                f'move-result {m["rres"]}\n'
                f'{m["tail"]}'
            ),
            1,
            'OPR maxNit brightness sentinel check',
        )
        pat2 = (
            rf'(?P<prefix>invoke-direct(?:/range)? \{{[^}}]+\}}, {esc_owner}->getRestrictedOprBrightnessForCurrentState\(F\)F\n'
            r'move-result (?P<rrstr>[vp]\d+)\n'
            rf'{_DEBUG_LOCALS_RE})'
            r'invoke-static(?:/range)? \{(?P=rrstr)(?: \.\. (?P=rrstr))?\}, Ljava/lang/Float;->isNaN\(F\)Z\n'
            r'move-result (?P<rflag>[vp]\d+)\n'
            r'if-eqz (?P=rflag), (?P<lbl2>:[A-Za-z_]\w*)\n'
            r'(?P<tail>return [vp]\d+)'
        )
        return sub_pattern(
            s,
            pat2,
            lambda m: (
                f'{m["prefix"]}'
                f'invoke-static {{{m["rrstr"]}}}, {OWNER}->schedulerValidBrightnessCap(F)Z\n'
                f'move-result {m["rflag"]}\n'
                f'if-nez {m["rflag"]}, {m["lbl2"]}\n'
                f'{m["tail"]}'
            ),
            1,
            'OPR restricted brightness NaN check',
        )

    if name == 'applyWhitelistBrightnessCapForManual':
        cap_m = re.findall(
            rf'invoke-direct(?:/range)? \{{[^}}]+\}}, {esc_owner}->getWhitelistBrightnessCapForAllVisible\(\)F\nmove-result ([vp]\d+)',
            s,
        )
        if len(cap_m) != 1:
            raise ValueError('Whitelist brightness cap producer changed')
        rcap = re.escape(cap_m[0])
        pat1 = (
            rf'(invoke-direct(?:/range)? \{{[^}}]+\}}, {esc_owner}->getWhitelistBrightnessCapForAllVisible\(\)F\n'
            rf'move-result {rcap}\n'
            rf'{_DEBUG_LOCALS_RE})'
            rf'invoke-static(?:/range)? \{{{rcap}(?: \.\. {rcap})?\}}, Ljava/lang/Float;->isNaN\(F\)Z\n'
            r'move-result (?P<rb1>[vp]\d+)\n'
            r'if-nez (?P=rb1), (?P<lbl1>:[A-Za-z_]\w*)'
        )
        s = sub_pattern(
            s,
            pat1,
            lambda m: (
                f'{m.group(1)}'
                f'invoke-static {{{cap_m[0]}}}, {OWNER}->schedulerValidBrightnessCap(F)Z\n'
                f'move-result {m["rb1"]}\n'
                f'if-eqz {m["rb1"]}, {m["lbl1"]}'
            ),
            1,
            'Whitelist apply cap guard',
        )
        pat2 = (
            rf'(iget-boolean (?P<rapp>[vp]\d+), p0, {esc_owner}->mAppliedWhitelistCap:Z\n'
            r'if-eqz (?P=rapp), (?P<lbl2>:[A-Za-z_]\w*)\n)'
            rf'invoke-static(?:/range)? \{{{rcap}(?: \.\. {rcap})?\}}, Ljava/lang/Float;->isNaN\(F\)Z\n'
            r'move-result (?P<rb2>[vp]\d+)\n'
            r'if-eqz (?P=rb2), (?P=lbl2)'
        )
        return sub_pattern(
            s,
            pat2,
            lambda m: (
                f'{m.group(1)}'
                f'invoke-static {{{cap_m[0]}}}, {OWNER}->schedulerValidBrightnessCap(F)Z\n'
                f'move-result {m["rb2"]}\n'
                f'if-nez {m["rb2"]}, {m["lbl2"]}'
            ),
            1,
            'Whitelist clear cap guard',
        )

    raise ValueError(name)


def executable(text):
    # Strip comments/debug metadata for a rebuilt/redecoded helper comparison.
    lines = []
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if not line or line.startswith(('.line ', '.prologue', '.local ', '.end local ', '.restart local ', '.param ', '.source ')):
            continue
        lines.append(line)
    text = '\n'.join(lines)
    labels = {}
    text = re.sub(r':[A-Za-z_][A-Za-z0-9_]*', lambda m: labels.setdefault(m[0], ':label'+str(len(labels))), text)
    return text


def verify_existing(methods, helper):
    expected = {method_name(m[0]): m[0] for m in METHOD.finditer(helper)}
    for name in HELPERS:
        if executable(methods[name][0]) != executable(expected[name]):
            raise ValueError('Existing brightness helper differs: '+name)
    save = executable(methods[TARGETS[0]][0]).splitlines()
    if [line for line in save[1:] if not line.startswith('.')] != ['return p1']:
        raise ValueError('Existing saver ceiling patch is partial')
    counts = {
        'adjustBrightnessByThermal': (HELPERS[0], 1),
        'adjustBrightnessByBattery': (HELPERS[1], 2),
        'adjustBrightnessToPeak': (HELPERS[1], 2),
        'getCurrentHdrMaxBrightness': (HELPERS[2], 1),
        'adjustBrightnessByOpr': (HELPERS[0], 2),
        'applyWhitelistBrightnessCapForManual': (HELPERS[0], 2),
    }
    for name, (callee, count) in counts.items():
        if methods[name][0].count(OWNER+'->'+callee+'(') != count:
            raise ValueError('Existing brightness patch is partial: '+name)


def analyze(decoded):
    found = list(Path(decoded).glob('smali*/com/android/server/display/DisplayPowerControllerImpl.smali'))
    if len(found) != 1:
        raise ValueError('Expected one miui-services DisplayPowerControllerImpl definition')
    path = found[0]
    before = path.read_text(encoding='utf-8')
    helper = Path(__file__).with_name('brightness_helpers.smali').read_text(encoding='utf-8')
    methods = {}
    for m in METHOD.finditer(before):
        name = method_name(m[0])
        if name in TARGETS + HELPERS:
            if name in methods:
                raise ValueError('Ambiguous brightness method: '+name)
            methods[name] = m
    if any(name not in methods for name in TARGETS):
        raise ValueError('One or more brightness target methods are absent')
    if any(name in methods for name in HELPERS):
        if any(name not in methods for name in HELPERS):
            raise ValueError('Partial existing brightness helpers')
        verify_existing(methods, helper)
        return path, before, {'status':'already-patched', 'methods':list(TARGETS), 'helper_count':3}
    replacements = [(methods[name], change(name, methods[name][0])) for name in TARGETS]
    after = before
    for match, body in sorted(replacements, key=lambda x: x[0].start(), reverse=True):
        after = after[:match.start()] + body + after[match.end():]
    after += '\n' + helper
    return path, after, {'status':'patched', 'methods':list(TARGETS), 'helper_count':3,
                        'upper_bounds':'finite and strictly positive',
                        'power_save_extra_ceiling':'removed', 'framework_jar_modified':False}
