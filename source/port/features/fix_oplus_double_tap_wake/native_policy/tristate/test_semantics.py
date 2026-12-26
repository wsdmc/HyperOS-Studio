"""Mutation checks using minimal classes/methods from this run's current ROM."""
from pathlib import Path
import argparse
import json
import re
import tempfile
import patch
from semantic_index import Method, prove_dispatch


def run(port, settings, services, miui, core, output):
    n = patch.helpers(port)
    discovery = patch.discover_all(settings, services, miui, core, n)
    dispatch, policy, contract = discovery
    results = []

    def check(name, action, fails=False):
        try:
            action()
        except RuntimeError as error:
            if not fails: raise
            results.append({'test': name, 'status': 'pass', 'rejected': str(error)})
        else:
            if fails: raise AssertionError('Unsafe match accepted: ' + name)
            results.append({'test': name, 'status': 'pass'})

    def compact(text, signatures=None):
        # Keep fields/class metadata and only relevant methods, not a decode snapshot.
        prefix = text[:text.index('.method ')]
        return prefix + '\n\n'.join(m.group() for m in n.METHOD.finditer(text)
                                    if signatures is None or m.group().splitlines()[0].split()[-1] in signatures)

    with tempfile.TemporaryDirectory(prefix='tristate-semantic-tests-') as tmp:
        root = Path(tmp)
        fixture = {}
        dispatcher = (miui / 'decoded' / dispatch['anchor']).read_text()
        dispatch_methods = [m.group() for m in n.METHOD.finditer(dispatcher)]
        wanted = {m.splitlines()[0].split()[-1] for m in dispatch_methods
                  if m.splitlines()[0].endswith(('(Landroid/content/Context;)' + patch.descriptor(dispatcher),
                    '(Ljava/lang/String;Ljava/lang/String;Landroid/os/Bundle;Z)Z',
                    '(Ljava/lang/String;Ljava/lang/String;Landroid/os/Bundle;ZLjava/lang/String;)Z'))}
        fixture['dispatch'] = (root / 'miui/decoded' / dispatch['anchor'], compact(dispatcher, wanted))
        fixture['policy'] = (root / 'services/decoded' / policy[0].relative_to(services / 'decoded'),
                             compact(policy[1], {'systemReady()V', 'interceptKeyBeforeQueueing(Landroid/view/KeyEvent;I)I'}))
        owner = settings / 'decoded' / contract['owner']
        fixture['settings'] = (root / 'settings/decoded' / contract['owner'], compact(owner.read_text(), {contract['method']}))
        header = n.class_file(settings / 'decoded', contract['header'].replace('.', '/') + '.smali')
        fixture['header'] = (root / 'settings/decoded' / header.relative_to(settings / 'decoded'), header.read_text())
        activity = core / 'decoded' / contract['activity_path']
        fixture['core'] = (root / 'core/decoded' / contract['activity_path'],
                           compact(activity.read_text(), {'<clinit>()V', 'onCreate(Landroid/os/Bundle;)V'}))

        def restore():
            for path in root.glob('*/decoded/smali*/**/*.smali'): path.unlink()
            for path, text in fixture.values():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)

        def discover():
            return patch.discover_all(root/'settings', root/'services', root/'miui', root/'core', n)

        restore()
        check('actual current ROM semantic selections', discover)
        renamed = {}
        for i, (_, text) in enumerate(fixture.values()):
            renamed[patch.descriptor(text)] = 'Lfixture/renamed/Type' + str(i) + ';'
        for i, (path, text) in enumerate(fixture.values()):
            for old, new in renamed.items(): text = text.replace(old, new)
            for old, new in ((dispatch['getter'], 'factoryZ'), (dispatch['method'], 'dispatchX'),
                             (contract['method'].split('(')[0], 'filterQ'), ('getSupportFragmentManager', 'fragmentAccessorY')):
                text = text.replace(old + '(', new + '(')
            text = re.sub(r'^\s*\.(?:param |end param|line |local |end local|restart local|source ).*\n', '', text, flags=re.M)
            path.unlink()
            target = root / path.relative_to(root).parts[0] / 'decoded'
            target = target / ('smali_classes' + str(21+i)) / (patch.descriptor(text)[1:-1] + '.smali')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        def verify_renamed():
            result = discover()
            assert result[0]['method'] == 'dispatchX'
            assert result[0]['getter'] == 'factoryZ'
            assert result[2]['method'] == 'filterQ(Ljava/util/List;)V'
            assert result[2]['activity'].startswith('fixture.renamed.')
        check('rename stock classes/methods + strip debug metadata + move all DEX directories', verify_renamed)
        restore()
        path, text = fixture['dispatch']
        duplicate = path.with_name('Duplicate.smali')
        duplicate.write_text(text.replace(patch.descriptor(text), 'Lfixture/Duplicate;'))
        check('ambiguous dispatcher explicitly rejected', discover, True)
        restore()
        path, text = fixture['core']
        path.with_name('DuplicateActivity.smali').write_text(text.replace(patch.descriptor(text), 'Lfixture/DuplicateActivity;'))
        check('ambiguous Activity explicitly rejected', discover, True)
        restore()
        path, text = fixture['header']
        path.write_text(text.replace('titleRes:I', 'renamedTitle:I'))
        check('unsupported Header field contract rejected', discover, True)
        restore()
        path, text = fixture['dispatch']
        path.write_text(text.replace('"launch_voice_note"', '"new_removed_action"'))
        check('removed stock action explicitly rejected', discover, True)

        stock_owner = patch.descriptor(dispatcher)
        main_body = n.one([m for m in dispatch_methods if all('"'+t+'"' in m for t in dispatch['tokens'])], 'token method')
        main = Method(stock_owner, main_body)
        wrapper = n.one([m for m in dispatch_methods if m.splitlines()[0].endswith('(Ljava/lang/String;Ljava/lang/String;Landroid/os/Bundle;Z)Z')], 'wrapper')
        def prove(body): prove_dispatch(main, Method(stock_owner, body), dispatch['tokens'], n)
        # Reordered arguments and a conflict at a control-flow join must not pass.
        matches = list(re.finditer(r'(?m)^\s*move-object(?:/from16)? (v\d+), p1$', wrapper))
        move = n.one(matches, 'actual function argument move')
        swapped = wrapper[:move.start()] + move.group().replace(', p1', ', p2') + wrapper[move.end():]
        check('reordered same-type public arguments rejected without debug names', lambda: prove(swapped), True)
        branch = (move.group() + '\n    if-eqz p4, :tristate_test_join\n'
                  '    move-object ' + move[1] + ', p2\n    :tristate_test_join')
        joined = wrapper[:move.start()] + branch + wrapper[move.end():]
        check('conflicting register provenance at branch join rejected', lambda: prove(joined), True)
        layout = n.register_layout(wrapper)
        registers = re.sub(r'\.locals \d+', '.registers ' + str(layout['total']), wrapper, count=1)
        registers = re.sub(r'\bp(\d+)\b', lambda m: 'v'+str(layout['locals']+int(m[1])), registers)
        check('physical parameter aliases with registers directive', lambda: prove(registers))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({'tests': results, 'count': len(results), 'status': 'passed'}, indent=2))
    print(f'Semantic mutation checks passed: {len(results)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('port', 'settings', 'services', 'miui', 'core', 'output'):
        parser.add_argument('--'+key, type=Path, required=True)
    args = parser.parse_args()
    run(args.port, args.settings, args.services, args.miui, args.core, args.output)
