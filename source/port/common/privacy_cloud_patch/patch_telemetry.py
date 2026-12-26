"""Selected in-package OneTrack event APIs; no global networking or local ad-usage edits."""
import json
from pathlib import Path

from patch_profiles import Tree, Plan, require, annotations

OWNER = 'Lcom/xiaomi/onetrack/OneTrack;'
ALLOWED = {'com.miui.guardprovider', 'com.miui.securitycenter', 'com.miui.systemAdSolution'}


def make_plan(tree):
    plan = Plan(tree)
    gate = tree.one('onetrack_disable_api', owner=OWNER, name='isDisable', params='', ret='Z', static=True)
    require('sget-boolean' in gate.body, 'OneTrack disable implementation changed')
    # Signature and API identity are public SDK anchors; internal obfuscated fields are not hardcoded.
    required = [('track', 'Ljava/lang/String;Ljava/util/Map;'),
                ('adTrack', 'Ljava/lang/String;Ljava/util/Map;')]
    for name, params in required:
        tree.one('onetrack_required_' + name, owner=OWNER, name=name, params=params, ret='V', static=False)
    text = f'.method {gate.head}\n    .locals 1\n\n{annotations(gate.body)}    const/4 v0, 0x1\n\n    return v0\n.end method'
    plan.add('onetrack_disable_api', gate, text, 'disable-telemetry-gate')
    events = [m for m in tree.by_owner.get(OWNER, ()) if 'public' in m.head.split()
              and m.ret == 'V' and (m.name.startswith('track') or m.name == 'adTrack')]
    require(len(events) >= 4, 'Missing OneTrack expected event API set')
    for method in events:
        require(not method.static, 'Unexpected static OneTrack event overload')
        require(method.calls and any(c.startswith('Lcom/xiaomi/onetrack/') for c in method.calls),
                'OneTrack event does not delegate into verified SDK namespace')
        plan.stub('onetrack_' + method.signature, method)
    plan.notes.append('Only isDisable and declared public void track*/adTrack are changed in these three packages. Local ad usage APIs, login/profile APIs, other SDKs and existing native/shared-service queues are not certified covered.')
    return plan


def apply(decoded, package, tree=None):
    require(package in ALLOWED, 'OneTrack profile package not allowed')
    decoded = Path(decoded).resolve()
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_file = decoded / '.privacy-onetrack-state.json'
    if state_file.exists():
        state = json.loads(state_file.read_text(encoding='utf-8'))
        require(state.get('version') == 1 and state.get('package') == package, 'Telemetry state identity mismatch')
        saved = state.get('changes')
        require(isinstance(saved, list) and saved, 'Empty telemetry state')
        seen = set()
        restored = []
        try:
            for item in saved:
                ident = item['identity']
                require(ident not in seen and ident in tree.by_id, 'Duplicate/missing telemetry state method')
                seen.add(ident)
                method = tree.by_id[ident]
                require(method.path.relative_to(decoded).as_posix() == item['file'] and method.text == item['after'],
                        'Patched telemetry method no longer matches')
                restored.append((method, method.text))
                tree.set_method_text(method, item['before'])
            plan = make_plan(tree)
            require(plan.changes == saved, 'Telemetry state no longer satisfies semantic rules')
            status = 'already-patched-verified'
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    else:
        plan = make_plan(tree)
        edits = {}
        for item in plan.changes:
            method = tree.by_id[item['identity']]
            edits.setdefault(method.path, []).append((method.start, method.end, item['after']))
        for path, replacements in edits.items():
            text = tree.files[path]
            for start, end, replacement in sorted(replacements, reverse=True):
                text = text[:start] + replacement + text[end:]
            path.write_text(text, encoding='utf-8', newline='\n')
            if not own_tree:
                tree.update_file(path, text)
        state_file.write_text(json.dumps({'version': 1, 'package': package, 'changes': plan.changes},
                                        ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        status = 'patched'
    files = sorted({c['file'] for c in plan.changes})
    dex = sorted({'classes.dex' if p.split('/')[0] == 'smali' else p.split('/')[0][6:] + '.dex' for p in files})
    return {'profile': 'onetrack', 'status': status, 'files': files, 'changed_entries': dex,
            'changes': [{k: v for k, v in c.items() if k not in ('before', 'after')} for c in plan.changes],
            'notes': plan.notes}
