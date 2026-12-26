from pathlib import Path
import subprocess
import build_root as b

for name in ('/usr/bin/java','/etc/alternatives/java','/usr/lib/jvm/java-21-openjdk-amd64/lib/libjli.so','/root/oneplus13-hyperos4-work/tools/android-ndk-r25c/toolchains/llvm/prebuilt/linux-x86_64/lib64/libc++.so.1','/usr/lib/x86_64-linux-gnu/libselinux.so.1','/etc/ld.so.cache'):
    path=b.guest_resolve(name)
    print(name,path,path.exists(),path.stat().st_size if path.exists() else None)
for command in (
    ['/usr/lib64/ld-linux-x86-64.so.2','--library-path','/usr/lib/jvm/java-21-openjdk-amd64/lib','/usr/lib/jvm/java-21-openjdk-amd64/bin/java','-version'],
    ['/usr/lib64/ld-linux-x86-64.so.2','--library-path',str(b.NDK/'toolchains/llvm/prebuilt/linux-x86_64/lib64'),str(b.NDK/'toolchains/llvm/prebuilt/linux-x86_64/bin/clang-14'),'--version'],
    ['/usr/sbin/ldconfig','-p'],
):
    result=subprocess.run(['chroot',str(b.ROOT),*command],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    print('CMD',command,'EXIT',result.returncode,'OUTPUT',result.stdout[:7000])
