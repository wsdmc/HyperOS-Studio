"""Review current-input UI semantics; only compact, disposable class fixtures mutate."""
from pathlib import Path
import argparse
import json
import re
import sys
import tempfile

import ui_contract as ui
from semantic_index import ClassInfo, METHOD, one


def reverse_diff(current, diff):
    lines = diff.splitlines(True)
    hunks = []
    for line in lines:
        if line.startswith('@@ '):
            hunks.append(([], []))
        elif hunks and line[:1] in (' ', '+', '-'):
            if line[0] != '+': hunks[-1][0].append(line[1:])
            if line[0] != '-': hunks[-1][1].append(line[1:])
    def normalize(text): return text.replace('const-string/jumbo ', 'const-string ')
    # Widening strings is the only post-patch text adjustment in these owners.
    current = normalize(current)
    for old, new in reversed(hunks):
        old, new = normalize(''.join(old)), normalize(''.join(new))
        if current.count(new) != 1:
            raise RuntimeError('Cannot reverse the recorded current-ROM method diff')
        current = current.replace(new, old, 1)
    return current


def run(port, root, output):
    decoded = root/'core/session/decoded'
    activity_path = 'smali/com/miui/miinput/gesture/aikey/GestureShortcutAiKeySettingsActivity.smali'
    current = ui.discover(decoded, activity_path)
    activity = ClassInfo(decoded/activity_path, (decoded/activity_path).read_text())
    fragment = ui._class(decoded, current['fragment'])
    pref = ui._class(decoded, 'L'+current['adapter']['PREFERENCE'].replace('.', '/')+';')
    drop = ui._class(decoded, 'L'+current['adapter']['DROPDOWN'].replace('.', '/')+';')
    group = ui._class(decoded, one((m.proto.split(')')[1] for m in pref.methods if m.name == 'getParent'), 'group'))
    listeners = [ui._class(decoded, one(re.findall(r'\((L[^;]+;)\)V',
        one((m for m in pref.methods if m.name == setter), setter).proto), setter))
        for setter in ('setOnPreferenceChangeListener', 'setOnPreferenceClickListener')]
    contract = ui._class(decoded, ui.CONTRACT)
    original = {cls.owner: cls.text for cls in [activity, fragment, pref, drop, group, contract]+listeners}
    results = []
    def check(name, work, reject=False):
        try: work()
        except RuntimeError as error:
            if not reject: raise
            results.append({'test': name, 'status': 'passed', 'rejected': str(error)})
        else:
            if reject: raise AssertionError('Unsafe owned input accepted: '+name)
            results.append({'test': name, 'status': 'passed'})
    with tempfile.TemporaryDirectory(prefix='tristate-owned-review-') as tmp:
        fixture = Path(tmp)/'core/session/decoded'
        dex = 'smali_classes47'
        def write(classes):
            for p in fixture.glob('smali*/**/*.smali'): p.unlink()
            for owner, text in classes.items():
                p = fixture/dex/(owner[1:-1]+'.smali')
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
        def discover(): return ui.discover(fixture, dex+'/'+activity.owner[1:-1]+'.smali')
        write(original)
        check('owned UI moves to DEX 47 and repeats identically', lambda:
            (one([r for r in [discover()] if r['adapter'] == current['adapter']], 'same live adapter'),
             one([r for r in [discover()] if r['adapter'] == current['adapter']], 'repeat adapter')))
        renamed = dict(original)
        for key in ('SET_ENTRIES', 'SET_VALUES', 'SET_VALUE'):
            old = current['adapter'][key]
            suffix = '(Ljava/lang/String;)V' if key == 'SET_VALUE' else '([Ljava/lang/CharSequence;)V'
            renamed[drop.owner] = renamed[drop.owner].replace(old+suffix, key.lower()+'New'+suffix)
        for key in ('ADD', 'REMOVE_ALL'):
            old = current['adapter'][key]
            suffix = '('+pref.owner+')Z' if key == 'ADD' else '()V'
            renamed[group.owner] = renamed[group.owner].replace(old+suffix, key.lower()+'New'+suffix)
        write(renamed)
        def renamed_check():
            adapter = discover()['adapter']
            for key in ('SET_ENTRIES', 'SET_VALUES', 'SET_VALUE', 'ADD', 'REMOVE_ALL'):
                assert adapter[key] == key.lower()+'New', (key, adapter)
        check('owned old constants do not override current renamed semantic methods', renamed_check)
        classes = dict(original)
        create = activity.method('onCreate(Landroid/os/Bundle;)V').body
        added = create.replace('    return-void', '    invoke-static {}, Lfixture/Extra;->run()V\n    return-void')
        classes[activity.owner] = classes[activity.owner].replace(create, added)
        write(classes)
        check('owned Activity without feature gate preserves added lifecycle work', lambda:
            one([r for r in [discover()] if r['activity_create'] == added], 'preserved activity work'))
        def broken(name, owner, change):
            classes = dict(original); classes[owner] = change(classes[owner]); write(classes)
            check(name, discover, True)
        signature = current['adapter']['SET_ENTRIES']+'([Ljava/lang/CharSequence;)V'
        broken('owned setter semantic evidence removed rejects', drop.owner,
               lambda t:t.replace('Landroid/widget/ArrayAdapter;->addAll([Ljava/lang/Object;)V', 'Lfixture/Unknown;->unproven([Ljava/lang/Object;)V'))
        broken('owned setter ambiguity rejects', drop.owner,
               lambda t:t+'\n'+drop.method(signature).body.replace(signature,'duplicateEntries([Ljava/lang/CharSequence;)V'))
        broken('owned private entry setter rejects', drop.owner,
               lambda t:t.replace(drop.method(signature).body,
                   drop.method(signature).body.replace('public','private',1)))
        broken('owned static entry setter rejects', drop.owner,
               lambda t:t.replace(drop.method(signature).body,
                   drop.method(signature).body.replace('public','public static',1)))
        broken('owned listener public contract removed rejects', pref.owner,
               lambda t:t.replace('.method public setOnPreferenceClickListener(','.method private setOnPreferenceClickListener('))
        broken('owned listener callback reordered rejects', listeners[0].owner,
               lambda t:t.replace('('+pref.owner+'Ljava/lang/Object;)Z','(Ljava/lang/Object;'+pref.owner+')Z'))
        broken('owned lifecycle receives wrong receiver rejects', fragment.owner,
               lambda t:t.replace('{p0 .. p0}, '+ui.PAGE+'->show','{p1 .. p1}, '+ui.PAGE+'->show'))
        broken('owned lifecycle extra work rejects before overwriting it', fragment.owner,
               lambda t:t.replace('    invoke-static/range {p0 .. p0}, '+ui.PAGE+'->show',
                                  '    invoke-static {}, Lfixture/Extra;->run()V\n    invoke-static/range {p0 .. p0}, '+ui.PAGE+'->show'))
        classes = dict(original); classes.pop(drop.owner); write(classes)
        check('owned missing adapter class rejects', discover, True)
        classes = dict(original); new = 'Lfixture/RenamedDropDown;'
        classes[new] = classes.pop(drop.owner).replace(drop.owner,new)
        write(classes)
        check('owned renamed descriptor with stale contract rejects explicitly', discover, True)
        write(original)
        duplicate = fixture/'smali_classes48'/(drop.owner[1:-1]+'.smali')
        duplicate.parent.mkdir(parents=True); duplicate.write_text(drop.text)
        check('owned duplicate class across DEX rejects', discover, True)
        # Recover only the two current ROM owners from their existing review diffs.
        stock = dict(original)
        for cls in (activity, fragment):
            diff = root/'patch/core'/(cls.path.relative_to(decoded).as_posix().replace('/','__')+'.patch')
            stock[cls.owner] = reverse_diff(cls.text, diff.read_text())
        stock.pop(ui.CONTRACT)
        write(stock)
        check('stock current ROM discovery from recorded original method diffs', lambda:
            one([r for r in [discover()] if not r['owned'] and r['adapter'] == current['adapter']], 'stock UI'))
        import test_ui_contract
        check('existing stock/UI/D8/repeat suite', lambda: test_ui_contract.run(port, fixture.parent,
            dex+'/'+activity.owner[1:-1]+'.smali', output.parent/'semantic-stock-ui-tests.json'))
        check('current owned XML reads actual original APK resource and rows', lambda:
            ui.validate_xml(port, root/'core/session', current))
        check('unknown current XML ID rejects', lambda:
            ui.validate_xml_dump('    resource 0x7f160010 xml/renamed\n      () (file) res/moved.xml type=XML', current['adapter']['XML']), True)
        check('current XML numeric ID/name/file offset migration resolves', lambda:
            one([r for r in [ui.validate_xml_dump('    resource 0x7f160010 xml/renamed\n      () (file) res/moved.xml type=XML', 0x7f160010)]
                 if r == ['res/moved.xml']], 'moved resource'))
        check('shared XML file across configurations is valid', lambda:
            ui.validate_xml_dump('    resource 0x7f160010 xml/renamed\n      () (file) res/moved.xml type=XML\n      (land) (file) res/moved.xml type=XML', 0x7f160010))
        check('duplicate XML resource ID rejects', lambda:
            ui.validate_xml_dump('    resource 0x7f160010 xml/first\n      () (file) res/first.xml type=XML\n    resource 0x7f160010 xml/second\n      () (file) res/second.xml type=XML', 0x7f160010), True)
        tree = '  E: PreferenceScreen\n    E: miuix.preference.DropDownPreference\n      A: android:key="gesture_shortcut_ai_key_option1"\n    E: miuix.preference.DropDownPreference\n      A: android:key="gesture_shortcut_ai_key_option2"\n'
        check('valid XML shape accepts independent resource names', lambda:ui.validate_xml_tree(tree))
        check('unknown XML row rejects', lambda:ui.validate_xml_tree(tree.replace('option2','changed')), True)
        check('ambiguous XML row rejects', lambda:ui.validate_xml_tree(tree+tree), True)
    output.write_text(json.dumps({'status':'passed','count':len(results),'tests':results,
        'inputs':'current final r3 compact method fixtures; original stock owner diffs',
        'production_modified':False},indent=2)+'\n')
    print('Current-input owned/stock UI review checks passed:',len(results))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('port','root','output'):parser.add_argument('--'+name,required=True,type=Path)
    args=parser.parse_args(); run(args.port,args.root,args.output)
