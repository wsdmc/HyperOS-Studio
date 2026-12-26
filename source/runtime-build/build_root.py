"""Build a private glibc appliance from explicit commands and ELF dependencies.

Only the isolated /root/op13-rust-runtime-build staging and this task's runtime
are written. No package installation, production image mount, or digest scan.
"""
from __future__ import annotations

import argparse
from collections import deque
import fnmatch
import gzip
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import time
import zipfile

TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
STAGE = Path('/root/op13-rust-runtime-build')
ROOT = STAGE/'root'
RUNTIME = TASK/'runtime'
PORT = Path('/root/oneplus13-hyperos4-work/port')
NDK = Path('/root/oneplus13-hyperos4-work/tools/android-ndk-r25c')
PACKAGES = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/research/portable-windows-20261110/packages')
RELEASE = '7.0.0-43-generic'

COMMANDS = '''bash python3 java javac jar openssl env ls cp mv rm mkdir stat chmod chown
realpath dirname basename cmp awk sed find grep rg sort uniq head tail cut tr xargs
mktemp tee touch readlink truncate du df file readelf objcopy objdump gcc g++ make
patch unzip zip rsync patchelf qemu-aarch64 mkfs.erofs mkfs.ext4 debugfs e2fsck resize2fs mount
umount mountpoint blkid ip sync xz zstd flock fstrim tar gzip bzip2 timeout strip
ar nm strings which nproc ps kill sleep uname free ldd ldconfig getconf printf
od dd cat ln date wc expr pwd true false install locale perl cpp as ld chattr
lsattr mknod statfs systemd-detect-virt'''.split()
# systemd-detect-virt is not needed at runtime; retained commands contain no
# daemons. BusyBox supplies controlled poweroff and initrd utilities.
COMMANDS.remove('systemd-detect-virt')
COMMANDS.remove('statfs')
OPTIONAL = {'which', 'chattr', 'lsattr'}

def run(args, **kwargs):
    args = list(map(str,args))
    print('RUN', ' '.join(args), flush=True)
    return subprocess.run(args, check=True, **kwargs)

def write_guest(path, text, mode=0o644):
    target = ROOT/path.lstrip('/')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding='utf-8')
    target.chmod(mode)

def copy_tree(source, destination=None, excludes=()):
    source=Path(source)
    target=ROOT/(destination or str(source)).lstrip('/')
    target.mkdir(parents=True, exist_ok=True)
    command=['rsync','-a','--exclude=.git','--exclude=__pycache__','--exclude=*.pyc']
    command += ['--exclude='+value for value in excludes]
    run(command+[str(source)+'/',str(target)+'/'])

def guest_resolve(path):
    """Resolve staging symlinks without following guest absolute links on host."""
    pending=deque(PurePosixPath(str(path)).parts)
    resolved=[]
    links=0
    while pending:
        part=pending.popleft()
        if part in ('/','.',''):
            continue
        if part=='..':
            if resolved:
                resolved.pop()
            continue
        candidate=ROOT.joinpath(*resolved,part)
        if candidate.is_symlink():
            links+=1
            if links>40:
                raise RuntimeError('Guest link cycle: '+str(path))
            target=os.readlink(candidate)
            if target.startswith('/'):
                resolved=[]
            pending.extendleft(reversed(PurePosixPath(target).parts))
        else:
            resolved.append(part)
    return ROOT.joinpath(*resolved)

class Copier:
    def __init__(self):
        self.copied=set()
        self.elf_done=set()
        self.elf_queue=deque()
        self.dependencies=[]
        self.command_paths={}
        self.cache={}
        self.library_cache={}
        self.source_inodes={}
        ld=subprocess.check_output(['ldconfig','-p'],text=True)
        for name,path in re.findall(r'^\s*(\S+)\s+.*?=>\s*(\S+)',ld,re.M):
            self.library_cache.setdefault(name,[]).append(path)

    def copy(self, source, guest_name=None):
        source=Path(source)
        guest_name=guest_name or str(source)
        if not guest_name.startswith('/'):
            raise RuntimeError('Guest path must be absolute')
        if (str(source),guest_name) in self.copied:
            return
        self.copied.add((str(source),guest_name))
        if not source.exists() and not source.is_symlink():
            raise FileNotFoundError(str(source))
        destination=ROOT/guest_name.lstrip('/')
        destination.parent.mkdir(parents=True,exist_ok=True)
        if source.is_symlink():
            value=os.readlink(source)
            if destination.is_symlink():
                if os.readlink(destination)!=value:
                    destination.unlink()
            if not destination.exists() and not destination.is_symlink():
                destination.symlink_to(value)
            # Keep all links in the chain. Host /bin -> /usr/bin is also
            # represented in staging, so canonical path resolution is safe.
            target=Path(value) if value.startswith('/') else source.parent/value
            guest_target=value if value.startswith('/') else str(PurePosixPath(guest_name).parent/value)
            self.copy(target,guest_target)
        elif source.is_dir():
            copy_tree(source,guest_name)
        elif source.is_file():
            if not destination.exists():
                info=source.stat()
                identity=(info.st_dev,info.st_ino)
                existing=self.source_inodes.get(identity)
                if existing is not None and existing.exists():
                    os.link(existing,destination)
                else:
                    shutil.copy2(source,destination)
                    self.source_inodes[identity]=destination
            self.enqueue(destination)
        else:
            raise RuntimeError('Unsupported source inode: '+str(source))

    def enqueue(self,path):
        with Path(path).open('rb') as f:
            header=f.read(64)
        if header[:4]==b'\x7fELF' and int.from_bytes(header[18:20],'little')==62:
            self.elf_queue.append(Path(path))

    def seed_tree(self,path):
        for parent,dirs,files in os.walk(path):
            for name in files:
                f=Path(parent)/name
                if f.is_symlink():
                    continue
                self.enqueue(f)

    def library(self,name,origin,rpaths):
        if name.startswith('/'):
            choices=[name]
        else:
            expanded=[]
            for p in rpaths:
                p=p.replace('${ORIGIN}',origin).replace('$ORIGIN',origin)
                if p.startswith('/'):
                    expanded.append(str(PurePosixPath(p)/name))
            # Bundled shared libraries resolve their peers in the package's
            # lib64 through the executable RUNPATH. Preserve this context for
            # the explicitly seeded dlopen libraries as well.
            peers=[str(PurePosixPath(origin)/name)] if origin.startswith('/root/oneplus13-hyperos4-work/tools/') else []
            if origin.startswith('/usr/lib/jvm/'):
                peers += [str(PurePosixPath(origin)/name),'/usr/lib/jvm/java-21-openjdk-amd64/lib/'+name,'/usr/lib/jvm/java-21-openjdk-amd64/lib/server/'+name]
            choices=expanded+peers+self.library_cache.get(name,[])+[
                str(PurePosixPath(directory)/name) for directory in
                ('/usr/lib/x86_64-linux-gnu','/lib/x86_64-linux-gnu','/lib64','/usr/lib64','/usr/lib','/lib')]
        for choice in dict.fromkeys(choices):
            target=guest_resolve(choice)
            if target.is_file():
                self.enqueue(target)
                return choice
            source=Path(choice)
            if source.is_file():
                self.copy(source,choice)
                return choice
        raise RuntimeError('Missing ELF library '+name+' from '+origin)

    def close(self):
        missing=[]
        while self.elf_queue:
            path=self.elf_queue.popleft()
            canonical=path.resolve() if not path.is_symlink() else guest_resolve('/'+str(path.relative_to(ROOT)))
            if canonical in self.elf_done:
                continue
            self.elf_done.add(canonical)
            info=subprocess.check_output(['readelf','-d','-l',str(canonical)],text=True,stderr=subprocess.DEVNULL)
            guest='/'+canonical.relative_to(ROOT).as_posix()
            origin=str(PurePosixPath(guest).parent)
            rpaths=[]
            for value in re.findall(r'\((?:RUNPATH|RPATH)\).*?\[(.*?)\]',info):
                rpaths.extend(value.split(':'))
            dependencies=[]
            for name in re.findall(r'\(NEEDED\).*?\[(.*?)\]',info):
                try:
                    found=self.library(name,origin,rpaths)
                except RuntimeError as exc:
                    missing.append(str(exc))
                    found=None
                dependencies.append({'name':name,'path':found})
            for loader in re.findall(r'Requesting program interpreter: (.*?)\]',info):
                self.library(loader,origin,())
            self.dependencies.append({'path':guest,'dependencies':dependencies})
        if missing:
            raise RuntimeError('ELF closure unresolved:\n'+'\n'.join(sorted(set(missing))))

    def commands(self):
        for command in COMMANDS:
            source=shutil.which(command)
            if not source:
                if command in OPTIONAL:
                    continue
                raise RuntimeError('Required command missing on builder: '+command)
            self.command_paths[command]=source
            self.copy(source)
        for tool in ('aarch64-linux-gnu-objcopy','aarch64-linux-gnu-strip','aarch64-linux-gnu-readelf'):
            source=shutil.which(tool)
            if source:
                self.copy(source)
                self.command_paths[tool]=source

def setup_root():
    if ROOT.exists():
        raise RuntimeError('Root already exists; use --refresh or an explicit reviewed staging reset')
    for path in ('dev','proc','sys','run','tmp','var/tmp','var/lib','var/log','root','work','etc','usr/bin','usr/sbin','usr/lib','usr/lib64','usr/share','opt/op13','mnt'):
        (ROOT/path).mkdir(parents=True,exist_ok=True)
    for name,target in (('bin','usr/bin'),('sbin','usr/sbin'),('lib','usr/lib'),('lib64','usr/lib64')):
        (ROOT/name).symlink_to(target)
    for path in ('tmp','var/tmp'):
        (ROOT/path).chmod(0o1777)

def python_packages():
    for name in ('capstone','elftools','PIL'):
        source=Path('/usr/lib/python3/dist-packages')/name
        copy_tree(source)
    # The bundled numpy/lz4 extensions are built for the same Python 3.14 ABI.
    for prefix in ('python3-numpy_','python3-lz4_','libblas3_','liblapack3_','libgfortran5_'):
        values=list(PACKAGES.glob(prefix+'*.deb'))
        if len(values)!=1:
            raise RuntimeError('Pinned package is not unique: '+prefix)
        run(['dpkg-deb','-x',values[0],ROOT])
    # Strip extracted documentation only in our private staging tree.
    docs=ROOT/'usr/share/doc'
    if docs.exists():
        for child in docs.iterdir():
            if child.is_symlink():
                # Debian copyright links may name a GCC documentation package
                # absent from staging. Preserve its license, not a broken link.
                value=os.readlink(child)
                source=Path('/usr/share/doc')/value if not value.startswith('/') else Path(value)
                child.unlink()
                child.mkdir()
                if (source/'copyright').is_file():
                    shutil.copy2(source/'copyright',child/'copyright')
                continue
            for node in list(child.iterdir()):
                if node.name not in ('copyright','LICENSE','LICENSE.txt','COPYING'):
                    if node.is_dir() and not node.is_symlink():
                        shutil.rmtree(node)
                    else:
                        node.unlink()
    for library in ('blas','lapack'):
        target=ROOT/('usr/lib/x86_64-linux-gnu/lib'+library+'.so.3')
        if not target.exists():
            target.symlink_to(library+'/lib'+library+'.so.3')
    wheels=list(PACKAGES.glob('pycryptodome-3.23.0-*.whl'))
    if len(wheels)!=1:
        raise RuntimeError('Pinned pycryptodome3.23 wheel missing')
    with zipfile.ZipFile(wheels[0]) as archive:
        archive.extractall(ROOT/'usr/lib/python3/dist-packages')

def pinned_runtime_packages():
    # A complete Java module tree includes libjsound, whose optional ALSA
    # library is absent on the WSL builder. Obtain it only for this appliance.
    filename='libasound2t64_1.2.15.3-1ubuntu1.1_amd64.deb'
    package=STAGE/filename
    if not package.is_file():
        run(['curl','-fL','--retry','2','--connect-timeout','12','--max-time','90','https://mirrors.tuna.tsinghua.edu.cn/ubuntu/pool/main/a/alsa-lib/'+filename,'-o',package])
    run(['dpkg-deb','-x',package,ROOT])

def ndk_tools(copier):
    target=ROOT/str(NDK).lstrip('/')
    target.mkdir(parents=True,exist_ok=True)
    for name in ('source.properties','NOTICE','NOTICE.toolchain','README.md'):
        if (NDK/name).is_file():
            copier.copy(NDK/name)
    base=NDK/'toolchains/llvm/prebuilt/linux-x86_64'
    names=['clang','clang++','clang-14','ld','ld.lld','lld','llvm-ar','llvm-ranlib','llvm-readelf','llvm-readobj','llvm-objcopy','llvm-strip','llvm-nm','llvm-objdump','llvm-size','llvm-strings','llvm-symbolizer','llvm-link','opt','llc','llvm-as','llvm-dis','llvm-dwarfdump']
    names += [p.name for p in (base/'bin').glob('aarch64-linux-android*-clang*')]
    for name in sorted(set(names)):
        if (base/'bin'/name).is_file():
            copier.copy(base/'bin'/name)
    # CFI/LTO builds can dlopen libLTO rather than declaring a DT_NEEDED edge.
    for name in ('libLTO.so','libLTO.so.14git','libLLVM-14git.so','LLVMPolly.so'):
        if (base/'lib64'/name).is_file():
            copier.copy(base/'lib64'/name)
    resource=base/'lib64/clang/14.0.7'
    copy_tree(resource/'include')
    # Sanitizer ignore lists are functional compiler inputs, not manuals.
    copy_tree(resource/'share')
    runtime=resource/'lib/linux'
    for node in runtime.iterdir():
        if node.is_file() and 'aarch64' in node.name:
            copier.copy(node)
    copy_tree(runtime/'aarch64',excludes=('lldb-server',))
    # Android platform headers are shared; only the actual ARM64 target's
    # architecture headers and all its available API libraries are shipped.
    copy_tree(base/'sysroot/usr/include',excludes=('arm-linux-androideabi','i686-linux-android','x86_64-linux-android'))
    copy_tree(base/'sysroot/usr/lib/aarch64-linux-android')

def gcc_tools(copier):
    # Preserve GCC helper executables, host headers, link scripts, crt and
    # sanitizer libraries needed by source-required host ABI tests.
    for directory in ('/usr/lib/gcc/x86_64-linux-gnu/15','/usr/libexec/gcc/x86_64-linux-gnu/15','/usr/include','/usr/lib/x86_64-linux-gnu/15'):
        if Path(directory).is_dir():
            copy_tree(directory)
    for filename in ('crt1.o','crti.o','crtn.o','Scrt1.o','libc.so','libc_nonshared.a','libm.so','libm-2.43.a','libmvec.a','libpthread.a','libdl.a','librt.a'):
        source=Path('/usr/lib/x86_64-linux-gnu')/filename
        if source.is_file():
            copier.copy(source)
    for prefix in ('libasan.so','libubsan.so','libstdc++.so','libtsan.so','libquadmath.so'):
        for path in Path('/usr/lib/x86_64-linux-gnu').glob(prefix+'*'):
            if path.is_file():
                copier.copy(path)

def data_files(copier):
    for directory in ('/usr/lib/python3.14','/usr/lib/jvm/java-21-openjdk-amd64','/usr/share/java','/etc/java-21-openjdk','/etc/ssl','/etc/alternatives','/usr/share/perl','/usr/share/perl5','/usr/lib/x86_64-linux-gnu/perl-base','/usr/lib/x86_64-linux-gnu/perl','/usr/share/common-licenses','/usr/lib/file'):
        if Path(directory).is_dir():
            excludes=('docs','lib/src.zip','test','tests') if directory.startswith('/usr/lib/jvm') else ('test','tests')
            copy_tree(directory,excludes=excludes)
    # NSS, OpenSSL provider, libselinux and capstone are loaded dynamically.
    for pattern in ('libselinux.so*','libcapstone.so*','libnss_files.so*','libnss_dns.so*','libnss_compat.so*'):
        for file in Path('/usr/lib/x86_64-linux-gnu').glob(pattern):
            if file.is_file():
                copier.copy(file)
    for directory in ('/usr/lib/x86_64-linux-gnu/ossl-modules','/usr/lib/ssl','/usr/lib/locale/C.utf8'):
        if Path(directory).is_dir():
            copy_tree(directory)
    for filename in ('/etc/mke2fs.conf','/etc/ld.so.conf','/etc/ld.so.conf.d/x86_64-linux-gnu.conf','/etc/os-release','/usr/share/misc/magic.mgc','/usr/share/zoneinfo/Asia/Shanghai','/usr/share/zoneinfo/UTC'):
        if Path(filename).is_file():
            copier.copy(filename)

def busybox(copier):
    boxes=list(PACKAGES.glob('busybox-static_*.deb'))
    if len(boxes)!=1:
        raise RuntimeError('Busybox static package missing')
    package=STAGE/'busybox-package'
    package.mkdir(exist_ok=True)
    run(['dpkg-deb','-x',boxes[0],package])
    binary=next(p for p in package.rglob('busybox') if p.is_file())
    copier.copy(binary,'/usr/bin/busybox')
    for name in ('poweroff','halt','reboot','insmod','rmmod','modprobe','switch_root','cpio','mdev'):
        path=ROOT/'usr/sbin'/name
        if not path.exists():
            path.symlink_to('../bin/busybox')
    (ROOT/'usr/bin/sh').symlink_to('bash')

def kernel_and_initrd():
    kernel=STAGE/'kernel'
    RUNTIME.mkdir(parents=True,exist_ok=True)
    kernel_output=RUNTIME/'vmlinuz.building'
    shutil.copy2(kernel/'boot'/('vmlinuz-'+RELEASE),kernel_output)
    if not (RUNTIME/'vmlinuz').is_file():
        os.replace(kernel_output,RUNTIME/'vmlinuz')
    else:
        # An active Windows VM may hold the published kernel/initrd handles.
        # Same pinned kernel need not be republished for each rootfs iteration.
        kernel_output.unlink()
    modules=ROOT/'usr/lib/modules'/RELEASE
    modules.mkdir(parents=True,exist_ok=True)
    module_source=kernel/'usr/lib/modules'/RELEASE/'kernel/fs/overlayfs/overlay.ko.zst'
    module=modules/'overlay.ko'
    with module.open('wb') as output:
        run(['zstd','-q','-d','-c',module_source],stdout=output)
    # The kernel builds block, network, ext4 and squashfs in. One unrelated
    # hardware/module tree is not required for the appliance.
    initrd=STAGE/'initrd'
    initrd.mkdir(exist_ok=True)
    for directory in ('bin','dev','proc','sys','newroot','lib/modules/'+RELEASE):
        (initrd/directory).mkdir(parents=True,exist_ok=True)
    shutil.copy2(ROOT/'usr/bin/busybox',initrd/'bin/busybox')
    shutil.copy2(module,initrd/'lib/modules'/RELEASE/'overlay.ko')
    for name in ('sh','mount','mkdir','sleep','switch_root','insmod','cat','echo','poweroff','ls','dmesg'):
        destination=initrd/'bin'/name
        if not destination.exists():
            destination.symlink_to('busybox')
    text='''#!/bin/sh
export PATH=/bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
insmod /lib/modules/RELEASE/overlay.ko || { echo "OP13_INITRD: overlay failed"; dmesg | tail; exec sh; }
for n in 1 2 3 4 5 6 7 8 9 10; do [ -b /dev/vda ] && break; sleep 1; done
mount -t squashfs -o ro /dev/vda /newroot || { echo "OP13_INITRD: root mount failed"; dmesg; exec sh; }
echo "OP13_INITRD: squashfs root mounted read-only"
target=/sbin/op13-init
case "$(cat /proc/cmdline)" in *op13.runtime_test=1*) target=/opt/op13/runtime-init.sh ;; esac
mount --move /dev /newroot/dev
mount --move /sys /newroot/sys
mount --move /proc /newroot/proc
exec switch_root /newroot "$target"
'''.replace('RELEASE',RELEASE)
    (initrd/'init').write_text(text)
    (initrd/'init').chmod(0o755)
    packed=RUNTIME/'initrd.gz.building'
    cpio(initrd,packed)
    try:
        os.replace(packed,RUNTIME/'initrd.gz')
    except OSError:
        if not (RUNTIME/'initrd.gz').is_file():
            raise
        print('Published initrd in use; completed replacement left as initrd.gz.building',flush=True)

def cpio(root,output):
    with gzip.open(output,'wb',compresslevel=9) as out:
        for inode,path in enumerate([root]+sorted(root.rglob('*')),1):
            name='.' if path==root else path.relative_to(root).as_posix()
            info=path.lstat()
            data=os.readlink(path).encode() if path.is_symlink() else path.read_bytes() if path.is_file() else b''
            nb=name.encode()+b'\0'
            fields=[inode,info.st_mode,0,0,1,0,len(data),0,0,0,0,len(nb),0]
            header=b'070701'+''.join(f'{v:08x}' for v in fields).encode()
            out.write(header+nb+b'\0'*((-len(header)-len(nb))%4))
            out.write(data+b'\0'*((-len(data))%4))
        nb=b'TRAILER!!!\0'
        head=b'070701'+''.join(f'{v:08x}' for v in [0,0,0,0,1,0,0,0,0,0,0,len(nb),0]).encode()
        out.write(head+nb+b'\0'*((-len(head)-len(nb))%4))

def guest_files(copier,required=False):
    source=TASK/'guest'
    for name in ('guest.py','pipeline_adapter.py','dolby_migration.py','runtime-build-id'):
        if (source/name).is_file():
            destination=ROOT/'opt/op13'/name
            if destination.exists():
                destination.unlink()
            copier.copy(source/name,'/opt/op13/'+name)
            if name == 'runtime-build-id':
                destination.chmod(0o644)
        elif required:
            raise RuntimeError('Guest source not ready: '+name)
    if (source/'appliance-init.sh').is_file():
        write_guest('/sbin/op13-init',(source/'appliance-init.sh').read_text().replace('\r\n','\n'),0o755)
    elif required:
        raise RuntimeError('Guest init not ready')
    else:
        write_guest('/sbin/op13-init','#!/bin/bash\nexec /opt/op13/runtime-init.sh\n',0o755)
    for name in ('runtime-init.sh','runtime_diagnose.py'):
        path=TASK/'runtime-build'/name
        if path.is_file():
            destination=ROOT/'opt/op13'/name
            shutil.copy2(path,destination)
            destination.chmod(0o755)

def configs():
    write_guest('/etc/passwd','root:x:0:0:root:/root:/bin/bash\n')
    write_guest('/etc/group','root:x:0:\n')
    write_guest('/etc/nsswitch.conf','passwd: files\ngroup: files\nhosts: files dns\n')
    write_guest('/etc/hosts','127.0.0.1 localhost\n::1 localhost\n')
    write_guest('/etc/resolv.conf','nameserver 10.0.2.3\n')
    write_guest('/etc/fstab','')
    write_guest('/etc/profile','export PATH=/usr/sbin:/usr/bin:/sbin:/bin\nexport LANG=C.UTF-8\nexport PYTHONDONTWRITEBYTECODE=1\nexport JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64\nexport ANDROID_NDK_HOME=/root/oneplus13-hyperos4-work/tools/android-ndk-r25c\n')
    # Build the cache from staged libraries, so ctypes.util.find_library sees
    # exactly the delivered libraries rather than the development machine.
    run(['ldconfig','-r',ROOT])

def measure(root):
    logical=allocated=files=0
    seen=set()
    for parent,dirs,names in os.walk(root):
        for name in names:
            path=Path(parent)/name
            info=path.lstat()
            if not stat.S_ISREG(info.st_mode):
                continue
            files+=1
            logical+=info.st_size
            key=(info.st_dev,info.st_ino)
            if key not in seen:
                allocated+=info.st_blocks*512
                seen.add(key)
    return {'files':files,'logical_bytes':logical,'allocated_bytes':allocated}

def preserve_command_hardlinks():
    # Ubuntu's current uutils coreutils package has one multicall ELF exposed
    # through hard links. Preserve the source inode relationship, without any
    # content scan/digest and without replacing the command implementation.
    source=Path('/usr/lib/cargo/bin/coreutils')
    destination=ROOT/'usr/lib/cargo/bin/coreutils'
    if not source.is_dir() or not destination.is_dir():
        return
    seen={}
    saved=0
    for src in source.iterdir():
        dst=destination/src.name
        if src.is_symlink() or not src.is_file() or not dst.is_file():
            continue
        info=src.stat()
        identity=(info.st_dev,info.st_ino)
        if identity not in seen:
            seen[identity]=dst
        elif dst.stat().st_ino!=seen[identity].stat().st_ino:
            saved+=dst.stat().st_blocks*512
            dst.unlink()
            os.link(seen[identity],dst)
    print('Coreutils source hardlinks restored; staging bytes reclaimed:',saved,flush=True)

def image(copier,processors,compression,guest_ready,image_name='rootfs.squashfs'):
    RUNTIME.mkdir(parents=True,exist_ok=True)
    output=RUNTIME/(image_name+'.building')
    if output.exists():
        output.unlink()
    start=time.monotonic()
    command=['mksquashfs',ROOT,output,'-noappend','-all-root','-comp',compression,'-b','1048576','-processors',str(processors),'-no-progress','-no-exports','-no-recovery']
    if compression=='xz':
        command += ['-Xdict-size','100%']
    elif compression=='zstd':
        command += ['-Xcompression-level','9']
    log=TASK/'reports/runtime-squashfs-build.log'
    with log.open('w') as stream:
        run(command,stdout=stream,stderr=subprocess.STDOUT)
    os.replace(output,RUNTIME/image_name)
    profile={
        'schema':2,'built_at':time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'runtime':'minimal glibc Linux appliance, x86_64; no services or package manager',
        'kernel':RELEASE,'root_format':'squashfs','root_device':'/dev/vda',
        'root_readonly':True,'work_device':'/dev/vdb','work_format':'ext4 on qcow2',
        'root_compression':compression,'root_block_bytes':1048576,
        'root_measurement':measure(ROOT),'root_file':image_name,'squashfs_bytes':(RUNTIME/image_name).stat().st_size,
        'kernel_bytes':(RUNTIME/'vmlinuz').stat().st_size,
        'initrd_bytes':(RUNTIME/'initrd.gz').stat().st_size,
        'build_seconds':round(time.monotonic()-start,2),'guest_integrated':guest_ready,
        'port_source':str(PORT),'port_measurement':measure(ROOT/str(PORT).lstrip('/')),
        'ndk_source':str(NDK),'ndk_measurement':measure(ROOT/str(NDK).lstrip('/')),
        'includes':['Python3.14 standard library and actual extensions','OpenJDK21 with java/javac/jar','GNU commands and DT_NEEDED closure','ARM64 Android NDK r25c clang/LTO/CFI/sysroot','latest port sources and approved fixed payloads','selected Xiaomi secilc/Bionic preparation code','BusyBox static init and poweroff'],
        'excludes':['distro package manager','systemd services','development .git history','debugger binaries','unrelated NDK target architectures','Python bytecode caches','distribution update services'],
        'validation':'pending appliance execution; full ROM completion not claimed',
    }
    (RUNTIME/'manifest.json').write_text(json.dumps(profile,ensure_ascii=False,indent=2)+'\n')
    (TASK/'reports/runtime-elf-closure.json').write_text(json.dumps({'commands':copier.command_paths,'elf_files':copier.dependencies,'scope':'DT_NEEDED closure plus explicit Java/Python/crypto/CFI dynamic libraries'},ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(profile,ensure_ascii=False),flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh',action='store_true')
    parser.add_argument('--image',action='store_true')
    parser.add_argument('--guest-ready',action='store_true')
    parser.add_argument('--processors',type=int,default=6)
    parser.add_argument('--compression',choices=('xz','zstd'),default='xz')
    parser.add_argument('--image-name',default='rootfs.squashfs')
    args=parser.parse_args()
    if Path(args.image_name).name!=args.image_name or not args.image_name.endswith('.squashfs'):
        raise RuntimeError('Image name must be a squashfs basename')
    if not 1<=args.processors<=16:
        raise RuntimeError('Bounded mksquashfs processor count required')
    STAGE.mkdir(exist_ok=True)
    (TASK/'reports').mkdir(parents=True,exist_ok=True)
    copier=Copier()
    if not args.refresh:
        setup_root()
        copier.commands()
        data_files(copier)
        python_packages()
        pinned_runtime_packages()
        gcc_tools(copier)
        ndk_tools(copier)
        copy_tree(PORT)
        busybox(copier)
    else:
        if not ROOT.is_dir():
            raise RuntimeError('Refresh requires an existing root staging')
        copier.command_paths={name:shutil.which(name) for name in COMMANDS}
    guest_files(copier,args.guest_ready)
    preserve_command_hardlinks()
    copier.seed_tree(ROOT)
    copier.close()
    configs()
    kernel_and_initrd()
    measurement=measure(ROOT)
    (TASK/'reports/runtime-staging.json').write_text(json.dumps({'measurement':measurement,'elf_count':len(copier.dependencies),'guest_integrated':args.guest_ready},indent=2)+'\n')
    print('STAGED',json.dumps(measurement),'ELF',len(copier.dependencies),flush=True)
    if args.image:
        image(copier,args.processors,args.compression,args.guest_ready,args.image_name)

if __name__=='__main__':
    main()
