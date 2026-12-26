"""Compile appended feature CIL against a read-only already merged project."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
from generate import generate

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--project', type=Path, required=True)
p.add_argument('--port', type=Path, required=True)
p.add_argument('--output', type=Path, required=True)
a = p.parse_args()
a.output.mkdir(parents=True, exist_ok=True)
delta, details = generate(a.project)
(a.output / 'scheduler-native.cil').write_text(delta, encoding='utf-8')
version = (a.project / 'vendor/etc/selinux/plat_sepolicy_vers.txt').read_text().strip()
inputs = [a.project / 'system/system/etc/selinux/plat_sepolicy.cil']
for part in ('system/system', 'system_ext', 'product'):
    base = a.project / part / 'etc/selinux'
    if part != 'system/system':
        inputs.append(base / (part + '_sepolicy.cil'))
    for suffix in ('.cil', '.compat.cil'):
        path = base / 'mapping' / (version + suffix)
        if path.is_file():
            inputs.append(path)
inputs += [a.project / 'vendor/etc/selinux/plat_pub_versioned.cil',
           a.project / 'vendor/etc/selinux/vendor_sepolicy.cil']
odm = a.project / 'odm/etc/selinux/odm_sepolicy.cil'
if odm.is_file():
    inputs.append(odm)
if os.name == 'nt':
    secilc = shutil.which('secilc')
    if not secilc and os.environ.get('OP13_RUNTIME_ROOT'):
        cand = Path(os.environ['OP13_RUNTIME_ROOT']) / 'tools/bin/secilc.exe'
        if cand.is_file():
            secilc = str(cand)
    if not secilc:
        raise RuntimeError('Missing native secilc on Windows')
    command = [secilc, '-m', '-M', 'true', '-G', '-N', '-c', '33',
               '-o', str(a.output / 'policy'), '-f', str(a.output / 'compiled-file-contexts')]
else:
    runtime = a.port / 'devices/oneplus13/policy_tools/xiaomi-runtime'
    command = ['qemu-aarch64', '-L', str(runtime), '-E',
               'LD_LIBRARY_PATH=' + str(runtime / 'system/lib64/bootstrap'),
               str(runtime / 'system/bin/secilc'), '-m', '-M', 'true', '-G', '-N', '-c', '33',
               '-o', str(a.output / 'policy'), '-f', str(a.output / 'compiled-file-contexts')]
command += list(map(str, inputs)) + [str(a.output / 'scheduler-native.cil')]
r = subprocess.run(command, capture_output=True, text=True)
(a.output / 'compile.log').write_text(r.stdout + r.stderr, encoding='utf-8')
details.update(exit=r.returncode, command=command,
               source_project_written=False, neverallow_checked=False,
               flags_origin='same -m -M true -G -N -c 33 as existing policy_merge.py')
(a.output / 'compile.json').write_text(json.dumps(details, indent=2), encoding='utf-8')
print(r.returncode, (r.stdout + r.stderr)[-5000:])
raise SystemExit(r.returncode)
