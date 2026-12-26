"""Portable all-class preservation fixtures; no APK/tool/device inputs."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--plugin', type=Path, default=ROOT.parent,
                    help='Current plugin directory (default: tests parent)')
parser.add_argument('--output', type=Path, help='Optional JSON report path')
args = parser.parse_args()
PLUGIN = args.plugin.resolve()
sys.path.insert(0, str(PLUGIN))
import verify_classes as shipped
from patch_profiles import Tree
assert Path(shipped.__file__).resolve().parent == PLUGIN
assert Path(sys.modules['fresh_evidence'].__file__).resolve().parent == PLUGIN

def method(name='preserved', value='0x1', debug=False):
    return '.method public static '+name+'()I\n    .locals 1\n'+('.line 30\n' if debug else '')+'    const/4 v0, '+value+'\n    return v0\n.end method'

def cls(methods, fields=''):
    return '.class public LTest;\n.super Ljava/lang/Object;\n'+fields+'\n\n'+'\n\n'.join(methods)+'\n'

BASE = cls([method(),method('selected','0x0')],'.field public static flag:Z\n.field public static count:I')
EXPECTED = BASE.replace('selected()I\n    .locals 1\n    const/4 v0, 0x0','selected()I\n    .locals 1\n    const/4 v0, 0x2')
SELECTED = {'LTest;->selected()I'}

def compare(module, original=BASE, expected=EXPECTED, actual=EXPECTED, selected=SELECTED, dex_actual=2, dex_expected=2, dex_original=2, extras=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        trees = []
        for name, text, dex in [('source',original,dex_original),('expected',expected,dex_expected),('actual',actual,dex_actual)]:
            folder=root/name/('smali' if dex == 1 else 'smali_classes'+str(dex))
            folder.mkdir(parents=True)
            (folder/'Test.smali').write_text(text,encoding='utf-8')
            if extras and name in extras:
                for filename, extra in extras[name].items():
                    (folder/filename).write_text(extra,encoding='utf-8')
            trees.append(Tree(root/name))
        return module.compare_trees(*trees, selected)

def catches(ranges, *, destination=':handler', type_name='Ljava/lang/Exception;'):
    body = '.method public static catchTest()V\n.locals 1\n:a\nconst/4 v0, 0x0\n:b\nconst/4 v0, 0x1\n:c\nreturn-void\n:handler\nmove-exception v0\nreturn-void\n:other\nreturn-void\n'
    body += '\n'.join('.catch '+typ+' {'+begin+' .. '+end+'} '+target
                      for begin,end,typ,target in ranges)
    return body+'\n.end method'

test_rows=[]
def check(name, function, want=True):
    try:
        actual = function(shipped)
        accepted = actual is not False
        error = None
    except (RuntimeError, ValueError, KeyError) as exc:
        accepted = False
        error = str(exc)
    test_rows.append({'name':name, 'expected_accept':want, 'accepted':accepted,
                      'error':error, 'correct':accepted == want})

check('legitimate-selected-output',lambda v:compare(v))
check('non-target-method-instruction-change',lambda v:compare(v,actual=EXPECTED.replace('preserved()I\n    .locals 1\n    const/4 v0, 0x1','preserved()I\n    .locals 1\n    const/4 v0, 0x3')),False)
check('non-target-change-also-in-expected-still-rejected',lambda v:compare(v,expected=EXPECTED.replace('preserved()I','renamed()I'),actual=EXPECTED.replace('preserved()I','renamed()I')),False)
check('non-target-method-disappears',lambda v:compare(v,actual=cls([method('selected','0x2')])),False)
check('original-method-disappears-from-both-expected-and-actual',lambda v:compare(v,expected=cls([method('selected','0x2')]),actual=cls([method('selected','0x2')])),False)
check('unrecorded-new-method',lambda v:compare(v,expected=EXPECTED+'\n'+method('unknown'),actual=EXPECTED+'\n'+method('unknown')),False)
check('recorded-new-method',lambda v:compare(v,expected=EXPECTED+'\n'+method('new'),actual=EXPECTED+'\n'+method('new'),selected=SELECTED|{'LTest;->new()I'}))
check('target-actual-output-differs',lambda v:compare(v,actual=EXPECTED.replace('const/4 v0, 0x2','const/4 v0, 0x3')),False)
check('assembled-dex-position-differs',lambda v:compare(v,dex_actual=7),False)
check('unrecorded-move-also-in-expected-rejected',lambda v:compare(v,dex_actual=7,dex_expected=7),False)
check('current-dex7-input-supported',lambda v:compare(v,dex_original=7,dex_actual=7,dex_expected=7))
check('unrecorded-new-class',lambda v:compare(v,extras={'expected':{'Other.smali':'.class public LOther;\n.super Ljava/lang/Object;\n'},'actual':{'Other.smali':'.class public LOther;\n.super Ljava/lang/Object;\n'}}),False)
check('unknown-added-field-in-both-expected-and-actual',lambda v:compare(v,expected=EXPECTED.replace('.field public static count:I','.field public static count:I\n.field public static mystery:I'),actual=EXPECTED.replace('.field public static count:I','.field public static count:I\n.field public static mystery:I')),False)
check('static-boolean-zero-default-equivalent',lambda v:compare(v,actual=EXPECTED.replace('flag:Z','flag:Z = false')))
check('static-integer-zero-default-equivalent',lambda v:compare(v,actual=EXPECTED.replace('count:I','count:I = 0x0')))
check('static-nonzero-default-not-normalized',lambda v:compare(v,actual=EXPECTED.replace('count:I','count:I = 0x1')),False)
check('static-boolean-true-not-normalized',lambda v:compare(v,actual=EXPECTED.replace('flag:Z','flag:Z = true')),False)
check('instance-field-default-retained',lambda v:v.dex_declarations('.class public LTest;\n.super Ljava/lang/Object;\n.field public count:I') == v.dex_declarations('.class public LTest;\n.super Ljava/lang/Object;\n.field public count:I = 0x0'),False)
check('long-default-zero-equivalent',lambda v:v.dex_declarations('.field public static l:J') == v.dex_declarations('.field public static l:J = 0x0L'))
check('reference-default-null-equivalent',lambda v:v.dex_declarations('.field public static r:Ljava/lang/String;') == v.dex_declarations('.field public static r:Ljava/lang/String; = null'))
check('array-default-null-equivalent',lambda v:v.dex_declarations('.field public static r:[I') == v.dex_declarations('.field public static r:[I = null'))
check('different-field-type-not-normalized',lambda v:v.dex_declarations('.field public static l:J') == v.dex_declarations('.field public static l:I = 0x0'),False)
annotated = '.class public LTest;\n.super Ljava/lang/Object;\n.field public static first:I\n.annotation runtime LMarkA;\n.end annotation\n.end field\n.field public static second:I\n.annotation runtime LMarkB;\n.end annotation\n.end field'
swapped_annotations = annotated.replace('first:I','temporary:I').replace('second:I','first:I').replace('temporary:I','second:I')
check('field-annotation-ownership-swapped',lambda v:v.dex_declarations(annotated) == v.dex_declarations(swapped_annotations),False)
header,blocks=annotated.split('.field ',1)
one,two=blocks.split('.field ',1)
reordered_fields=header+'.field '+two+'\n.field '+one
check('annotated-whole-field-reorder-equivalent',lambda v:v.dex_declarations(annotated) == v.dex_declarations(reordered_fields))
check('field-annotation-value-change-rejected',lambda v:v.dex_declarations(annotated) == v.dex_declarations(annotated.replace('LMarkA;','LMarkC;')),False)
check('field-annotation-removal-rejected',lambda v:v.dex_declarations(annotated) == v.dex_declarations(annotated.replace('.annotation runtime LMarkA;\n.end annotation\n.end field\n','')),False)
check('duplicate-field-identity-rejected',lambda v:v.dex_declarations('.field public static f:I\n.field public static f:I = 0x1') == v.dex_declarations('.field public static f:I\n.field public static f:I = 0x1'),False)
check('method-debug-lines-equivalent',lambda v:v.same_body(method(),method(debug=True)))
check('method-register-allocation-alias-equivalent',lambda v:v.same_body(method(),method().replace('.locals 1','.registers 1')))
check('method-annotation-change-retained',lambda v:v.same_body(method(),method().replace('.locals 1','.locals 1\n.annotation runtime LDeprecated;\n.end annotation')),False)
check('catch-adjacent-split-equivalent',lambda v:v.same_body(catches([(':a',':c','Ljava/lang/Exception;',':handler')]),catches([(':a',':b','Ljava/lang/Exception;',':handler'),(':b',':c','Ljava/lang/Exception;',':handler')])))
check('catch-range-coverage-change',lambda v:v.same_body(catches([(':a',':c','Ljava/lang/Exception;',':handler')]),catches([(':a',':b','Ljava/lang/Exception;',':handler')])),False)
check('catch-handler-change',lambda v:v.same_body(catches([(':a',':c','Ljava/lang/Exception;',':handler')]),catches([(':a',':c','Ljava/lang/Exception;',':other')])),False)
check('catch-type-change',lambda v:v.same_body(catches([(':a',':c','Ljava/lang/Exception;',':handler')]),catches([(':a',':c','Ljava/lang/Throwable;',':handler')])),False)
check('catch-order-change',lambda v:v.same_body(catches([(':a',':c','Ljava/lang/IllegalArgumentException;',':handler'),(':a',':c','Ljava/lang/Exception;',':other')]),catches([(':a',':c','Ljava/lang/Exception;',':other'),(':a',':c','Ljava/lang/IllegalArgumentException;',':handler')])),False)
check('catchall-typed-difference',lambda v:v.same_body(catches([(':a',':c','Ljava/lang/Exception;',':handler')]),catches([(':a',':c','Ljava/lang/Exception;',':handler')]).replace('.catch Ljava/lang/Exception;','.catchall')),False)
check('empty-unknown-catch-rejected',lambda v:v.same_body(catches([]),catches([(':a',':a','Ljava/lang/Exception;',':handler')])),False)
check('unknown-catch-shape-rejected',lambda v:v.same_body(catches([]),catches([]).replace('.end method','.catch Ljava/lang/Exception; INVALID\n.end method')),False)
check('catch-reversed-range-rejected',lambda v:v.same_body(catches([]),catches([(':c',':a','Ljava/lang/Exception;',':handler')])),False)


check('single-identity-record', lambda v: v.change_identities({'identity':'LTest;->selected()I'}) == SELECTED)
check('guard-grouped-method-record', lambda v: v.change_identities({'methods':['LTest;->selected()I','LTest;->preserved()I']}) == (SELECTED|{'LTest;->preserved()I'}))
check('class-and-signature-record', lambda v: v.change_identities({'class':'LTest;','signature':'selected()I'}) == SELECTED)
for label, grouped in [('string','LTest;->selected()I'),('nonstring',[23]),('missing-owner',['selected()I'])]:
    check('invalid-grouped-'+label+'-rejected',lambda v,g=grouped:v.change_identities({'methods':g}),False)
def grouped_selection(v):
    records = [{'methods':['LTest;->selected()I']}, {'identity':'LTest;->new()I'}]
    return {identity for change in records for identity in v.change_identities(change)}
check('guard-grouped-record-authorizes-exact-new-method',lambda v:compare(v,expected=EXPECTED+'\n'+method('new'),actual=EXPECTED+'\n'+method('new'),selected=grouped_selection(v)))
check('guard-grouped-record-unrelated-change-rejected',lambda v:compare(v,actual=EXPECTED.replace('preserved()I\n    .locals 1\n    const/4 v0, 0x1','preserved()I\n    .locals 1\n    const/4 v0, 0x3'),selected=grouped_selection(v)),False)
check('guard-grouped-record-target-output-differs',lambda v:compare(v,actual=EXPECTED.replace('const/4 v0, 0x2','const/4 v0, 0x3'),selected=grouped_selection(v)),False)

build=(PLUGIN/'build_one.sh').read_text(encoding='utf-8')
hook={'class_verify_after_finalize':build.index('python3 "$privacy_plugin/verify_classes.py"') > build.index('apk_patcher_finalize\n'),
      'expected_current_session':'--expected "$SESSION_DECODE_DIR"' in build,
      'class_record_saved':'--output "$privacy_work/class-verification.json"' in build,
      'strict_failure_propagation':'set -euo pipefail' in build}
report={'status':'passed' if all(r['correct'] for r in test_rows) and all(hook.values()) else 'failed',
        'test_count':len(test_rows), 'checks':test_rows,'build_one_hook':hook,
        'failures':[r['name'] for r in test_rows if not r['correct']],
        'fixture_only':True,'digest_performed':False,'device_access':False}
if args.output:
    args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
print(json.dumps(report),flush=True)
sys.exit(0 if report['status']=='passed' else 1)
