from pathlib import Path
import argparse, os, subprocess, json, zipfile, sys
BASE=Path(__file__).resolve().parent
PORT=Path(os.environ.get('COS_WALLET_PORT',str(Path(__file__).resolve().parents[3])))
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=BASE/'build/helpers');args=parser.parse_args()
    out=args.output;out.mkdir(parents=True,exist_ok=True)
    subprocess.run([sys.executable,str(BASE/'generate_sources.py'),'--output',str(out/'src')],check=True)
    toolchain=Path(os.environ.get('COS_WALLET_KOTLIN_TOOLS',str(BASE/'toolchain'))).resolve(strict=True)
    manifest=json.loads((toolchain/'manifest.json').read_text())
    expected=['kotlin-compiler-embeddable-2.2.10.jar','kotlin-stdlib-2.2.10.jar','kotlin-script-runtime-2.2.10.jar','kotlin-daemon-embeddable-2.2.10.jar','annotations-13.0.jar','kotlinx-coroutines-core-jvm-1.8.0.jar','kotlin-reflect-1.6.10.jar']
    if [item['file'] for item in manifest]!=expected:raise RuntimeError('Unsupported compiler manifest')
    jars=[]
    for item in manifest:
        jar=(toolchain/item['file']).resolve(strict=True)
        if jar.parent!=toolchain or not jar.is_file():raise RuntimeError('Unsafe toolchain path')
        for license in item['license_files']:
            if not (toolchain/license).is_file():raise RuntimeError('Missing tool license '+license)
        jars.append(jar)
    sdk=PORT/'host_tools/android-sdk37/android.jar';stdlib=jars[1]
    commands=[]
    def run(cmd):
        commands.append(list(map(str,cmd)))
        with (out/('command-%d.log'%len(commands))).open('w') as log:
            result=subprocess.run(list(map(str,cmd)),stdout=log,stderr=subprocess.STDOUT,env=dict(os.environ,JAVA_TOOL_OPTIONS='-Xmx1800m'))
        (out/'commands.json').write_text(json.dumps(commands,indent=2))
        if result.returncode:raise RuntimeError((out/('command-%d.log'%len(commands))).read_text()[-10000:])
    run(['java','-cp',os.pathsep.join(map(str,jars)),'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler','-no-stdlib','-no-reflect','-jvm-target','1.8','-classpath',os.pathsep.join(map(str,[sdk,stdlib,jars[4]])),'-d',out/'runtime.jar',*sorted((out/'src').glob('*.kt'))])
    config=out/'r8.pro';config.write_text('''-keep class local.mio.coloroswalletcompat.NfcRuntime { public static *; }\n-keepclassmembers class local.mio.coloroswalletcompat.** { *; }\n-repackageclasses local.mio.coloroswalletcompat.runtime\n-dontwarn org.jetbrains.annotations.**\n-dontwarn kotlin.**\n-dontwarn java.lang.invoke.**\n-dontwarn java.lang.ClassValue\n-dontwarn java.lang.reflect.AnnotatedType\n-allowaccessmodification\n''')
    dex=out/'dex';dex.mkdir(exist_ok=True)
    run(['java','-cp',PORT/'host_tools/android-build-tools/lib/d8.jar','com.android.tools.r8.R8','--release','--min-api','33','--lib',sdk,'--pg-conf',config,'--output',dex,out/'runtime.jar',stdlib])
    with zipfile.ZipFile(out/'payload.jar','w') as z:z.write(dex/'classes.dex','classes.dex')
    run(['java','-jar',PORT/'host_tools/apktool_3.0.3.jar','d','-f','-r','-o',out/'decoded',out/'payload.jar'])
    print(out/'decoded')
if __name__=='__main__':main()
