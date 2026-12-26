#!/usr/bin/env python3
"""Extract named AIDL proxy transaction constants from the actual source libraries."""
import argparse,json,re,subprocess
from pathlib import Path
def extract(library, klass, objdump):
    text=subprocess.check_output([objdump,'-d','--demangle',str(library)],text=True)
    entries={}
    for block in re.split(r'(?m)^(?=[0-9a-f]{16} <)',text):
        head=block.splitlines()[0] if block else ''
        if '::'+klass+'::' not in head or '@plt' in head: continue
        name=head.split('::'+klass+'::',1)[1].split('(',1)[0]
        if not name.startswith(('get','set','is','healthd_')):continue
        if '<AIBinder_transact@plt>' not in block:continue
        before=block.split('<AIBinder_transact@plt>',1)[0]
        values=re.findall(r'\bmov\s+w1, #(0x[0-9a-f]+|[0-9]+)',before)
        if not values:raise RuntimeError('No transaction argument for '+head)
        entries[name]=int(values[-1],0)
    return entries,text
def main():
    a=argparse.ArgumentParser();a.add_argument('--objdump',required=True);a.add_argument('--mi',type=Path,required=True);a.add_argument('--oplus',type=Path,required=True);a.add_argument('--out',type=Path,required=True);a.add_argument('--record',type=Path,required=True);x=a.parse_args()
    mi,mitext=extract(x.mi,'BpMiCharge',x.objdump);op,optext=extract(x.oplus,'BpCharger',x.objdump)
    required_mi=['getQuickChargeType','getChargingPowerMax','getCarChargingType','getSocDecimal','getSocDecimalRate']
    required_op=['getChgConfig','healthd_update_ui_soc_decimal','getPsyBatteryLevel','getPsyUsbOnline','getPsyAcOnline','getWirelessOnline','getFastCharge','getBattPPSChgIng','getBattPPSChgPower','getWirelessAdapterPower']
    for name,values,required in [('Xiaomi',mi,required_mi),('Oplus',op,required_op)]:
        missing=set(required)-values.keys()
        if missing:raise RuntimeError(name+' missing named methods: '+','.join(sorted(missing)))
    hashes=re.findall(r'(?m)^[0-9a-f]{40}$',subprocess.check_output(['strings',str(x.mi)],text=True))
    if len(hashes)!=1:raise RuntimeError('MiCharge AIDL interface identifier is ambiguous')
    lines=['#pragma once','#include <stdint.h>','constexpr int MI_VERSION = 2;','constexpr char MI_HASH[] = "'+hashes[0]+'";']
    for prefix,values in [('MI',mi),('OP',op)]:
        lines += [f'constexpr uint32_t {prefix}_{name} = {code};' for name,code in sorted(values.items())]
    getters=[v for k,v in mi.items() if k.startswith('get') and k not in ('getInterfaceHash','getInterfaceVersion')]
    setters=[v for k,v in mi.items() if k.startswith('set')]
    for name,values in [('miIsStringGetter',getters),('miIsSetter',setters)]:
        lines += [f'inline bool {name}(uint32_t code) {{ switch(code) {{']
        lines += [f'case {v}:' for v in sorted(values)]
        lines += ['return true; default:return false; } }']
    x.out.parent.mkdir(parents=True,exist_ok=True);x.out.write_text('\n'.join(lines)+'\n')
    x.record.write_text(json.dumps({'xiaomi':mi,'oplus':op,'source_libraries':[str(x.mi),str(x.oplus)],'method_location':'named AIDL proxy functions, w1 argument to AIBinder_transact','content_digest_computed':False},indent=2)+'\n')
if __name__=='__main__':main()
