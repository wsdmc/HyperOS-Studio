"""Exercise official-UI discovery against this run's current ROM and real D8 output."""
from pathlib import Path
import argparse
import json
import re
import sys
import tempfile

import ui_contract
from semantic_index import ClassInfo, one


def run(port, core, activity_path, output):
    sys.path.insert(0, str(Path(port) / 'tools'))
    import native_smali as native
    decoded = Path(core) / 'decoded'
    current = ui_contract.discover(decoded, activity_path)
    if current['owned']:
        raise RuntimeError('UI mutation tests require the original current-ROM session before patching')
    adapter = current['adapter']
    activity = ClassInfo(decoded/activity_path, (decoded/activity_path).read_text())
    fragment = ui_contract._class(decoded, current['fragment'])
    dropdown = ui_contract._class(decoded, 'L' + adapter['DROPDOWN'].replace('.', '/') + ';')
    preference = ui_contract._class(decoded, 'L' + adapter['PREFERENCE'].replace('.', '/') + ';')
    # Find the real declaring class of add/removeAll by walking the preference
    # screen's parents, not by keeping a fixed obfuscated class name.
    group_candidates = []
    for target in fragment.method(current['on_create_preferences']).calls:
        owner, signature = target.split('->', 1)
        if signature == adapter['ADD'] + '(' + preference.owner + ')Z':
            group_candidates.append(ui_contract._class(decoded, owner))
    group = one(group_candidates, 'current add-preference owner')
    listeners = []
    for setter in ('setOnPreferenceChangeListener', 'setOnPreferenceClickListener'):
        method = one((m for m in preference.methods if m.name == setter), setter)
        owner = one(re.findall(r'\((L[^;]+;)\)V', method.proto), setter + ' type')
        listeners.append(ui_contract._class(decoded, owner))
    originals = {cls.owner: cls.text for cls in [activity, fragment, dropdown, preference, group] + listeners}
    results = []

    def check(name, work, fails=False):
        try:
            work()
        except RuntimeError as error:
            if not fails: raise
            results.append({'test': name, 'status': 'passed', 'rejected': str(error)})
        else:
            if fails: raise AssertionError('Ambiguous or unsupported UI accepted: ' + name)
            results.append({'test': name, 'status': 'passed'})

    with tempfile.TemporaryDirectory(prefix='tristate-official-ui-') as temporary:
        root = Path(temporary)
        fixture = root/'fixture'

        def write(classes, dex='smali_classes27'):
            for file in fixture.glob('smali*/**/*.smali'): file.unlink()
            for owner, text in classes.items():
                path = fixture/dex/(owner[1:-1]+'.smali')
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)

        def discover(owner=activity.owner, dex='smali_classes27'):
            return ui_contract.discover(fixture, dex+'/'+owner[1:-1]+'.smali')

        write(originals)
        check('current ROM official XML and MIUIX APIs', lambda: discover())
        renames = {owner: 'Lfixture/Type' + str(i) + ';' for i, owner in enumerate(originals)}
        renamed = {}
        for owner, body in originals.items():
            for old, new in renames.items(): body = body.replace(old, new)
            for key, suffix in (('SET_ENTRIES', '([Ljava/lang/CharSequence;)V'),
                                ('SET_VALUES', '([Ljava/lang/CharSequence;)V'),
                                ('SET_VALUE', '(Ljava/lang/String;)V'),
                                ('ADD', '('+renames[preference.owner]+')Z')):
                body = body.replace(adapter[key]+suffix, key.lower()+'X'+suffix)
            if owner == group.owner:
                body = body.replace(' '+adapter['REMOVE_ALL']+'()V', ' clearX()V')
            body = re.sub(r'^\s*\.(?:line |source |param |end param).*\n', '', body, flags=re.M)
            renamed[renames[owner]] = body
        write(renamed)

        def verify_renamed():
            result = discover(renames[activity.owner])
            for key in ('SET_ENTRIES', 'SET_VALUES', 'SET_VALUE', 'ADD'):
                assert result['adapter'][key] == key.lower()+'X'
            assert result['adapter']['REMOVE_ALL'] == 'clearX'
            assert result['fragment'] == renames[fragment.owner]
            assert 'ai key not support, finish!' not in result['activity_create']
            assert 'miui.hardware.input.shortcut.MiAiItemUtils' not in result['activity_create']
            assert set(re.findall(r'const-class [vp]\d+, (L[^;]+;)', result['activity_create'])) == {renames[fragment.owner]}
        check('renamed classes/methods, moved DEX and stripped debug metadata', verify_renamed)

        def verify_v2_redirect_and_case_collision():
            v2_classes = dict(originals)
            fm_call = re.search(r'(?m)^    invoke-virtual(?:/range)? \{[^}]+\}, L[^;]+;->[\w$]+\(\)Landroidx/fragment/app/FragmentManager;$',
                                current['activity_create'])
            assert fm_call is not None
            tail_from_fm = current['activity_create'][fm_call.start():]
            synth_create = (
                '.method public final onCreate(Landroid/os/Bundle;)V\n'
                '    .locals 3\n'
                '    invoke-super {p0, p1}, ' + activity.parent + '->onCreate(Landroid/os/Bundle;)V\n'
                '    sget-boolean v0, ' + activity.owner + '->b:Z\n'
                '    if-nez v0, :cond_0\n'
                '    const-string p1, "Tag"\n'
                '    const-string v0, "ai key not support, finish!"\n'
                '    invoke-static {p1, v0}, Landroid/util/Slog;->i(Ljava/lang/String;Ljava/lang/String;)I\n'
                '    invoke-virtual {p0}, Lmiuix/appcompat/app/AppCompatActivity;->finish()V\n'
                '    return-void\n'
                '    :cond_0\n'
                '    if-nez p1, :cond_1\n'
                '    invoke-virtual {p0}, Landroid/app/Activity;->getIntent()Landroid/content/Intent;\n'
                '    move-result-object p1\n'
                '    invoke-virtual {p0, p1}, ' + activity.owner + '->redirectV2(Landroid/content/Intent;)Z\n'
                '    move-result p1\n'
                '    if-eqz p1, :cond_1\n'
                '    invoke-virtual {p0}, Lmiuix/appcompat/app/AppCompatActivity;->finish()V\n'
                '    return-void\n'
                '    :cond_1\n'
                '    const-string p1, "miui.hardware.input.shortcut.MiAiItemUtils"\n'
                '    invoke-static {p1}, Lfixture/Reflect;->findClass(Ljava/lang/String;)Ljava/lang/Class;\n'
                '    move-result-object p1\n'
                '    if-nez p1, :cond_2\n'
                '    const-class p1, ' + fragment.owner + '\n'
                '    goto :goto_0\n'
                '    :cond_2\n'
                '    const-class p1, Lg2/c;\n'
                '    :goto_0\n'
                '    invoke-virtual {p1}, Ljava/lang/Class;->getName()Ljava/lang/String;\n'
                '    move-result-object p1\n'
                + tail_from_fm
            )
            v2_classes[activity.owner] = native.edit_method(originals[activity.owner], 'onCreate(Landroid/os/Bundle;)V', lambda _: synth_create)
            write(v2_classes)
            upper = fixture/'smali_classes27/G2/c.smali'
            upper.parent.mkdir(parents=True, exist_ok=True)
            upper.write_text('.class public final synthetic LG2/c;\n.super Ljava/lang/Object;\n')
            lower = fixture/'smali_classes27/g2.1/c.1.smali'
            lower.parent.mkdir(parents=True, exist_ok=True)
            lower.write_text(
                '.class public Lg2/c;\n.super ' + fragment.parent + '\n'
                '.method public final onCreatePreferences(Landroid/os/Bundle;Ljava/lang/String;)V\n'
                '    .locals 0\n    return-void\n.end method\n'
            )
            res = discover()
            assert res['fragment'] == fragment.owner
            assert 'MiAiItemUtils' not in res['activity_create']
            assert 'Lg2/c;' not in res['activity_create']
            assert set(re.findall(r'const-class [vp]\d+, (L[^;]+;)', res['activity_create'])) == {fragment.owner}
        check('V2 redirect, MiAiItemUtils branch and baksmali case-collision fragment selection', verify_v2_redirect_and_case_collision)

        def reject_unsafe_pre_fm():
            unsafe_body = (
                '.method public final onCreate(Landroid/os/Bundle;)V\n'
                '    .locals 3\n'
                '    invoke-super {p0, p1}, ' + activity.parent + '->onCreate(Landroid/os/Bundle;)V\n'
                '    sget-boolean v0, ' + activity.owner + '->b:Z\n'
                '    if-nez v0, :cond_0\n'
                '    const-string p1, "Tag"\n'
                '    const-string v0, "ai key not support, finish!"\n'
                '    invoke-static {p1, v0}, Landroid/util/Slog;->i(Ljava/lang/String;Ljava/lang/String;)I\n'
                '    invoke-virtual {p0}, Lmiuix/appcompat/app/AppCompatActivity;->finish()V\n'
                '    return-void\n'
                '    :cond_0\n'
                '    invoke-virtual {p0}, Lfixture/Unknown;->initRequiredState()V\n'
                '    const-class p1, ' + fragment.owner + '\n'
                '    invoke-virtual {p1}, Ljava/lang/Class;->getName()Ljava/lang/String;\n'
                '    move-result-object p1\n'
                '    invoke-virtual {p0}, Landroidx/fragment/app/y;->getSupportFragmentManager()Landroidx/fragment/app/FragmentManager;\n'
                '    return-void\n'
                '.end method'
            )
            ui_contract.activity_create(unsafe_body, fragment.owner)
        check('unknown pre-FragmentManager setup is rejected', reject_unsafe_pre_fm, True)

        duplicate = dict(originals)
        entries = dropdown.method(adapter['SET_ENTRIES']+'([Ljava/lang/CharSequence;)V').body
        duplicate[dropdown.owner] += '\n'+entries.replace(adapter['SET_ENTRIES']+'(', 'duplicateEntries(')+'\n'
        write(duplicate)
        check('ambiguous MIUIX entry setter is rejected', discover, True)
        changed = dict(originals)
        changed[fragment.owner] = changed[fragment.owner].replace('gesture_shortcut_ai_key_option1', 'removed_ai_option')
        write(changed)
        check('changed stock preference form is rejected', discover, True)

        # Use the actual Java/D8/apktool toolchain for static-final formatting,
        # then revisit the lifecycle transforms as the second patch would.
        source = root/'TristateUiContract.java'
        source.write_text(ui_contract.java(current))
        generated = native.build_helpers(Path(port), [source], root/'compiled')
        contract_file = one(generated.glob('smali*/**/TristateUiContract.smali'), 'D8 UI contract')
        repeated = dict(originals)
        repeated[activity.owner] = native.edit_method(repeated[activity.owner], 'onCreate(Landroid/os/Bundle;)V', lambda _: current['activity_create'])
        def lifecycle(body, call):
            return body.splitlines()[0]+'\n    .locals 0\n    invoke-static/range {p0 .. p0}, '+ui_contract.PAGE+'->'+call+'(Ljava/lang/Object;)V\n    return-void\n.end method'
        repeated[fragment.owner] = native.edit_method(repeated[fragment.owner], current['on_create_preferences'], lambda body: lifecycle(body, 'show'))
        repeated[fragment.owner] = native.edit_method(repeated[fragment.owner], current['on_resume'], lambda body:
            body.splitlines()[0]+'\n    .locals 0\n    invoke-super/range {p0 .. p0}, '+current['fragment_parent']+'->onResume()V\n'
            '    invoke-static/range {p0 .. p0}, '+ui_contract.PAGE+'->refresh(Ljava/lang/Object;)V\n    return-void\n.end method')
        repeated[ui_contract.CONTRACT] = contract_file.read_text()
        write(repeated)

        def verify_repeated():
            result = discover()
            assert result['owned']
            assert result['adapter'] == adapter
            assert result['activity_create'] == current['activity_create']
        check('repeat discovery accepts the same-session D8 contract', verify_repeated)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({'status': 'passed', 'count': len(results), 'tests': results}, indent=2))
    print('Official UI mutation and idempotence tests passed:', len(results))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('port', 'core', 'output'): parser.add_argument('--'+key, required=True, type=Path)
    parser.add_argument('--activity-path', required=True)
    args = parser.parse_args()
    run(args.port, args.core, args.activity_path, args.output)
