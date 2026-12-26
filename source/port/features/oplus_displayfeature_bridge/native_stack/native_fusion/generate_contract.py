#!/usr/bin/env python3
"""Derive the SensorDevice singleton call and hook words from this ROM input."""
import argparse
import json
from pathlib import Path, PurePosixPath
import struct

from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
from elftools.elf.elffile import ELFFile

from native_preflight import Image, packed_relocations, sensor_contract, sleb


def runtime_path(value):
    p = PurePosixPath(value)
    if not p.is_absolute() or not str(p).startswith('/system_ext/lib64/') or '..' in p.parts or p.suffix != '.so' or '\\' in value or '"' in value:
        raise argparse.ArgumentTypeError('Runtime library must be an absolute /system_ext/lib64/*.so path')
    return str(p)


def packed_rela(data):
    for offset, sym_idx, rtype, addend in packed_relocations(data):
        yield offset, (sym_idx << 32) | rtype, addend


def inspect(path):
    if path.is_symlink():
        raise ValueError('Input must be a regular file')
    verified = sensor_contract(path)
    img = Image(path)
    names = [
        '_ZN7android13SensorService10onFirstRefEv',
        '_ZN7android12SensorDevice8activateEPvii',
        '_ZN7android12SensorDevice5batchEPviill',
        '_ZN7android12SensorDevice37updateSensorActivationsForIdentLockedEPv',
        '_ZN7android12SensorDevice25notifyConnectionDestroyedEPv',
    ]
    methods = {n: img.symbol(n) for n in names}
    ins = img.body(names[0])
    candidates = []
    for i in ins[:64]:
        if i.mnemonic == 'bl' and i.operands and i.operands[0].type == ARM64_OP_IMM:
            target = i.operands[0].imm
            try:
                callee_ins = []
                for ci in img.cs.disasm(img.read(target, 192), target):
                    callee_ins.append(ci)
                    if ci.mnemonic == 'ret':
                        break
                refs = {r['symbol'] for r in img.got_references(callee_ins)}
            except ValueError:
                continue
            if {
                '_ZN7android9SingletonINS_12SensorDeviceEE9sInstanceE',
                '_ZN7android9SingletonINS_12SensorDeviceEE5sLockE',
            } <= refs:
                candidates.append(target)
    if len(set(candidates)) != 1 or candidates[0] != verified['singleton_getter']['target']:
        raise ValueError('Singleton call is absent or ambiguous')
    return {
        'source': str(path),
        'get_instance': candidates[0],
        'sensor_stride': 104,
        'native_preflight': verified,
        'symbols': {
            n: {
                'address': methods[n]['st_value'],
                'prologue': list(struct.unpack('<5I', img.read(methods[n]['st_value'], 20))),
            }
            for n in names
        },
        'run_seam': run_seam_contract(path),
    }


def _signed_imm32(val):
    val &= 0xFFFFFFFF
    return val - 0x100000000 if val & 0x80000000 else val


def run_seam_contract(path):
    """Verify SensorService::onFirstRef Thread::run virtual dispatch via symbolic dataflow.

    fusion_bootstrap.cpp's threadRunSeam captures x4=x8 (original virtual target)
    and x5=x19 (SensorService*), so x19 must hold `this` un-clobbered up to the call,
    while setup instruction ordering and temporary ADRP registers inside the window
    may vary across compiler releases.
    """
    img = Image(path)
    body = img.body('_ZN7android13SensorService10onFirstRefEv')
    service_reg = None
    service_idx = None
    for idx, ins in enumerate(body[:24]):
        if ins.mnemonic == 'mov' and len(ins.operands) == 2 and all(o.type == ARM64_OP_REG for o in ins.operands):
            dst, src = ins.reg_name(ins.operands[0].reg), ins.reg_name(ins.operands[1].reg)
            if src == 'x0' and dst == 'x19':
                service_reg = dst
                service_idx = idx
                break
    if service_reg != 'x19':
        raise ValueError('onFirstRef service lifetime register contract changed')

    candidates = []
    for call_idx, call_ins in enumerate(body):
        if call_idx < 7 or call_ins.mnemonic != 'blr' or call_ins.op_str != 'x8':
            continue
        # Ensure x19 is never overwritten between service_idx+1 and call_idx.
        if call_idx <= service_idx:
            continue
        clobbered = False
        for mid in body[service_idx + 1:call_idx]:
            _reads, writes = mid.regs_access()
            if any(mid.reg_name(w) in ('x19', 'w19') for w in writes):
                clobbered = True
                break
        if clobbered:
            continue

        # Symbolically evaluate straight-line window leading into blr x8.
        scan_start = max(service_idx + 1, call_idx - 12)
        sym = {'x19': ('svc', 0)}
        for ins in body[scan_start:call_idx]:
            mn = ins.mnemonic
            ops = ins.operands
            if mn.startswith(('b', 'cb', 'tb')) and mn != 'bti':
                sym = {'x19': ('svc', 0)}
                continue
            if mn == 'nop':
                continue
            if mn == 'adrp' and len(ops) == 2:
                sym[ins.reg_name(ops[0].reg)] = ('va', ops[1].imm)
                continue
            if mn == 'adr' and len(ops) == 2:
                sym[ins.reg_name(ops[0].reg)] = ('va', ops[1].imm)
                continue
            if mn == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
                dst, src = ins.reg_name(ops[0].reg), ins.reg_name(ops[1].reg)
                shift = ops[2].shift.value if ops[2].shift.type else 0
                imm = ops[2].imm << shift
                sval = sym.get(src)
                if sval and sval[0] in ('va', 'svc'):
                    sym[dst] = (sval[0], sval[1] + imm)
                else:
                    sym.pop(dst, None)
                continue
            if mn in ('mov', 'movn', 'movz') and len(ops) == 2 and ops[0].type == ARM64_OP_REG:
                dst = ins.reg_name(ops[0].reg)
                if ops[1].type == ARM64_OP_REG:
                    src = ins.reg_name(ops[1].reg)
                    if src in ('xzr', 'wzr'):
                        sym[dst] = ('imm', 0)
                    elif src in sym:
                        sym[dst] = sym[src]
                    else:
                        sym.pop(dst, None)
                elif ops[1].type == ARM64_OP_IMM:
                    shift = ops[1].shift.value if ops[1].shift.type else 0
                    val = ops[1].imm << shift
                    if mn == 'movn':
                        val = ~val
                    sym[dst] = ('imm', _signed_imm32(val) if dst.startswith('w') else val)
                continue
            if mn == 'ldr' and len(ops) == 2 and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_MEM:
                dst = ins.reg_name(ops[0].reg)
                mem = ops[1].mem
                base = ins.reg_name(mem.base)
                bval = sym.get(base)
                if ins.writeback and ops[1].op_str if hasattr(ops[1], 'op_str') else ('!' in ins.op_str):
                    # Pre-index `ldr dst, [base, #disp]!`: base += disp, then load [base].
                    if bval and bval[0] == 'svc' and mem.index == 0:
                        new_base = ('svc', bval[1] + mem.disp)
                        sym[base] = new_base
                        bval = new_base
                        disp = 0
                    else:
                        sym.pop(base, None)
                        sym.pop(dst, None)
                        continue
                else:
                    disp = mem.disp
                if bval and bval[0] == 'svc' and mem.index == 0 and bval[1] + disp == 0x20:
                    sym[dst] = ('thread_vtable', 0)
                elif bval and bval[0] == 'thread_vtable' and mem.index == 0 and disp == 0x10:
                    sym[dst] = ('thread_run_fn', 0)
                else:
                    sym.pop(dst, None)
                continue
            _reads, writes = ins.regs_access()
            for w in writes:
                rname = ins.reg_name(w)
                if rname != 'x19':
                    sym.pop(rname, None)

        x0_ok = sym.get('x0') == ('svc', 0x20)
        x1_val = sym.get('x1')
        w2_val = sym.get('w2') or sym.get('x2')
        x3_val = sym.get('x3') or sym.get('w3')
        x8_ok = sym.get('x8') == ('thread_run_fn', 0)
        if not (x0_ok and x8_ok and x1_val and x1_val[0] == 'va'):
            continue
        if not (w2_val and w2_val[0] == 'imm' and _signed_imm32(w2_val[1]) == -8):
            continue
        if not (x3_val and x3_val[0] == 'imm' and x3_val[1] == 0):
            continue
        try:
            if img.read(x1_val[1], 14) != b'SensorService\0':
                continue
        except ValueError:
            continue
        win_va = call_ins.address - 28
        words = list(struct.unpack('<8I', img.read(win_va, 32)))
        candidates.append({
            'window_va': win_va,
            'call_va': call_ins.address,
            'words': words,
            'expected_call_word': words[-1],
            'replacement': 'BL runtime bootstrap threadRunSeam',
            'arguments': 'x0=actual Thread subobject; x1=name; w2=-8; x3=stack; x8=actual original run target; x19=service',
            'registration_phase': 'Restore alias, onSensorFound/registerOplusCustomizeSensor BEFORE original Thread run',
        })
    if len(candidates) != 1:
        raise ValueError('Current SensorService Thread::run seam missing or ambiguous')
    if candidates[0]['expected_call_word'] != 0xD63F0100:
        raise ValueError('Current Thread run call is not BLR x8')
    return candidates[0]


def cwb_words(path, name):
    with path.open('rb') as f:
        elf = ELFFile(f)
        hits = [s for s in elf.get_section_by_name('.dynsym').iter_symbols() if s.name == name and s['st_value']]
        if len(hits) != 1:
            raise ValueError('CWB symbol is absent or ambiguous')
        va = hits[0]['st_value']
        segs = [s for s in elf.iter_segments() if s['p_type'] == 'PT_LOAD' and s['p_vaddr'] <= va and va + 20 <= s['p_vaddr'] + s['p_filesz']]
        if len(segs) != 1:
            raise ValueError('CWB symbol outside mapped file')
        seg = segs[0]
        f.seek(seg['p_offset'] + va - seg['p_vaddr'])
        return list(struct.unpack('<5I', f.read(20)))


def load_entry_symbols(path):
    if path is None:
        return {}
    data = json.loads(path.read_text())
    mapping = data.get('entry_symbols', data)
    if not isinstance(mapping, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v or '\0' in v for k, v in mapping.items()):
        raise ValueError('Invalid official extension entry-symbol mapping')
    return mapping


def near_map_file_offset(path):
    # mmap uses runtime pages up to 16 KiB. Select an actual executable load page.
    with path.open('rb') as f:
        elf = ELFFile(f)
        for seg in elf.iter_segments():
            if seg['p_type'] == 'PT_LOAD' and seg['p_flags'] & 1:
                offset = seg['p_offset'] & ~(16384 - 1)
                if offset + 16384 <= path.stat().st_size:
                    return offset
    raise ValueError('No file-backed executable page for near trampoline')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--sensor', type=Path, required=True)
    p.add_argument('--cwb', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--extension-runtime-path', type=runtime_path, default='/system_ext/lib64/op13fusion/libop13fusion_sensorserviceextimpl.so')
    p.add_argument('--cwb-runtime-path', type=runtime_path, default='/system_ext/lib64/op13fusion/libop13fusion_cwb_client.so')
    p.add_argument('--roi-backend', choices=['native-sampling', 'hardware-cwb'], default='hardware-cwb')
    p.add_argument('--entry-symbols', type=Path)
    a = p.parse_args()
    mapping = load_entry_symbols(a.entry_symbols)
    result = inspect(a.sensor)
    result['cwb_source'] = str(a.cwb)
    result.update({
        'extension_runtime_path': a.extension_runtime_path,
        'cwb_runtime_path': a.cwb_runtime_path,
        'roi_backend': a.roi_backend,
    })
    rows = [
        '#pragma once',
        '#include <cstdint>',
        f'constexpr uintptr_t kCurrentGetInstance={result["get_instance"]:#x};',
        f'constexpr char kCurrentExtensionPath[]={json.dumps(a.extension_runtime_path)};',
        f'constexpr char kCurrentCwbPath[]={json.dumps(a.cwb_runtime_path)};',
        f'constexpr bool kUseNativeSampling={str(a.roi_backend == "native-sampling").lower()};',
    ]
    result['near_map_file_offsets'] = {'sensor': near_map_file_offset(a.sensor), 'cwb': near_map_file_offset(a.cwb)}
    rows.extend([
        f"constexpr uintptr_t kCurrentSensorMapFileOffset={result['near_map_file_offsets']['sensor']:#x};",
        f"constexpr uintptr_t kCurrentCwbMapFileOffset={result['near_map_file_offsets']['cwb']:#x};",
    ])
    seam = result['run_seam']
    rows.extend([
        f'constexpr uintptr_t kRunWindowVA={seam["window_va"]:#x};',
        f'constexpr uintptr_t kRunSeamVA={seam["call_va"]:#x};',
        'constexpr uint32_t kRunWindowWords[8]={' + ','.join(hex(x) for x in seam['words']) + '};',
    ])
    entries = [
        ('FactoryCreate', 'createExtendedFactory'),
        ('CreateService', '_ZN7android15ExtendedFactory22createSensorServiceExtEv'),
        ('CreateDevice', '_ZN7android15ExtendedFactory21createSensorDeviceExtEv'),
        ('OnSensorFound', '_ZN7android20SensorServiceExtImpl13onSensorFoundEPK8sensor_tm'),
        ('RegisterSensors', '_ZN7android20SensorServiceExtImpl28registerOplusCustomizeSensorEPK8sensor_tmPNS_13SensorServiceE'),
        ('ActivateFusion', '_ZN7android19SensorDeviceExtImpl20activateFusionSensorEib'),
        ('BatchFusion', '_ZN7android19SensorDeviceExtImpl17batchFusionSensorEill'),
        ('MainPower', '_ZN7android23OplusFusionLightExtImpl13setScreenModeEi'),
        ('PanelPower', '_ZN7android23OplusFusionLightNextGen13setScreenModeEii'),
    ]
    for label, original in entries:
        rows.append(f'constexpr char kEntry{label}[]={json.dumps(mapping.get(original, original))};')
    result['entry_symbols'] = {original: mapping.get(original, original) for _, original in entries}
    for label, row in zip(['First', 'Activate', 'Batch', 'UpdateClient', 'DestroyClient'], result['symbols'].values()):
        rows.append('constexpr uint32_t k' + label + 'Prologue[5]={' + ','.join(hex(x) for x in row['prologue']) + '};')
    for label, name in [
        ('CwbActivate', '_ZN9CwbClient18activateScreenShotEN7android4RectEb'),
        ('CwbGet', '_ZN9CwbClient12getScreenRGBEN7android4RectElPNSt3__16vectorIiNS2_9allocatorIiEEEERi'),
    ]:
        words = cwb_words(a.cwb, name)
        result[label] = words
        rows.append('constexpr uint32_t k' + label + 'Prologue[5]={' + ','.join(hex(x) for x in words) + '};')
    a.output.mkdir(parents=True, exist_ok=True)
    (a.output / 'current_sensor_contract.inc').write_text('\n'.join(rows) + '\n')
    (a.output / 'sensor-contract.json').write_text(json.dumps(result, indent=2) + '\n')
    print('Current SensorDevice contract generated')


if __name__ == '__main__':
    main()
