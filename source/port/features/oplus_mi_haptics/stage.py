#!/usr/bin/env python3
"""Stage the narrow HAL preload and named source RTP assets."""
import argparse,json,os,re,subprocess,sys
from pathlib import Path
def main():
    a=argparse.ArgumentParser();a.add_argument('--project',type=Path,required=True);a.add_argument('--stage',type=Path,required=True);a.add_argument('--rtp',type=Path,required=True);args=a.parse_args()
    root=Path(__file__).resolve().parent
    service=args.project/'odm/bin/hw/vendor.oplus.hardware.vibrator-service'
    symbols=subprocess.check_output(['readelf','-Ws',str(service)],text=True,encoding='utf-8',errors='replace')
    if 'AIBinder_setExtension' not in symbols:raise RuntimeError('Oplus service lacks Binder extension contract')
    ndk=args.project/'odm/lib64/android.hardware.vibrator-V2-ndk.so'
    syms=subprocess.check_output(['readelf','-Ws',str(ndk)],text=True,encoding='utf-8',errors='replace')
    if 'AIBinder_Class_define' not in syms:raise RuntimeError('Base vibrator does not call NDK class registration')
    candidates=[]
    for f in (args.project/'odm/etc/init').glob('*.rc'):
        if re.search(r'(?m)^service\s+\S+\s+/odm/bin/hw/vendor\.oplus\.hardware\.vibrator-service\s*$',f.read_text()):candidates.append(f)
    if len(candidates)!=1:raise RuntimeError('Native vibrator RC service is ambiguous')
    rc=candidates[0];text=rc.read_text()
    preload='    setenv LD_PRELOAD /odm/lib64/liboplus_mi_haptics.so\n'
    blocks=list(re.finditer(r'(?ms)^service\s+\S+\s+/odm/bin/hw/vendor\.oplus\.hardware\.vibrator-service\s*\n.*?(?=^(?:service|on)\s|\Z)',text))
    block=blocks[0]
    if re.search(r'(?m)^\s+setenv LD_PRELOAD ',block.group()) and preload.strip() not in block.group():raise RuntimeError('Service has a different preload; merge explicitly')
    if preload.strip() not in block.group():
        start=text.index('\n',block.start())+1;text=text[:start]+preload+text[start:]
    assets=[]
    for source in sorted(args.rtp.glob('effect_*.bin')):
        if int(source.stem.split('_')[1])<=12:continue
        assets.append(source)
    if not assets:raise RuntimeError('Source RTP assets missing')
    for asset in assets:
        if asset.is_symlink() or not asset.is_file():raise RuntimeError('RTP source is not a regular file: '+str(asset))
    expected=[int(x) for x in re.search(r'PACKAGED_EFFECTS\[\] = \{([^}]+)\}',(root/'include/haptic_contract.h').read_text())[1].split(',')]
    actual=sorted(int(x.stem.split('_')[1]) for x in assets)
    if actual!=sorted(expected):raise RuntimeError('RTP assets differ from the compiled effect contract; rebuild first')
    props_path=root/'config/haptics.props'
    props={}
    for line in props_path.read_text().splitlines():
        if not line or line.startswith('#'):continue
        key,value=line.split('=',1)
        if not re.fullmatch(r'sys\.haptic\.[a-zA-Z0-9_.]+',key) or not re.fullmatch(r'[a-zA-Z0-9.,_-]+',value):
            raise RuntimeError('Malformed haptic property: '+line)
        if key in props:raise RuntimeError('Duplicate haptic property: '+key)
        props[key]=value
    if not props:raise RuntimeError('No haptic scene properties')
    # Existing boot_completed linear toggle is retained but no longer initializes
    # the framework too late: post-fs-data precedes zygote-start.
    begin='# BEGIN oplus_mi_haptics early scenes'
    end='# END oplus_mi_haptics early scenes'
    early=begin+'\non post-fs-data\n'+''.join('    setprop '+k+' '+v+'\n' for k,v in props.items())+end+'\n'
    if begin in text or end in text:
        pattern=re.escape(begin)+r'.*?'+re.escape(end)+r'\n?'
        text,count=re.subn(pattern,lambda _:early,text,flags=re.S)
        if count!=1:raise RuntimeError('Ambiguous early haptic action')
    else:text=text.rstrip()+'\n\n'+early
    staged_rc=args.stage/'vibrator.rc';staged_rc.parent.mkdir(parents=True,exist_ok=True);staged_rc.write_text(text)
    contexts=[r'/odm/lib64/liboplus_mi_haptics\.so u:object_r:vendor_file:s0',
              r'/odm/etc/vibrator/miui_rtp(/.*)? u:object_r:vendor_configs_file:s0']
    fs=['odm/lib64/liboplus_mi_haptics.so 0 0 0644','odm/etc/vibrator/miui_rtp 0 0 0755']
    fs += ['odm/etc/vibrator/miui_rtp/'+x.name+' 0 0 0644' for x in assets]
    _p=(lambda x:x.as_posix()) if os.name=='nt' else str
    (args.stage/'contexts').write_text('\n'.join(contexts)+'\n',encoding='utf-8',newline='\n');(args.stage/'fsconfig').write_text('\n'.join(fs)+'\n',encoding='utf-8',newline='\n')
    (args.stage/'rc.path').write_text(_p(rc),encoding='utf-8',newline='\n')
    (args.stage/'manifest.json').write_text(json.dumps({'rc':_p(rc),'source_rtp':[_p(x) for x in assets],'injected':'LD_PRELOAD for original vibrator service and pre-zygote scene properties','early_properties':props,'standard_effects':'Xiaomi 7 maps to calibrated OnePlus 2; other 0-12 retain waveform; source-keyed explicit gain is translated','private_effects':len(assets)},indent=2)+'\n',encoding='utf-8',newline='\n')
if __name__=='__main__':
    try:main()
    except (RuntimeError,OSError,subprocess.CalledProcessError) as error:
        print('haptic staging: '+str(error),file=sys.stderr);sys.exit(1)
