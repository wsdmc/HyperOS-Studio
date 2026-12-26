#!/usr/bin/env python3
"""Current label-derived NFC delta for existing bundle/Maga provider."""
from pathlib import Path
import argparse,json,re,sys

def label(path, expression):
    values=[r.split()[1].split(':')[2] for r in path.read_text().splitlines() if len(r.split())==2 and r.split()[0].replace('\\','')==expression.replace('\\','')]
    if len(values)!=1:raise ValueError('Expected unique context: '+expression)
    return values[0]

def generate(project):
    project=Path(project)
    whole='\n'.join(p.read_text() for root in ['system/system','system_ext','product','vendor','odm'] for p in (project/root/'etc/selinux').glob('*.cil'))
    symbols=set(re.findall(r'\((?:type|typeattribute)\s+(\S+)\)',whole))
    service=label(project/'vendor/etc/selinux/vendor_service_contexts','vendor.nxp.nxpnfc_aidl.INxpNfc/default')
    data=label(project/'vendor/etc/selinux/vendor_file_contexts','/data/vendor/nfc(/.*)?')
    for name in ['nfc','hal_nfc_default',service,data]:
        if name not in symbols:raise ValueError('Current policy missing '+name)
    rules=[f'(allow nfc {service} (service_manager (find)))','(allow nfc hal_nfc_default (binder (call transfer)))','(allow hal_nfc_default nfc (binder (transfer)))',f'(allow nfc {data} (dir (getattr open read search)))',f'(allow nfc {data} (file (getattr open read)))']
    return '; COS wallet current NFC endpoint and RF file reads\n'+'\n'.join(rules)+'\n',{'rules':rules,'context_derived':[service,data],'permissive_added':False,'untrusted_app_grants_added':False,'compiler':'existing bundle/Maga stage'}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--report',type=Path);a=p.parse_args()
    try:
        text,report=generate(a.project);a.output.write_text(text)
        if a.report:a.report.write_text(json.dumps(report,indent=2)+'\n')
    except (OSError,ValueError) as e:print(e,file=sys.stderr);raise SystemExit(1)
