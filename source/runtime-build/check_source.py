from pathlib import Path
import subprocess
import json
import os

p=Path('/root/oneplus13-hyperos4-work/port')
r=json.loads(Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui/reports/runtime-inventory.json').read_text())
for name in ('six','PIL','numpy','Crypto'):
    print(name, r['import_owners'].get(name))
print(subprocess.check_output(['find','/usr/libexec/gcc','-maxdepth','5','-type','f'],text=True)[:5000])
print(subprocess.check_output(['gcc','-v'],stderr=subprocess.STDOUT,text=True))
for name in ('libselinux.so.1','libcapstone.so.5','libfontconfig.so.1','libpng16.so.16'):
    print(name,subprocess.check_output(['ldconfig','-p'],text=True).split(name)[-1][:120])
print(subprocess.check_output(['find',str(p/'devices/oneplus13/policy_tools'),'-maxdepth','3','-type','f'],text=True))
print(subprocess.check_output(['rg','-n',r'policy_tools|xiaomi-runtime|qemu-aarch64|QEMU_LD_PREFIX',str(p/'devices/oneplus13/policy_merge.py')],text=True))
