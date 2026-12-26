"""Contract checks on current inputs; mutations stay in memory or TemporaryDirectory."""
from pathlib import Path
import argparse
import importlib.util
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
sys.dont_write_bytecode = True

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--patcher', type=Path, default=Path(__file__).with_name('patch_spatializer_log.py'))
    parser.add_argument('--library', type=Path, required=True)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('spatializer_patch_test', args.patcher)
    patch = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = patch
    spec.loader.exec_module(patch)
    data = args.library.read_bytes()
    base = patch.inspect(data)
    assert base['state'] == 'original'
    image = patch.Image(data)
    call = int(base['call_address'], 16)
    results = []
    def check(name, fixture, state='original', offset=None):
        try:
            found = patch.inspect(bytes(fixture))
        except patch.Unsupported:
            assert state == 'reject', name
        else:
            assert state != 'reject' and found['state'] == state, name
            if offset is not None:
                assert found['file_offset'] == offset, name
        results.append(name)
    check('current_original', data)
    candidate = bytearray(data)
    candidate[base['file_offset']:base['file_offset']+4] = patch.NOP
    check('nop_is_idempotent', candidate, 'patched')
    assert len(candidate) == len(data)
    assert [i for i,(a,b) in enumerate(zip(data,candidate)) if a!=b] == list(range(base['file_offset'],base['file_offset']+4))
    results.append('only_four_bytes_changed')
    check('unrelated_existing_modification_preserved', data + b'existing-other-patch\x00')

    header = struct.unpack_from('<16sHHIQQQIHHHHHH', data)
    # Move file-backed executable LOAD and all following sections/headers by
    # one page. Their VAs and instructions stay intact; file offsets move.
    split = min(off for off,va,size,flags in image.loads if flags & 1)
    assert split >= 64
    delta = 4096
    moved = bytearray(data[:split] + bytes(delta) + data[split:])
    phoff, shoff = header[5], header[6]
    newph, newsh = phoff + (delta if phoff >= split else 0), shoff + (delta if shoff >= split else 0)
    struct.pack_into('<QQ', moved, 32, newph, newsh)
    for i in range(header[10]):
        pos = newph + i * header[9]
        off = struct.unpack_from('<Q', moved, pos + 8)[0]
        if off >= split:
            struct.pack_into('<Q', moved, pos + 8, off + delta)
    for i in range(header[12]):
        pos = newsh + i * header[11]
        off = struct.unpack_from('<Q', moved, pos + 24)[0]
        if off >= split:
            struct.pack_into('<Q', moved, pos + 24, off + delta)
    check('ELF_file_layout_shift', moved, offset=base['file_offset']+delta)

    # Shift all linked VAs by aligned pages. ADRP/BL relative instructions
    # remain unchanged, while symbols, sections and GOT relocations move.
    rebased = bytearray(data)
    shift = 0x400000
    for i in range(header[10]):
        pos = phoff + i * header[9]
        kind = struct.unpack_from('<I', rebased, pos)[0]
        if kind:
            for field in (16,24):
                old = struct.unpack_from('<Q', rebased, pos+field)[0]
                struct.pack_into('<Q', rebased, pos+field, old+shift)
    for i, sec in enumerate(image.sections):
        if sec[2] & 2:
            struct.pack_into('<Q', rebased, shoff+i*header[11]+16, sec[3]+shift)
        if sec[1] in (2,11):
            for off in range(sec[4],sec[4]+sec[5],24):
                shndx = struct.unpack_from('<H',rebased,off+6)[0]
                if 0 < shndx < 0xff00:
                    old = struct.unpack_from('<Q',rebased,off+8)[0]
                    struct.pack_into('<Q',rebased,off+8,old+shift)
        if sec[1] == 4:
            for off in range(sec[4],sec[4]+sec[5],24):
                old = struct.unpack_from('<Q',rebased,off)[0]
                struct.pack_into('<Q',rebased,off,old+shift)
    check('function_string_PLT_GOT_VA_shift', rebased)
    assert int(patch.inspect(bytes(rebased))['call_address'],16) == call+shift
    # Different temporary allocation and stack slots with consistent flows.
    renamed = bytearray(data)
    swaps = {9:11, 10:12, 22:26, 23:27, 24:28}
    for relative in (-100,-96,-88,-84,-80,-76,-72,-64,-60,-56,-52,-48,-44,-40,-36,-32,4,12,20,28):
        off=image.offset(call+relative)
        word=struct.unpack_from('<I',renamed,off)[0]
        name, regs, imm=patch.decode(word)
        fields=(5,) if name=='tst-one' else (0,16) if name=='mov' else (0,5,16) if name=='csel-eq' else (0,5)
        for field, reg in zip(fields, regs):
            word=(word & ~(31<<field)) | (swaps.get(reg,reg)<<field)
        if name in ('ldr','ldrb','add') and regs[1]==31:
            scale=8 if name=='ldr' else 1
            word=(word & ~(4095<<10)) | (((imm+64)//scale)<<10)
        struct.pack_into('<I',renamed,off,word)
    check('temporary_register_and_stack_shift',renamed)
    for name,relative,word in (('fourth_argument_added',-40,0xaa0303e6),
                              ('return_value_live',4,0x39400008),
                              ('unknown_call',0,0xd65f03c0),
                              ('wrong_cleanup_branch',8,0x36000008),
                              ('branch_into_setup',-104,0x14000002)):
        fixture=bytearray(data)
        struct.pack_into('<I',fixture,image.offset(call+relative),word)
        check(name,fixture,'reject')
    fixture=bytearray(data);struct.pack_into('<H',fixture,18,62)
    check('wrong_architecture',fixture,'reject')
    fixture=bytearray(data);fixture[image.offset(call-20):image.offset(call-20)+4]=patch.NOP
    check('zero_candidate',fixture,'reject')
    fixture=bytearray(data)
    target_name=None
    for sec in image.sections:
        if sec[1] not in (2,11):continue
        for off in range(sec[4],sec[4]+sec[5],24):
            name_index,info,other,shndx,va,size=struct.unpack_from('<IBBHQQ',data,off)
            strings=image.section_data(sec[6])
            if strings[name_index:strings.find(b'\0',name_index)].decode()==patch.SYMBOL:
                target_name=name_index
        if target_name is not None:
            for off in range(sec[4],sec[4]+sec[5],24):
                name_index,info,other,shndx,va,size=struct.unpack_from('<IBBHQQ',data,off)
                if (info&15)==2 and shndx and va != int(base['function_address'],16):
                    struct.pack_into('<I',fixture,off,target_name)
                    break
            break
    assert target_name is not None
    check('ambiguous_function_symbol',fixture,'reject')
    with tempfile.TemporaryDirectory(prefix='spatializer-contract-') as tmp:
        target=Path(tmp)/'library.so';target.write_bytes(data);os.chmod(target,0o640)
        before=target.stat()
        command=[sys.executable,str(args.patcher),'--file',str(target),'--in-place']
        result=subprocess.run(command,capture_output=True,text=True)
        assert result.returncode==0,result.stderr
        assert target.read_bytes()==candidate
        after=target.stat()
        assert stat.S_IMODE(before.st_mode)==stat.S_IMODE(after.st_mode)
        assert (before.st_uid,before.st_gid)==(after.st_uid,after.st_gid)
        result=subprocess.run(command,capture_output=True,text=True)
        assert result.returncode==0 and json.loads(result.stdout)['changed'] is False
        assert target.stat().st_mtime_ns==after.st_mtime_ns
        results.extend(('CLI_exact_delta_and_file_attributes','CLI_repeat_no_write'))
        result=subprocess.run([sys.executable,str(args.patcher),'--file',str(target),'--report',str(target)],capture_output=True,text=True)
        assert result.returncode!=0 and target.read_bytes()==candidate
        results.append('report_alias_rejected_without_mutation')
    report={'passed':len(results),'cases':results,'runtime_verified':False,'digests_computed':False}
    if args.report:args.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2))
if __name__=='__main__':main()
