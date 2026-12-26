"""Assemble read-only supplied baselines into a Linux-native workspace."""
from __future__ import annotations
import json
import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time
from source_inputs import directory, read_selection, record_directory

PORT = Path(__file__).resolve().parents[2]


def metadata_paths(root, part):
    query = ('set -euo pipefail\nsource "$1/tools/tools.sh"\n'
             'project_dir="$2"\n_load_config_profile "$project_dir"\n'
             'get_part_contexts_path "$3"\nget_part_fsconfig_path "$3"\n'
             'get_config_path "$3_fs_options"\n')
    values = subprocess.run(['bash','-c',query,'assemble-metadata',str(PORT),str(root),part],
                            check=True,capture_output=True,text=True).stdout.splitlines()
    if len(values) != 3:
        raise ValueError('Incomplete partition metadata paths: ' + str(root))
    return dict(zip(('file_contexts','fs_config','fs_options'),map(Path,values)))

SOURCE = Path('/mnt/e/MIO')
WORK = SOURCE / 'OnePlus13-HyperOS4-work'
LINUX = Path('/root/oneplus13-hyperos4-work')
STAGE = LINUX / 'project'
BASE = SOURCE / 'OnePlus13-ColorOS17'
DONOR = SOURCE / 'XiaoMi-Release'
PARTS = {'vendor': (BASE,'vendor'), 'odm': (BASE,'odm'),
         'system': (DONOR,'system'), 'system_ext': (DONOR,'system_ext'), 'product': (DONOR,'product'),
         'my_product': (BASE,'my_product'), 'mi_ext': (DONOR,'mi_ext'),
         'mi_product': (DONOR,'mi_product'), 'mi_vendor': (DONOR,'vendor'), 'mi_odm': (DONOR,'odm')}

def convert_links(root: Path) -> list[dict]:
    conversions=[]
    for current,dirs,files in os.walk(root, followlinks=False):
        dirs.sort(); files.sort()
        for name in files:
            path=Path(current)/name
            if path.is_symlink():
                continue
            with path.open('rb') as stream:
                head=stream.read(10)
                if head != b'!<symlink>':
                    continue
                raw=head+stream.read(65536)
            payload=raw[10:]
            if payload.startswith(b'\xff\xfe'):
                dest=payload[2:].decode('utf-16-le').rstrip('\x00')
            else:
                raise RuntimeError(f'Unsupported Cygwin symlink encoding: {path}')
            if not dest or '\x00' in dest:
                raise RuntimeError(f'Malformed link: {path}')
            path.unlink()
            path.symlink_to(dest)
            conversions.append({'path':str(path.relative_to(STAGE)), 'target':dest})
    return conversions

def apply_fsconfig(tree: Path, config: Path, part: str) -> dict:
    files={}
    for line in config.read_text().splitlines():
        fields=line.split()
        if len(fields)<4 or fields[0].startswith('#'):continue
        path,uid,gid,mode=fields[:4]
        if path=='/':rel=''
        elif path.rstrip('/')==part:rel=''
        elif path.startswith(part+'/'):rel=path[len(part)+1:]
        else:continue
        files[rel]=(int(uid),int(gid),int(mode,8),fields[4:])
    count=0
    for rel,(uid,gid,mode,extra) in files.items():
        path=tree/rel
        if not path.exists() and not path.is_symlink():continue
        os.chown(path,uid,gid,follow_symlinks=False)
        if not path.is_symlink():os.chmod(path,mode)
        count+=1
    return {'entries_applied':count,'metadata_entries':len(files)}

def main():
    global SOURCE, BASE, DONOR, STAGE, WORK, PARTS
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,required=True)
    parser.add_argument('--donor',type=Path,required=True)
    parser.add_argument('--project',type=Path,required=True)
    parser.add_argument('--record-dir',type=Path,required=True)
    args=parser.parse_args()
    BASE=directory(args.base);DONOR=directory(args.donor);STAGE=args.project.resolve()
    WORK=record_directory(args.record_dir,STAGE,BASE,DONOR)
    selection=read_selection(STAGE,BASE,DONOR)
    PARTS={'vendor':(BASE,'vendor'),'odm':(BASE,'odm'),'system':(DONOR,'system'),'system_ext':(DONOR,'system_ext'),'product':(DONOR,'product'),'my_product':(BASE,'my_product'),'mi_ext':(DONOR,'mi_ext'),'mi_product':(DONOR,'mi_product'),'mi_vendor':(DONOR,'vendor'),'mi_odm':(DONOR,'odm')}
    if STAGE.exists():
        raise SystemExit(f'Refusing to overwrite populated stage: {STAGE}; use a fresh work directory for a rebuild')
    inputs={}
    for target,(source_root,source_part) in PARTS.items():
        tree=source_root/source_part
        if not tree.is_dir() or tree.is_symlink():
            raise ValueError('Missing unpacked input partition: '+str(tree))
        inputs[target]=metadata_paths(source_root,source_part)
        for kind,path in inputs[target].items():
            if kind!='fs_options' and (path.is_symlink() or not path.is_file()):
                raise ValueError('Missing or unsafe input metadata: '+str(path))
    (WORK/'research').mkdir(parents=True,exist_ok=True)
    (STAGE/'config').mkdir(parents=True)
    report={'started':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'stage':str(STAGE),'parts':[],'symlink_conversions':[]}
    for target,(source_root,source_part) in PARTS.items():
        print(f'Staging {target} <- {source_root/source_part}',flush=True)
        start=time.monotonic()
        subprocess.run(['rsync','-rlt','--no-perms','--no-owner','--no-group',str(source_root/source_part)+'/',str(STAGE/target)+'/'],check=True)
        for suffix in ('fs_config','file_contexts','fs_options'):
            source=inputs[target][suffix]
            if source.exists():
                contents=source.read_text()
                if source_part!=target and suffix!='fs_options':
                    lines=[]
                    for line in contents.splitlines():
                        prefix='/' if suffix=='file_contexts' else ''
                        old=prefix+source_part
                        if line.startswith(old+'/') or line.startswith(old+'\\/') or line.startswith(old+' '):
                            line=prefix+target+line[len(old):]
                        lines.append(line)
                    contents='\n'.join(lines)+'\n'
                (STAGE/'config'/f'{target}_{suffix}').write_text(contents)
        links=convert_links(STAGE/target)
        permissions=apply_fsconfig(STAGE/target,STAGE/'config'/f'{target}_fs_config',target)
        row={'target':target,'source_root':str(source_root),'source_partition':source_part,'symlinks_restored':len(links),'permissions':permissions,'seconds':round(time.monotonic()-start,2)}
        report['parts'].append(row);report['symlink_conversions'].extend(links)
        (WORK/'research'/'stage-manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(f'Completed {target}: {len(links)} Linux links restored, {permissions["entries_applied"]} metadata entries',flush=True)
    (STAGE/'config'/'parts_info').write_text(json.dumps({p:'erofs' for p in ('system','system_ext','product','vendor','odm')},indent=2)+'\n')
    (STAGE/'.baseline_assembled').write_text('ColorOS17 vendor/odm + Xiaomi release system/system_ext/product\n')
    (STAGE/'.port-sources.json').write_text(json.dumps(selection,indent=2)+'\n')
    print('Baseline assembled; no SELinux merge has run.',flush=True)

if __name__=='__main__': main()
