"""Boundary fixtures for a static float positive-zero declaration equivalence.

Reads the explicitly supplied verifier only. Synthetic smali trees and the JSON
result are the only outputs; no APK, ROM, device, digest, Java or image access.
Can run from source passed to Python -c; does not use this script's __file__.
"""
from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import struct
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plugin', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    plugin = args.plugin.resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(plugin))
    verifier = importlib.import_module('verify_classes')
    profiles = importlib.import_module('patch_profiles')
    evidence = importlib.import_module('fresh_evidence')
    for module in (verifier, profiles, evidence):
        if Path(module.__file__).resolve().parent != plugin:
            raise RuntimeError('Fixture loaded a module outside --plugin: ' + module.__name__)

    rows = []

    def check(name, operation, expected_accept):
        try:
            returned = operation()
            accepted = returned is not False
            error = None
        except (RuntimeError, ValueError, KeyError) as exc:
            accepted = False
            error = str(exc)
        rows.append({'name': name, 'expected_accept': expected_accept,
                     'accepted': accepted, 'error': error,
                     'correct': accepted == expected_accept})

    def method(name, value):
        return ('.method public static ' + name + '()I\n'
                '    .locals 1\n    const/4 v0, ' + value + '\n'
                '    return v0\n.end method\n')

    def cls(fields, selected_value, preserved_value='0x1'):
        return ('.class public LTest;\n.super Ljava/lang/Object;\n'
                '.source "Fixture"\n' + fields + '\n\n'
                + method('preserved', preserved_value)
                + method('selected', selected_value))

    selected = {'LTest;->selected()I'}

    def compare(original_fields, expected_fields, actual_fields, *,
                actual_preserved='0x1', actual_selected='0x2'):
        with tempfile.TemporaryDirectory(prefix='float-default-fixture-') as tmp:
            scratch = Path(tmp)
            trees = []
            for name, text in (
                ('original', cls(original_fields, '0x0')),
                ('expected', cls(expected_fields, '0x2')),
                ('actual', cls(actual_fields, actual_selected, actual_preserved)),
            ):
                root = scratch / name
                folder = root / 'smali'
                folder.mkdir(parents=True)
                (folder / 'Test.smali').write_text(text, encoding='utf-8')
                trees.append(profiles.Tree(root))
            return verifier.compare_trees(*trees, selected)

    def declarations_equal(left, right):
        return verifier.dex_declarations(left) == verifier.dex_declarations(right)

    bare = '.field public static volatile b:F'
    explicit = bare + ' = 0.0f'

    # This exact representation change was observed in the real failed Lal2;.
    real_expected = ('.class public abstract Lal2;\n.super Ljava/lang/Object;\n'
                     '.source "SourceFile"\n.field public static final a:Lev;\n'
                     '.field public static volatile b:F = 0.0f\n'
                     '.field public static c:Ljava/lang/String; = null\n'
                     '.field public static d:Z = false\n')
    real_actual = ('.class public abstract Lal2;\n.super Ljava/lang/Object;\n'
                   '.source "SourceFile"\n.field public static final a:Lev;\n'
                   '.field public static volatile b:F\n'
                   '.field public static c:Ljava/lang/String;\n'
                   '.field public static d:Z\n')
    check('observed-Lal2-explicit-to-implicit',
          lambda: declarations_equal(real_expected, real_actual), True)
    check('observed-Lal2-implicit-to-explicit',
          lambda: declarations_equal(real_actual, real_expected), True)
    check('full-compare-static-positive-zero-removed',
          lambda: compare(explicit, explicit, bare), True)
    check('full-compare-static-positive-zero-added',
          lambda: compare(bare, bare, explicit), True)

    for modifiers in ('public static', 'public static final', 'static volatile'):
        declaration = '.field ' + modifiers + ' f:F'
        check('positive-zero-' + modifiers.replace(' ', '-'),
              lambda field=declaration: declarations_equal(field, field + ' = 0.0f'), True)

    # Exact positive zero only: retain the observable negative sign bit and
    # every nondefault value. Do not parse floats using numeric equality to 0.
    for name, value in (
        ('negative-zero', '-0.0f'),
        ('nan', 'NaNf'),
        ('positive-infinity', 'Infinityf'),
        ('negative-infinity', '-Infinityf'),
        ('positive-one', '1.0f'),
        ('negative-one', '-1.0f'),
        ('positive-subnormal', '1.4E-45f'),
        ('negative-subnormal', '-1.4E-45f'),
    ):
        declaration = bare + ' = ' + value
        check(name + '-does-not-collapse-to-default',
              lambda field=declaration: compare(explicit, explicit, field), False)
        check(name + '-original-cannot-be-hidden-in-expected-and-actual',
              lambda field=declaration: compare(field, bare, bare), False)

    check('negative-zero-and-positive-zero-remain-distinct-both-directions',
          lambda: declarations_equal(bare + ' = -0.0f', explicit)
          or declarations_equal(explicit, bare + ' = -0.0f'), False)

    for name, declaration in (
        ('instance', '.field public volatile b:F'),
        ('double-not-part-of-repair', '.field public static b:D'),
        ('char-not-part-of-repair', '.field public static b:C'),
    ):
        value = '0.0' if declaration.endswith(':D') else ('0x0' if declaration.endswith(':C') else '0.0f')
        check(name + '-explicit-default-retained',
              lambda field=declaration, initial=value:
                  declarations_equal(field, field + ' = ' + initial), False)

    for name, declaration in (
        ('field-rename', bare.replace('b:F', 'other:F')),
        ('descriptor-change', bare.replace(':F', ':D')),
        ('access-change', bare.replace('public', 'private')),
        ('volatile-removed', bare.replace(' volatile', '')),
        ('final-added', bare.replace('static', 'static final')),
        ('static-removed', bare.replace(' static', '')),
        ('field-removed', ''),
        ('extra-field', bare + '\n.field public static extra:F'),
    ):
        check(name + '-rejected-with-zero-elision',
              lambda field=declaration: compare(explicit, explicit, field), False)
        check(name + '-cannot-be-hidden-in-expected-and-actual',
              lambda field=declaration: compare(explicit, field, field), False)

    annotation = '\n.annotation runtime LMarker;\n    value = "one"\n.end annotation\n.end field'
    annotated_explicit = explicit + annotation
    annotated_bare = bare + annotation
    check('field-annotation-preserved-with-positive-zero-elision',
          lambda: compare(annotated_explicit, annotated_explicit, annotated_bare), True)
    check('field-annotation-preserved-with-positive-zero-addition',
          lambda: compare(annotated_bare, annotated_bare, annotated_explicit), True)
    check('annotation-value-change-rejected',
          lambda: compare(annotated_explicit, annotated_explicit,
                          annotated_bare.replace('"one"', '"two"')), False)
    check('annotation-type-change-rejected',
          lambda: compare(annotated_explicit, annotated_explicit,
                          annotated_bare.replace('LMarker;', 'LOther;')), False)
    check('annotation-removal-rejected',
          lambda: compare(annotated_explicit, annotated_explicit, bare), False)
    moved_expected = annotated_explicit + '\n.field public static other:F'
    moved_actual = bare + '\n.field public static other:F' + annotation
    check('annotation-owner-change-rejected',
          lambda: compare(moved_expected, moved_expected, moved_actual), False)
    check('annotation-change-in-expected-and-actual-still-rejected',
          lambda: compare(annotated_explicit, annotated_bare.replace('"one"', '"two"'),
                          annotated_bare.replace('"one"', '"two"')), False)

    # Retain the surrounding method preservation checks, not only the field
    # comparator's result, after accepting the legitimate declaration change.
    check('unselected-method-change-still-rejected',
          lambda: compare(explicit, explicit, bare, actual_preserved='0x3'), False)
    check('selected-method-candidate-diff-still-rejected',
          lambda: compare(explicit, explicit, bare, actual_selected='0x3'), False)

    def ieee_boundaries():
        positive = struct.unpack('>I', struct.pack('>f', 0.0))[0]
        negative = struct.unpack('>I', struct.pack('>f', -0.0))[0]
        return positive == 0 and negative == 0x80000000 and positive != negative

    check('ieee-positive-and-negative-zero-bits-distinct', ieee_boundaries, True)
    report = {'schema': 1, 'scope': 'Synthetic declaration and all-class comparator boundary fixtures',
              'plugin': str(plugin), 'repair': 'Only static F exact 0.0f elision equivalence',
              'tests': rows, 'total': len(rows),
              'passed': sum(row['correct'] for row in rows),
              'ok': all(row['correct'] for row in rows),
              'apk_or_rom_read': False, 'hashes_calculated': False,
              'image_readback_performed': False, 'production_source_modified': False}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
