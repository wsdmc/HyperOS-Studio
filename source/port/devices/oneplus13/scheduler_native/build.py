"""Build the native payload using explicit host-tool arguments; no ROM writes."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile

P=Path(__file__).resolve().parent

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--ndk',type=Path,required=True)
    ap.add_argument('--android-jar',type=Path,required=True)
    ap.add_argument('--d8',type=Path,required=True,help='d8 executable or d8.jar')
    ap.add_argument('--java',default='java')
    ap.add_argument('--javac',default='javac')
    ap.add_argument('--host-cxx',default='clang++')
    args=ap.parse_args()
    b=P/'tests/runtime/build';b.mkdir(parents=True,exist_ok=True)
    tmp=b/'tmp';tmp.mkdir(exist_ok=True)
    env=dict(os.environ,TMPDIR=str(tmp),TEMP=str(tmp),TMP=str(tmp),PYTHONDONTWRITEBYTECODE='1')
    records=[]
    def run(name,command):
        command=list(map(str,command))
        result=subprocess.run(command,cwd=P,env=env,capture_output=True,text=True,errors='replace')
        (b/(name+'.log')).write_text(result.stdout+result.stderr,encoding='utf-8')
        records.append({'name':name,'command':command,'exit':result.returncode})
        (b/'report.json').write_text(json.dumps(records,indent=2),encoding='utf-8')
        print(name,result.returncode,flush=True)
        if result.returncode:raise RuntimeError((result.stdout+result.stderr)[-4000:])
    common=['-std=c++17','-Wall','-Wextra','-Werror','-I'+str(P/'src'),'-I'+str(P/'generated'),'-pthread']
    for case in ['core','cpu_ordinal']:
        run(case+'-host-build',[args.host_cxx,*common,'-O1','-g','-fsanitize=address,undefined',P/'src/bridge.cpp',P/'tests/runtime'/(case+'_test.cpp'),'-ldl','-o',b/(case+'-test')])
    run('qcom-fixture-build',[args.host_cxx,*common,'-shared','-fPIC',P/'tests/runtime/qcom_fixture.cpp','-o',b/'libqcom-fixture.so'])
    run('core-host-test',[b/'core-test',b/'libqcom-fixture.so'])
    run('ordinal-host-test',[b/'cpu_ordinal-test'])
    run('mode-lifecycle',[sys.executable,'-B',P/'tests/runtime/mode_lifecycle_test.py','--cxx',args.host_cxx])
    run('package-cache-test-build',[args.host_cxx,*common,'-O1','-g','-fsanitize=address,undefined',P/'tests/runtime/package_cache_test.cpp','-o',b/'package-cache-test'])
    import tempfile
    with tempfile.TemporaryDirectory(prefix='cache-test-',dir=b) as cache_test:
        run('package-cache-test',[b/'package-cache-test',cache_test])
    host_tag='windows-x86_64' if os.name=='nt' else 'linux-x86_64'
    llvm_bin=args.ndk/'toolchains/llvm/prebuilt'/host_tag/'bin'
    cands=([llvm_bin/'aarch64-linux-android33-clang++.exe',llvm_bin/'aarch64-linux-android33-clang++.cmd']
           if os.name=='nt' else [llvm_bin/'aarch64-linux-android33-clang++'])
    compiler=next((c for c in cands if c.is_file()),cands[0])
    android=[*common,'-O2','-fPIE','-pie','-static-libstdc++','-Wl,--build-id=none','-Wl,-z,max-page-size=16384']
    payloads=[
      ('scheduler-uniperf-r1',[P/'src/bridge.cpp',P/'src/service.cpp',P/'generated/vendor/xiaomi/hardware/uniperf/IUniperf.cpp'],'vendor/bin/scheduler-uniperf-r1',['-lbinder_ndk','-llog','-ldl']),
      ('scheduler-moded',[P/'src/moded.cpp'],'system_ext/bin/scheduler-moded',['-llog','-ldl']),
      ('op13-qesd-start',[P/'src/qesd_start.cpp'],'system_ext/bin/op13-qesd-start',['-lbinder_ndk','-llog','-ldl'])]
    for name,sources,target,libs in payloads:
        out=P/'prebuilt'/target;out.parent.mkdir(parents=True,exist_ok=True)
        run(name+'-android-build',[compiler,*android,*sources,*libs,'-o',out]);out.chmod(0o755)
        run(name+'-elf',['readelf','-h','-l','-d',out])
    j=b/'java';j.mkdir(exist_ok=True)
    run('observer-javac',[args.javac,'-encoding','UTF-8','--release','8','-cp',args.android_jar,'-d',j,P/'java/ModeObserver.java'])
    with zipfile.ZipFile(j/'classes.jar','w') as z:
        for f in sorted(j.rglob('*.class')):z.write(f,f.relative_to(j).as_posix())
    d8=[args.java,'-cp',args.d8,'com.android.tools.r8.D8'] if args.d8.suffix=='.jar' else [args.d8]
    run('observer-d8',[*d8,'--lib',args.android_jar,'--min-api','33','--output',j,j/'classes.jar'])
    out=P/'prebuilt/system_ext/framework/op13-scheduler-observer.jar';out.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:z.write(j/'classes.dex','classes.dex')
    out.chmod(0o644)
    for source,target in [('vendor.op13-scheduler.rc','vendor/etc/init/vendor.op13-scheduler.rc'),('op13-scheduler.rc','system_ext/etc/init/op13-scheduler.rc')]:
        dest=P/'prebuilt'/target;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(P/'runtime'/source,dest);dest.chmod(0o644)
    print('Native runtime payload built; SELinux and native boot validation are separate.',flush=True)

if __name__=='__main__':
    try:main()
    except (OSError,RuntimeError) as exc:print(str(exc),file=sys.stderr);raise SystemExit(1)
