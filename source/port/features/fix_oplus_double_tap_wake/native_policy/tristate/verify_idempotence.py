"""Compare only edited owners/helpers in memory; never snapshot decoded trees."""
from pathlib import Path
import json
import sys
import patch
import ui_contract
import policy_entry

port, root = map(Path, sys.argv[1:])
n = patch.helpers(port)
settings, services, miui, core = [root / name / 'session' for name in ('settings', 'services', 'miui-services', 'core')]
discovery = patch.discover_all(settings, services, miui, core, n)
entry = policy_entry.discover(miui/'decoded', services/'decoded', n, discovery[1])
paths = {discovery[1][0], settings/'decoded'/discovery[2]['owner'], core/'decoded'/discovery[2]['activity_path']}
paths.add(miui/'decoded'/entry['path'])
ui = ui_contract.discover(core/'decoded', discovery[2]['activity_path'])
paths.add(core/'decoded'/ui['fragment_path'])
for session in (settings, services, miui, core):
    paths.update((session/'decoded').glob('smali*/**/Tristate*.smali'))
    paths.update((session/'decoded').glob('smali*/**/OplusWakePolicy*.smali'))
    paths.add(session/'changed.entries')
before = {p: p.read_bytes() for p in paths}
# Resolve the actual build_helpers return tree, whose layout is framework-owned.
payloads = [p for p in (root/'patch/build/payload').rglob('TristatePolicy.smali')]
owner = n.one(payloads, 'compiled policy payload')
payload = next(p.parent for p in owner.parents if p.name.startswith('smali'))
report = root/'idempotence'
patch.patch_services(port, services, payload, report/'services', discovery[1])
policy_entry.patch_miui_services(port, miui, services, report/'miui-services', discovery[1], entry)
patch.patch_settings(port, settings, core, payload, report/'settings', discovery[2])
patch.patch_core(port, settings, core, payload, report/'core', discovery[2])
changed = [str(p) for p, data in before.items() if p.read_bytes() != data]
if changed: raise RuntimeError('Second application changed code: ' + ', '.join(changed))
(root/'idempotence.json').write_text(json.dumps({'status': 'passed', 'compared_files': len(paths),
    'comparison': 'exact in-memory bytes of owners, helper classes and changed.entries', 'tree_snapshot': False}, indent=2))
print('Repeated patch preserved all edited owners and helpers')
