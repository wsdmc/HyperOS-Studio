"""One-time library loader update for an already patched FinShell; ROM builds only copy it."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
from prepare_manifest import patch_manifest
import sys
import re


def prepare(port,source,output):
    port=Path(port).resolve(strict=True);source=Path(source).resolve(strict=True);output=Path(output).resolve()
    if output.exists() and any(output.iterdir()):raise ValueError('Use fresh preparation records')
    output.mkdir(parents=True,exist_ok=True)
    candidate=output/'FinShellWallet.apk';shutil.copyfile(source,candidate)
    session=output/'session';session.mkdir()
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',JAVA_TOOL_OPTIONS='-Xmx1536m -XX:ActiveProcessorCount=3')
    commands=[]
    def run(label,cmd):
        command=list(map(str,cmd))
        with (output/(label+'.log')).open('w') as log:
            r=subprocess.run(command,env=env,cwd=port,stdout=log,stderr=subprocess.STDOUT)
        commands.append({'label':label,'command':command,'exit_code':r.returncode})
        (output/'commands.json').write_text(json.dumps(commands,indent=2)+'\n')
        if r.returncode:raise RuntimeError(label+' failed: '+str(output/(label+'.log')))
    run('decode',['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk','wallet',port,session,candidate])
    run('resources',['java','-Xmx1024m','-jar',port/'host_tools/apktool_3.0.3.jar','d','-f','-s','-o',output/'resources',source])
    result=patch_manifest(session,output/'resources',output/'patch')
    sys.path.insert(0,str(port/'tools'))
    from native_smali import build_helpers, install_helpers, widen_strings
    helper=output/'helper';helper.mkdir()
    identities=list((session/'decoded').glob('smali*/local/mio/walletnative/WalletIdentity.smali'))
    if len(identities)!=1:raise RuntimeError('Prepared wallet identity helper is not unique')
    # Recompile only WalletCompat against a declaration stub; the already prepared
    # WalletIdentity DEX and its actual C17 values are retained without modification.
    stub=helper/'WalletIdentity.java'
    fields={}
    for name in ('MODEL','OTA'):
        matches=re.findall(r'(?m)^\.field public static final '+name+r':Ljava/lang/String; = ("[^"\n]*")$',identities[0].read_text())
        if len(matches)!=1:raise RuntimeError('Prepared identity constant missing: '+name)
        fields[name]=json.loads(matches[0])
    stub.write_text('package local.mio.walletnative; public final class WalletIdentity { public static final java.util.Map<String,String> PROPERTIES=null; '+
                    ''.join('public static final String '+name+'='+json.dumps(value)+';' for name,value in fields.items())+' }\n')
    payload=build_helpers(port,[Path(__file__).parent/'src/WalletCompat.java',stub],helper)
    for path in payload.glob('smali*/local/mio/walletnative/WalletIdentity.smali'):path.unlink()
    owners=list((session/'decoded').glob('smali*/local/mio/walletnative/WalletCompat.smali'))
    if len(owners)!=1:raise RuntimeError('Prepared WalletCompat helper is not unique')
    install_helpers(session,owners[0],payload,output/'patch')
    widen_strings(session,output/'patch')
    run('finalize',['bash',port/'tools/apk_patcher.sh','finalize',session])
    result.update(source=str(source),artifact=str(candidate),version='5.50.9',version_code=550098,
                  wallet_business_dex_semantics_changed=False,wallet_compat_loader_changed=True,reuse_on_future_rom_builds=True)
    (output/'manifest.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ['port','source','output']:p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args()
    try:print(json.dumps(prepare(a.port,a.source,a.output),indent=2))
    except (ValueError,RuntimeError,OSError) as error:p.exit(1,str(error)+'\n')
