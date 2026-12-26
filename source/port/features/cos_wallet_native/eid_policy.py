"""Package-scoped restoration of the approved EidService SELinux identity."""
from pathlib import Path
import json,re,xml.etree.ElementTree as ET
from support import safe

def build_mapping(project, certificate, output):
    certificate=Path(certificate).read_bytes().hex()
    if not certificate.startswith('30') or len(certificate)<1000:raise ValueError('Invalid Eid DER certificate')
    target='system_ext/etc/selinux/system_ext_mac_permissions.xml'
    path=safe(project,target,True);xml=ET.fromstring(path.read_bytes())
    if xml.tag!='policy':raise ValueError('Invalid mac_permissions root')
    hits=[]
    for partition in ['system/system','system_ext','product','vendor','odm']:
        for current in (Path(project)/partition/'etc/selinux').glob('*mac_permissions.xml'):
            safe(project,current.relative_to(project).as_posix(),True)
            for signer in ET.fromstring(current.read_bytes()).findall('signer'):
                if signer.get('signature','').lower()!=certificate:continue
                if signer.findall('seinfo'):raise ValueError('Existing global Eid certificate mapping requires review')
                values=[n.get('value') for node in signer.findall('package') if node.get('name')=='com.oplus.eid' for n in node.findall('seinfo')]
                if values and values!=['platform']:raise ValueError('Conflicting Eid seinfo')
                if values:hits.append(current)
    if len(hits)>1 or (hits and hits[0]!=path):raise ValueError('Eid mapping has another owner')
    if not hits:
        signer=next((x for x in xml.findall('signer') if x.get('signature','').lower()==certificate),None)
        if signer is None:signer=ET.SubElement(xml,'signer',{'signature':certificate})
        package=ET.SubElement(signer,'package',{'name':'com.oplus.eid'})
        ET.SubElement(package,'seinfo',{'value':'platform'})
    seapp=safe(project,'system/system/etc/selinux/plat_seapp_contexts',True).read_text()
    if 'user=_app seinfo=platform domain=platform_app_36 type=app_data_file levelFrom=user' not in seapp.splitlines():raise ValueError('Platform seapp contract changed')
    cil=safe(project,'vendor/etc/selinux/vendor_sepolicy.cil',True).read_text()
    if not re.search(r'\(typeattributeset hal_eid_client \([^()]*\bplatform_app_36\b[^()]*\)\)',cil):raise ValueError('platform_app_36 lacks hal_eid_client')
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    destination=output/'system_ext_mac_permissions.xml';ET.indent(xml,space='    ')
    destination.write_bytes(ET.tostring(xml,encoding='utf-8',xml_declaration=True)+b'\n')
    (output/'eid-seinfo.json').write_text(json.dumps({'package':'com.oplus.eid','certificate_bytes':len(certificate)//2,'seinfo':'platform','predicted_domain':'platform_app_36','source':'approved C16-plant vendor_mac_permissions exact signer','scope':'certificate AND package','permissive_added':False,'runtime_verified':False},indent=2)+'\n')
    return {'path':target,'source':str(destination),'directory':False,'contexts':'/'+re.escape(target)+' u:object_r:system_file:s0','fsconfig':target+' 0 0 0644','provenance':'current_rom_patched'}
