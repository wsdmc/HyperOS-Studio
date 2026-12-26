"""Exercise damaged repeated hooks and current carrier hooks without modifying inputs."""
from pathlib import Path
import argparse
import json
import sys

import owned_hooks


def run(port, current, output):
    sys.path.insert(0, str(port / 'tools'))
    import native_smali as native
    import patch
    results = []

    def check(name, body, validator, accepted):
        try:
            value = validator(body, native)
        except RuntimeError as error:
            if accepted:
                raise
            results.append({'test': name, 'status': 'passed', 'rejected': str(error)})
        else:
            if not accepted:
                raise AssertionError('Damaged hook accepted: ' + name)
            assert value
            results.append({'test': name, 'status': 'passed'})

    def ready(code, registers='.locals 2'):
        return '.method public systemReady()V\n    ' + registers + '\n' + code + '\n    return-void\n.end method'

    def settings(code, registers='.locals 2'):
        return '.method public filter(Ljava/util/List;)V\n    ' + registers + '\n' + code + '\n.end method'

    init = '    invoke-static/range {p0 .. p0}, ' + owned_hooks.INITIALIZE
    ensure = '    invoke-static/range {p0 .. p1}, ' + owned_hooks.ENSURE
    check('initialize original receiver at entry', ready(init), owned_hooks.initialization, True)
    check('initialize DEX physical receiver alias', ready(init.replace('p0', 'v2')), owned_hooks.initialization, True)
    check('initialize allocator copy retains original receiver', ready('    move-object/from16 v0, p0\n' + init.replace('p0', 'v0')), owned_hooks.initialization, True)
    check('initialize wrong receiver rejected', ready(init.replace('p0', 'v0')), owned_hooks.initialization, False)
    check('initialize conditional entry rejected', ready('    if-eqz p0, :skip\n' + init + '\n    :skip'), owned_hooks.initialization, False)
    check('initialize duplicate rejected', ready(init + '\n' + init), owned_hooks.initialization, False)
    check('initialize changed receiver origin rejected', ready('    const/4 p0, 0x0\n' + init), owned_hooks.initialization, False)
    exits = '    if-eqz p1, :empty\n' + ensure + '\n    return-void\n    :empty\n' + ensure + '\n    return-void'
    check('Settings both exits are independently hooked', settings(exits), owned_hooks.settings_exits, True)
    check('Settings DEX alias arguments accepted', settings(exits.replace('p0 .. p1', 'v2 .. v3')), owned_hooks.settings_exits, True)
    check('Settings explicit non-range invocation accepted', settings((ensure + '\n    return-void').replace('/range {p0 .. p1}', ' {p0, p1}')), owned_hooks.settings_exits, True)
    check('Settings allocator copies accepted', settings('    move-object v0, p0\n    move-object v1, p1\n' + ensure.replace('p0 .. p1', 'v0 .. v1') + '\n    return-void'), owned_hooks.settings_exits, True)
    check('Settings wrong arguments rejected', settings(ensure.replace('p0 .. p1', 'v0 .. v1') + '\n    return-void'), owned_hooks.settings_exits, False)
    duplicated = '    if-eqz p1, :empty\n' + ensure + '\n' + ensure + '\n    return-void\n    :empty\n    return-void'
    check('Settings counts matching exits still reject misplaced duplicate', settings(duplicated), owned_hooks.settings_exits, False)
    check('Settings label bypassing hook rejected', settings(ensure + '\n    :bypass\n    return-void'), owned_hooks.settings_exits, False)
    check('Settings incoming physical register overwrite rejected', settings('    const/4 v2, 0x0\n' + ensure + '\n    return-void'), owned_hooks.settings_exits, False)
    check('Settings lost argument origin rejected', settings('    move-object v0, p1\n    move-object v1, p0\n' + ensure.replace('p0 .. p1', 'v0 .. v1') + '\n    return-void'), owned_hooks.settings_exits, False)

    discovery = patch.discover_all(current/'settings/session', current/'services/session',
                                   current/'miui-services/session', current/'core/session', native)
    policy = discovery[1]
    contract = discovery[2]
    check('existing current services hook', native.one(native.methods(policy[1], 'systemReady()V'), 'systemReady').group(),
          owned_hooks.initialization, True)
    text = (current/'settings/session/decoded'/contract['owner']).read_text()
    check('existing current Settings hook', native.one(native.methods(text, contract['method']), 'Settings method').group(),
          owned_hooks.settings_exits, True)
    output.write_text(json.dumps({'status': 'passed', 'count': len(results), 'tests': results,
                                  'current_carriers_modified': False}, indent=2) + '\n')
    print('Owned hook cases passed:', len(results))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('port', 'current', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    run(args.port, args.current, args.output)
