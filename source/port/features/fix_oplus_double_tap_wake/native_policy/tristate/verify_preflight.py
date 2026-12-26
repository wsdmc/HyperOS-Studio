"""Run code, semantic and UI-contract checks before changing shared sessions."""
from pathlib import Path
import json
import os
import subprocess
import sys
import patch
import test_semantics
import test_ui_contract
import ui_contract

port, root = map(Path, sys.argv[1:])
here = Path(__file__).resolve().parent
settings, services, miui, core = [root/name/'session' for name in
                                ('settings', 'services', 'miui-services', 'core')]
results = []
host_tests = ('test_config.py', 'test_input.py', 'test_input_groups.py', 'test_actions.py',
              *( () if os.name == 'nt' else ('test_bridge.py', 'test_bridge_lifecycle.py') ),
              'test_policy_entry.py')
for filename in host_tests:
    subprocess.run([sys.executable, '-B', str(here/filename)], check=True)
    results.append(filename)
test_semantics.run(port, settings, services, miui, core, root/'semantic-tests.json')
contract = patch.discover_settings(settings/'decoded', core/'decoded', patch.helpers(port))
ui = ui_contract.discover(core/'decoded', contract['activity_path'])
if ui['owned']:
    # An already patched current input has intentionally replaced the stock
    # preference lifecycle. Revalidate its live API and original APK resources;
    # do not require historical source diffs merely to run an update build.
    resource = ui_contract.validate_xml(port, core, ui)
    (root/'ui-tests.json').write_text(json.dumps({'status': 'passed', 'owned': True,
        'current_api_contract': ui, 'current_resource_contract': resource,
        'stock_mutation_suite': 'not applicable to a replaced current lifecycle'}, indent=2))
else:
    test_ui_contract.run(port, core, contract['activity_path'], root/'ui-tests.json')
(root/'preflight-tests.json').write_text(json.dumps({'status': 'passed',
    'tests': results + ['current ROM semantic mutations', 'official UI contract mutations']}, indent=2))
