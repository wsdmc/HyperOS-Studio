"""Generate wallet grants from actual manifests and current framework permissions."""
from pathlib import Path
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from support import module, safe
from account_input import PERMISSION as ACCOUNT_PERMISSION, declared_permissions

PACKAGES={'com.finshell.wallet','com.heytap.htms','com.heytap.tas','com.unionpay.tsmservice','com.oplus.eid','com.oplus.account'}


def generate(port, project, rows, output, aapt2):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    library=module('wallet_permission_parser',Path(port)/'devices/oneplus13/camera_c17/permissions.py')
    def dump(*args):
        return subprocess.run([str(aapt2),'dump',*map(str,args)],check=True,capture_output=True,text=True,encoding='utf-8',errors='replace').stdout
    system_prop=safe(project,'system/system/build.prop',True).read_text()
    sdk=re.findall(r'^ro.build.version.sdk=(\d+)\s*$',system_prop,re.M)
    if len(sdk)!=1:raise ValueError('Current ROM SDK property must be unique')
    framework=safe(project,'system/system/framework/framework-res.apk',True)
    levels=library.framework_permissions(dump('xmltree',framework,'--file','AndroidManifest.xml'))
    # This vendor permission belongs to the prepared account APK, not framework-res.
    # Keep its original signature|privileged level and only grant actual requests.
    account_sources=[]
    for row in rows:
        if row['directory'] or not row['path'].endswith('.apk'):continue
        package,_,_=library.requested_permissions(dump('permissions',row['source']),int(sdk[0]))
        if package=='com.oplus.account':account_sources.append(row['source'])
    if len(account_sources)!=1:raise ValueError('Missing or duplicate account APK')
    account_levels=declared_permissions(dump('xmltree',account_sources[0],'--file','AndroidManifest.xml'))
    if account_levels.get(ACCOUNT_PERMISSION)!=18:raise ValueError('Account permission protection changed')
    if ACCOUNT_PERMISSION in levels:raise ValueError('Account permission already owned by current framework')
    levels[ACCOUNT_PERMISSION]=account_levels[ACCOUNT_PERMISSION]
    defaults={p:ET.Element('exceptions') for p in ('system','system_ext')}
    privileged={p:ET.Element('permissions') for p in ('system','system_ext')}
    seen={}
    for row in rows:
        if row['directory'] or not row['path'].endswith('.apk'):continue
        package,requests,expired=library.requested_permissions(dump('permissions',row['source']),int(sdk[0]))
        if package not in PACKAGES:continue
        if package in seen:raise ValueError('Duplicate wallet APK: '+package)
        part=row['path'].split('/')[0]
        classified=library.classify(requests,levels)
        seen[package]={'source':row['source'],'target':row['path'],'sdk':int(sdk[0]),
                       'skipped_max_sdk':expired,**classified}
        exception=ET.SubElement(defaults[part],'exception',{'package':package})
        for permission in sorted(classified['runtime']):
            ET.SubElement(exception,'permission',{'name':permission,'fixed':'false'})
        if classified['privileged']:
            if '/priv-app/' not in row['path']:
                raise ValueError('Privileged permission requested outside priv-app: '+package)
            node=ET.SubElement(privileged[part],'privapp-permissions',{'package':package})
            for permission in sorted(classified['privileged']):
                ET.SubElement(node,'permission',{'name':permission})
    if set(seen)!=PACKAGES:raise ValueError('Missing wallet inputs: '+str(PACKAGES-set(seen)))
    generated=[]
    for part in ('system','system_ext'):
        base='system/system' if part=='system' else part
        for kind,document,folder in [('default',defaults[part],'default-permissions'),('privapp',privileged[part],'permissions')]:
            if not len(document):continue
            filename='cos-wallet-'+kind+'-permissions.xml';target=base+'/etc/'+folder+'/'+filename
            path=output/(part+'-'+filename);library.write_xml(document,path)
            generated.append({'path':target,'source':str(path),'directory':False,
                              'contexts':'/'+re.escape(target)+' u:object_r:system_file:s0',
                              'fsconfig':target+' 0 0 0644','provenance':'generated_current_manifest_permissions'})
    (output/'permission-inventory.json').write_text(json.dumps(seen,indent=2)+'\n')
    return generated
