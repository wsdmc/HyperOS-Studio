#!/usr/bin/env python3
"""Build a new framework.jar from the caller's current staged JAR, without deploying it."""
import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
from framework_hiddenapi import Metadata, added_policy, require, restore, vuint
from settings_framework import OWNER, IMPL, PUBLIC, patch, method


def defines(data, descriptor):
    require(data[:8] in (b'dex\n039\0', b'dex\n040\0') and
            len(data) == struct.unpack_from('<I', data, 32)[0], 'unsupported framework DEX')
    u = lambda i: struct.unpack_from('<I', data, i)[0]
    count = 0
    for i in range(u(96)):
        t = u(u(100) + 32*i)
        s = u(u(68) + 4*t)
        _, k = vuint(data, u(u(60) + 4*s))
        if data.startswith(descriptor+b'\0', k):
            count += 1
    return count


def apktool(run_root, args, port):
    script = port/'tools/toolchain.sh'
    require(script.is_file(), 'port/tools/toolchain.sh not found')
    wrapper = ('set -eu; source "$1"; shift; toolchain_resolve_apktool; '
               '"$' + '{PORT_TOOL_APKTOOL_COMMAND[@]}" "$@"')
    script_arg = script.as_posix() if os.name == 'nt' else str(script)
    subprocess.run(['bash', '-c', wrapper, 'apktool', script_arg, *args], cwd=run_root, check=True)


def decode(run_root, raw, name, port):
    fragment = run_root/(name + '.jar')
    with zipfile.ZipFile(fragment, 'x') as z:
        z.writestr('classes.dex', raw)
    apktool(run_root, ['d', '-r', '--no-assets', '-j', '2', '-o', name, str(fragment)], port)
    sm = run_root/name/'smali/android/app/ApplicationPackageManager.smali'
    require(sm.is_file(), 'expected decoded framework client')
    return sm


def repack(original, name, dex, out):
    # Preserve original local/central metadata, padding, compressed resource streams
    # and descriptors; only the target DEX CRC/size and subsequent offsets move.
    blob = bytearray(original.read_bytes())
    with zipfile.ZipFile(original) as z:
        info = z.getinfo(name)
        cdir = z.start_dir
        entries = z.infolist()
    require(info.compress_type == zipfile.ZIP_STORED and not info.flag_bits and
            cdir < (1 << 32), 'unsupported target ZIP entry')
    pos = info.header_offset
    require(blob[pos:pos+4] == b'PK\x03\x04', 'invalid local header')
    namelen, extralen = struct.unpack_from('<HH', blob, pos+26)
    start = pos+30+namelen+extralen
    require(start%4 == 0 and info.file_size == info.compress_size and len(dex)%4 == info.file_size%4,
            'unsupported target DEX alignment')
    crc = zlib.crc32(dex)
    delta = len(dex)-info.file_size
    struct.pack_into('<III', blob, pos+14, crc, len(dex), len(dex))
    cd = cdir
    for entry in entries:
        require(blob[cd:cd+4] == b'PK\x01\x02', 'invalid central directory')
        n, extra, comment = struct.unpack_from('<HHH', blob, cd+28)
        require(struct.unpack_from('<I', blob, cd+42)[0] == entry.header_offset, 'ZIP64/prefixed archive unsupported')
        if entry.filename == name:
            struct.pack_into('<III', blob, cd+16, crc, len(dex), len(dex))
        if entry.header_offset > pos:
            struct.pack_into('<I', blob, cd+42, entry.header_offset + delta)
        cd += 46+n+extra+comment
    require(blob[cd:cd+4] == b'PK\x05\x06' and
            cd+22+struct.unpack_from('<H', blob, cd+20)[0] == len(blob) and
            struct.unpack_from('<I', blob, cd+16)[0] == cdir and
            struct.unpack_from('<I', blob, cd+12)[0] == cd-cdir, 'unsupported trailing ZIP directory')
    struct.pack_into('<I', blob, cd+16, cdir+delta)
    blob[start:start+info.file_size] = dex
    out.write_bytes(blob)
    with zipfile.ZipFile(original) as a, zipfile.ZipFile(out) as b:
        require(a.namelist() == b.namelist() and b.read(name) == dex and
                all(a.read(k) == b.read(k) for k in a.namelist() if k != name), 'unexpected JAR payload changes')


def build(src, target, port):
    require(src.is_file() and not target.exists() and not target.is_symlink() and
            target.parent.is_dir(), 'input missing, output already exists, or output parent missing')
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
        require(len(set(names)) == len(names) and not any(re.fullmatch(
                r'META-INF/(?:[^/]+\.(?:SF|RSA|EC|DSA)|SIG-[^/]+)', n, flags=re.I) for n in names),
                'unexpected duplicate or signed JAR')
        hits = []
        for n in names:
            if re.fullmatch(r'classes(?:[2-9]|[1-9]\d+)?\.dex', n):
                raw = z.read(n)
                if (count := defines(raw, OWNER.encode())):
                    require(count == 1, 'ambiguous client within DEX')
                    hits.append((n, raw))
        require(len(hits) == 1, 'expected one defining framework DEX')
        name, raw = hits[0]
    with tempfile.TemporaryDirectory(prefix='native-ui-settings-build-') as work:
        where = Path(work)
        sm = decode(where, raw, 'source', port)
        original_smali = sm.read_text()
        new, changed = patch(original_smali)
        if not changed:
            metas = Metadata(raw)
            require(all(metas.members.get(k) == v for k, v in added_policy().items()), 'unexpected private helper policy')
            final = src
            report = 'already applied: byte-identical input copied'
        else:
            orig = method(original_smali, PUBLIC).group()
            priv = method(new, IMPL).group()
            require(orig.split('\n',1)[1] == priv.split('\n',1)[1], 'vendor query body changed unexpectedly')
            require(not patch(new)[1], 'generated method shape check failed')
            sm.write_text(new)
            apktool(where, ['b', '-j', '2', '-o', 'reassembled.jar', 'source'], port)
            with zipfile.ZipFile(where/'reassembled.jar') as z:
                require(z.namelist() == ['classes.dex'], 'unexpected reassembled entries')
                dex = restore(raw, z.read('classes.dex'))
            require(defines(dex, OWNER.encode()) == 1, 'final DEX missing client class')
            if os.environ.get('OP13_VERIFY_REOPEN') == '1':
                checked = decode(where, dex, 'audit', port)
                require(not patch(checked.read_text())[1], 'final DEX method semantics not verified')
                report = 'patched and re-decoded'
            else:
                report = 'patched'
            final = where/'framework-new.jar'
            repack(src, name, dex, final)
        with target.open('xb') as fout:
            try:
                with final.open('rb') as fin:
                    shutil.copyfileobj(fin, fout)
            except BaseException:
                fout.close()
                target.unlink()
                raise
        print(f'Framework Settings client: {name}: {report}: {target}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--port', type=Path, required=True)
    a = p.parse_args()
    try:
        build(a.input.resolve(), a.output.absolute(), a.port.resolve())
    except (OSError, ValueError, struct.error, KeyError, IndexError, subprocess.CalledProcessError, zipfile.BadZipFile) as e:
        p.exit(1, f'Framework Settings: {e}\n')


if __name__ == '__main__':
    main()
