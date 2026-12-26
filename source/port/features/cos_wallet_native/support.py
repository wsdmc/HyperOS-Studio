"""Isolated wallet file/metadata integration, using the existing port helpers."""
from __future__ import annotations
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile

PARTS = ('system','system_ext','product','vendor','odm')


def resolve_aapt2(port, config=None):
    if os.name == 'nt':
        aapt_str = shutil.which('aapt2')
        if not aapt_str and os.environ.get('OP13_RUNTIME_ROOT'):
            cand = Path(os.environ['OP13_RUNTIME_ROOT']) / 'tools/bin/aapt2.exe'
            if cand.is_file():
                aapt_str = str(cand)
        if not aapt_str:
            raise ValueError('Missing Windows aapt2 executable')
        return Path(aapt_str)
    rel = config['aapt2'] if isinstance(config, dict) and 'aapt2' in config else 'devices/oneplus13/camera_c17/tools/aapt2'
    return Path(port) / rel


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


def safe(root, relative, must_exist=False):
    root = Path(root).resolve(strict=True)
    rel = PurePosixPath(relative)
    if not relative or rel.is_absolute() or str(rel) != relative or any(x in ('', '.', '..') for x in rel.parts):
        raise ValueError('Unsafe relative path: '+relative)
    path = root
    for item in rel.parts:
        path /= item
        if path.is_symlink():
            raise ValueError('Symlink in managed path: '+str(path))
        if path != root/rel and path.exists() and not path.is_dir():
            raise ValueError('Non-directory ancestor: '+str(path))
    if not path.resolve().is_relative_to(root):
        raise ValueError('Path escaped root: '+relative)
    if must_exist and not path.exists():
        raise ValueError('Missing input: '+str(path))
    return path


def metadata_paths(port, project, parts=PARTS):
    # Match tools.sh profile priority (DNA_config > config) and filename templates directly.
    project = Path(project).resolve(strict=True)
    profiles = (
        ('DNA_config', '{part}_contexts.txt', '{part}_fsconfig.txt'),
        ('config', '{part}_file_contexts', '{part}_fs_config'),
    )
    selected = None
    for name, c_tmpl, f_tmpl in profiles:
        if (project / name).is_dir():
            selected = (project / name, c_tmpl, f_tmpl)
            break
    if selected is None:
        raise ValueError('Project lacks supported metadata directory (DNA_config or config): ' + str(project))
    cfg_dir, c_tmpl, f_tmpl = selected
    paths = {}
    for part in parts:
        if not part or not re.fullmatch(r'[A-Za-z0-9_.-]+', part):
            raise ValueError('Invalid partition name: ' + str(part))
        c_path = cfg_dir / c_tmpl.format(part=part)
        f_path = cfg_dir / f_tmpl.format(part=part)
        safe(project, c_path.relative_to(project).as_posix(), True)
        safe(project, f_path.relative_to(project).as_posix(), True)
        paths[part] = (c_path, f_path)
    return paths


def indexed_metadata(pm, lines, kind):
    seen={}
    for line in lines:
        key=pm.metadata_key(line,kind)
        if key is None:continue
        previous=seen.get(key)
        # Escaped spelling is semantically identical, fields must agree.
        fields=line.split()[1:]
        if previous and previous.split()[1:]!=fields:
            raise ValueError('Conflicting '+kind+' metadata: '+key)
        seen[key]=line
    return seen


def prepared_tree(port, root, relative, destination):
    """Require both source metadata entries for every copied file/directory."""
    pm=module('wallet_partition_metadata',Path(port)/'tools/partition_metadata.py')
    root=Path(root).resolve(strict=True)
    source=safe(root,relative,True)
    if not source.is_dir():raise ValueError('Prepared app must be a directory')
    part=relative.split('/')[0]
    pair=metadata_paths(port,root,(part,))[part]
    indexes=[indexed_metadata(pm,pm.read_lines(p),kind) for p,kind in zip(pair,('contexts','fsconfig'))]
    result=[]
    for path in [source,*sorted(source.rglob('*'))]:
        old=path.relative_to(root).as_posix();safe(root,old,True)
        if not path.is_file() and not path.is_dir():raise ValueError('Unsupported app inode: '+old)
        # Compiled sidecars are never imported across Android versions.
        if 'oat' in path.relative_to(source).parts or path.suffix in ('.fsv_meta','.prof','.odex','.vdex','.art'):continue
        target=destination+old[len(relative):]
        c=indexes[0].get('/'+old);f=indexes[1].get(old)
        if c is None or f is None:raise ValueError('Source app lacks paired metadata: '+old)
        fields=f.split()
        if len(fields)<4 or not re.fullmatch(r'0?[0-7]{3,4}',fields[3]):raise ValueError('Invalid source fsconfig: '+f)
        # Use upstream prefix translation; retain source spelling/owner/mode/capabilities.
        cs=pm.translate_prefix([c],'contexts','/'+relative,'/'+destination)[0]
        fs=pm.translate_prefix([f],'fsconfig',relative,destination)[0]
        result.append({'path':target,'source':str(path),'directory':path.is_dir(),
                       'contexts':cs,'fsconfig':fs,'provenance':'approved_prepared_input',
                       'source_metadata':[str(x) for x in pair]})
    return result


def same_file(left,right):
    if not right.is_file() or left.stat().st_size!=right.stat().st_size:return False
    with left.open('rb') as a,right.open('rb') as b:
        while True:
            x=a.read(1024*1024);y=b.read(1024*1024)
            if x!=y:return False
            if not x:return True


def replace_file_if_different(source,target):
    source=Path(source);target=Path(target)
    if source.is_symlink() or not source.is_file():
        raise ValueError('Invalid payload source: '+str(source))
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('Target is not a regular file: '+str(target))
    if same_file(source,target):
        return False
    target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp_name=tempfile.mkstemp(prefix='.'+target.name+'.tmp.',dir=target.parent)
    os.close(fd)
    tmp_path=Path(tmp_name)
    try:
        shutil.copy2(source,tmp_path)
        os.replace(tmp_path,target)
    finally:
        tmp_path.unlink(missing_ok=True)
    return True


def install(port, project, rows, record, apply=False):
    """Preflight all files and metadata before modifying the selected test tree."""
    port=Path(port).resolve(strict=True);project=Path(project).resolve(strict=True)
    record=Path(record);record.mkdir(parents=True,exist_ok=True)
    pm=module('wallet_install_metadata',port/'tools/partition_metadata.py')
    metadata=metadata_paths(port,project)
    paths=set();by_part={p:[] for p in PARTS}
    explicit={row['path']:row for row in rows}
    for row in rows:
        rel=row['path'];target=safe(project,rel)
        if rel in paths:raise ValueError('Duplicate payload target: '+rel)
        paths.add(rel)
        if rel.split('/')[0] not in PARTS:raise ValueError('Nonfinal target partition')
        if rel.startswith('system/') and not rel.startswith('system/system/'):
            raise ValueError('System payload must use inner system/system')
        if row['directory']:
            if target.exists() and not target.is_dir():raise ValueError('Target is not a directory: '+rel)
        else:
            source=Path(row['source'])
            if source.is_symlink() or not source.is_file():raise ValueError('Invalid payload source: '+str(source))
            if target.exists() and not target.is_file():raise ValueError('Target is not a file: '+rel)
        if pm.metadata_key(row['contexts'],'contexts')!='/'+rel or pm.metadata_key(row['fsconfig'],'fsconfig')!=rel:
            raise ValueError('Payload metadata does not match destination: '+rel)
        fields=row['fsconfig'].split()
        if len(fields)<4 or not fields[1].isdigit() or not fields[2].isdigit() or not re.fullmatch(r'0?[0-7]{3,4}',fields[3]):
            raise ValueError('Invalid payload ownership/mode: '+rel)
        if int(fields[1])>4294967294 or int(fields[2])>4294967294:
            raise ValueError('Payload uid/gid outside range: '+rel)
        by_part[rel.split('/')[0]].append(row)
    metadata_plan=[]
    for part,items in by_part.items():
        if not items:continue
        pair=metadata[part]
        originals=[pm.read_lines(p) for p in pair]
        indexes=[indexed_metadata(pm,lines,kind) for lines,kind in zip(originals,('contexts','fsconfig'))]
        generated=[[],[]]
        for row in items:
            rel=row['path'];target=project/rel
            # Existing inode ownership/label is preserved; reject conflicting app migration.
            for i,kind in enumerate(('contexts','fsconfig')):
                key=('/' if i==0 else '')+rel
                existing=indexes[i].get(key)
                desired=row[kind]
                if target.exists() and existing is None:raise ValueError('Existing target lacks metadata: '+key)
                if existing:
                    if existing.split()[1:]!=desired.split()[1:]:
                        if row.get('provenance')=='current_rom_patched':
                            desired=existing;row[kind]=existing
                        else:raise ValueError('Refusing metadata conflict at '+key)
                generated[i].append(desired)
            parent=target.parent
            while parent!=project/part:
                relative_parent=parent.relative_to(project).as_posix()
                for i,kind in enumerate(('contexts','fsconfig')):
                    key=('/' if i==0 else '')+relative_parent
                    if key not in indexes[i] and relative_parent not in explicit:
                        if parent.exists():raise ValueError('Existing parent lacks metadata: '+key)
                        label='u:object_r:system_file:s0'
                        generated[i].append(re.escape(key).replace('\\/','/')+' '+label if i==0 else key+' 0 0 0755')
                parent=parent.parent
        for p,orig,patch,kind in zip(pair,originals,generated,('contexts','fsconfig')):
            metadata_plan.append((p,pm.merge_metadata(patch,orig,kind),kind))
    changed=[row['path'] for row in rows if not row['directory'] and not same_file(Path(row['source']),project/row['path'])]
    report={'status':'preflight_passed','project':str(project),'files':len([r for r in rows if not r['directory']]),
            'changed_paths':changed,'metadata_files':[p.relative_to(project).as_posix() for p,_,_ in metadata_plan],
            'applied':apply,'new_signature':False,'automatic_backups_created':False}
    (record/'install-plan.json').write_text(json.dumps(report,indent=2)+'\n')
    if apply:
        for row in sorted(rows,key=lambda r:(r['path'].count('/'),r['path'])):
            target=project/row['path'];mode=int(row['fsconfig'].split()[3],8)
            if row['directory']:target.mkdir(parents=True,exist_ok=True)
            else:
                target.parent.mkdir(parents=True,exist_ok=True)
                replace_file_if_different(row['source'],target)
            target.chmod(mode)
            if hasattr(os,'chown'):
                fields=row['fsconfig'].split();os.chown(target,int(fields[1]),int(fields[2]))
        for p,lines,kind in metadata_plan:pm.write_lines(p,lines,kind,preserve_from=p)
        report['status']='installed_pending_bundle_policy'
        (record/'install-result.json').write_text(json.dumps(report,indent=2)+'\n')
    return report


def stale_artifacts(project, carriers):
    project=Path(project).resolve(strict=True);result=set()
    for rel in carriers:
        target=safe(project,rel)
        # New prepared apps may not exist yet; stale siblings can still be present.
        if target.exists() and not target.is_file():
            raise ValueError('Code artifact is not regular: '+rel)
        candidates=[target.with_name(target.name+x) for x in ('.fsv_meta','.prof','.prof.fsv_meta')]
        oat=target.parent/'oat'
        if oat.exists():
            safe(project,oat.relative_to(project).as_posix(),True)
            for path in oat.rglob('*'):
                if path.is_file() and (target.suffix=='.apk' or path.name.startswith(target.stem+'.')):candidates.append(path)
        for path in candidates:
            if path.exists():
                relative=path.relative_to(project).as_posix();safe(project,relative,True)
                if not path.is_file():raise ValueError('Stale code artifact is not regular: '+relative)
                result.add(relative)
    return sorted(result)


def remove_stale(port,project,paths,record):
    """Remove only enumerated stale compilation/integrity metadata."""
    project=Path(project).resolve(strict=True)
    by_part={}
    for relative in paths:
        target=safe(project,relative,True)
        by_part.setdefault(relative.split('/',1)[0],[]).append((relative,target))
    if by_part:
        pm=module('wallet_stale_metadata',Path(port)/'tools/partition_metadata.py')
        meta=metadata_paths(port,project,tuple(by_part))
        for part,items in by_part.items():
            c_path,f_path=meta[part]
            c_lines=pm.read_lines(c_path);f_lines=pm.read_lines(f_path)
            for relative,target in items:
                if target.exists() or target.is_symlink():
                    if target.is_dir() and not target.is_symlink():shutil.rmtree(target)
                    else:target.unlink()
                c_prefix='/'+relative;f_prefix=relative
                pm.validate_prefix('contexts',c_prefix);pm.validate_prefix('fsconfig',f_prefix)
                c_lines=pm.remove_prefix(c_lines,'contexts',c_prefix)
                f_lines=pm.remove_prefix(f_lines,'fsconfig',f_prefix)
            pm.write_lines(c_path,c_lines,'contexts',preserve_from=c_path)
            pm.write_lines(f_path,f_lines,'fsconfig',preserve_from=f_path)
    Path(record).write_text(json.dumps({'removed':paths,'method':'tools.sh remove_path_if_exists + remove_part_metadata_prefix'},indent=2)+'\n')
