#!/usr/bin/env python3
"""Generate HAL bridge constants from named AIDL proxy routines."""
import argparse,json,re,subprocess
from pathlib import Path
def extract(library,klass,tool):
    text=subprocess.check_output([tool,'-d','--demangle',str(library)],text=True);entries={}
    for b in re.split(r'(?m)^(?=[0-9a-f]{16} <)',text):
        head=b.splitlines()[0] if b else ''
        if '::'+klass+'::' not in head or '@plt' in head:continue
        name=head.split('::'+klass+'::',1)[1].split('(',1)[0]
        if name.startswith('~') or name==klass or '<AIBinder_transact@plt>' not in b:continue
        before=b.split('<AIBinder_transact@plt>',1)[0]
        values=re.findall(r'\bmov\s+w1, #(0x[0-9a-f]+|[0-9]+)',before)
        if values:entries[name]=int(values[-1],0)
    return entries
def interface_id(path):
    ids=re.findall(r'(?m)^[0-9a-f]{40}$',subprocess.check_output(['strings',str(path)],text=True))
    return ids
def main():
    a=argparse.ArgumentParser();a.add_argument('--objdump',required=True);a.add_argument('--rtp',type=Path,required=True);args=a.parse_args()
    root=Path(__file__).resolve().parent;sources=root/'sources'
    specs=[
        ('MI','vendor.hardware.vibratorfeature.IVibratorExt-V1-ndk.so','BpVibratorExt',['setAmplitudeExt','configStrengthForEffect','stop','setUsageExt']),
        ('OP','vendor.oplus.hardware.oplusvibrator-V2-ndk.so','BpOplusVibrator',['performRtp','stop','setAmplitude']),
        ('RT','vendor.aac.hardware.richtap.vibrator-V2-ndk.so','BpRichtapVibrator',['performRtp','stop','setAmplitude']),
        ('BASE','android.hardware.vibrator-V2-ndk.so','BpVibrator',['off','on','perform','compose','composePwle','getSupportedEffects','setAmplitude'])
    ]
    lines=['#pragma once'];record={}
    for prefix,file,klass,methods in specs:
        entries=extract(sources/file,klass,args.objdump)
        missing=set(methods)-entries.keys()
        if missing:raise RuntimeError(file+' missing '+','.join(missing))
        record[prefix]=entries
        lines += [f'constexpr int {prefix}_{name} = {entries[name]};' for name in methods]
    ids=interface_id(sources/specs[0][1])
    if len(ids)!=1:raise RuntimeError('Xiaomi extension interface ID ambiguous')
    lines+=['constexpr char MI_VIB_HASH[] = "'+ids[0]+'";']
    # Callback identity comes from the original source (AIDL wire identifier,
    # not a calculated content digest).
    callback='298dd3bb711fa1f23baaf23ba7ba03997fef4459'
    if callback not in interface_id(sources/specs[2][1]):raise RuntimeError('RichTap callback identity changed')
    lines+=['constexpr char RTP_CB_HASH[] = "'+callback+'";']
    effects=sorted(int(f.stem.split('_')[1]) for f in args.rtp.glob('effect_*.bin') if int(f.stem.split('_')[1])>12)
    if not effects:raise RuntimeError('No source RTP assets')
    lines+=['constexpr int PACKAGED_EFFECTS[] = {'+','.join(map(str,effects))+'};']
    (root/'include/haptic_contract.h').write_text('\n'.join(lines)+'\n')
    record['rtp_effects']=effects
    (root/'build-contract.json').write_text(json.dumps(record,indent=2)+'\n')
if __name__=='__main__':main()
