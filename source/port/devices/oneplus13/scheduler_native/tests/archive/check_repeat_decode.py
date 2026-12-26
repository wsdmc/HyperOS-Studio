"""Reuse actual resource decode to check max-version repeat recognition."""
from pathlib import Path
import json
import shutil
import sys

sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'patches'))
import patch_decoded

work=Path(sys.argv[1])
session=work/'session'
decoded=session/'decoded'
# Restore only these two compiler inputs to the original resource-decode
# state, before the old max_version routine added an unnecessary attribute.
for name in ['AndroidManifest.xml','apktool.yml']:
    shutil.copyfile(work/'resources'/name,decoded/name)
record=Path(sys.argv[2])
result=patch_decoded.patch('securitycenter',decoded,session,record)
assert result['status']=='already-patched' and result['changed_files']==[]
print(json.dumps({'status':result['status'],'changed_files':result['changed_files'],
                 'versionCode':result['details']['versionCode'],'reused_decode':str(work)},indent=2))
