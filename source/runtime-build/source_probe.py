from pathlib import Path
import subprocess
import sys
import os
import json

for name in ('gcc','g++','aarch64-linux-gnu-gcc','qemu-aarch64','java','python3'):
    path = subprocess.check_output(['which',name],text=True).strip()
    print(name,path,Path(path).resolve())
for arg in ('-print-search-dirs','-print-file-name=cc1','-print-file-name=cc1plus'):
    print(subprocess.check_output(['gcc',arg],text=True))
for path in ('/usr/lib/gcc','/usr/lib/gcc-cross','/usr/include','/usr/aarch64-linux-gnu','/usr/libexec/gcc','/usr/libexec/gcc-cross'):
    if Path(path).exists():
        print(subprocess.check_output(['du','-sh',path],text=True))
print('Python local:')
print(subprocess.check_output(['du','-h','-d2','/usr/local/lib/python3.14'],text=True))
print('NDK tool links:')
p=Path('/root/oneplus13-hyperos4-work/tools/android-ndk-r25c/toolchains/llvm/prebuilt/linux-x86_64/bin')
for n in ('clang','clang++','ld.lld','llvm-objcopy','llvm-strip','llvm-ranlib','llvm-readelf'):
    f=p/n
    print(n,f.resolve())
print('ldd java:',subprocess.check_output(['ldd','/usr/lib/jvm/java-21-openjdk-amd64/lib/server/libjvm.so'],text=True))
print('PE modules:')
p=Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/research/portable-windows-20261110/qemu')
print('module names', [str(f.relative_to(p)) for f in (p/'lib/qemu').glob('*')])
