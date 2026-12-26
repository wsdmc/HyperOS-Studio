"""Adversarial tests against the 29 focused classes from the reviewed APK."""
from pathlib import Path
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import patch_security_battery_ui as patch
import fresh_evidence as fresh
from patch_profiles import Tree, PatchError, METHOD_RE


class SecurityBatteryUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = Path(os.environ.get('PRIVACY_BATTERY_FIXTURE', ROOT / 'source-fixture'))
        if not cls.fixture.is_dir():
            raise unittest.SkipTest('Set PRIVACY_BATTERY_FIXTURE to the reviewed current-ROM 29-class fixture')

    def setUp(self):
        scratch = ROOT / 'test-work' / 'semantic'
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.root = Path(self.temp.name) / 'decoded'
        shutil.copytree(self.fixture, self.root)
        self.tree = Tree(self.root)
        self.found = patch.locate(self.tree)

    def tearDown(self):
        self.temp.cleanup()

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob('*') if p.is_file()}

    def change(self, method, edit):
        current = method.path.read_text(encoding='utf-8')
        after = edit(method.text)
        self.assertNotEqual(after, method.text)
        self.assertEqual(current.count(method.text), 1)
        method.path.write_text(current.replace(method.text, after), encoding='utf-8')

    def reject_no_writes(self):
        before = self.snapshot()
        with self.assertRaises(PatchError):
            patch.apply(self.root)
        self.assertEqual(before, self.snapshot())

    def test_apply_reapply_and_exact_preserved_paths(self):
        expected = patch.build(self.tree)
        first = patch.apply(self.root)
        self.assertEqual(first['status'],'patched')
        self.assertEqual(len(expected.changes), 59)
        after = Tree(self.root)
        for role in ('permission_click', 'permission_bind', 'permission_result', 'permission_view',
                     'permission_tick', 'sidebar_load', 'score_animation'):
            original = self.found[role]
            self.assertEqual(after.by_id[original.identity].text, original.text)
        for i in range(5):
            for role in (f'home_frame_{i}', f'home_init_{i}'):
                original = self.found[role]
                self.assertEqual(after.by_id[original.identity].text, original.text)
        loader = after.by_id[self.found['sidebar_load'].identity].text
        self.assertEqual(loader.count('0xa'), self.found['sidebar_load'].text.count('0xa'))
        self.assertNotIn('0x32', loader)
        snapshot = self.snapshot()
        second = patch.apply(self.root)
        self.assertEqual(second['status'],'already-patched-fresh-method-verified')
        self.assertEqual(snapshot, self.snapshot())
        for change in expected.changes:
            if change['before'] is not None:
                before_alloc = re.search(r'^\s*\.(?:locals|registers) \d+',change['before'],re.M)[0]
                after_alloc = re.search(r'^\s*\.(?:locals|registers) \d+',change['after'],re.M)[0]
                self.assertEqual(before_alloc,after_alloc)
                before_annotations = re.findall(r'\.annotation .*?\.end annotation',change['before'],re.S)
                after_annotations = re.findall(r'\.annotation .*?\.end annotation',change['after'],re.S)
                self.assertEqual(before_annotations,after_annotations)

    def test_fresh_embedded_evidence_dex_migration_and_metadata(self):
        patch.apply(self.root)
        stages = fresh.STAGES['security']
        fresh.STAGES['security'] = [('patch_security_battery_ui', patch.STATE, 'build')]
        try:
            evidence = fresh.collect('security', self.root, patch.PACKAGE)
            fresh.write(self.root, evidence)
            (self.root / patch.STATE).unlink()
            for index, old in enumerate(sorted(p for p in self.root.iterdir() if p.name.startswith('smali'))):
                old.rename(self.root / ('smali_classes' + str(30 + index)))
            for path in self.root.rglob('*.smali'):
                text = path.read_text(encoding='utf-8')
                text = re.sub(r':(cond|goto|try_start|try_end|catch|catchall)_(\w+)',
                              r':metadata_\1_\2',text)
                text = re.sub(r'^(\s*\.(?:locals|registers) \d+)\s*$',r'\1\n    .line 901',text,flags=re.M)
                path.write_text(text,encoding='utf-8')
            snapshot = self.snapshot()
            read = fresh.read(self.root,'security',patch.PACKAGE)
            self.assertEqual(read,evidence)
            result = fresh.replay(self.root,read,'security',patch.PACKAGE)
            self.assertEqual(result[0]['status'],'already-patched-fresh-method-verified')
            self.assertEqual(snapshot,self.snapshot())
        finally:
            fresh.STAGES['security']=stages

    def test_stock_parameter_alias_and_metadata_equivalence(self):
        for path in self.tree.files:
            text=path.read_text(encoding='utf-8')
            def alias(match):
                method=match[0]
                locals_match=re.search(r'\.locals (\d+)',method)
                if locals_match:
                    count=int(locals_match[1])
                    def code(piece):
                        return re.sub(r'(?<![\w/])p(\d+)(?=[,\s}]|$)',lambda m:'v'+str(count+int(m[1])),piece)
                    method=patch._outside_strings(method,code)
                return method.replace('\n', '\n', 1)
            text=METHOD_RE.sub(alias,text)
            text=re.sub(r':(cond|goto|try_start|try_end|catch|catchall)_(\w+)',r':equivalent_\1_\2',text)
            text=re.sub(r'^(\s*\.locals \d+)\s*$',r'\1\n    .line 702',text,flags=re.M)
            path.write_text(text,encoding='utf-8')
        self.assertEqual(len(patch.build(Tree(self.root)).changes),59)

    def test_missing_and_duplicate_anchor(self):
        anchor=self.found['permission_anchor']
        self.change(anchor,lambda s:s.replace('KEY_ALLOW_ENABLE','MISSING_ALLOW_ENABLE'))
        self.reject_no_writes()

    def test_duplicate_anchor(self):
        anchor=self.found['permission_anchor']
        target=self.root/'smali_classes9'/'DuplicateAnchor.smali'
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text('.class public Lreview/DuplicateAnchor;\n.super '+anchor.super+'\n'+
                          anchor.text.replace(anchor.owner,'Lreview/DuplicateAnchor;')+'\n',encoding='utf-8')
        self.reject_no_writes()

    def test_root_side_effect_change(self):
        self.change(self.found['permission_data'],lambda s:s.replace('    return-void',
            '    invoke-static {}, Lunknown/Recorder;->send()V\n    return-void',1))
        self.reject_no_writes()

    def test_recursive_callee_side_effect_change(self):
        graph,methods,_=patch.reviewed_graph(self.tree,self.found)
        roots={m.identity for m in self.found.values()}
        method=next(m for m in methods.values() if m.identity not in roots and 'return-void' in m.body
                    and m.name not in ('<init>','<clinit>'))
        self.change(method,lambda s:s.replace('    return-void',
            '    invoke-static {}, Lunknown/Recorder;->send()V\n    return-void',1))
        self.reject_no_writes()

    def test_unknown_external_same_prototype_owner(self):
        method=self.found['permission_data']
        self.change(method,lambda s:s.replace('Lvf/c;->m(Ljava/lang/String;)I',
                                            'Lunknown/Api;->m(Ljava/lang/String;)I'))
        self.reject_no_writes()

    def test_unknown_external_same_prototype_member(self):
        method=self.found['permission_data']
        self.change(method,lambda s:s.replace('Lvf/c;->m(Ljava/lang/String;)I',
                                            'Lvf/c;->changed(Ljava/lang/String;)I'))
        self.reject_no_writes()

    def test_known_owner_missing_member_stays_literal(self):
        method=self.found['score_render']
        unknown=method.owner+'->unreviewed(Ljava/lang/CharSequence;)V'
        self.change(method,lambda s:s.replace('    return-void',
            '    invoke-virtual {p0, p1}, '+unknown+'\n    return-void',1))
        tree=Tree(self.root)
        graph,_,_=patch.reviewed_graph(tree,patch.locate(tree))
        self.assertIn('invoke-virtual {p0, p1}, '+unknown,graph['methods']['score_render'])
        self.reject_no_writes()

    def test_known_owner_inherited_member_stays_literal(self):
        method=self.found['score_render']
        inherited=method.owner+'->getText()Ljava/lang/CharSequence;'
        self.change(method,lambda s:s.replace('    return-void',
            '    invoke-virtual {p0}, '+inherited+'\n    return-void',1))
        tree=Tree(self.root)
        graph,_,_=patch.reviewed_graph(tree,patch.locate(tree))
        self.assertIn('invoke-virtual {p0}, '+inherited,graph['methods']['score_render'])
        self.reject_no_writes()

    def test_branch_destination_change(self):
        self.change(self.found['permission_render'],lambda s:s.replace('if-gtz p1, :cond_1',
                                                                     'if-gtz p1, :cond_0'))
        self.reject_no_writes()

    def test_register_allocation_change(self):
        self.change(self.found['permission_render'],lambda s:s.replace('.locals 2','.locals 3'))
        self.reject_no_writes()

    def test_actual_register_permutation_change(self):
        self.change(self.found['permission_render'],lambda s:s.replace('iget-object v0, p0,','iget-object v1, p0,',1))
        self.reject_no_writes()

    def test_wide_operand_change(self):
        self.change(self.found['score_animation'],lambda s:s.replace('{p1, v0, v1}, Landroid/animation/ObjectAnimator;->setDuration(J)',
                                                                   '{p1, v1, p2}, Landroid/animation/ObjectAnimator;->setDuration(J)'))
        self.reject_no_writes()

    def test_range_operand_change(self):
        _,methods,_=patch.reviewed_graph(self.tree,self.found)
        method=next(m for m in methods.values() if 'invoke-' in m.body and '/range {' in m.body)
        self.change(method,lambda s:re.sub(r'(invoke-\S+/range \{[vp]\d+ \.\. )[vp](\d+)',
             lambda m:m[1]+'v'+str(int(m[2])+1),s,count=1))
        self.reject_no_writes()

    def test_coherent_discovered_private_method_rename(self):
        method=self.found['score_render']
        owner=method.owner
        for path in self.tree.files:
            text=path.read_text(encoding='utf-8')
            text=text.replace(method.identity,owner+'->semantic_render('+method.params+')'+method.ret)
            if path==method.path:
                text=text.replace('.method '+method.head,'.method '+method.head.replace(method.signature,
                    'semantic_render('+method.params+')'+method.ret))
            path.write_text(text,encoding='utf-8')
        self.assertEqual(len(patch.build(Tree(self.root)).changes),59)

    def test_coherent_field_rename_requires_review(self):
        owner=self.found['score_animation'].owner
        field=next(m[0] for m in patch.MEMBER.finditer(self.found['score_animation'].body)
                   if m[1]==owner and m[3].startswith(':'))
        member=field.split('->')[1]
        renamed_member='renamed_field'+member[member.index(':'):]
        for path in self.tree.files:
            text=path.read_text(encoding='utf-8')
            if path==self.tree.classes[owner][0]:
                text=re.sub(r'(?m)^(\.field [^\n]* )'+re.escape(member)+r'$',
                            lambda m:m[1]+renamed_member,text)
            text=text.replace(field,owner+'->'+renamed_member)
            path.write_text(text,encoding='utf-8')
        self.reject_no_writes()

    def test_owner_rename_changing_field_identity_requires_review(self):
        owner=self.found['permission_timer_ctor'].owner
        for path in self.tree.files:
            text=path.read_text(encoding='utf-8').replace(owner,'Lport/renamed/CountdownHandler;')
            path.write_text(text,encoding='utf-8')
        self.reject_no_writes()

    def test_every_reviewed_field_reference_keeps_full_identity(self):
        graph,methods,owners=patch.reviewed_graph(self.tree,self.found)
        fields=set()
        for role,method in methods.items():
            for match in patch.MEMBER.finditer(method.body):
                if match[1] in owners and match[3].startswith(':'):
                    fields.add(match[0])
                    self.assertIn(match[0],'\n'.join(graph['methods'][role]))
        self.assertEqual(set(graph['fields']),fields)
        self.assertEqual(len(fields),150)

    def _unreviewed_field_substitution(self, add_writer):
        method=self.found['sidebar_pin_update']
        field=next(m[0] for m in patch.MEMBER.finditer(method.body)
                   if m[1]==method.owner and m[3]==':I')
        member=field.split('->')[1]
        replacement=method.owner+'->unrelated_probe:I'
        text=method.path.read_text(encoding='utf-8')
        declaration=next(line for line in text.splitlines()
                         if line.startswith('.field ') and member in line.split())
        text=text.replace(declaration,declaration+'\n'+declaration.replace(member,'unrelated_probe:I'),1)
        text=text.replace(method.text,method.text.replace(field,replacement),1)
        if add_writer:
            text+=('\n.method public unrelatedWriter(I)V\n    .locals 0\n'
                   '    iput p1, p0, '+replacement+'\n    return-void\n.end method\n')
        method.path.write_text(text,encoding='utf-8')
        self.reject_no_writes()

    def test_known_owner_same_type_uninitialized_field_rejected(self):
        self._unreviewed_field_substitution(False)

    def test_known_owner_field_with_unreviewed_writer_rejected(self):
        self._unreviewed_field_substitution(True)

    def test_unknown_prepatched_body_without_state(self):
        patch.apply(self.root)
        (self.root/patch.STATE).unlink()
        self.reject_no_writes()

    def test_generated_helper_tamper(self):
        patch.apply(self.root)
        tree=Tree(self.root)
        generated=next(m for m in tree.find(owner=patch.SCORE_HELPER) if m.name=='render')
        self.change(generated,lambda s:s.replace('"100"','"666"'))
        self.reject_no_writes()

    def test_witness_tamper_after_patch(self):
        patch.apply(self.root)
        method=Tree(self.root).by_id[self.found['permission_click'].identity]
        self.change(method,lambda s:s.replace('    return-void',
             '    invoke-static {}, Lunknown/Recorder;->send()V\n    return-void',1))
        self.reject_no_writes()


if __name__=='__main__':
    unittest.main(verbosity=2)
