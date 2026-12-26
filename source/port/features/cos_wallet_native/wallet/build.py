"""Prepare the newer donor wallet once, then retain the APK for ROM integrations."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
import patch
from prepare_manifest import patch_manifest
from native_smali import build_helpers, widen_strings, class_owners

def build(port,source,donor,output,resources=None):
    port=Path(port).resolve(strict=True);source=Path(source).resolve(strict=True);donor=Path(donor).resolve(strict=True)
    output=Path(output).resolve()
    if output.exists() and any(output.iterdir()):raise RuntimeError('Choose a fresh output directory')
    output.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',JAVA_TOOL_OPTIONS='-Xmx1536m',WALLET_PORT=str(port))
    commands=[]
    def run(label,cmd):
        start=time.monotonic()
        with (output/(label+'.log')).open('w') as log:r=subprocess.run(list(map(str,cmd)),env=env,cwd=port,stdout=log,stderr=subprocess.STDOUT)
        commands.append({'label':label,'command':list(map(str,cmd)),'exit_code':r.returncode,'seconds':round(time.monotonic()-start,2)})
        (output/'commands.json').write_text(json.dumps(commands,indent=2))
        if r.returncode:raise RuntimeError(label+': '+(output/(label+'.log')).read_text()[-2000:])
    candidate=output/'FinShellWallet.apk';shutil.copyfile(source,candidate)
    session=output/'session';session.mkdir()
    run('decode',['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk','wallet',port,session,candidate])
    res=Path(resources) if resources else output/'resources'
    if resources is None:run('resources',['java','-Xmx1024m','-jar',port/'host_tools/apktool_3.0.3.jar','d','-f','-s','-o',res,source])
    import xml.etree.ElementTree as ET,re
    if ET.parse(res/'AndroidManifest.xml').getroot().get('package')!='com.finshell.wallet':raise RuntimeError('Wrong source package')
    version={k:re.search(r'(?m)^  '+k+r': (.+)$',(res/'apktool.yml').read_text()).group(1) for k in ('versionCode','versionName')}
    if int(version['versionCode'])<=544093:raise RuntimeError('Wallet is not newer than approved old 5.44.9')
    helper=output/'helper';identity=patch.build_identity(donor,helper)
    old_env=os.environ.copy();os.environ.update(env)
    try:
        payload=build_helpers(port,[Path(__file__).parent/'src/WalletCompat.java',helper/'WalletIdentity.java'],helper)
        result=patch.patch(session,payload,output/'patch',identity)
        manifest=patch_manifest(session,res,output/'patch')
        widen_strings(session,output/'patch')
    finally:os.environ.clear();os.environ.update(old_env)
    run('finalize',['bash',port/'tools/apk_patcher.sh','finalize',session])
    class_owners(candidate)
    report={'source':str(source),'donor':str(donor),'version':version,'artifact':str(candidate),'code_source':'NEW current donor APK','old_wallet_dex_used':False,'reusable_framework':'LSP oplus-fwk.jar appended unchanged to FinShell app classloader','reuse_authorized':True,'signature_workflow':'original META-INF and Signing Block retained by tools/apk_patcher.sh; no signing key used','manifest':manifest,'changes':result['changed_files'],'commands':str(output/'commands.json'),'device_validation':False}
    (output/'manifest.json').write_text(json.dumps(report,indent=2))
    return report

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--port',type=Path,required=True);a.add_argument('--source',type=Path,required=True);a.add_argument('--donor',type=Path,required=True);a.add_argument('--output',type=Path,required=True);a.add_argument('--resources',type=Path)
    args=a.parse_args()
    try:print(json.dumps(build(args.port,args.source,args.donor,args.output,args.resources),indent=2))
    except (RuntimeError,OSError,ValueError) as error:a.exit(1,str(error)+'\n')
