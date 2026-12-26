from pathlib import Path
import json
import os
import subprocess

TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
PORT = Path('/root/oneplus13-hyperos4-work/port')
NDK = Path('/root/oneplus13-hyperos4-work/tools/android-ndk-r25c')
print('Large framework files:')
large = sorted(((p.stat().st_size, str(p.relative_to(PORT))) for p in PORT.rglob('*') if p.is_file() and not p.is_symlink()), reverse=True)
for size, name in large[:55]:
    print(size, name)
print('Native compile calls:')
r = subprocess.run(['rg','-n',r'aarch64-linux-(?:android|gnu)|armv7a-linux-android|arm-linux-androideabi|gcc|clang\+\+|NDK_BIN|sysroot|\[.make.',str(PORT),'-g','*.py','-g','*.sh','-g','!test*','-g','!*/session_evidence/*'], text=True, stdout=subprocess.PIPE)
print(r.stdout[:22000])
print('JVM links:', subprocess.check_output(['find','/usr/lib/jvm','-type','l','-printf','%p -> %l\n'],text=True))
print('NDK large files:')
for size, name in sorted(((p.stat().st_size, str(p.relative_to(NDK))) for p in NDK.rglob('*') if p.is_file() and not p.is_symlink()), reverse=True)[:35]:
    print(size, name)
print('Modules:', subprocess.check_output(['find','/root/op13-rust-runtime-build/kernel','-iname','*overlay*','-o','-iname','*erofs*','-o','-iname','*zstd*'],text=True))
print('Python search:', subprocess.check_output(['python3','-c','import sys; print(sys.path)'],text=True))
print('GNU compilers:', subprocess.check_output(['find','/usr/lib/gcc','-maxdepth','3','-type','f','-name','cc1*'],text=True))
print('Aarch64 paths:', subprocess.check_output(['find','/usr/lib/gcc-cross','-maxdepth','3','-type','f','-name','cc1*'],text=True))
