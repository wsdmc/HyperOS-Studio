"""Lightweight fresh-decode replay regression tests; no APK building or devices."""
import argparse
import difflib
import json
import tempfile
import copy
from pathlib import Path
import unittest

import fresh_evidence as evidence
from patch_profiles import Tree


class CanonicalTests(unittest.TestCase):
    def test_label_renaming_preserves_destination(self):
        body = '.method public a()V\n.locals 1\nconst/4 v0, 0x0\nif-eqz v0, :yes\n:no\nreturn-void\n:yes\nreturn-void\n.end method'
        self.assertEqual(evidence.canonical(body), evidence.canonical(body.replace(':yes', ':cond_12').replace(':no', ':cond_9')))
        self.assertNotEqual(evidence.canonical(body), evidence.canonical(body.replace('if-eqz v0, :yes', 'if-eqz v0, :no')))

    def test_descriptor_is_never_a_register(self):
        body = '.method public a()V\n.locals 1\ninvoke-static {}, Lx/v2;->v1()V\nreturn-void\n.end method'
        self.assertNotEqual(evidence.canonical(body), evidence.canonical(body.replace('Lx/v2;', 'Lx/p1;')))
        self.assertNotEqual(evidence.canonical(body), evidence.canonical(body.replace('->v1()', '->p0()')))
        self.assertNotEqual(evidence.canonical(body.replace('Lx/v2;', 'Lx/const-string/jumbo;')),
                            evidence.canonical(body.replace('Lx/v2;', 'Lx/const-string;')))

    def test_register_alias_only(self):
        body = '.method public a(I)V\n.locals 1\nmove v0, p1\ninvoke-static {p0, p1}, Lx/A;->b(Ljava/lang/Object;I)V\nreturn-void\n.end method'
        self.assertEqual(evidence.canonical(body), evidence.canonical(body.replace('.locals 1', '.registers 3').replace('p0', 'v1').replace('p1', 'v2')))

    def test_string_comment_and_annotation_are_distinct(self):
        body = '.method public a()V\n.locals 1\nconst-string v0, "x#v2"\nreturn-void\n.end method'
        self.assertEqual(evidence.canonical(body), evidence.canonical(body.replace('return-void', '# debug\n.line 88\nreturn-void')))
        self.assertNotEqual(evidence.canonical(body), evidence.canonical(body.replace('x#v2', 'x#p1')))
        self.assertEqual(evidence.canonical(body.replace('x#v2', "it\\'s")),
                         evidence.canonical(body.replace('x#v2', "it's")))

    def test_annotations_preserve_keys_and_parameter_ownership(self):
        body = '.method public a(I)V\n.locals 1\n.param p1\n.annotation runtime Ltest/Anno;\nv2 = 0x1\n.end annotation\n.end param\nreturn-void\n.end method'
        self.assertNotEqual(evidence.canonical(body), evidence.canonical(body.replace('v2 =', 'p1 =')))
        self.assertNotEqual(evidence.canonical(body), evidence.canonical(body.replace('.param p1', '.param p0')))
        self.assertEqual(evidence.canonical(body), evidence.canonical(body.replace('.param p1', '.param v2, "arg"')))

    def test_payload_destinations_are_preserved(self):
        body = '.method public a()V\n.locals 1\nconst/4 v0, 0x0\npacked-switch v0, :table\n:one\nreturn-void\n:two\nnop\nreturn-void\n:table\n.packed-switch 0x0\n:one\n:two\n.end packed-switch\n.end method'
        self.assertEqual(evidence.canonical(body), evidence.canonical(body.replace(':one', ':cond_23').replace(':table', ':pswitch_data_34')))
        self.assertNotEqual(evidence.canonical(body), evidence.canonical(body.replace('.packed-switch 0x0\n:one', '.packed-switch 0x0\n:two')))

    def test_analytics_sql_string_escaping_changes_no_predicate(self):
        import patch_analytics_queue
        import inspect
        text = inspect.getsource(patch_analytics_queue.build)
        start = text.index('    conversion_sql = (')
        end = text.index('    require(transform.owner', start)
        code = text[start:end]
        sql = "(appid != '001' or event_name != 'onetrack_active') AND " + patch_analytics_queue.EXCLUDE_SQL
        from types import SimpleNamespace
        scope = dict(re=patch_analytics_queue.re, json=json, PatchError=patch_analytics_queue.PatchError,
                     require=patch_analytics_queue.require, EXCLUDE_SQL=patch_analytics_queue.EXCLUDE_SQL,
                     transform=SimpleNamespace(strings=[sql.replace("'", "\\'")]))
        exec('if True:\n'+code, scope)
        scope['transform'] = SimpleNamespace(strings=[sql.replace("'", "\\'").replace(' AND ', ' OR ')])
        with self.assertRaises(RuntimeError):
            exec('if True:\n'+code, scope)


class PayloadTests(unittest.TestCase):
    def fixture(self, root):
        smali = root / 'smali' / 'x'
        smali.mkdir(parents=True)
        (smali / 'A.smali').write_text('.class public Lx/A;\n.super Ljava/lang/Object;\n\n.method public a()V\n.locals 0\nreturn-void\n.end method\n', encoding='utf-8')
        return {'schema': evidence.SCHEMA, 'profile': 'systemhelper', 'package': 'com.mobiletools.systemhelper',
                'stages': [{'module': 'patch_profiles', 'state': {'version': 1, 'profile': 'systemhelper', 'changes': [{'identity': 'Lx/A;->a()V'}]}}]}

    def test_fields_can_reorder_and_move_dex_without_rewrite(self):
        with tempfile.TemporaryDirectory(prefix='privacy-evidence-test-') as temporary:
            root = Path(temporary)
            value = self.fixture(root)
            entry, changed = evidence.write(root, value)
            self.assertTrue(changed)
            carrier = root / 'smali' / (evidence.OWNER[1:-1]+'.smali')
            lines = carrier.read_text(encoding='utf-8').splitlines()
            fields = sorted(line for line in lines if line.startswith('.field '))
            text = '\n'.join(line for line in lines if not line.startswith('.field '))+'\n'+ '\n'.join(fields)+'\n'
            moved = root / 'smali_classes7' / (evidence.OWNER[1:-1]+'.smali')
            moved.parent.mkdir(parents=True)
            moved.write_text(text, encoding='utf-8')
            carrier.unlink()
            self.assertEqual(evidence.read(root, 'systemhelper', value['package']), value)
            self.assertEqual(evidence.write(root, value), ('classes7.dex', False))
            self.assertEqual(moved.read_text(encoding='utf-8'), text)
            moved.write_text(text+'\n.method public static fake()V\n.locals 0\nreturn-void\n.end method\n', encoding='utf-8')
            with self.assertRaises(RuntimeError):
                evidence.read(root, 'systemhelper', value['package'])

    def test_payload_conflict_and_missing_fragment_reject(self):
        with tempfile.TemporaryDirectory(prefix='privacy-evidence-test-') as temporary:
            root = Path(temporary)
            value = self.fixture(root)
            evidence.write(root, value)
            conflict = copy.deepcopy(value)
            conflict['contract'] = 'different'
            with self.assertRaises(RuntimeError):
                evidence.write(root, conflict)
            carrier = root / 'smali' / (evidence.OWNER[1:-1]+'.smali')
            carrier.write_text(carrier.read_text(encoding='utf-8').replace('part0000', 'part0001'), encoding='utf-8')
            with self.assertRaises(RuntimeError):
                evidence.read(root, 'systemhelper', value['package'])

    def test_migration_accepts_all_rejects_partial_and_allows_new_stock(self):
        with tempfile.TemporaryDirectory(prefix='privacy-evidence-test-') as temporary:
            root = Path(temporary)
            value = self.fixture(root)
            path = root / 'smali/x/A.smali'
            after_a = '.method public a()V\n.locals 0\nreturn-void\n.end method'
            after_b = '.method public b()V\n.locals 0\nreturn-void\n.end method'
            changes = [{'identity': 'Lx/A;->a()V', 'after': after_a},
                       {'identity': 'Lx/A;->b()V', 'after': after_b}]
            value['stages'][0]['state']['changes'] = changes
            path.write_text('.class public Lx/A;\n.super Ljava/lang/Object;\n'+after_a+'\n'+after_b+'\n', encoding='utf-8')
            self.assertTrue(evidence.migration_matches(root, value, 'systemhelper', value['package']))
            path.write_text(path.read_text(encoding='utf-8').replace(after_b, after_b.replace('return-void', 'nop\nreturn-void')), encoding='utf-8')
            with self.assertRaises(RuntimeError):
                evidence.migration_matches(root, value, 'systemhelper', value['package'])
            path.write_text(path.read_text(encoding='utf-8').replace(after_a, after_a.replace('return-void', 'nop\nreturn-void')), encoding='utf-8')
            self.assertFalse(evidence.migration_matches(root, value, 'systemhelper', value['package']))


def real_replay(args):
    value = evidence.collect(args.profile, args.recorded_decoded, args.package)
    tree = Tree(args.decoded)
    for stage in value['stages']:
        for identity, item in evidence._state_items(stage['state']):
            actual, expected = evidence.canonical(tree.by_id[identity].text), evidence.canonical(item['after'])
            if actual != expected:
                print('CURRENT METHOD DIFF: ' + identity)
                print('\n'.join(difflib.unified_diff(expected, actual)))
                raise RuntimeError('Fresh replay body mismatch')
    results = evidence.replay(args.decoded, value, args.profile, args.package)
    print(json.dumps({'profile': args.profile, 'stages': len(results),
                      'methods': sum(len(r['changes']) for r in results),
                      'decoded_mutated': False, 'apk_build': False}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=evidence.STAGES)
    parser.add_argument('--package')
    parser.add_argument('--recorded-decoded', type=Path)
    parser.add_argument('--decoded', type=Path)
    parser.add_argument('--ast-only', action='store_true')
    args = parser.parse_args()
    if args.ast_only:
        import ast
        files = ['fresh_evidence.py', 'patch_decoded.py', 'build_project.py', 'test_fresh_evidence.py']
        for name in files:
            ast.parse((Path(__file__).parent / name).read_text(encoding='utf-8'))
        print('AST passed: ' + str(len(files)))
    elif args.profile:
        real_replay(args)
    else:
        unittest.main(argv=['test_fresh_evidence.py'])
