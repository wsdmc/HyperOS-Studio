"""Exercise the user's current MI secilc/Bionic on a tiny owned CIL input."""
from pathlib import Path
import json
import subprocess
import sys
import time

TASK=Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
PORT=Path('/root/oneplus13-hyperos4-work/port')
root=Path('/root/op13-rust-runtime-build/selected-policy-check')
root.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(PORT/'devices/oneplus13'))
from source_inputs import prepare_xiaomi_runtime
rows=prepare_xiaomi_runtime('/mnt/e/MIO/MI',root/'xiaomi-runtime')
cil=root/'minimal.cil'
cil.write_text('''(class file (read write open getattr))
(classorder (file))
(sid kernel)
(sidorder (kernel))
(sensitivity s0)
(sensitivityorder (s0))
(level systemlow (s0))
(levelrange systemlowrange (systemlow systemlow))
(user user_u)
(role role_r)
(type type_t)
(roletype role_r type_t)
(userrole user_u role_r)
(userlevel user_u systemlow)
(userrange user_u systemlowrange)
(context kernel_context (user_u role_r type_t systemlowrange))
(sidcontext kernel kernel_context)
(allow type_t self (file (read write open getattr)))
''')
runtime=root/'xiaomi-runtime'
command=['qemu-aarch64','-L',str(runtime),'-E','LD_LIBRARY_PATH='+str(runtime/'system/lib64/bootstrap'),str(runtime/'system/bin/secilc'),'-M','false','-c','33','-o',str(root/'minimal.policy'),'-f',str(root/'minimal.file_contexts'),str(cil)]
started=time.monotonic()
result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace')
report={'command':command,'exit_code':result.returncode,'seconds':round(time.monotonic()-started,3),'compiler_sources':rows,'policy_bytes':(root/'minimal.policy').stat().st_size if (root/'minimal.policy').is_file() else None,'output':result.stdout,'scope':'Tiny CIL proves selected donor compiler/Bionic execution; final merged ROM policy is a separate workflow','hashes_calculated':False}
(TASK/'reports/runtime-selected-policy.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,ensure_ascii=False),flush=True)
sys.exit(result.returncode)
