"""Meaningful appliance diagnostics on a tiny owned work filesystem."""
from pathlib import Path
import ctypes
import ctypes.util
import json
import os
import shutil
import subprocess
import sys
import time

BASE=Path('/work/diagnostics')
PORT=Path('/root/oneplus13-hyperos4-work/port')
NDK=Path('/root/oneplus13-hyperos4-work/tools/android-ndk-r25c')
REPORT={'started':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'python':sys.version,'checks':[]}

def check(name,action):
    started=time.monotonic()
    try:
        result=action()
        row={'name':name,'ok':True,'seconds':round(time.monotonic()-started,3),'result':result}
    except Exception as exc:
        row={'name':name,'ok':False,'seconds':round(time.monotonic()-started,3),'error':str(exc)}
    REPORT['checks'].append(row)
    (BASE/'report.json').write_text(json.dumps(REPORT,ensure_ascii=False,indent=2)+'\n')
    print('OP13_CHECK '+json.dumps(row,ensure_ascii=False),flush=True)

def run(command,cwd=None):
    result=subprocess.run(list(map(str,command)),cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace',timeout=600)
    if result.returncode:
        raise RuntimeError('exit '+str(result.returncode)+': '+result.stdout[-4000:])
    return result.stdout[-4000:]

def python_extensions():
    import capstone
    import elftools
    import numpy
    import lz4.frame
    from Crypto.Cipher import AES
    from PIL import Image
    key=b'0123456789abcdef'
    ciphertext=AES.new(key,AES.MODE_ECB).encrypt(key)
    assert AES.new(key,AES.MODE_ECB).decrypt(ciphertext)==key
    assert lz4.frame.decompress(lz4.frame.compress(key))==key
    assert (numpy.arange(8)**2).tolist()==[0,1,4,9,16,25,36,49]
    assert list(capstone.Cs(capstone.CS_ARCH_ARM64,capstone.CS_MODE_ARM).disasm(bytes.fromhex('c0035fd6'),0))[0].mnemonic=='ret'
    image=Image.new('RGBA',(16,16),(255,0,0,128))
    image.save(BASE/'pillow.png')
    return {'numpy':numpy.__version__,'capstone':capstone.__version__,'elftools':elftools.__version__,'crypto':'AES encryption/decryption','lz4':'frame roundtrip','pillow':'PNG written'}

def java():
    source=BASE/'RuntimeCheck.java'
    source.write_text('public class RuntimeCheck { public static void main(String[] a) { System.out.println("JAVA_OK 中文"); } }\n')
    results=[run(['java','-version']),run(['javac','-encoding','UTF-8',source]),run(['jar','--create','--file',BASE/'runtime-check.jar','-C',BASE,'RuntimeCheck.class']),run(['java','-cp',BASE/'runtime-check.jar','RuntimeCheck'])]
    if 'JAVA_OK 中文' not in results[-1]:
        raise RuntimeError('Java output did not preserve UTF-8')
    return results

def host_compile():
    source=BASE/'host.cpp'
    source.write_text('#include <iostream>\n#include <thread>\nint main(){std::cout << "HOST_GCC_OK\\n";return 0;}\n')
    build=run(['g++','-std=c++17','-fsanitize=address,undefined','-fno-omit-frame-pointer','-no-pie',source,'-o',BASE/'host-check'])
    output=run([BASE/'host-check'])
    return {'build':build,'run':output}

def ndk_compile():
    source=BASE/'android.cpp'
    source.write_text('#include <cstdio>\n#include <vector>\nextern "C" __attribute__((visibility("default"))) int op13_check(){std::vector<int> x{1,2,3};return x.size();}\n')
    tools=NDK/'toolchains/llvm/prebuilt/linux-x86_64/bin'
    results=[]
    results.append(run([tools/'aarch64-linux-android33-clang++','-std=c++17','-shared','-fPIC','-O1','-flto','-fsanitize=cfi','-fsanitize-cfi-cross-dso','-fvisibility=hidden','-Wl,-z,max-page-size=16384','-Wl,-soname,libop13-runtime-check.so',source,'-o',BASE/'libop13-runtime-check.so']))
    details=run([tools/'llvm-readelf','-h','-l','-d',BASE/'libop13-runtime-check.so'])
    if 'AArch64' not in details or '0x4000' not in details:
        raise RuntimeError('NDK result lacks ARM64/16KiB properties')
    results.append(details)
    results.append(run([tools/'llvm-nm','-D','--defined-only',BASE/'libop13-runtime-check.so']))
    return results

def selinux_library():
    name=ctypes.util.find_library('selinux')
    if not name:
        raise RuntimeError('ctypes cannot resolve libselinux')
    library=ctypes.CDLL(name)
    library.selabel_open
    return name

def overlay():
    root=BASE/'overlay'
    for name in ('lower','upper','work','merged'):
        (root/name).mkdir(parents=True,exist_ok=True)
    data=root/'lower/data'
    with data.open('wb') as f:
        f.write(b'A'*1024*1024)
    (root/'lower/removed').write_text('removable\n')
    options=','.join(('lowerdir='+str(root/'lower'),'upperdir='+str(root/'upper'),'workdir='+str(root/'work'),'metacopy=on','index=off','redirect_dir=on','xino=on'))
    run(['mount','-t','overlay','overlay','-o',options,root/'merged'])
    try:
        os.chmod(root/'merged/data',0o600)
        info=(root/'upper/data').stat()
        attrs={key:os.getxattr(root/'upper/data',key).hex() for key in os.listxattr(root/'upper/data')}
        if info.st_blocks*512>=1024*1024:
            raise RuntimeError('Metadata chmod copied full input data')
        if not any('metacopy' in key for key in attrs):
            raise RuntimeError('Upper inode lacks overlay metacopy marker')
        (root/'merged/removed').unlink()
        assert not (root/'merged/removed').exists()
        (root/'merged/data').write_bytes(b'patched')
        assert data.read_bytes()==b'A'*1024*1024
        assert (root/'merged/data').read_bytes()==b'patched'
        return {'mount_options':options,'metadata_upper_allocated':info.st_blocks*512,'metadata_upper_xattrs':attrs,'lower_unchanged':True,'whiteout_delete':True}
    finally:
        run(['umount',root/'merged'])

def xattrs_erofs():
    root=BASE/'erofs-tree'
    (root/'bin').mkdir(parents=True,exist_ok=True)
    path=root/'bin/hello'
    path.write_text('small filesystem smoke\n')
    path.chmod(0o755)
    os.setxattr(path,'user.op13',b'owned-fixture')
    assert os.getxattr(path,'user.op13')==b'owned-fixture'
    contexts=BASE/'file_contexts'
    contexts.write_text('/fixture(/.*)? u:object_r:system_file:s0\n')
    output=BASE/'fixture.erofs'
    log=run(['mkfs.erofs','-zlz4hc','-b4096','-T','0','--mount-point=/fixture','--file-contexts='+str(contexts),output,root])
    return {'command_exit':0,'bytes':output.stat().st_size,'log':log,'xattr_roundtrip':True,'image_readback':False}

def apktool():
    return run(['java','-jar',PORT/'host_tools/apktool_3.0.3.jar','--version'])

def bionic():
    runtime=PORT/'devices/oneplus13/policy_tools/xiaomi-runtime'
    command=['qemu-aarch64','-L',runtime,'-E','LD_LIBRARY_PATH='+str(runtime/'system/lib64/bootstrap'),runtime/'system/bin/secilc','--help']
    result=subprocess.run(list(map(str,command)),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace',timeout=120)
    if not ('Usage' in result.stdout or 'usage' in result.stdout):
        raise RuntimeError('Xiaomi secilc failed: exit '+str(result.returncode)+': '+result.stdout[-4000:])
    return {'exit':result.returncode,'output':result.stdout[-4000:],'source':'bundled pinned Xiaomi runtime for diagnostic; final selected donor prepared per job'}

def process_services():
    names=[]
    for path in Path('/proc').iterdir():
        if path.name.isdecimal():
            try:
                value=(path/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
                if value:
                    names.append(value)
            except OSError:
                pass
    if any('systemd' in name or 'unattended-upgrade' in name for name in names):
        raise RuntimeError('Unneeded service process active')
    return names

def root_readonly():
    mounts=Path('/proc/mounts').read_text()
    root=next(row for row in mounts.splitlines() if row.split()[1]=='/')
    if 'squashfs' not in root or 'ro' not in root.split()[3].split(','):
        raise RuntimeError('Root is not read-only SquashFS: '+root)
    return {'root_mount':root,'work_statvfs':{'block_bytes':os.statvfs('/work').f_frsize,'allocated_bytes':(os.statvfs('/work').f_blocks-os.statvfs('/work').f_bfree)*os.statvfs('/work').f_frsize}}

def main():
    BASE.mkdir(parents=True,exist_ok=True)
    check('read-only compressed root',root_readonly)
    check('Python ELF extension execution',python_extensions)
    check('Java javac jar UTF-8',java)
    check('GCC C++ sanitizer host compile',host_compile)
    check('NDK ARM64 CFI LTO compile',ndk_compile)
    check('ctypes libselinux resolution',selinux_library)
    check('OverlayFS metadata copy-up and whiteout',overlay)
    check('EROFS lz4hc build and xattr',xattrs_erofs)
    check('apktool jar execution',apktool)
    check('Xiaomi secilc Bionic execution',bionic)
    check('only task processes active',process_services)
    REPORT['finished']=time.strftime('%Y-%m-%dT%H:%M:%S%z')
    REPORT['ok']=all(row['ok'] for row in REPORT['checks'])
    (BASE/'report.json').write_text(json.dumps(REPORT,ensure_ascii=False,indent=2)+'\n')
    print('OP13_RUNTIME_RESULT '+json.dumps(REPORT,ensure_ascii=False),flush=True)
    return 0 if REPORT['ok'] else 1

if __name__=='__main__':
    sys.exit(main())
