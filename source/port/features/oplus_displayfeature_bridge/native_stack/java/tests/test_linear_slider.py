"""Exercise current-code admission and the emitted float mapping instructions."""
from pathlib import Path
import importlib.util
import math
import re
import struct
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PORT = ROOT.parents[3]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


patch = load('test_linear_patch', ROOT / 'linear_patch.py')
native = patch.load_native(PORT)
OWNER = 'Lcom/android/systemui/controlcenter/policy/BrightnessUtils;'


def fixture(order='IFF', variant=0):
    body = patch.FORWARD_STOCK
    if order == 'FFI':
        body = re.sub(r'\bp([012])\b', lambda m: {'0':'p2', '1':'p0', '2':'p1'}[m[1]], body)
    return ('.class public final ' + OWNER + '\n.super Ljava/lang/Object;\n'
            '.field public static final GAMMA_SPACE_MAX:I = 0x3fff\n'
            '.method public static convertGammaToLinearFloat(' + order + ')F\n.locals 3\n' + body + '.end method\n'
            '.method public static convertLinearToGammaFloat(FFF)I\n.locals 0\n' + patch.INVERSE_PREFIX +
            patch.INVERSE_HIGH[variant] + patch.INVERSE_SUFFIX + '.end method\n'
            '.method public static unrelated()I\n.locals 1\nconst/4 v0, 0x7\nreturn v0\n.end method\n').replace('Lslider/Owner;', OWNER)


def f32(value):
    return struct.unpack('<f', struct.pack('<f', value))[0]


def execute(code, params, maximum):
    """Small fail-closed interpreter for emitted instructions, not a second mapper."""
    lines = [row for _, _, row in native.semantic_rows(code)]
    labels = {row: n for n, row in enumerate(lines) if row.startswith(':')}
    registers = {'p' + str(n): value for n, value in enumerate(params)}
    ip, result = 0, None
    for _ in range(100):
        row = lines[ip]
        ip += 1
        if row.startswith(':'):
            continue
        op, operands = row.split(' ', 1)
        args = operands.split(', ')
        if op == 'sget':
            if not args[1].endswith('->GAMMA_SPACE_MAX:I'):
                raise AssertionError('Unexpected static field')
            registers[args[0]] = maximum
        elif op in ('if-lez', 'if-eqz'):
            value = registers[args[0]]
            if (value <= 0 if op == 'if-lez' else value == 0):
                ip = labels[args[1]]
        elif op == 'goto':
            ip = labels[args[0]]
        elif op == 'int-to-float':
            registers[args[0]] = f32(registers[args[1]])
        elif op.startswith('const'):
            value = int(args[1], 16)
            registers[args[0]] = struct.unpack('<f', struct.pack('<I', value))[0] if op == 'const/high16' else value
        elif op == 'cmpl-float':
            a, b = registers[args[1]], registers[args[2]]
            registers[args[0]] = int(a > b) - int(a < b)
        elif op.startswith(('add-float', 'sub-float', 'mul-float', 'div-float')):
            dest = args[0]
            a, b = (registers[dest], registers[args[1]]) if op.endswith('/2addr') else (registers[args[1]], registers[args[2]])
            value = {'add':lambda:a+b, 'sub':lambda:a-b, 'mul':lambda:a*b, 'div':lambda:a/b}[op.split('-')[0]]()
            registers[dest] = f32(value)
        elif op == 'invoke-static':
            used, target = operands.split('}, ')
            values = [registers[key] for key in used[1:].split(', ')]
            if target == 'Ljava/lang/Math;->min(FF)F':
                result = min(values)
            elif target == 'Ljava/lang/Math;->max(FF)F':
                result = max(values)
            elif target == 'Ljava/lang/Math;->round(F)I':
                result = math.floor(values[0] + 0.5)
            else:
                raise AssertionError('Unexpected invoked method: ' + target)
        elif op == 'move-result':
            registers[args[0]] = result
        elif op == 'return':
            return registers[args[0]]
        else:
            raise AssertionError('Unexpected opcode: ' + row)
    raise AssertionError('No bounded return')


class LinearSliderTests(unittest.TestCase):
    def test_current_variants_and_repeat(self):
        for order in ('IFF', 'FFI'):
            for variant in (0, 1):
                first, report = patch.patch_class(native, fixture(order, variant))
                self.assertEqual(len(report['changed_methods']), 2)
                second, repeated = patch.patch_class(native, first)
                self.assertEqual(first, second)
                self.assertEqual(repeated['changed_methods'], [])
                self.assertIn('unrelated()I', second)

    def test_emitted_mapping_endpoints_slope_and_roundtrip(self):
        for maximum in (16383, 65535):
            for low, high in ((f32(3.66256e-4), f32(0.87612325)), (0.0, 1.0), (10.0, 1060.0)):
                for order in ('IFF', 'FFI'):
                    code = patch.affine_forward(OWNER, order)
                    for fraction in (0, 0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99, 1):
                        position = round(maximum * fraction)
                        params = (position, low, high) if order == 'IFF' else (low, high, position)
                        actual = execute(code, params, maximum)
                        expected = low + (high-low) * position / maximum
                        self.assertAlmostEqual(actual, expected, delta=max(1e-6, abs(high-low)*2e-7))
                        self.assertLessEqual(abs(execute(patch.affine_inverse(OWNER), (actual, low, high), maximum)-position), 1)

    def test_clamping_and_zero_span(self):
        forward, reverse = patch.affine_forward(OWNER), patch.affine_inverse(OWNER)
        self.assertEqual(execute(forward, (-100, 0.0, 1.0), 16383), 0.0)
        self.assertEqual(execute(forward, (20000, 0.0, 1.0), 16383), 1.0)
        self.assertEqual(execute(forward, (3, 0.5, 0.8), 0), 0.5)
        self.assertEqual(execute(reverse, (-2.0, 0.0, 1.0), 16383), 0)
        self.assertEqual(execute(reverse, (2.0, 0.0, 1.0), 16383), 16383)
        self.assertEqual(execute(reverse, (0.5, 0.5, 0.5), 16383), 0)

    def test_unknown_semantics_and_duplicate_methods_rejected(self):
        for changed in (fixture().replace('->exp(F)F', '->sqrt(F)F'),
                        fixture().replace('convertGammaToLinearFloat(IFF)F', 'convertGammaToLinearFloat(FFF)F'),
                        fixture() + native.one(native.methods(fixture(), 'convertLinearToGammaFloat(FFF)I'), 'inverse').group()):
            with self.assertRaises(RuntimeError):
                patch.patch_class(native, changed)

    def test_dex_relocation_and_changed_entry(self):
        with tempfile.TemporaryDirectory() as temp:
            session = Path(temp)
            path = session/'decoded/smali_classes7/com/android/systemui/controlcenter/policy/BrightnessUtils.smali'
            path.parent.mkdir(parents=True)
            path.write_text(fixture())
            report = patch.patch_session(session, 'SystemUI', PORT, session/'reports')
            self.assertEqual(report['classes'][0]['entry'], 'classes7.dex')
            self.assertEqual((session/'changed.entries').read_text().splitlines(), ['classes7.dex'])
            self.assertEqual(patch.patch_session(session, 'SystemUI', PORT, session/'reports')['status'], 'already-linear')

    def test_extra_systemui_session_has_empty_owned_helpers(self):
        build = load('test_linear_build', ROOT/'build.py')
        sessions_patch = load('test_linear_sessions', ROOT/'patch_sessions.py')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            session = root/'systemui'
            (session/'decoded').mkdir(parents=True)
            (session/'ready').touch()
            result = sessions_patch.patch_sessions({'SystemUI':session}, {}, root/'reports', PORT)
            self.assertEqual(result['helper_manifest']['SystemUI'], {'prefixes':[], 'classes':[], 'sources':[], 'removed':[]})
            self.assertEqual(build.helper_contract({'Lexisting;':'classes.dex'}, {'Lexisting;':'classes.dex'}, result['helper_manifest']['SystemUI']), ([], []))


if __name__ == '__main__':
    unittest.main()
