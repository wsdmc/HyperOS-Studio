#!/usr/bin/env python3
"""Windows software delta builder; the released EXE and complete ZIP are the input authorities.
Stage and verify on native Linux. Build and run the final Rust host with the ZIP's Windows toolchain."""
from __future__ import annotations
import argparse, copy, datetime, json, os, re, shutil, stat, subprocess, sys, tempfile, zipfile
from pathlib import Path
import appliance_format as w
import fixture_bootstrap
AREA='source/runtime-repairs/windows-source-delta/'
OLD='op13-rust-runtime-20261208-zstd-guest-25'
NEW='op13-rust-runtime-20261211-zstd-guest-26'
retired=()
def req(c,m):
    if not c: raise ValueError(m)
def j(p):return json.loads(p.read_bytes().decode('utf-8-sig'))
def jb(x):return (json.dumps(x,ensure_ascii=False,indent=2)+'\n').encode()
def fresh(p,b):w.write(p,b)
def filemode(z,n):return stat.S_IMODE(z.getinfo(n).external_attr>>16)
def rootname(n):
    if n.startswith('source/port/'):return w.PORT+n[len('source/port/'):]
    if n.startswith('source/guest/'):
        v=n[len('source/guest/'):]
        if not (v.startswith('test_') or v.endswith('.md')):return w.GUEST+v
    return None
def config(plan):
    obj=j(plan);req(obj['schema']==1,'expected frozen manifest schema 1');rows=obj['files'];result={}
    for r in rows:
        platform=r.get('platform');req(platform in (None,'linux','windows'),'unexpected platform')
        if platform=='linux':continue
        scope=r['scope'];rel=w.cleanpath(r['relative']);req(scope in ('port','guest','host'),'unknown scope')
        n={'port':'source/port/','guest':'source/guest/','host':'source/app/'}[scope]+rel
        typ={'add':'add','modify':'modify','remove':'delete'}[r['action']];mode=r.get('mode','0644')
        req(n.startswith(('source/port/','source/guest/','source/app/')) and n.casefold() not in {k.casefold() for k in result} and typ in ('add','modify','delete'),'bad delta row '+n)
        req(re.fullmatch('0[0-7]{3}',mode) and int(mode,8)&0o600==0o600,'bad file mode '+n)
        if typ=='delete':
            req(n.startswith(retired),'deletion outside documented removed components: '+n)
        result[n]=dict(action=typ,declared_mode=mode,source=scope+'/'+rel)
    return result
def stagedir(a): return a.workspace/'candidate'
def add_identity(rows,z):
    identity={'source/guest/runtime-build-id':(NEW+'\n').encode(),
              'source/guest/dolby_migration.py':w.idbody(z.read('source/guest/dolby_migration.py'),OLD,NEW),
              'source/guest/test_dolby_migration.py':w.current_dolby_fixture(z,NEW)}
    for n in identity:
        req(n not in rows,'identity is generated once by builder; duplicate '+n);rows[n]={'action':'modify','declared_mode':'0644'}
    return identity
def stage(a):
    req(os.geteuid()==0,'root required');root=stagedir(a);staged=a.workspace/'staged21.json';req(not staged.exists(),'already staged')
    ix,tab,old,raw=w.package(a.exe);prep=j(a.workspace/'prep.json');req(old['build_id']==OLD==prep['build_id'] and str(root.resolve())==prep['root'],'wrong base')
    rows=config(a.plan);ov=a.overlay.resolve(strict=True);specific=a.windows_overlay.resolve(strict=True) if getattr(a,'windows_overlay',None) else (ov/'windows' if (ov/'windows').is_dir() else None)
    candidates={p.relative_to(ov).as_posix() for scope in ('host','guest','port') for p in (ov/scope).rglob('*') if p.is_file() or p.is_symlink()}
    expected={r['source'] for r in rows.values() if r['action']!='delete'}
    allsource={r['scope']+'/'+r['relative'] for r in j(a.plan)['files'] if r['action']!='remove'}
    req(candidates<=allsource,'unlisted frozen source members')
    if specific:
        winfiles={p.relative_to(specific).as_posix() for p in specific.rglob('*') if p.is_file() or p.is_symlink()}
        req(winfiles<=expected,'unlisted Windows override members')
    else:winfiles=set()
    req(expected<=candidates|winfiles,'missing effective Windows input: '+str(expected-(candidates|winfiles)))
    ixroot=tab[old['root_file']]['offset']; pending={};known={};host=a.bundle/'source/app';req(host.is_dir(),'extracted offline build tree required')
    with zipfile.ZipFile(a.zip) as z:
        rp,inv=w.oldcheck(z,tab,old,raw);identity=add_identity(rows,z);prior={i.filename for i in z.infolist()}
        for prefix in retired:
            req({n for n in prior if n.startswith(prefix)}=={n for n,r in rows.items() if n.startswith(prefix) and r['action']=='delete'},'removed ZIP subtree not fully declared: '+prefix)
        for n,r in rows.items():
            typ=r['action'];r['zip_mode']=format(filemode(z,n) if typ!='add' else int(r['declared_mode'],8),'04o')
            req((n in prior)==(typ!='add'),'ZIP action mismatch '+n); rn=rootname(n);r['guest_path']=rn
            isapp=n.startswith('source/app/'); oldb=None
            if typ!='add':oldb=z.read(n)
            if rn:
                target=w.direct(root,rn);req(target.exists()==(typ!='add'),'root action mismatch '+rn)
                if typ!='add':
                    st=target.lstat();req(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==0 and st.st_gid==0 and not os.listxattr(target),'linked/unexpected metadata: '+rn)
                    tb=target.read_bytes()
                    if n!='source/port/common/privacy_cloud_patch/verify_classes.py':
                        req(tb==oldb or tb.replace(b'\r\n',b'\n')==oldb.replace(b'\r\n',b'\n'),'guest/source base diverged: '+n)
                    else:
                        oldb=tb
                r['guest_mode']=format(stat.S_IMODE(target.stat().st_mode) if typ!='add' else int(r['declared_mode'],8),'04o')
            if isapp:
                target=w.direct(a.bundle,n);req(target.exists()==(typ!='add'),'host action mismatch: '+n)
                if typ!='add':req(target.read_bytes()==oldb,'build host does not match ZIP: '+n)
            if typ!='delete':
                v=identity[n] if n in identity else w.ordinary(w.direct(specific if r['source'] in winfiles else ov,r['source'])).read_bytes()
                req(typ=='add' or oldb!=v,'unchanged modify: '+n);pending[n]=v
        # Compare baseline package bodies for ALL touched original worker entries, including removed members.
        members=[r['guest_path'] for r in rows.values() if r['guest_path'] and r['action']!='add']
        with tempfile.TemporaryDirectory(dir=a.workspace) as td:
            p=Path(td)/'pre';w.exec_ok(['unsquashfs','-no-progress','-processors','3','-no-wildcards','-strict-errors','-offset',ixroot,'-d',p,a.exe,*members],stdout=subprocess.DEVNULL)
            for n,r in rows.items():
                if r['guest_path'] and r['action']!='add' and n!='source/port/common/privacy_cloud_patch/verify_classes.py':
                    eb,zb=(p/r['guest_path']).read_bytes(),z.read(n)
                    req(eb==zb or eb.replace(b'\r\n',b'\n')==zb.replace(b'\r\n',b'\n'),'accepted EXE differs from ZIP: '+n)
        before=w.tree_metadata(root)
        targets={r['guest_path'] for r in rows.values() if r['guest_path']}; removed_dirs=set()
        for n,r in rows.items():
            typ=r['action'];rn=r['guest_path']
            if rn:
                if typ=='delete':w.ordinary(w.direct(root,rn)).unlink()
                else:w.install_file(root,rn,pending[n],int(r['guest_mode'],8),typ)
            elif n.startswith('source/app/'):
                q=w.direct(a.bundle,n);req(typ in ('add','modify'),'unexpected host action');q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(pending[n])
            if typ!='delete':
                dst=w.direct(a.workspace/'payload',n);dst.parent.mkdir(parents=True,exist_ok=True);fresh(dst,pending[n])
        for prefix in retired:
            directory=w.direct(root,rootname(prefix.rstrip('/')))
            req(directory.is_dir(),'retired subtree missing unexpectedly')
            subs=sorted([p for p in directory.rglob('*') if p.is_dir() and not p.is_symlink()],key=lambda q:len(q.parts),reverse=True)
            for p in [*subs,directory]:p.rmdir();removed_dirs.add(p.relative_to(root).as_posix())
        after=w.tree_metadata(root)
        newparents={p.as_posix() for x in targets for p in Path(x).parents}
        req(set(before)-set(after)<=targets|removed_dirs and set(after)-set(before)<=targets|newparents,'unexpected removed/added files in guest')
        req(all(after[n]==v for n,v in before.items() if n in after and n not in targets),'unrelated root metadata changed')
    fresh(staged,jb(dict(schema=1,build_id=NEW,parent=OLD,entries=rows,baseline_metadata_entries=len(before),removed_directories=sorted(removed_dirs),scope='software source and runtime only')))
def effective(rows):return {r['guest_path']:(n,int(r['guest_mode'],8)) for n,r in rows.items() if r['guest_path'] and r['action']!='delete'}
def inventory_absent(image,offset,files):
    listing=w.capture(['unsquashfs','-offset',offset,'-ls',image]).decode('utf8').splitlines();names={x[len('squashfs-root/'):] for x in listing if x.startswith('squashfs-root/')}
    req(len(names)>10000,'unexpected appliance listing')
    for n,r in files.items():
        if r['action']=='delete':req(r['guest_path'] not in names,'removed guest file remains: '+n)
    for prefix in retired:
        rn=rootname(prefix.rstrip('/'));req(not any(v==rn or v.startswith(rn+'/') for v in names),'removed guest subtree remains: '+rn)
def runtime(a):
    root=stagedir(a);rr=j(a.workspace/'staged21.json');fs=rr['entries'];sq=a.workspace/'rootfs.squashfs';req(not sq.exists(),'choose a fresh squashfs output');ix,tab,old,raw=w.package(a.exe);req(old['build_id']==OLD and rr['build_id']==NEW,'wrong ID')
    w.exec_ok(['mksquashfs',root,sq,'-noappend','-all-root','-comp','zstd','-Xcompression-level','9','-b','1048576','-processors','4','-mem','512M','-no-progress','-no-exports','-no-recovery'])
    w.assert_files(sq,0,root,effective(fs));inventory_absent(sq,0,fs)
    rrdir=w.zip_path_from_tree(a.bundle)
    with zipfile.ZipFile(a.zip) as z:
        rp,inv=w.oldcheck(z,tab,old,raw);req((rrdir/'manifest.json').read_bytes()==raw,'offline build runtime drift')
    measure=sum(v['bytes'] for k,v in tab.items() if k not in ('manifest.json',old['root_file']))+sq.stat().st_size
    m=json.loads(w.newmanifest(old,NEW,{},sq.stat().st_size,measure))
    m.pop('port_source_delta',None);m['runtime_lineage_note']='Released guest24 -> guest25; no cross-version job resume.'
    m.update(source_delta={'list':AREA+'release-files.json','sources':len(fs),'changes':{k:sum(r['action']==k for r in fs.values()) for k in ('add','modify','delete')}},host_build='rebuild-windows.ps1 -Action Package: current Rust source, bundled Rust/MinGW/Cargo offline',validation={'scope':'Host build, actual Windows guest diagnose, release sources, real ROM component live-patch verification and final embedded runtime'})
    mb=jb(m)
    # This is a private scratch extracted from the released source, not any installed cache.
    shutil.copyfile(sq,rrdir/'rootfs.squashfs'); (rrdir/'manifest.json').write_bytes(mb)
    script=a.bundle/'rebuild-windows.ps1';script.write_bytes(w.updated_guard(script.read_bytes(),OLD,NEW))
    fresh(a.workspace/'manifest21.json',mb)
def verify(a):
    root=stagedir(a); rr=j(a.workspace/'staged21.json');fs=rr['entries'];ix,tab,old,raw=w.package(a.exe);nx,nt,m,mb=w.package(a.packed)
    req(old['build_id']==OLD and m['build_id']==NEW and m['parent_build_id']==OLD and m['resume_compatible_builds']==[] and m['resume_requires_unstarted_stages']==[] and m['resume_requires_unfinished_stages']==[],'wrong migration guard')
    req(list(nt)==list(tab) and j(a.workspace/'manifest21.json')==m,'resource set or manifest drift');host=w.ordinary(a.host);sq=a.workspace/'rootfs.squashfs'
    require_changed=False
    with a.packed.open('rb') as f,host.open('rb') as h,a.exe.open('rb') as p,sq.open('rb') as s:
        req(host.stat().st_size==nx['host_bytes'] and w.range_equal(h,f,nx['host_bytes']),'host was not the actual offline build')
        if host.stat().st_size!=ix['host_bytes']:require_changed=True
        else:h.seek(0);require_changed=not w.range_equal(h,p,ix['host_bytes'])
        if any(n.startswith('source/app/') for n in fs):
            req(require_changed,'Rust host is unchanged from previous release')
        for n,v in nt.items():
            f.seek(v['offset'])
            if n==m['root_file']:req(v['bytes']==sq.stat().st_size and w.range_equal(f,s,v['bytes']),'embedded root mismatch')
            elif n!='manifest.json':
                q=tab[n];p.seek(q['offset']);req(q['bytes']==v['bytes'] and w.range_equal(f,p,v['bytes']),'unrelated resource modified: '+n)
    off=nt[m['root_file']]['offset'];ef=effective(fs);w.assert_files(a.packed,off,root,ef);inventory_absent(a.packed,off,fs)
    preserved_prefixes=['devices/oneplus13/native_ui/clock/','devices/oneplus13/native_ui/settings-client/']
    with zipfile.ZipFile(a.zip) as previous, tempfile.TemporaryDirectory(dir=a.workspace) as preserved:
        keep={w.PORT+n[len('source/port/'):]:n for n in previous.namelist() if n.startswith(tuple('source/port/'+p for p in preserved_prefixes)) or n=='source/port/devices/oneplus13/native_ui/commit.sh'}
        req(all(any(k.startswith(w.PORT+p) for k in keep) for p in preserved_prefixes),'missing required clock/settings reference sources')
        dest=Path(preserved)/'reopened';w.exec_ok(['unsquashfs','-processors','2','-no-progress','-strict-errors','-no-wildcards','-offset',off,'-d',dest,a.packed,*keep],stdout=subprocess.DEVNULL)
        for x,n in keep.items():req(w.ordinary(dest/x).read_bytes()==previous.read(n),'clock/settings source no longer matches released source: '+n)
    with tempfile.TemporaryDirectory(dir=a.workspace) as td:
        dr=Path(td)/'active';opt=dr/w.GUEST;dev=w.PORT+'devices/oneplus13/'
        selected={*ef,*[w.GUEST+x for x in ('guest.py','pipeline_adapter.py','cache_batch_diagnose.py')],*[dev+x for x in ('source_inputs.py','policy_state.py','entry.py','config/log_repairs.json')]}
        w.exec_ok(['unsquashfs','-processors','3','-no-progress','-strict-errors','-no-wildcards','-offset',off,'-d',dr,a.packed,*selected],stdout=subprocess.DEVNULL)
        test=a.workspace/'payload/source/guest/test_dolby_migration.py'
        migr=json.loads(w.capture([sys.executable,'-B',test,'--guest-source',opt]));req(migr['status']=='passed','identity fixture failed')
        chain=json.loads(w.capture([sys.executable,'-B',opt/'pipeline_adapter.py','inventory','--port',dr/w.PORT,'--work',td]))
        req(chain['phases']==m['phases']==old['phases'] and len(chain['phases'])==20,'active ordering mismatch')
    fresh(a.record,jb(dict(status='passed',build_id=NEW,parent=OLD,exe_bytes=a.packed.stat().st_size,actual_compiled_PE_bytes=nx['host_bytes'],compiled_host_equals_embedded_PE=True,old_host_reused=False,other_resources_byte_equal=len(tab)-2,runtime_items=len(nt),squashfs_bytes=sq.stat().st_size,changed_runtime_members_reopened=len(ef),unchanged_clock_settings_commit_compared=len(keep),removed_files_absent=sum(r['action']=='delete' for r in fs.values()),removed_trees_absent=[s.rstrip('/') for s in retired],resume_compatible_builds=m['resume_compatible_builds'],migration=migr,active_phase_count=len(chain['phases']),full_rom=False,phone=False)))
def archive(a):
    ix,tab,m0,raw=w.package(a.exe);nx,nt,m,mb=w.package(a.packed);fs=j(a.workspace/'staged21.json')['entries']
    req(m['build_id']==NEW and m0['build_id']==OLD and m['parent_build_id']==OLD,'archive identity mismatch')
    build=j(a.build_report);test=j(a.test_report);diagnosis=j(a.diagnosis);verified=j(a.result)
    req(build['offline'] is True and build['action']=='Package' and test['action']=='Test' and test['offline'] is True and all(d['exit_code']==0 for d in build['commands']+test['commands']) and all(r['runtime_build_id']==NEW for r in (build,test)),'offline compilation/test gate missing')
    req(verified['status']==diagnosis['status']=='passed' and verified['build_id']==diagnosis['build_id']==NEW and diagnosis['accelerator']=='whpx','wrong operating diagnostics')
    sq=a.workspace/'rootfs.squashfs';root=stagedir(a);zactive=a.bundle/'source/app';updates={};drops={n for n,r in fs.items() if r['action']=='delete'}
    with zipfile.ZipFile(a.zip) as old:
        rp,inv=w.oldcheck(old,tab,m0,raw);names=set(old.namelist())
        for n,r in fs.items():
            if r['action']=='delete':continue
            p=a.workspace/'payload'/n
            if n.startswith('source/app/'):req((a.bundle/n).read_bytes()==p.read_bytes(),'host source in compilation differs: '+n)
            if r['guest_path']:req((root/r['guest_path']).read_bytes()==p.read_bytes(),'source in root differs: '+n)
            updates[n]=(w.ordinary(p),int(r['zip_mode'],8))
        stale={n for n in names if n.startswith(AREA)}
        drops|=stale
        mn='verification/windows-current-guest-source-check.json';dn='verification/windows-current-guest-diagnosis.json'
        readme=f"""# HyperOS Studio Windows 完整源码与离线构建（guest25）
版本 `{NEW}`，上个发布版本为 guest24。本版使用同包离线工具链重编 Rust 宿主与更新后的软件运行根；旧作业不允许跨版本恢复。
本版新增 6 项一加 13 HyperOS 4 运行时与充电修复：（1）Wi-Fi `cnss2` 与全 `remoteproc` 子系统崩溃转 SSR 软恢复防死机（不改动任何 Wi-Fi `.ko`）；（2）开机完成后自动静音 `oplus_chg_v2` `-524` `dmesg` 刷屏；（3）`vendor_modprobe.sh` 幂等屏蔽孤立 `oplus_sys_hans`（`millet` 原封不动）；（4）DexKit 风格动态定位修补 `CneApp.apk` 未注册网络回调解绑崩溃并无损保留原厂签名块；（5）双开微信（`user 999`）通知渠道关闭后重进页面自动重开修复（反射 + 动态语义定位）；（6）纯 `NETLINK_KOBJECT_UEVENT` 事件驱动 0 待机耗电守护进程 `/vendor/bin/op13_shell_tempd`（真实机身温度减 2.0℃ 动态喂入 `/proc/shell-temp` 改善 PPS 快充功率）。同时完整保留 `camera_c17` 动态画幅放行、安全补丁日历自定义日期、`privacy_cloud_patch`、`fix_nci_nfc` 等全部既有能力。完整细节以 `source/port`、`source/app` 与冻结清单为准。

在 Windows NTFS 目录解开完整 ZIP，于包根运行 `.\\rebuild-windows.ps1 -Action Check` 确认工具链与运行根；`-Action Test` 运行 Rust 单元测试；`-Action Package -OutputDirectory D:\\op13-build` 从当前源码用离线 Rust/MinGW 与 Cargo vendor 真实编译宿主并封装 EXE。单独从当前源码重放软件根，以及由上个发布版本生成新交付，见 `source/runtime-repairs/windows-source-delta/README.md`。Rust 重编不承诺逐字节复现。

成品 WHPX、实际嵌入宿主与软件根核对记录在 verification/windows-current-*.json。
"""
        tools_readme=f"""# 当前 Windows 软件根重建
本目录包括 `security_release.py`、其本地模块 `appliance_format.py`、冻结清单 `release-files.json`、各路径的实际属主/模式记录 `effective.json`。
在装有 squashfs-tools 的 Linux 上，以 root 运行 `python3 -B security_release.py replay --bundle /path/to/extracted-source --workspace /fresh/linux/work --out /fresh/rebuilt.squashfs`。workspace 预先建在 ext4 等原生文件系统；不得与源码包重叠。
该命令从当前包内的软件根解出完整工具/系统，从 source/port 与 source/guest 重放本次涉及的工作者文件，检验删除路径和重新生成的软件根。不需前一版、手机或 ROM。改动宿主用主目录离线 Rust 命令。软件根的压缩字节不保证完全复现。

升级构建的工作步骤：先用随包 appliance_format.py 的 prep 子命令和上一版本配对的 EXE/ZIP，得到独立 Linux 工作目录的 candidate。将上一版本源码包的 offline-build、source/app、source/guest、runtime 及 rebuild-windows.ps1 解在 Windows NTFS。使用冻结清单和平台覆盖执行 security_release.py stage；runtime 生成新 squashfs、manifest 与离线 PowerShell guard；在 Windows 跑 Test、Package；用 verify、diagnose、archive 核对并生成完整源码；每个子命令的参数见 --help。正式交付 {NEW} 的证明见包根 verification。历史记录仅说明历史验收。
"""
        updates.update({rp+'manifest.json':(mb,filemode(old,rp+'manifest.json')),rp+'rootfs.squashfs':(sq,filemode(old,rp+'rootfs.squashfs')),
            'README.md':(readme.encode(),0o644),'source/REBUILD.md':(readme.encode(),0o644),
            'source/guest/README.md':((f'# guest25 Windows worker\n\n当前运行身份：{NEW}。软件根 opt/op13 的 worker 与宿主必须报告相同身份。仅允许当前版本作业；本次新增 SSR 防死机、开机后 oplus_chg_v2 -524 静音、oplus_sys_hans 屏蔽、CneApp 动态防崩、双开微信通知防自动重开与 0 待机耗电 op13_shell_tempd (-2.0C) PPS 快充温控守护服务。使用 source/guest 的 test_dolby_migration.py 可离线检查严格身份和迁移约束。\n').encode(),0o644),
            'rebuild-windows.ps1':(a.bundle/'rebuild-windows.ps1',filemode(old,'rebuild-windows.ps1')),AREA+'README.md':(tools_readme.encode(),0o644),
            AREA+'security_release.py':(Path(__file__).resolve(),0o755),AREA+'appliance_format.py':(Path(w.__file__).resolve(),0o644),
            AREA+'windows_checks.py':(Path(__file__).with_name('windows_checks.py'),0o755),
            AREA+'fixture_bootstrap.py':(Path(fixture_bootstrap.__file__).resolve(),0o644),
            AREA+'release-files.json':(a.plan,0o644),AREA+'effective.json':(a.workspace/'staged21.json',0o644),
            mn:(a.result,0o644),dn:(a.diagnosis,0o644),'verification/windows-current-cross-version-resume.json':(a.diagnosis.with_name('cross-version-resume.json'),0o644),
            'verification/windows-current-offline-test.json':(a.test_report,0o644),'verification/windows-current-offline-package.json':(a.build_report,0o644)})
        drops-=updates.keys()
        for local,entry in (('host-rust-suite.json','verification/windows-current-rust-suite.json'),('dolby-fixture.json','verification/windows-current-dolby-fixture.json'),('live-rom-verification.json','verification/guest25-20261208-live-rom-verification.json')):
            proof=a.result.with_name(local);req(j(proof)['status']=='passed','missing '+local);updates[entry]=(proof,0o644)
        idx={r['path']:r for r in inv['files'] if r['path'] not in drops}
        for n,(v,mode) in updates.items():idx[n]=dict(path=n,bytes=len(v) if isinstance(v,bytes) else v.stat().st_size,uid=0,gid=0,mode=mode,update_provenance=NEW)
        hist={k:inv.pop(k) for k in list(inv) if k.startswith('current_') or k=='version'}
        inv['guest24_previous_active_records']=hist
        inv.update(schema=1,version=NEW,current_runtime_build_id=NEW,created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),files=list(idx.values()),file_count_excluding_inventory=len(idx),bytes_excluding_inventory=sum(r['bytes'] for r in idx.values()),current_runtime_component_files=len(nt),current_windows_acceptance={'status':'offline tests, actual compilation and WHPX diagnosis','full_rom_completed':False,'phone_tested':False},rom_images_included=False,md5_sha_calculated=False)
        updates[w.INV]=(jb(inv),0o644)
        with zipfile.ZipFile(a.out,'x',allowZip64=True) as dest:
            dest.comment=old.comment
            for i in old.infolist():
                if i.filename in drops:continue
                if i.filename in updates:w.put(dest,i.filename,*updates[i.filename])
                else:w.rawcopy(old,dest,i)
            for n in sorted(updates.keys()-names):w.put(dest,n,*updates[n])
        with zipfile.ZipFile(a.out) as z,a.packed.open('rb') as ef:
            req(set(z.namelist())==(names-drops)|updates.keys(),'bad source archive membership')
            w.oldcheck(z,nt,m,mb);req(not any(n.startswith(retired) for n in z.namelist()),'retired software paths in final ZIP')
            for n,(v,mode) in updates.items():
                if n==rp+'rootfs.squashfs':continue
                req(z.read(n)==(v if isinstance(v,bytes) else v.read_bytes()) and filemode(z,n)==mode,'written source mismatch: '+n)
            for n in names-drops-updates.keys():
                i=old.getinfo(n);q=z.getinfo(n)
                req((i.CRC,i.file_size,i.compress_size,i.compress_type,i.external_attr)==(q.CRC,q.file_size,q.compress_size,q.compress_type,q.external_attr),'metadata mismatch: '+n)
                w.zip_local_data(old,i);w.zip_local_data(z,q);req(w.range_equal(old.fp,z.fp,i.compress_size),'unchanged source body mismatch: '+n)
            for n,r in nt.items():
                ef.seek(r['offset'])
                with z.open(rp+n) as f:req(w.range_equal(ef,f,r['bytes']) and not f.read(1),'ZIP/EXE runtime differs: '+n)
            # All application files, not just edited GUI/worker code, must be the sources that Cargo saw.
            for i in z.infolist():
                if i.filename.startswith('source/app/'):req(z.read(i)==(a.bundle/i.filename).read_bytes(),'actual Cargo input differs: '+i.filename)
            result=dict(status='passed',build_id=NEW,zip_bytes=a.out.stat().st_size,entries=len(z.infolist()),runtime_resources_equals_exe=len(nt),changed_members_verified=len(updates),unchanged_compressed_members_compared=len(names-drops-updates.keys()),removed_members=len(drops),offline_cargo_test_and_build=True,full_rom=False,phone=False)
        fresh(a.record,jb(result))
def replay(a):
    base=a.bundle.resolve(strict=True);workspace=a.workspace.resolve(strict=True);root=workspace/'candidate';new=a.out.resolve()
    req(not root.exists() and os.geteuid()==0 and new.suffix=='.squashfs' and not new.exists() and not new.is_relative_to(base) and not workspace.is_relative_to(base),'requires new independent Linux native scratch and squashfs outputs')
    req(w.capture(['stat','-f','-c','%T',workspace]).strip() in (b'ext2/ext3',b'xfs',b'btrfs',b'f2fs'),'expected native filesystem')
    rd=w.zip_path_from_tree(base);sq=rd/'rootfs.squashfs';m=j(rd/'manifest.json');fs=j(base/AREA/'effective.json')['entries']
    req(m['build_id']==NEW and sq.stat().st_size==m['squashfs_bytes'],'wrong bundled base')
    w.exec_ok(['unsquashfs','-processors','4','-no-progress','-strict-errors','-d',root,sq])
    for rn,(n,mode) in effective(fs).items():
        f=w.ordinary(w.direct(root,rn)); source=w.ordinary(w.direct(base,n));s=f.stat()
        req(f.read_bytes()==source.read_bytes() and stat.S_IMODE(s.st_mode)==mode and s.st_uid==s.st_gid==0,'current source drift: '+n)
        with source.open('rb') as src,f.open('r+b') as out:w.exactcopy(src,out,s.st_size)
        os.utime(f,ns=(s.st_atime_ns,s.st_mtime_ns))
    stamp=w.capture(['unsquashfs','-mkfs-time',sq]).decode().strip();req(stamp.isdigit(),'bad filesystem time')
    w.exec_ok(['mksquashfs',root,new,'-noappend','-all-root','-comp','zstd','-Xcompression-level','9','-b','1048576','-processors','4','-mem','512M','-no-progress','-no-exports','-no-recovery','-mkfs-time',stamp])
    w.assert_files(new,0,root,effective(fs));inventory_absent(new,0,fs);print(jb({'status':'passed','runtime_build_id':NEW,'files_replayed':len(effective(fs)),'rom':False}).decode())
def main():
    p=argparse.ArgumentParser(description=__doc__);cmd=p.add_subparsers(dest='command',required=True)
    for name,fn,fields in [('stage',stage,'workspace exe zip overlay plan bundle'),('runtime',runtime,'workspace exe zip bundle'),('verify',verify,'workspace exe zip packed host record'),('archive',archive,'workspace exe zip packed plan bundle diagnosis result test_report build_report out record'),('replay',replay,'workspace bundle out')]:
        s=cmd.add_parser(name)
        for f in fields.split():s.add_argument('--'+f.replace('_','-'),required=True,type=Path)
        if name=='stage':s.add_argument('--windows-overlay',type=Path)
        s.set_defaults(fn=fn)
    a=p.parse_args();a.fn(a)
if __name__=='__main__':main()


