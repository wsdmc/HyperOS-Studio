"""Build ROM action assets and an explicit delta for the existing Maga pipeline."""
from pathlib import Path
import json
import re
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from build_bridge import build as build_bridge

SERVICES=('activity','activity_task','package','audio','power','input','window',
          'bluetooth_manager','media_projection')
OPTIONAL_SERVICES=('color_screenshot',)


def policy(project):
    project=Path(project)
    symbols=set(); labels={}
    for part in ('system/system','system_ext','product','vendor','odm'):
        root=project/part/'etc/selinux'
        for path in root.glob('*.cil'):
            symbols.update(re.findall(r'\((?:type|typeattribute)\s+([^\s()]+)\s*\)',path.read_text()))
        for path in root.glob('*service_contexts'):
            for line in path.read_text().splitlines():
                fields=line.split()
                if len(fields)==2 and fields[0] in SERVICES+OPTIONAL_SERVICES:
                    labels.setdefault(fields[0],set()).add(fields[1])
    text=(HERE/'rom/actions-policy.cil').read_text()
    declared=set(re.findall(r'\(type\s+([^\s()]+)\)',text))
    refs=set()
    for source,target in re.findall(r'\(allow\s+(\S+)\s+(\S+)\s+\(',text):
        refs.update((source,target))
    refs.update(re.findall(r'\(typeattributeset\s+(\S+)',text))
    missing=refs-symbols-declared-{'self'}
    if missing:raise RuntimeError('Action policy types unavailable: '+', '.join(sorted(missing)))
    selected={}
    for service in SERVICES+OPTIONAL_SERVICES:
        matches=labels.get(service,set())
        if not matches and service in OPTIONAL_SERVICES:continue
        if len(matches)!=1:raise RuntimeError('Current service label is missing or ambiguous: '+service)
        label=next(iter(matches))
        match=re.fullmatch(r'u:object_r:([A-Za-z0-9_]+):s0',label)
        if not match or match[1] not in symbols:raise RuntimeError('Unresolved service label: '+service)
        selected[service]=match[1]
    text+='\n; Service-manager labels resolved from this ROM, never a wildcard.\n'
    text+='\n'.join(f'(allow oplus_tristate_actions {label} (service_manager (find)))'
                    for label in sorted(set(selected.values())))+'\n'
    return text,{'domain':'oplus_tristate_actions','service_labels':selected,
                 'enforcing':False,'permissive_added':['oplus_tristate_actions'],
                 'permissive_authorization':'user explicitly authorized the dedicated action domain',
                 'sysfs_write_grants':['vendor_sysfs_usb_supply'],
                 'hardware_write_node':'/sys/class/oplus_chg/battery/mmi_charging_enable',
                 'hardware_label_scope':'existing label covers additional charger supply files; no generic sysfs write',
                 'system_file_execution':'required by current cmd/dumpsys/service labels',
                 'compiler':'existing native-policy.cil -> Maga normal/debug',
                 'compiled':False,'runtime_verified':False}


def live_policy(text):
    """Translate this owned CIL subset for a temporary ksud domain probe."""
    output=[]
    for raw in text.splitlines():
        line=raw.strip()
        if not line or line.startswith(';'):continue
        match=re.fullmatch(r'\(type (\w+)\)',line)
        if match:output.append('type '+match[1]);continue
        match=re.fullmatch(r'\(typepermissive (\w+)\)',line)
        if match:output.append('permissive '+match[1]);continue
        match=re.fullmatch(r'\(typeattributeset (\w+) \((\w+)\)\)',line)
        if match:output.append('typeattribute '+match[2]+' '+match[1]);continue
        match=re.fullmatch(r'\(allow (\w+) (\w+) \((\w+) \(([^()]+)\)\)\)',line)
        if match:
            target=match[1] if match[2]=='self' else match[2]
            output.append('allow '+match[1]+' '+target+' '+match[3]+' { '+match[4]+' }');continue
        match=re.fullmatch(r'\(typetransition (\w+) (\w+) (\w+) (\w+)\)',line)
        if match:output.append('type_transition '+' '.join(match.groups()));continue
        raise RuntimeError('Unsupported owned live-policy expression: '+line)
    return '\n'.join(output)+'\n'


def build(port,project,output):
    output=Path(output);assets=output/'assets';metadata=output/'metadata'
    policy_text,policy_report=policy(project)
    destinations={
        'system/system/etc/init/oplus-tristate.rc':HERE/'rom/oplus-tristate.rc',
        **{'system/system/etc/oplus-tristate/'+name:HERE/'test-module'/name
           for name in ('actions.sh','t-stage.sh','cust.sh')},
    }
    for source in destinations.values():
        if source.is_symlink() or not source.is_file():raise RuntimeError('Invalid action source: '+str(source))
    metadata.mkdir(parents=True,exist_ok=True)
    binary=assets/'system/system/bin/oplus-tristate-actions'
    build_bridge(port,binary)
    for relative,source in destinations.items():
        target=assets/relative;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(source.read_bytes());target.chmod(0o644)
    files={'system/system/bin/oplus-tristate-actions':'0755',**{path:'0644' for path in destinations}}
    fsconfig=['system/system/etc/oplus-tristate 0 0 0755']
    fsconfig.extend(path+' 0 0 '+mode for path,mode in files.items())
    runtime=[
        '/system/bin/oplus-tristate-actions u:object_r:oplus_tristate_actions_exec:s0',
        r'/system/etc/init/oplus-tristate\.rc u:object_r:system_file:s0',
        '/system/etc/oplus-tristate(/.*)? u:object_r:system_file:s0',
        '/data/system/oplus-tristate(/.*)? u:object_r:oplus_tristate_data_file:s0',
    ]
    pack=[line.replace('/system/','/system/system/',1) for line in runtime if line.startswith('/system/')]
    (metadata/'system.fsconfig.patch').write_text('\n'.join(fsconfig)+'\n')
    (metadata/'system.contexts.patch').write_text('\n'.join(pack)+'\n')
    (metadata/'runtime.contexts.patch').write_text('\n'.join(runtime)+'\n')
    (metadata/'files.tsv').write_text('\n'.join(path+'\t'+mode for path,mode in files.items())+'\n')
    (output/'actions-policy.cil').write_text(policy_text)
    (output/'actions-policy.live').write_text(live_policy(policy_text))
    (output/'policy.json').write_text(json.dumps(policy_report,indent=2)+'\n')
    (output/'assets.json').write_text(json.dumps({'files':files,'data_directory':'/data/system/oplus-tristate',
        'data_permissions':'root:root 0700; templates root:root 0600 initialized only if missing',
        'runtime_contexts':runtime,'init':'class late_start; post-fs-data labels user scripts',
        'required_policy':'actions-policy.cil in native-policy.cil; final normal/debug compile',
        'project_modified':False,'phone_operations':False},indent=2)+'\n')
    return output
