from pathlib import Path
import argparse,json,os,shutil,subprocess,sys,zipfile,importlib.util
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE));import patch

def verify(first,output,port):
    first=Path(first).resolve(strict=True);output=Path(output).resolve();port=Path(port).resolve(strict=True)
    if output.exists():raise RuntimeError('Fresh roundtrip directory required')
    output.mkdir(parents=True);session=output/'session';session.mkdir()
    src=first/'XMNfcNci.apk';candidate=output/'XMNfcNci.apk';shutil.copyfile(src,candidate)
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',JAVA_TOOL_OPTIONS='-Xmx1800m')
    commands=[]
    def run(label,args):
        with (output/(label+'.log')).open('w') as log:result=subprocess.run(list(map(str,args)),stdout=log,stderr=subprocess.STDOUT,env=env)
        commands.append({'command':list(map(str,args)),'exit_code':result.returncode})
        (output/'commands.json').write_text(json.dumps(commands,indent=2))
        if result.returncode:raise RuntimeError(label+' failed')
    run('decode',['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk','verify',port,session,candidate])
    patch.patch(session,first/'helpers/decoded',output/'patch')
    patch.widen_strings(session,output/'jumbo')
    run('finalize',['bash',port/'tools/apk_patcher.sh','finalize',session])
    with zipfile.ZipFile(src) as a,zipfile.ZipFile(candidate) as b:
        assert a.namelist()==b.namelist()
        changed=[n for n in a.namelist() if a.read(n)!=b.read(n)]
        report={'roundtrip_idempotent':not changed,'changed_members':changed,'members':len(a.namelist())}
    (output/'roundtrip.json').write_text(json.dumps(report,indent=2))
    if changed:raise RuntimeError('Changed ZIP members after roundtrip '+repr(changed))
    return report
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('first',type=Path);p.add_argument('output',type=Path);p.add_argument('--port',type=Path,default=patch.PORT);a=p.parse_args();print(json.dumps(verify(a.first,a.output,a.port)))
