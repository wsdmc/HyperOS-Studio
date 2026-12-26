from pathlib import Path
import ast
import collections
import json
import os
import shutil
import subprocess
import sys

TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
PORT = Path('/root/oneplus13-hyperos4-work/port')
NDK = Path('/root/oneplus13-hyperos4-work/tools/android-ndk-r25c')

def sizes(root, depth):
    out = subprocess.check_output(['du', '-h', '-d'+str(depth), str(root)], text=True)
    return out

def main():
    imports = collections.Counter()
    import_owners = collections.defaultdict(list)
    for f in PORT.rglob('*.py'):
        if any(x in f.parts for x in ('.git', '__pycache__', 'test', 'tests', 'session_evidence')):
            continue
        try:
            a = ast.parse(f.read_text(errors='replace'))
        except SyntaxError:
            continue
        names = []
        for n in ast.walk(a):
            if isinstance(n, ast.Import):
                names.extend(x.name.split('.')[0] for x in n.names)
            elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
                names.append(n.module.split('.')[0])
        for n in set(names):
            imports[n] += 1
            import_owners[n].append(str(f.relative_to(PORT)))
    commands = '''bash python3 java javac jar env ls cp mv rm mkdir stat chmod chown realpath dirname basename cmp awk sed find grep sort uniq head tail cut tr xargs mktemp tee touch readlink truncate du df file readelf objcopy gcc g++ make patch unzip zip rsync patchelf qemu-aarch64 mkfs.erofs mkfs.ext4 debugfs mount blkid ip sync poweroff xz lz4 zstd flock fstrim tar gzip bzip2 timeout strip ar nm getfattr setfattr cpio perl clang clang++ ld.lld aarch64-linux-gnu-gcc aarch64-linux-gnu-g++ aarch64-linux-gnu-objcopy aarch64-linux-gnu-strip strings which nproc ps kill sleep uname free ldd ldconfig git curl wget'''.split()
    report = {
        'imports': imports,
        'import_owners': import_owners,
        'commands': {n:shutil.which(n) for n in commands},
        'kernel': subprocess.check_output(['rg', 'CONFIG_(OVERLAY_FS|SQUASHFS|EROFS|EXT4_FS|VIRTIO|DEVTMPFS|FS_MBCACHE|ZSTD_DECOMPRESS|XZ_DEC|LZO_DECOMPRESS)', '/root/op13-rust-runtime-build/kernel/boot/config-7.0.0-43-generic'], text=True),
        'port_sizes': sizes(PORT, 3),
        'ndk_sizes': sizes(NDK/'toolchains/llvm/prebuilt/linux-x86_64', 5),
    }
    target = TASK/'reports/runtime-inventory.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(report['kernel'])
    print('Imports:', json.dumps(imports, ensure_ascii=False))
    print('Unavailable commands:', [n for n,p in report['commands'].items() if not p])
    print(subprocess.check_output(['du', '-h', '-d2', str(PORT/'devices/oneplus13')],text=True))
    print(subprocess.check_output(['du', '-h', '-d2', str(NDK/'toolchains/llvm/prebuilt/linux-x86_64')],text=True))
    print((PORT/'local.properties').read_text())

if __name__ == '__main__':
    main()
