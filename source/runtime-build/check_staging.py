from pathlib import Path
import json
import os
import subprocess
import sys
import build_root as b

root=b.ROOT
def run(name,command):
    result=subprocess.run(['chroot',str(root),*map(str,command)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace',timeout=90)
    print(json.dumps({'name':name,'exit':result.returncode,'output':result.stdout[-3000:]}),flush=True)
    return result

run('Python imports',['/usr/bin/python3','-B','-c','import capstone, elftools, numpy,lz4.frame; from Crypto.Cipher import AES; from PIL import Image; print(numpy.__version__,capstone.__version__); import ctypes.util; print(ctypes.util.find_library("selinux"))'])
run('Java version',['/usr/bin/java','-version'])
run('GCC version',['/usr/bin/g++','--version'])
run('NDK clang version',[str(b.NDK/'toolchains/llvm/prebuilt/linux-x86_64/bin/clang'),'--version'])
runtime=b.PORT/'devices/oneplus13/policy_tools/xiaomi-runtime'
run('Xiaomi secilc help',['qemu-aarch64','-L',runtime,'-E','LD_LIBRARY_PATH='+str(runtime/'system/lib64/bootstrap'),runtime/'system/bin/secilc','--help'])
