#!/usr/bin/env python3
"""Maintain the Windows guest appliance from a released EXE and complete source ZIP.
The EXE's embedded *software* root is the authority. Never accepts Android image inputs."""
from __future__ import annotations
import argparse, ast, copy, datetime, io, json, os, re, shutil, stat, struct, subprocess, sys, tempfile, zipfile
from pathlib import Path

MAGIC=b'OP13RUSTPKG0001\0'
PORT='root/oneplus13-hyperos4-work/port/'
GUEST='opt/op13/'
CHUNK=2**20
TOOLS='source/runtime-repairs/windows-source-delta/'
INV='BACKUP-INVENTORY.json'
SOURCE_SCRIPT='windows_delivery.py'
def require(condition, message):
    if not condition: raise ValueError(message)
def jb(d): return (json.dumps(d,ensure_ascii=False,indent=2)+'\n').encode()
def jsonfile(p): return json.loads(p.read_bytes().decode('utf-8-sig'))
def write(p,b):
    with p.open('xb') as w: w.write(b)
def cleanpath(n):
    require(isinstance(n,str) and n and '\\' not in n and ':' not in n and '\0' not in n and
            all(s and s not in ('.','..') and not s.endswith(('.',' ')) for s in n.split('/')),f'unsafe path: {n!r}')
    return n
def ordinary(p):
    require(p.is_file() and not p.is_symlink(),f'not a regular file: {p}')
    return p
def direct(root,rel):
    p=root / cleanpath(rel)
    while p!=root:
        require(not p.is_symlink(),f'link in requested path: {p}')
        p=p.parent
    return root/rel
def exactcopy(src,dst,size):
    while size:
        n=min(CHUNK,size); b=src.read(n);require(len(b)==n,'unexpected end of source');dst.write(b); size-=n
def range_equal(a,b,n):
    while n:
        k=min(CHUNK,n); av=a.read(k);bv=b.read(k)
        if len(av)!=k or av!=bv:return False
        n-=k
    return True
def package(exe):
    require(exe.suffix.lower()=='.exe','input must be a Windows appliance EXE')
    with ordinary(exe).open('rb') as f:
        size=exe.stat().st_size
        f.seek(-40,2);off,n,host,magic=struct.unpack('<QQQ16s',f.read(40))
        require(magic==MAGIC and host<off and off+n==size-40 and 0<n<16*CHUNK,'invalid package footer')
        f.seek(0);require(f.read(2)==b'MZ','not PE');f.seek(60); ph=struct.unpack('<I',f.read(4))[0]
        require(ph+180<host,'PE header exceeds package host'); f.seek(ph); pe=f.read(190)
        require(pe[:4]==b'PE\0\0' and int.from_bytes(pe[24:26],'little')==0x20b,'expected PE32+ host')
        cert=struct.unpack_from('<II',pe,24+112+8*4)
        require(cert==(0,0),'signed host requires its own signing/release procedure')
        f.seek(off); ix=json.loads(f.read(n)); require(ix['schema']==1 and ix['host_bytes']==host,'index host mismatch')
        table={}; folded=set(); pos=host
        for r in ix['files']:
            s=cleanpath(r['path']); require(s.casefold() not in folded and type(r['bytes']) is int and r['bytes']>=0 and r['offset']==pos,'invalid resource or duplicate: '+s)
            folded.add(s.casefold());table[s]=r;pos+=r['bytes']
        require(pos==off,'payload extent mismatch')
        mr=table['manifest.json'];require(mr['bytes']<16*CHUNK,'oversized manifest');f.seek(mr['offset']);raw=f.read(mr['bytes']);m=json.loads(raw)
        require(m['build_id']==ix['build_id'] and m['root_file']=='rootfs.squashfs' and m['root_format']=='squashfs','manifest mismatch')
        root=table[m['root_file']];require(root['bytes']==m['squashfs_bytes'],'wrong root length')
        f.seek(root['offset']);require(f.read(4)==b'hsqs','embedded filesystem magic mismatch')
    return ix,table,m,raw
def version(s):
    m=re.fullmatch(r'op13-rust-runtime-(\d{8})-zstd-guest-(\d+)',s)
    require(bool(m),'invalid build ID: '+str(s));return m[1],int(m[2])
def nextver(old,new):
    a,b=version(old);c,d=version(new)
    abandoned=(old=='op13-rust-runtime-20261123-zstd-guest-17' and new=='op13-rust-runtime-20261128-zstd-guest-19')
    require((d==b+1 or abandoned) and c>=a,'only the next ID or the documented guest17 -> guest19 transition is supported')
def ziproot(z):
    ns=[i.filename[:-len('manifest.json')] for i in z.infolist() if i.filename.startswith('runtime/') and i.filename.endswith('/manifest.json')];require(len(ns)==1,'ambiguous bundled runtime directory');return ns[0]
def oldcheck(z,table,m,raw):
    require(ziproot(z) and z.read(ziproot(z)+'manifest.json')==raw,'source and EXE manifests differ')
    rp=ziproot(z); ii=z.infolist(); names=[cleanpath(i.filename) for i in ii]
    require(len({x.casefold() for x in names})==len(names),'source ZIP has duplicate members')
    require({i.filename[len(rp):]:i.file_size for i in ii if i.filename.startswith(rp)}=={k:v['bytes'] for k,v in table.items()},'resource membership/length mismatch between EXE and ZIP')
    require(z.read('source/guest/runtime-build-id')==(m['build_id']+'\n').encode(),'source guest marker mismatch')
    inv=json.loads(z.read(INV));rows={r['path']:r['bytes'] for r in inv['files']}
    require(len(inv['files'])==len(rows) and {i.filename:i.file_size for i in ii if i.filename!=INV}==rows and inv['current_runtime_build_id']==m['build_id'],'predecessor source inventory mismatch')
    return rp,inv
def exec_ok(args,**kw): return subprocess.run(list(map(str,args)),check=True,**kw)
def capture(args):return exec_ok(args,stdout=subprocess.PIPE).stdout
def scan_root(container,offset,*names):
    args=['unsquashfs','-offset',str(offset),'-no-wildcards','-cat',container,*names]
    return capture(args)
def prep(a):
    ix,tab,m,raw=package(a.exe);require(m['build_id']==a.parent,'EXE is not intended predecessor')
    with zipfile.ZipFile(ordinary(a.zip)) as z:oldcheck(z,tab,m,raw)
    require(os.geteuid()==0 and not a.root.exists() and not a.root.is_symlink(),'prep needs a new directory and Linux root')
    require(capture(['stat','-f','-c','%T',a.root.parent]).strip() in (b'ext2/ext3',b'xfs',b'btrfs',b'f2fs'),'guest requires native Linux filesystem')
    r=tab[m['root_file']]
    require(scan_root(a.exe,r['offset'],GUEST+'runtime-build-id')==(a.parent+'\n').encode(),'embedded identity mismatch')
    exec_ok(['unsquashfs','-processors','4','-no-progress','-strict-errors','-offset',r['offset'],'-d',a.root,a.exe])
    require((a.root/(GUEST+'runtime-build-id')).read_bytes()==(a.parent+'\n').encode(),'extracted marker mismatch')
    write(a.root.parent/'prep.json',jb(dict(schema=1,build_id=a.parent,root=str(a.root.resolve()),source='embedded released EXE',host_bytes=ix['host_bytes'],resource_count=len(tab),rootfs_offset=r['offset'],rootfs_bytes=r['bytes'],input_exe_bytes=a.exe.stat().st_size,source_zip_bytes=a.zip.stat().st_size,rom_opened=False)))
def mapping(plan,port):
    m=jsonfile(plan); require(m['schema']==1 and isinstance(m['files'],list) and m['files'],'empty mapping')
    rows={}; given={x.relative_to(port).as_posix() for x in port.rglob('*') if x.is_file() or x.is_symlink()}
    for row in m['files']:
        n=cleanpath(row['relative']); require(n.casefold() not in {k.casefold() for k in rows} and row['mode'] in ('0644','0755') and row['action'] in ('add','modify'),'duplicate/invalid port entry: '+n)
        rows[n]={'action':row['action'],'mode':row['mode']};ordinary(direct(port,n))
    require(given==set(rows),'unlisted/missing overlay files: '+str(sorted(given^set(rows))));return rows
def idbody(old,pre,new):
    data=old.decode(); t=ast.parse(data); matches=[n for n in t.body if isinstance(n,ast.Assign) and any(isinstance(v,ast.Name) and v.id=='RUNTIME_BUILDS' for v in n.targets)]
    require(len(matches)==1,'invalid identity declaration'); node=matches[0]; values=ast.literal_eval(node.value)
    require(type(values) is tuple and values[-1]==pre and new not in values and node.lineno==node.end_lineno,'identity tuple predecessor mismatch')
    lines=data.splitlines(keepends=True); line=lines[node.lineno-1]; before=repr(pre)+')'; require(line.count(before)==1,'unexpected allowlist format')
    lines[node.lineno-1]=line.replace(before,repr(pre)+', '+repr(new)+')'); result=''.join(lines)
    require(ast.literal_eval(ast.parse(result).body[t.body.index(node)].value)==values+(new,),'identity list was not strictly extended')
    return result.encode()
def install_file(root,name,src,mode,action):
    dest=direct(root,name);require((dest.exists() and dest.is_file())==(action=='modify'),'wrong action: '+name)
    if action=='modify':
        st=dest.stat();require(st.st_nlink==1 and st.st_uid==0 and st.st_gid==0 and not os.listxattr(dest),'unexpected existing metadata: '+name)
    for d in reversed(dest.parents):
        if d!=root and root in d.parents and not d.exists():
            d.mkdir(mode=0o755); d.chmod(0o755)
    if isinstance(src,bytes): dest.write_bytes(src)
    else: shutil.copyfile(src,dest)
    os.chmod(dest,mode)
def rootfiles(rows):
    out={GUEST+'runtime-build-id':('source/guest/runtime-build-id',0o644),GUEST+'dolby_migration.py':('source/guest/dolby_migration.py',0o755)}
    out.update({PORT+n:('source/port/'+n,int(v.get('guest_mode',v['mode']),8)) for n,v in rows.items()})
    return out
def tree_metadata(root):
    result={}
    for directory,dirs,files in os.walk(root,followlinks=False):
        for name in dirs+files:
            p=Path(directory)/name;s=p.lstat();normal=not stat.S_ISDIR(s.st_mode)
            result[p.relative_to(root).as_posix()]=(s.st_mode,s.st_uid,s.st_gid,s.st_size if normal else None,
                s.st_mtime_ns if normal else None,s.st_nlink if normal else None,os.readlink(p) if p.is_symlink() else None)
    return result

def stage(a):
    ix,tab,m,raw=package(a.exe);pre=m['build_id'];nextver(pre,a.build);pr=jsonfile(a.root.parent/'prep.json')
    require(pr['root']==str(a.root.resolve()) and pr['build_id']==pre and (a.root/(GUEST+'runtime-build-id')).read_bytes()==(pre+'\n').encode(),'wrong/mutated staging root')
    rows=mapping(a.plan,a.port);files=rootfiles(rows);newvalues={}
    with zipfile.ZipFile(a.zip) as z:
        oldcheck(z,tab,m,raw)
        for target,(zn,mode) in files.items():
            actual=direct(a.root,target);is_add=target.startswith(PORT) and rows[target[len(PORT):]]['action']=='add'
            require((zn in z.namelist())== (not is_add) and actual.exists()==(not is_add),'source ZIP vs appliance action conflict: '+target)
            if not is_add:
                original=z.read(zn);require(original==ordinary(actual).read_bytes(),'staging and source baseline differ: '+target)
                # Compare active source content with exact accepted software image, not a loose tree.
                require(original==scan_root(a.exe,tab[m['root_file']]['offset'],target),'staged source does not match original embedded root: '+target)
            if target.startswith(PORT):
                relative=target[len(PORT):];v=a.port/relative;row=rows[relative]
                if not is_add:
                    mode=stat.S_IMODE(actual.stat().st_mode)
                    zm=stat.S_IMODE(z.getinfo(zn).external_attr>>16)
                    require(mode in (0o600,0o644,0o664,0o700,0o755,0o775,0o777) and zm in (0o600,0o644,0o664,0o700,0o755,0o775,0o777),'unexpected released regular-file mode: '+target)
                    row.update(guest_mode=format(mode,'04o'),zip_mode=format(zm,'04o'))
                else: row.update(guest_mode=row['mode'],zip_mode=row['mode'])
                if not is_add: require(v.read_bytes()!=original,'unchanged modify in delta: '+target)
            elif target.endswith('runtime-build-id'):v=(a.build+'\n').encode()
            else:v=idbody(original,pre,a.build)
            newvalues[target]=(v,mode,'add' if is_add else 'modify')
    before=tree_metadata(a.root)
    for target,(v,mode,action) in newvalues.items():install_file(a.root,target,v,mode,action)
    after=tree_metadata(a.root);ancestor={p.as_posix() for n in newvalues for p in Path(n).parents if p.as_posix() not in before}
    require(not (set(before)-set(after)) and set(after)-set(before)<=set(newvalues)|ancestor and all(after[k]==v for k,v in before.items() if k not in newvalues),'root metadata changed outside authorized path set')
    write(a.root.parent/'staged.json',jb(dict(schema=1,build_id=a.build,parent=pre,files=rows,baseline_metadata_entries_checked=len(before),other_entry_metadata_preserved=True)))
def squash(a):
    s=jsonfile(a.root.parent/'staged.json'); require(s['build_id']==a.build and not a.out.exists(),'wrong staging or existing squashfs')
    require(a.out.name.endswith('.squashfs') and os.geteuid()==0,'expected new software SquashFS')
    exec_ok(['mksquashfs',a.root,a.out,'-noappend','-all-root','-comp','zstd','-Xcompression-level','9','-b','1048576','-processors','4','-mem','512M','-no-progress','-no-exports','-no-recovery'])
    assert_files(a.out,0,a.root,rootfiles(s['files']))
def assert_files(image,offset,root,files):
    # Extract the selected paths together; check byte content, type, uid/gid and mode.
    with tempfile.TemporaryDirectory(dir=root.parent) as td:
        d=Path(td)/'selected'
        exec_ok(['unsquashfs','-processors','2','-no-progress','-strict-errors','-no-wildcards','-offset',offset,'-d',d,image,*files],stdout=subprocess.DEVNULL)
        for n,(_,mode) in files.items():
            p=ordinary(d/n); st=p.stat()
            require(st.st_uid==st.st_gid==0 and stat.S_IMODE(st.st_mode)==mode and not os.listxattr(p),'embedded source metadata mismatch: '+n)
            require(p.read_bytes()==ordinary(root/n).read_bytes(),'embedded source byte mismatch: '+n)
def newmanifest(old,target,rows,size,total):
    m=copy.deepcopy(old);old_id=m['build_id'];nextver(old_id,target)
    m['prior_release_validation']={k:m.pop(k) for k in ('current_revision','validation','root_measurement_basis') if k in m}
    m.update(build_id=target,parent_build_id=old_id,source_runtime_build_id=target,built_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),squashfs_bytes=size,
             current_revision={'build_id':target,'status':'changed_guest_files_and_root_metadata_verified','full_rom_completed':False,'physical_phone_tested':False},
             validation={'current_scope':'Software packaging; see the complete source for runtime diagnosis and delta receipts. Full ROM and phone not run.'},
             root_measurement_basis='Compressed bytes measured on the current appliance; older source inventory refers to its recorded build.',
             resume_compatible_builds=[],resume_requires_unstarted_stages=[],resume_requires_unfinished_stages=[],
             resume_compatibility_basis='Use a fresh job; completed phases from earlier releases are not reusable for this revision.',
             port_source_delta={'paths':list(rows),'source_list':'source/runtime-repairs/windows-source-delta/changed-port-paths.json'})
    if target=='op13-rust-runtime-20261128-zstd-guest-19':
        m['unreleased_skipped_build_ids']=['op13-rust-runtime-20261128-zstd-guest-18']
        m['runtime_lineage_note']='Guest18 was an unpublished local candidate; the last released parent is guest17.'
    m['distribution_measurement']['logical_bytes_without_manifest']=total
    return jb(m)
def pack(a):
    ix,tab,old,raw=package(a.exe);s=jsonfile(a.root.parent/'staged.json');require(s['build_id']==a.build and s['parent']==old['build_id'] and not a.out.exists(),'wrong staging or package output exists')
    root=ordinary(a.squashfs);require(scan_root(root,0,GUEST+'runtime-build-id')==(a.build+'\n').encode(),'wrong compression input')
    assert_files(root,0,a.root,rootfiles(s['files']));manifest=newmanifest(old,a.build,s['files'],root.stat().st_size,sum(r['bytes'] for k,r in tab.items() if k not in ('manifest.json',old['root_file']))+root.stat().st_size)
    newix={'schema':1,'host_bytes':ix['host_bytes'],'build_id':a.build,'files':[]}
    with a.exe.open('rb') as prev, a.out.open('xb') as out:
        exactcopy(prev,out,ix['host_bytes'])
        for name,r in tab.items():
            pos=out.tell()
            if name=='manifest.json':out.write(manifest)
            elif name==old['root_file']:
                with root.open('rb') as f:exactcopy(f,out,root.stat().st_size)
            else:
                prev.seek(r['offset']);exactcopy(prev,out,r['bytes'])
            newix['files'].append({'path':name,'offset':pos,'bytes':out.tell()-pos})
        offset=out.tell(); index=json.dumps(newix,separators=(',',':')).encode();out.write(index);out.write(struct.pack('<QQQ16s',offset,len(index),ix['host_bytes'],MAGIC))
    require(a.out.stat().st_size<2**32,'Windows single-EXE loader boundary exceeded')
    write(a.root.parent/'manifest.json',manifest)
def current_dolby_fixture(z,build):
    n='source/guest/test_dolby_migration.py';data=z.read(n).decode()
    matches=re.findall(r"^EXPECTED_RUNTIME_BUILD = '([^']+)'$",data,flags=re.M)
    require(len(matches)==1,'unexpected source Dolby fixture schema');previous=matches[0];version(previous)
    require(data.count("'"+previous+"'")==2 and "else '"+previous+"')" in data,'fixture hard-coded execution expectations changed')
    return data.replace("'"+previous+"'","'"+build+"'").encode()

def verify_exe(a):
    ix,tab,old,_=package(a.exe);nx,nt,m,raw=package(a.out); nextver(old['build_id'],m['build_id'])
    require(nx['build_id']==a.build and list(tab)==list(nt) and ix['host_bytes']==nx['host_bytes'],'host or resource membership changed')
    s=jsonfile(a.root.parent/'staged.json'); files=rootfiles(s['files'])
    require(jsonfile(a.root.parent/'manifest.json')==m and m['parent_build_id']==old['build_id'],'incorrect embedded manifest')
    offset=nt[m['root_file']]['offset']
    assert_files(a.out,offset,a.root,files)
    with a.exe.open('rb') as orig,a.out.open('rb') as updated, a.squashfs.open('rb') as sq:
        require(range_equal(orig,updated,ix['host_bytes']),'Windows host PE changed')
        for name,v in tab.items():
            if name in ('manifest.json',old['root_file']):continue
            w=nt[name];require(w['bytes']==v['bytes'],'resource size drift: '+name);orig.seek(v['offset']);updated.seek(w['offset'])
            require(range_equal(orig,updated,v['bytes']),'unrelated appliance resource differs: '+name)
        updated.seek(offset);require(a.squashfs.stat().st_size==nt[m['root_file']]['bytes'] and range_equal(sq,updated,a.squashfs.stat().st_size),'EXE rootfs differs from checked software root')
    # Execute exact production modules re-extracted from the new EXE. No Android input.
    with tempfile.TemporaryDirectory(dir=a.root.parent) as td:
        tmp=Path(td);dr=tmp/'active'; opt=dr/GUEST;dev='devices/oneplus13/'
        needed=list({*files,GUEST+'guest.py',GUEST+'pipeline_adapter.py',GUEST+'cache_batch_diagnose.py',*[PORT+dev+k for k in ('source_inputs.py','policy_state.py','entry.py','config/log_repairs.json')]})
        exec_ok(['unsquashfs','-processors','2','-no-progress','-strict-errors','-no-wildcards','-offset',offset,'-d',dr,a.out,*needed],stdout=subprocess.DEVNULL)
        code="import sys;sys.path.insert(0,sys.argv[1]); import dolby_migration as d; assert d.runtime_build_id()==sys.argv[2]; assert d.RUNTIME_BUILDS[-1]==sys.argv[2];\ntry: d.validate_runtime_build_id('not-a-release')\nexcept RuntimeError: pass\nelse: raise RuntimeError('unknown runtime accepted')"
        exec_ok([sys.executable,'-B','-I','-c',code,opt,a.build])
        skipped=m.get('unreleased_skipped_build_ids',[])
        if a.build=='op13-rust-runtime-20261128-zstd-guest-19':
            require(skipped==['op13-rust-runtime-20261128-zstd-guest-18'] and m.get('resume_compatible_builds')==[],'withdrawn candidate cannot be resumed or be a published parent')
            denial="import sys;sys.path.insert(0,sys.argv[1]);import dolby_migration as d; assert sys.argv[2] not in d.RUNTIME_BUILDS;\\ntry:d.validate_runtime_build_id(sys.argv[2])\\nexcept RuntimeError:pass\\nelse:raise RuntimeError('withdrawn candidate was accepted')".replace('\\n','\n')
            exec_ok([sys.executable,'-B','-I','-c',denial,opt,skipped[0]])
        with zipfile.ZipFile(a.zip) as z:write(tmp/'test_dolby_migration.py',current_dolby_fixture(z,a.build))
        migration=json.loads(capture([sys.executable,'-B',tmp/'test_dolby_migration.py','--guest-source',opt]))
        require(migration['status']=='passed','strict identity fixture failed')
        inventory=json.loads(capture([sys.executable,'-B',opt/'pipeline_adapter.py','inventory','--port',dr/PORT,'--work',tmp]))
        pc="import sys,json;sys.path.insert(0,sys.argv[1]);import entry; print(json.dumps(list(entry.plan_phases([],all_phases=True,references=True))))"
        plan=json.loads(capture([sys.executable,'-B','-I','-c',pc,dr/PORT/dev]))
        require(len(plan)==20 and plan==inventory['phases']==m['phases']==old['phases'],'20-phase plan differs from predecessor')
    result=dict(schema=1,status='passed',build_id=a.build,parent=old['build_id'],host_bytes=nx['host_bytes'],exe_bytes=a.out.stat().st_size,
                host_PE_byte_equal=True,PE_authenticode_certificate_directory=[0,0],software_resource_count=len(nt),unchanged_resource_bytes_checked=len(nt)-2,
                current_rootfs_bytes=nt[m['root_file']]['bytes'],embedded_files_reextracted=len(files),uid_gid_mode_checked=True,
                executing_runtime_build_id=a.build,unknown_runtime_rejected=True,withdrawn_builds_rejected=skipped,dolby_fixture=migration,port_modes=s['files'],
                actual_adapter_phase_count=len(plan),plan=plan,groups=inventory['groups'],resume_compatible_builds=m['resume_compatible_builds'],
                full_rom=False,phone=False)
    write(a.record,jb(result))
def diagnose(a):
    require(os.name=='nt' and not a.out.exists() and not a.cache.exists(),'diagnose needs Windows and new private output/cache directories')
    ix,tt,m,_=package(a.exe);require(ix['build_id']==a.build,'wrong EXE passed to diagnose')
    out=a.record.with_suffix('.stdout.log');err=a.record.with_suffix('.stderr.log')
    with out.open('xb') as of,err.open('xb') as ef:
        p=subprocess.run([str(a.exe),'diagnose','--out',str(a.out),'--cache',str(a.cache),'--cpus','4','--memory-mb','4096'],stdout=of,stderr=ef,creationflags=subprocess.CREATE_NO_WINDOW)
    require(p.returncode==0,'Windows diagnosis failed: '+str(p.returncode))
    j=jsonfile(a.out/'job.json');require(j['action']=='diagnose' and j['runtime_build_id']==a.build and j['status']==j['guest_finished']=='completed' and j['guest_ready'] and not j['errors'] and not j['input_requests'] and not j['imported_bytes'] and not j['config']['base'] and not j['config']['donor'],'guest diagnosis state failed')
    cache=list((a.out/'records/files').glob('*-cache-batch-diagnostic.json'));require(len(cache)==1,'missing embedded runtime diagnostic record')
    cat=jsonfile(cache[0]);require(cat['status']=='passed' and cat['runtime_build_id']==a.build and cat['success'] is True,'guest runner identity diagnosis failed')
    write(a.record,jb(dict(schema=1,status='passed',build_id=a.build,exit_code=p.returncode,host=j['status'],guest=j['guest_finished'],accelerator=j['accelerator'],guest_cache_check=cat['status'],guest_kernel=cat['platform']['kernel_release'],input_bytes=j['imported_bytes'],input_requests=j['input_requests'],full_rom=False,phone=False)))
def updated_guard(buf,pre,build):
    old=buf.decode('utf-8-sig');start="if ($manifest.build_id -ne '"+pre+"') { throw 'Bundled runtime identity differs from "+pre+".' }"
    require(old.count(start)==1,'rebuild script predecessor guard changed')
    return old.replace(start,start.replace(pre,build)).encode('utf-8')
def rawcopy(z,q,info):
    # Central offsets change; local compressed bytes and original central metadata stay intact.
    # This bounded fast path supports plain local ZIP records without trailing data descriptors.
    require(not info.flag_bits & 0x9 and info.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED),'unsupported ZIP member: '+info.filename)
    z.fp.seek(info.header_offset); h=z.fp.read(30);require(len(h)==30 and h[:4]==b'PK\x03\x04','invalid ZIP local header')
    n,e=struct.unpack_from('<HH',h,26);raw=z.fp.read(n+e)
    require(raw[:n].decode('utf-8' if info.flag_bits & 0x800 else 'cp437')==info.filename and struct.unpack_from('<H',h,6)[0]==info.flag_bits and struct.unpack_from('<H',h,8)[0]==info.compress_type,'ZIP local/central header mismatch')
    require(struct.unpack_from('<I',h,14)[0]==info.CRC,'ZIP local/central CRC mismatch')
    entry=copy.copy(info);entry.header_offset=q.fp.tell();q.fp.write(h);q.fp.write(raw);exactcopy(z.fp,q.fp,info.compress_size)
    q.filelist.append(entry);q.NameToInfo[entry.filename]=entry;q.start_dir=q.fp.tell();q._didModify=True
def zip_local_data(z,i):
    z.fp.seek(i.header_offset);h=z.fp.read(30);require(h[:4]==b'PK\x03\x04','invalid ZIP local header in verification')
    n,e=struct.unpack_from('<HH',h,26);z.fp.seek(n+e,1)

def ziname(n,mode):
    info=zipfile.ZipInfo(n,datetime.datetime.now().timetuple()[:6]);info.create_system=3;info.external_attr=(stat.S_IFREG|mode)<<16
    info.compress_type=zipfile.ZIP_DEFLATED
    return info
def put(z,n,v,mode):
    info=ziname(n,mode)
    # Current rootfs already uses zstd. STORE it without CPU-intensive deflate.
    if n.endswith('/rootfs.squashfs'):info.compress_type=zipfile.ZIP_STORED
    with z.open(info,'w',force_zip64=True) as w:
        if isinstance(v,bytes):w.write(v)
        else:
            with v.open('rb') as f:shutil.copyfileobj(f,w,CHUNK)
def archive(a):
    base,tab,old,raw=package(a.exe);new,nt,m,now=package(a.packed)
    require(m['build_id']==a.build and old['build_id']==m['parent_build_id'],'mismatched EXE inputs')
    requested=mapping(a.plan,a.port);rows=jsonfile(a.root.parent/'staged.json')['files']
    require(requested=={n:{k:v[k] for k in ('action','mode')} for n,v in rows.items()},'archive delta differs from staged plan')
    srcroot=a.root;record=jsonfile(a.record);diagnostic=jsonfile(a.diagnosis)
    require(record['status']==diagnostic['status']=='passed' and record['build_id']==diagnostic['build_id']==a.build,'missing current verification')
    require(a.squashfs.stat().st_size==m['squashfs_bytes'] and scan_root(a.squashfs,0,GUEST+'runtime-build-id')==(a.build+'\n').encode(),'bad source ZIP runtime input')
    assert_files(a.squashfs,0,a.root,rootfiles(rows))
    with zipfile.ZipFile(a.zip) as oldz:
        rp,inv=oldcheck(oldz,tab,old,raw);pre=old['build_id']
        updates={z:(srcroot/t, (int(rows[t[len(PORT):]]['zip_mode'],8) if t.startswith(PORT) else stat.S_IMODE(oldz.getinfo(z).external_attr>>16))) for t,(z,mode) in rootfiles(rows).items()}
        for k in rows:require((a.port/k).read_bytes()==(srcroot/PORT/k).read_bytes(),'overlay differs from staged version: '+k)
        updates.update({rp+'manifest.json':(now,0o644),rp+m['root_file']:(a.squashfs,0o644),
            'rebuild-windows.ps1':(updated_guard(oldz.read('rebuild-windows.ps1'),pre,a.build),0o644),
            TOOLS+SOURCE_SCRIPT:(Path(__file__).resolve(),0o755),TOOLS+'changed-port-paths.json':(a.plan,0o644),
            TOOLS+'effective-port-modes.json':(jb(rows),0o644),
            TOOLS+'README.md':(next(p for p in (Path(__file__).with_name('WINDOWS-REBUILD.md'),Path(__file__).with_name('README.md')) if p.is_file()),0o644),
            TOOLS+'test_windows_delivery.py':(Path(__file__).with_name('test_windows_delivery.py'),0o755),
            'verification/windows-current-guest-source-check.json':(a.record,0o644),'verification/windows-current-guest-diagnosis.json':(a.diagnosis,0o644)})
        rd=('''# HyperOS Studio Windows 完整源码与离线重建材料

本包对应 `BUILD`，前驱为 `PARENT`。软件运行根：`RPDIRrootfs.squashfs`。Windows 宿主 PE、QEMU 及其他启动资源沿用前驱；程序从实际 EXE 内部启动的身份和无 ROM 诊断见 `verification/windows-current-guest-diagnosis.json`。旧版本测试与本次测试分开记录；本次没有运行 ROM 移植、输出手机分区或测试手机。

Windows 解压全包后运行 `.\\rebuild-windows.ps1 -Action Check` 校验离线构建输入；`-Action Package` 从 `source/app` 离线编译宿主并用此包中的运行环境重新组装 EXE。如果要从源码重新制作运行根，见 `source/runtime-repairs/windows-source-delta/README.md`。本版不新增签名或完整性豁免；此宿主从前驱沿用，无 Authenticode 证书。离线重编宿主不承诺与发布 PE 逐字节一致。

本次逐文件改动见 `source/runtime-repairs/windows-source-delta/changed-port-paths.json`；对应源文件在 `source/port/`。更新内容已核对实际运行根中的字节、类型、权限和属主。当前 20 阶段计划、执行身份和拒绝未知版本的结果见 `verification/windows-current-guest-source-check.json`。
''').replace('BUILD',a.build,1).replace('PARENT',pre,1).replace('RPDIR',rp,1).encode()
        updates['README.md']=(rd,0o644)
        updates['source/guest/test_dolby_migration.py']=(current_dolby_fixture(oldz,a.build),0o644)
        updates['source/guest/README.md']=(('# Windows appliance worker\n\n当前执行版本：'+a.build+'。实际 EXE 内运行标记、严格执行标识允许列表、与 20 阶段计划已核对。只接受本次软件根报告的身份，跨版本运行必须新建作业。\n\n此目录含随包 worker 源码与独立测试。运行根位于 /opt/op13；测试不属于生产 worker。用 python -B test_dolby_migration.py --guest-source . 检查当前 Windows worker 的迁移与身份约束。验证证据见包根 verification/windows-current-guest-source-check.json 和 verification/windows-current-guest-diagnosis.json。\n').encode(),0o644)
        updates['source/REBUILD.md']=(('当前 Windows 软件构建版本：'+a.build+'。\n\n宿主离线编译和封包：从解出的完整源码根运行 `.\\rebuild-windows.ps1 -Action Package`。\n\n软件根改动/重建、基线和验证边界详见 `runtime-repairs/windows-source-delta/README.md` 及包根 `README.md`。包内历史 source/runtime-build 脚本使用当时电脑的绝对路径；本版更新请用上述相对目录、当前软件根和允许的文件清单。历史修复与 ROM 记录不作为本版整机验收。\n').encode(),0o644)
        measured=lambda v:len(v) if isinstance(v,bytes) else v.stat().st_size
        rowsi={r['path']:r for r in inv['files']}
        for n,(value,mode) in updates.items():rowsi[n]=dict(path=n,bytes=measured(value),mode=mode,uid=0,gid=0,update_provenance=a.build)
        currentkeys=[k for k in inv if k.startswith('current_') or k in ('linux_same_input_output_release','offline_windows_rebuild_scope','full_source_update','version','ui_revision','ota_revision')]
        inv['predecessor_active_records']={k:inv.pop(k) for k in currentkeys}
        inv.update(version=a.build,created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),files=list(rowsi.values()),current_runtime_build_id=a.build,
            file_count_excluding_inventory=len(rowsi),bytes_excluding_inventory=sum(r['bytes'] for r in rowsi.values()),current_runtime_component_files=len(nt),
            current_windows_acceptance=dict(status='local_checks_only',full_rom_completed=False,phone_tested=False,diagnosis=diagnostic,check='verification/windows-current-guest-source-check.json'),
            rom_images_included=False,md5_sha_calculated=False)
        updates[INV]=(jb(inv),0o644)
        with zipfile.ZipFile(a.out,'x',allowZip64=True) as z:
            z.comment=oldz.comment
            for i in oldz.infolist():
                if i.filename in updates:put(z,i.filename,*updates[i.filename])
                else:rawcopy(oldz,z,i)
            for n in sorted(updates.keys()-oldz.NameToInfo.keys()):put(z,n,*updates[n])
        # Check entire directory + all updated entries + each software resource against the final EXE.
        # Ordinary unchanged local records were copied directly without decoding; verify central CRC/size.
        with zipfile.ZipFile(a.out) as z, a.packed.open('rb') as exe:
            oldcheck(z,nt,m,now)
            require(set(z.namelist())==set(oldz.namelist())|updates.keys(),'new ZIP membership mismatch')
            for i in oldz.infolist():
                if i.filename not in updates:
                    newi=z.getinfo(i.filename)
                    require((i.CRC,i.compress_size,i.file_size,i.compress_type,i.external_attr)==(newi.CRC,newi.compress_size,newi.file_size,newi.compress_type,newi.external_attr),'unchanged ZIP member metadata differs: '+i.filename)
                    zip_local_data(oldz,i);zip_local_data(z,newi)
                    require(range_equal(oldz.fp,z.fp,i.compress_size),'unchanged compressed member bytes differ: '+i.filename)
            for n,(val,mode) in updates.items():
                if n.startswith(rp):continue
                expected=val if isinstance(val,bytes) else val.read_bytes()
                require(z.read(n)==expected and (z.getinfo(n).external_attr>>16)&0o777==mode,'changed member/mode mismatch: '+n)
            for name,r in nt.items():
                exe.seek(r['offset'])
                with z.open(rp+name) as f:
                    require(range_equal(exe,f,r['bytes']) and not f.read(1),'ZIP runtime differs from EXE: '+name)
            guards=z.read('rebuild-windows.ps1').decode('utf-8-sig')
            require(guards.count("if ($manifest.build_id -ne '"+a.build+"')")==1,'invalid current rebuild guard')
            report=dict(schema=1,status='passed',build_id=a.build,source_entries=len(z.infolist()),zip_bytes=a.out.stat().st_size,
                        delta_sources=len(rows),exe_resource_contents_equal=len(nt),all_changed_zip_members_verified=len(updates),
                        unchanged_source_members_raw_preserved=len(oldz.infolist())-len(set(oldz.namelist()) & updates.keys()),
                        current_rootfs_and_source_equal=True,full_rom=False,phone=False,full_rust_rebuild=False)
        write(a.archive_record,jb(report))

def contained(a):
    """Rebuild a clean current software SquashFS using the bundle and listed sources; no prior release needed."""
    base=a.bundle.resolve(strict=True);rd=zip_path_from_tree(base);m=jsonfile(rd/'manifest.json');old=ordinary(rd/m['root_file'])
    require(old.name=='rootfs.squashfs' and old.stat().st_size==m['squashfs_bytes'],'invalid bundled SquashFS')
    require(os.geteuid()==0 and not a.root.exists() and not a.out.exists() and a.out.suffix=='.squashfs','Linux root, new native staging and output required')
    require(capture(['stat','-f','-c','%T',a.root.parent]).strip() in (b'ext2/ext3',b'xfs',b'btrfs',b'f2fs'),'staging must use a native filesystem')
    require(a.root.resolve()!=base and not a.root.resolve().is_relative_to(base) and not a.out.resolve().is_relative_to(base),'choose staging/output outside bundled inputs')
    plan=jsonfile(base/TOOLS/'changed-port-paths.json'); require(plan['schema']==1,'invalid bundle delta')
    rows={cleanpath(r['relative']):{'action':r['action'],'mode':r['mode']} for r in plan['files']}
    require(len(rows)==len(plan['files']) and all(v['action'] in ('add','modify') and v['mode'] in ('0644','0755') for v in rows.values()),'invalid declared source map')
    effective=jsonfile(base/TOOLS/'effective-port-modes.json')
    require(rows=={n:{k:v[k] for k in ('action','mode')} for n,v in effective.items()},'effective mode list does not match the declared delta')
    files=rootfiles(effective)
    exec_ok(['unsquashfs','-no-progress','-strict-errors','-processors','4','-d',a.root,old])
    for n,(zpath,mode) in files.items():
        source=ordinary(direct(base,zpath));p=ordinary(direct(a.root,n)); st=p.stat()
        require(source.read_bytes()==p.read_bytes(),'current source drift; create a new guest identity with the delta builder instead: '+zpath)
        require(stat.S_IMODE(st.st_mode)==mode and st.st_uid==st.st_gid==0,'invalid source mode/ownership')
        # Replay the source with the same content and preserve the guest inode timestamp.
        with source.open('rb') as f,p.open('r+b') as out:exactcopy(f,out,st.st_size)
        os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
    require((a.root/(GUEST+'runtime-build-id')).read_bytes()==(m['build_id']+'\n').encode(),'runtime identity mismatch')
    stamp=capture(['unsquashfs','-mkfs-time',old]).decode().strip();require(stamp.isdigit(),'invalid filesystem timestamp')
    exec_ok(['mksquashfs',a.root,a.out,'-noappend','-all-root','-comp','zstd','-Xcompression-level','9','-b','1048576','-processors','4','-mem','512M','-no-progress','-no-exports','-no-recovery','-mkfs-time',stamp])
    assert_files(a.out,0,a.root,files)
    print(json.dumps({'status':'passed','runtime_build_id':m['build_id'],'listed_files_replayed':len(files),'new_squashfs_bytes':a.out.stat().st_size,'identical_compressed_bytes_claimed':False,'rom_inputs':False}))
def zip_path_from_tree(base):
    r=list((base/'runtime').glob('*/manifest.json'));require(len(r)==1,'ambiguous bundled runtime');return r[0].parent
def check_rebuild(a):
    require(os.name=='nt' and not a.out.exists(),'requires Windows and a new scratch directory')
    a.out.mkdir();root=a.out.resolve(strict=True)
    with zipfile.ZipFile(a.zip) as z:
        rp=ziproot(z);m=json.loads(z.read(rp+'manifest.json'));require(m['build_id']==a.build,'wrong source ZIP to validate')
        required=['rebuild-windows.ps1','source/app/Cargo.toml','source/app/Cargo.lock','source/app/.cargo/config.toml','source/app/vendor/egui_glass/Cargo.toml','source/app/vendor/tiny_http/Cargo.toml',
           'offline-build/rust-toolchain/bin/cargo.exe','offline-build/rust-toolchain/bin/rustc.exe','offline-build/rust-toolchain/lib/rustlib/x86_64-pc-windows-gnu/bin/self-contained/x86_64-w64-mingw32-gcc.exe',
           'offline-build/mingw64/bin/dlltool.exe','offline-build/mingw64/bin/as.exe',*[rp+s for s in ('manifest.json','rootfs.squashfs','vmlinuz','initrd.gz','qemu/qemu-system-x86_64.exe')]]
        required+=sorted(i.filename for i in z.infolist() if re.fullmatch(r'offline-build/cargo-vendor/[^/]+/Cargo\.toml',i.filename))
        require(len(required)==len(set(required)),'duplicate required files')
        for name in required:
            dst=direct(root,name);dst.parent.mkdir(parents=True,exist_ok=True)
            with dst.open('xb') as out,z.open(name) as src:shutil.copyfileobj(src,out,CHUNK)
    raw=capture(['powershell.exe','-NoProfile','-NonInteractive','-File',root/'rebuild-windows.ps1','-Action','Check'])
    result=json.loads(raw.decode('utf-8-sig',errors='replace'))
    require(result['required_files_present'] and result['runtime_build_id']==a.build and result['cargo_config_offline'] and result['cargo_config_relative'] and result['vendor_crates']==len(required)-16 and not result['compiler_or_cargo_executed'],'offline rebuild input guard failed')
    write(a.record,jb(dict(schema=1,status='passed',build_id=a.build,script_action='Check',checked_original_members=len(required),rust_or_cargo_run=False,complete_source_extracted=False,current_result=result)))

def rust_pack(a):
    """Use the released Rust Windows packer for the actual EXE."""
    ix,tab,old,raw=package(a.exe);s=jsonfile(a.root.parent/'staged.json')
    require(s['build_id']==a.build and s['parent']==old['build_id'] and not a.out.exists(),'wrong staging/package output')
    root=ordinary(a.squashfs);assert_files(root,0,a.root,rootfiles(s['files']))
    require(scan_root(root,0,GUEST+'runtime-build-id')==(a.build+'\n').encode(),'wrong identity')
    manifest=newmanifest(old,a.build,s['files'],root.stat().st_size,sum(v['bytes'] for k,v in tab.items() if k not in ('manifest.json',old['root_file']))+root.stat().st_size)
    def winpath(p):return capture(['wslpath','-w',p.resolve()]).decode().strip()
    with tempfile.TemporaryDirectory(prefix='rust-runtime-',dir=root.parent) as td:
        runtime=Path(td)
        with a.exe.open('rb') as f:
            for name,v in tab.items():
                dst=direct(runtime,name);dst.parent.mkdir(parents=True,exist_ok=True)
                if name=='manifest.json':write(dst,manifest)
                elif name==old['root_file']:
                    try:os.link(root,dst)
                    except OSError:shutil.copyfile(root,dst)
                else:
                    f.seek(v['offset'])
                    with dst.open('xb') as w:exactcopy(f,w,v['bytes'])
        p=exec_ok([a.exe,'package','--source',winpath(runtime),'--output',winpath(a.out)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        if p.stdout:sys.stdout.buffer.write(p.stdout)
        if p.stderr:sys.stderr.buffer.write(p.stderr)
    nx,nt,m,now=package(a.out);require(nx['build_id']==a.build and now==manifest and a.out.stat().st_size<2**32,'Rust package identity/size mismatch')
    write(a.root.parent/'manifest.json',manifest)

def parse_args():
    p=argparse.ArgumentParser(description=__doc__);sp=p.add_subparsers(dest='action',required=True)
    for name,fn,opts in [('prep',prep,'exe zip parent root'),('stage',stage,'exe zip root plan port build'),('squash',squash,'root build out'),('pack',rust_pack,'exe squashfs root build out'),
                         ('verify-exe',verify_exe,'exe zip out root squashfs build record'),('diagnose',diagnose,'exe build out cache record'),
                         ('archive',archive,'exe zip packed build root port plan squashfs diagnosis record archive_record out'),
                         ('rebuild-contained-root',contained,'bundle root out'),('check-rebuild',check_rebuild,'zip build out record')]:
        q=sp.add_parser(name)
        for k in opts.split():q.add_argument('--'+k.replace('_','-'),required=True,type=(str if k in ('parent','build') else Path))
        q.set_defaults(fn=fn)
    return p.parse_args()
if __name__=='__main__':
    a=parse_args();a.fn(a)

