"""Portable known-recipe migration fixtures; no production-only operations."""
import argparse
import ast
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--plugin',type=Path,default=ROOT.parent,
                    help='Current plugin directory (default: tests parent)')
parser.add_argument('--output',type=Path,help='Optional JSON report path')
args=parser.parse_args()
PLUGIN=args.plugin.resolve()
sys.path.insert(0,str(PLUGIN))
import fresh_evidence as fresh
import privacy_recipe_upgrade as upgrade
assert Path(fresh.__file__).resolve().parent==PLUGIN
assert Path(upgrade.__file__).resolve().parent==PLUGIN

def fixture():
    evidence = {'schema': 1, 'profile': 'security', 'package': upgrade.PACKAGE, 'stages': []}
    import importlib
    for name, _, _ in fresh.STAGES['security'][:9]:
        module = importlib.import_module(name)
        state = {'version': 1 if name == 'patch_xsof' else getattr(module, 'VERSION', 1),
                 'package': upgrade.PACKAGE, 'profile': getattr(module, 'PROFILE', 'security'),
                 'changes': []}
        evidence['stages'].append({'module': name, 'state': state})
    return evidence


def run_fixtures():
    results = []
    def check(name, fn):
        fn()
        results.append(name)
    old = fixture()
    import importlib
    import patch_profiles
    configs = json.loads((Path(patch_profiles.__file__).parent/'profiles.json').read_text(encoding='utf-8'))['profiles']
    for profile in ('analytics',):
        envelope = {'schema':1,'profile':profile,'package':configs[profile]['package'],'stages':[]}
        for name, _, _ in fresh.STAGES[profile][:upgrade.KNOWN_OLD[profile]]:
            module = importlib.import_module(name)
            envelope['stages'].append({'module':name,'state':{'version':getattr(module,'VERSION',1),
                'package':configs[profile]['package'],'profile':getattr(module,'PROFILE',profile),'changes':[]}})
        check(profile+'-known-production-prefix-supported',
              lambda e=envelope,p=profile: upgrade.validate_supported(e,p,e['package']))
        check(profile+'-needs-current-stage-upgrade',
              lambda e=envelope,p=profile: require(upgrade.needs_upgrade(e,p,e['package'])))
    for profile in ('msa','installer'):
        envelope = {'schema':1,'profile':profile,'package':configs[profile]['package'],'stages':[]}
        for name, _, _ in fresh.STAGES[profile]:
            module = importlib.import_module(name)
            envelope['stages'].append({'module':name,'state':{'version':getattr(module,'VERSION',1),
                'package':configs[profile]['package'],'profile':getattr(module,'PROFILE',profile),'changes':[]}})
        check(profile+'-retained-prefix-no-removed-stage-upgrade',
              lambda e=envelope,p=profile: require(not upgrade.needs_upgrade(e,p,e['package'])))
        check(profile+'-retained-prefix-envelope-supported',
              lambda e=envelope,p=profile: fresh._validate_envelope(e,p,e['package']))
    check('known-old-9-stage-envelope', lambda: upgrade.validate_supported(old, 'security', upgrade.PACKAGE))
    check('old-evidence-needs-upgrade', lambda: require(upgrade.needs_upgrade(old, 'security', upgrade.PACKAGE)))
    for name, alter in [('unknown-stage-set', lambda e: e['stages'].pop()),
                        ('future-xsof-version', lambda e: e['stages'][2]['state'].update(version=3)),
                        ('wrong-profile', lambda e: e['stages'][4]['state'].update(profile='foreign'))]:
        changed = copy.deepcopy(old)
        alter(changed)
        try:
            upgrade.validate_supported(changed, 'security', upgrade.PACKAGE)
            raise AssertionError(name + ' unexpectedly accepted')
        except RuntimeError:
            results.append(name + '-rejected')
    current = copy.deepcopy(old)
    current['stages'][2]['state']['version'] = 2
    import importlib
    for module_name, _, _ in fresh.STAGES['security'][9:]:
        module = importlib.import_module(module_name)
        current['stages'].append({'module': module_name, 'state': {
            'version': module.VERSION, 'package': upgrade.PACKAGE, 'profile': module.PROFILE, 'changes': []}})
    check('current-complete-evidence-idempotent', lambda: require(not upgrade.needs_upgrade(current, 'security', upgrade.PACKAGE)))
    intermediate = copy.deepcopy(current)
    intermediate['stages'][2]['state']['version'] = 1
    check('197-method-intermediate-xsof-upgrade-supported',
          lambda: upgrade.validate_supported(intermediate, 'security', upgrade.PACKAGE))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        owner = path/'smali_classes7/Test.smali'
        owner.parent.mkdir()
        method = '.method public static old()I\n    .locals 1\n    const/4 v0, 0x0\n    return v0\n.end method'
        unrelated = '.method public static retained()I\n    .locals 1\n    const/4 v0, 0x7\n    return v0\n.end method'
        content = '.class public LTest;\n.super Ljava/lang/Object;\n\n'+method+'\n\n'+unrelated+'\n'
        owner.write_text(content, encoding='utf-8')
        tree = fresh.Tree(path)
        after = method.replace('const/4 v0, 0x0','const/4 v0, 0x1')
        changes = [{'identity': 'LTest;->old()I', 'file': 'smali_classes7/Test.smali', 'before': method, 'after': after},
                   {'identity': 'LTest;->new()I', 'file': 'smali_classes7/Test.smali', 'before': None,
                    'after': after.replace('old()I','new()I')}]
        outputs = upgrade._replace_in_memory(tree, changes)
        check('no-write-before-plan-complete', lambda: require(owner.read_text(encoding='utf-8') == content))
        check('unrelated-method-exactly-preserved', lambda: require(unrelated in outputs[owner]))
        check('new-method-added-to-current-dex', lambda: require('LTest;->new()I' in tree.by_id))
        check('multidex-entry-current-location', lambda: require(upgrade.fresh_entry(changes[0]['file']) == 'classes7.dex'))
        try:
            upgrade._replace_in_memory(tree, changes)
            raise AssertionError('duplicate fixture writes unexpectedly accepted')
        except RuntimeError:
            results.append('drift-or-repeated-unverified-plan-rejected')
        fresh.write(path, old)
        check('old-evidence-read-accepted-for-upgrade', lambda: require(fresh.read(path,'security',upgrade.PACKAGE) == old))
        fresh.write(path, current, previous_evidence=old)
        check('replacement-evidence-contains-new-stage-set', lambda: require(fresh.read(path,'security',upgrade.PACKAGE) == current))
        entry, changed = fresh.write(path, current)
        check('evidence-repeat-writes-nothing', lambda: require(not changed and entry == 'classes7.dex'))
        try:
            fresh.write(path, current, previous_evidence=old)
            raise AssertionError('evidence drift unexpectedly accepted')
        except RuntimeError:
            results.append('evidence-drift-rejected')
    for name in ('privacy_recipe_upgrade.py','fresh_evidence.py','patch_decoded.py','build_project.py'):
        ast.parse((PLUGIN/name).read_text(encoding='utf-8'))
    results.append('current-plugin-python-ast')
    report = {'status': 'passed', 'checks': results, 'digest_performed': False,
              'device_access': False, 'fixture_only': True}
    if args.output:
        args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report), flush=True)


def require(condition):
    assert condition


if __name__ == '__main__':
    run_fixtures()
