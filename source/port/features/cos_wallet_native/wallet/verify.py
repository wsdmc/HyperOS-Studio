"""DEX roundtrip, semantic reapplication and deliberate ambiguity/drift checks."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
import patch
from native_smali import canonical_code, class_owners
from semantics import class_code

def verify(source_build,out):
    source_build=Path(source_build);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    session=out/'session';session.mkdir(exist_ok=True);candidate=out/'FinShellWallet.apk'
    if not candidate.exists():shutil.copyfile(source_build/'FinShellWallet.apk',candidate)
    port=patch.PORT
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',JAVA_TOOL_OPTIONS='-Xmx1536m')
    if not (session/'ready').exists():
      with (out/'decode.log').open('w') as log:
        subprocess.run(['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk','wallet',str(port),str(session),str(candidate)],check=True,env=env,stdout=log,stderr=subprocess.STDOUT)
    identity=json.loads((source_build/'helper/identity.json').read_text())
    first=source_build/'session/decoded';second=session/'decoded'
    mismatches=[]
    for p in first.glob('smali*/**/*.smali'):
        q=second/p.relative_to(first)
        if not q.is_file() or class_code(p.read_text())!=class_code(q.read_text()):mismatches.append(str(p.relative_to(first)))
    if mismatches:raise RuntimeError('DEX roundtrip changed executable semantics: '+str(mismatches[:12]))
    print('roundtrip semantic comparison passed',flush=True)
    result=patch.patch(session,source_build/'helper/decoded',out/'repeat',identity)
    print('reapplication completed',flush=True)
    if result['changed_files']!=0:raise RuntimeError('Reapplication changed stock methods')
    changed=(session/'changed.entries').read_text().splitlines() if (session/'changed.entries').exists() else []
    if changed:raise RuntimeError('Reapplication changed DEX helpers '+str(changed))
    # Deliberately duplicate a class with semantic anchors: parser must reject before writes.
    p=next(second.glob('smali*/com/finshell/common/util/g.smali'));duplicate=p.with_name('wallet_test_duplicate.smali');duplicate.write_text(p.read_text())
    try:
        try:patch.patch(session,source_build/'helper/decoded',out/'duplicate',identity)
        except RuntimeError as error:
            if 'Ambiguous duplicate class' not in str(error):raise
        else:raise RuntimeError('Duplicate class accepted')
    finally:duplicate.unlink()
    # Restore exact bytes after destructive test; never touches original input.
    p=next(second.glob('smali*/com/finshell/common/util/h0.smali'));before=p.read_text();p.write_text(before.replace('->propertyOverride(Ljava/lang/String;)Ljava/lang/String;','->propertyOverrideBroken(Ljava/lang/String;)Ljava/lang/String;'))
    try:
        try:patch.patch(session,source_build/'helper/decoded',out/'drift',identity)
        except RuntimeError:pass
        else:raise RuntimeError('Altered owned helper call accepted')
    finally:p.write_text(before)
    class_owners(candidate)
    # No MD5/SHA: compare ZIP members directly, including all META-INF and manifest/library payloads.
    with zipfile.ZipFile(candidate) as a,zipfile.ZipFile(source_build/'FinShellWallet.apk') as b:
        if a.namelist()!=b.namelist() or any(a.read(n)!=b.read(n) for n in a.namelist()):raise RuntimeError('Repeat output changed ZIP member bytes')
    summary={'DEX_roundtrip_semantics':'pass','reapplication_changed_files':0,'reapplication_changed_entries':[],'duplicate_class_rejection':'pass','owned_branch_drift_rejection':'pass','repeat_archive_member_equality':'pass','device_validation':False}
    (out/'verification.json').write_text(json.dumps(summary,indent=2));return summary
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--build',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    try:print(json.dumps(verify(a.build,a.out),indent=2))
    except (RuntimeError,ValueError,OSError) as error:p.exit(1,str(error)+'\n')
