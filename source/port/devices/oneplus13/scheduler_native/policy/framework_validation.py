"""Exercise unchanged framework policy merger and Maga on a policy-only fixture."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import importlib.util
from generate import generate, LAYOUT

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--source-project', required=True, type=Path)
p.add_argument('--port', required=True, type=Path)
p.add_argument('--output', required=True, type=Path)
a = p.parse_args()
a.output.mkdir(parents=True, exist_ok=True)
project = a.output / 'project'
if project.exists():
    raise SystemExit('Use a fresh output fixture directory')
project.mkdir()
for relative in LAYOUT:
    shutil.copytree(a.source_project / relative, project / relative, symlinks=True)
profile = 'DNA_config' if (a.source_project / 'DNA_config').is_dir() else 'config'
shutil.copytree(a.source_project / profile, project / profile, symlinks=True)
delta, report = generate(project)
fragment = a.output / 'scheduler-native.cil'
fragment.write_text(delta, encoding='utf-8')
commands = []


def run(name, args):
    args = list(map(str, args))
    result = subprocess.run(args, capture_output=True, text=True)
    (a.output / (name + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
    commands.append({'name': name, 'argv': args, 'exit': result.returncode})
    (a.output / 'commands.json').write_text(json.dumps(commands, indent=2), encoding='utf-8')
    print(name, result.returncode, flush=True)
    if result.returncode:
        print((result.stdout + result.stderr)[-4000:])
        raise SystemExit(result.returncode)


merger = a.port / 'tools/selinux_merge/selinux_merge.py'
for variant in ('', '_debug'):
    policy = project / ('vendor/etc/selinux/vendor_sepolicy' + variant + '.cil')
    if not policy.is_file():
        continue
    outputs = [a.output / ('merged' + variant + str(i) + '.cil') for i in (1, 2)]
    source = policy
    for index, output in enumerate(outputs):
        run('merge' + variant + str(index + 1),
            [sys.executable, merger, 'merge-policy', '--policy', source,
             '--output', output, '--fragment', fragment, '--api-version', '202404'])
        source = output
    assert outputs[0].read_bytes() == outputs[1].read_bytes(), 'Framework merge is not idempotent'
    shutil.copyfile(outputs[0], policy)

# The plugin installs contexts into their actual owner partitions. Use the
# same shared metadata merge implementation rather than a custom merger.
metadata = a.port / 'tools/partition_metadata.py'
here = Path(__file__).resolve().parent
for name, target in [('file_contexts', 'system_ext/etc/selinux/system_ext_file_contexts'),
                     ('service_contexts', 'system_ext/etc/selinux/system_ext_service_contexts')]:
    run('contexts-' + name, [sys.executable, metadata, 'merge', '--kind', 'contexts',
                            '--patch', here / name, '--target', project / target])
# This is the framework's selector-aware seapp parser; the filename parameter
# selects the format, not the output partition.
spec = importlib.util.spec_from_file_location('framework_policy_merge', merger)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
seapp_path = project / 'system_ext/etc/selinux/system_ext_seapp_contexts'
seapp = seapp_path.read_text()
seapp_source = (here / 'seapp_contexts').read_text()
seapp_result, *_ = module.merge_contexts(seapp, seapp_source, 'vendor_seapp_contexts')
seapp_again, *_ = module.merge_contexts(seapp_result, seapp_source, 'vendor_seapp_contexts')
assert seapp_result == seapp_again
empty, count, *_ = module.merge_contexts('# fixture\n', seapp_source, 'vendor_seapp_contexts')
assert count == 1 and 'name=vendor.qti.frameworks.utils' in empty
seapp_path.write_text(seapp_result)

runtime = a.output / 'runtime-record'
runtime.mkdir()
(runtime / 'runtime-policy.cil').write_text('; no unrelated runtime delta\n')
(runtime / 'runtime-property-contexts.txt').write_text('# no new property labels\n')
run('maga', [sys.executable, a.port / 'devices/oneplus13/policy_merge.py',
             '--project', project, '--record', a.output / 'maga-record',
             '--runtime-record', runtime])
report.update(framework_merge_idempotent=True, seapp_framework_merge_idempotent=True, maga_pipeline=True,
              original_project_written=False, commands='commands.json',
              validation='maga-record/policy-installed.json')
(a.output / 'framework-validation.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
