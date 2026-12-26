"""Build NFC candidate from current project into a fresh isolated output directory."""
from pathlib import Path
import argparse, importlib.util,json,os,shutil,subprocess,sys,time,zipfile
HERE=Path(__file__).resolve().parent
TARGET='system/system/app/XMNfcNci/XMNfcNci.apk'
def retain_identical_current_archive(source,candidate):
    """Ignore ZIP timestamps only after comparing every rebuilt member byte."""
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(candidate) as rebuilt:
        old=original.namelist();new=rebuilt.namelist()
        if len(old)!=len(set(old)) or len(new)!=len(set(new)):
            raise RuntimeError('Duplicate NFC ZIP entries')
        if set(old)!=set(new):return False
        if any(original.read(name)!=rebuilt.read(name) for name in old):return False
    shutil.copyfile(source,candidate)
    return True

def build(port,project,output):
    port=Path(port).resolve(strict=True);project=Path(project).resolve(strict=True);output=Path(output).resolve()
    if output.exists():raise RuntimeError('NFC output must be fresh; refusing stale DEX/session reuse')
    if project==output or project in output.parents:raise RuntimeError('NFC output must be outside project')
    source=project/TARGET
    if source.is_symlink() or not source.is_file():raise RuntimeError('Missing/unsafe current NFC input')
    output.mkdir(parents=True);session=output/'session';session.mkdir()
    candidate=output/'XMNfcNci.apk';shutil.copyfile(source,candidate)
    commands=[]
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',JAVA_TOOL_OPTIONS='-Xmx1800m',COS_WALLET_PORT=str(port))
    def run(label,args):
        args=list(map(str,args));start=time.monotonic()
        with (output/(label+'.log')).open('w') as log:result=subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,env=env)
        commands.append({'command':args,'exit_code':result.returncode,'seconds':round(time.monotonic()-start,2)})
        (output/'commands.json').write_text(json.dumps(commands,indent=2))
        if result.returncode:raise RuntimeError(label+': '+(output/(label+'.log')).read_text()[-4000:])
    run('helper-build',[sys.executable,HERE/'build_helpers.py','--output',output/'helpers'])
    run('decode',['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk','nfc',port,session,candidate])
    run('patch',[sys.executable,HERE/'patch.py',session,output/'helpers/decoded',output/'patch'])
    run('jumbo',[sys.executable,'-c','import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from native_smali import widen_strings;widen_strings(Path(sys.argv[2]),Path(sys.argv[3]))',port/'tools',session,output/'jumbo'])
    run('finalize',['bash',port/'tools/apk_patcher.sh','finalize',session])
    unchanged=retain_identical_current_archive(source,candidate)
    manifest={'source':str(source),'code_source':'current_project_script_patched','target':TARGET,'candidate':str(candidate),'new_signature':False,'signing_workflow':'port/tools/apk_patcher.sh original META-INF + original Signing Block','prebuilt_carrier_dex_used':False,'identical_members_retained_current_archive':unchanged,'runtime_source':str(HERE/'src'),'hardware_runtime_validated':False}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2))
    return {TARGET:str(candidate)}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--port',type=Path,required=True);p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    print(json.dumps(build(a.port,a.project,a.output)))
