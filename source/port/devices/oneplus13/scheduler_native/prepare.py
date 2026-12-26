"""Prepare current-input archive patches and the native install manifest."""
from pathlib import Path, PurePosixPath
import argparse, concurrent.futures, json, os, re, shutil, subprocess, sys, tempfile, xml.etree.ElementTree as ET
from enable_power_mode import patch as power_feature

HERE=Path(__file__).resolve().parent
CARRIERS={'securitycenter':'product/priv-app/MIUISecurityCenter/MIUISecurityCenter.apk',
          'miui-services':'system_ext/framework/miui-services.jar'}

def run(argv,log):
    cmd=[(a.as_posix() if isinstance(a,Path) else str(a)) for a in argv] if argv and argv[0]=='bash' else list(map(str,argv))
    with log.open('w',encoding='utf-8') as out:
        result=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT,
                              env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'))
    if result.returncode:raise RuntimeError(f'{log.name}: '+log.read_text(encoding='utf-8',errors='replace')[-2000:])

def member(root,relative):
    root=Path(root).resolve(strict=True)
    rel=PurePosixPath(relative)
    if not relative or rel.is_absolute() or str(rel)!=relative or '..' in rel.parts:
        raise ValueError('Unsafe project path: '+str(relative))
    f=root
    for part in rel.parts:
        f/=part
        if f.is_symlink():raise ValueError('Symlink project path: '+str(f))
        if f!=root/rel and f.exists() and not f.is_dir():
            raise ValueError('Non-directory project ancestor: '+str(f))
    if not f.resolve().is_relative_to(root):raise ValueError('Path leaves project: '+str(f))
    return f

def prepare(project,port,record,feature):
    project=project.resolve(strict=True);record.mkdir(parents=True,exist_ok=True)
    payload=[];deleted=[];warnings=[];archives=[]
    def add(source,relative,mode='0644',context='system_file'):
        if not source.is_file() or source.is_symlink():raise ValueError('Missing regular input: '+str(source))
        member(project,relative)
        target=member(project,relative)
        if target.exists() and not target.is_file():raise ValueError('Payload target is not regular: '+relative)
        payload.append((source.as_posix(),relative,mode,context))
    # Existing native services are preserved; avoid a second provider owner.
    for part in ('vendor','odm','system_ext'):
        for rc in (project/part/'etc/init').glob('*.rc'):
            if not rc.is_file():continue
            if rc.name in ('vendor.op13-scheduler.rc','op13-scheduler.rc'):continue
            if 'interface aidl vendor.xiaomi.hardware.uniperf.IUniperf/default' in rc.read_text(encoding='utf-8'):
                raise ValueError('Existing UniPerf init owner requires explicit migration: '+str(rc))
    for rel in ['vendor/lib64/libqti-perfd-client.so']:
        if not member(project,rel).is_file():raise ValueError('Original backend dependency missing: '+rel)
    for name in ['liboplus-uah-client.so','vendor.oplus.hardware.urcc-V1-ndk.so']:
        rel='system_ext/lib64/'+name
        if not member(project,rel).is_file():add(HERE/'sources'/name,rel,context='system_lib_file')
    # Ask the existing bundle generator to expose missing original policy
    # dependencies before changing any project file. It does not merge policy.
    run([sys.executable,HERE/'policy/generate.py','--project',project,'--output',record/'scheduler-native.cil'],record/'policy-generate.log')
    for f in sorted((HERE/'prebuilt').rglob('*')):
        if not f.is_file():continue
        rel=f.relative_to(HERE/'prebuilt').as_posix()
        mode='0755' if '/bin/' in rel else '0644'
        context='hal_uniperf_default_exec' if rel=='vendor/bin/scheduler-uniperf-r1' else 'op13_scheduler_mode_exec' if '/bin/' in rel else 'vendor_configs_file' if rel.startswith('vendor/') else 'system_file'
        add(f,rel,mode,context)
    add(HERE/'sources/FrameworksUtilsSysService.apk','system_ext/priv-app/FrameworksUtilsSysService/FrameworksUtilsSysService.apk')
    add(HERE/'config/privapp-permissions-op13-qesdsys.xml','system_ext/etc/permissions/privapp-permissions-op13-qesdsys.xml')
    add(HERE/'config/op13-scheduler-properties.rc','system_ext/etc/init/op13-scheduler-properties.rc')
    # Preserve an already declared original QESD framework manifest.
    manifests=[]
    for part in ('system/system','system_ext','product','vendor','odm'):
        for f in (project/part/'etc/vintf').rglob('*.xml'):
            if not f.is_file():continue
            if 'vendor.qti.qesdsys' not in f.read_text(encoding='utf-8'):continue
            root=ET.parse(f).getroot()
            if root.tag=='manifest' and any(h.findtext('name')=='vendor.qti.qesdsys' for h in root.findall('hal')):manifests.append(f.relative_to(project).as_posix())
    if not manifests:add(HERE/'config/vendor.qti.qesdsys.service.xml','system_ext/etc/vintf/manifest/vendor.qti.qesdsys.service.xml')
    def _prepare_carrier(item):
        kind,relative=item
        source=member(project,relative)
        if not source.exists():return ('missing',kind,relative,None,None,[])
        if source.is_symlink():raise ValueError('Current archive must be a regular file: '+str(source))
        # A fresh transaction uses the current project input, never an old DEX.
        work=Path(tempfile.mkdtemp(prefix=kind+'-',dir=record));session=work/'session';session.mkdir()
        candidate=work/source.name;shutil.copyfile(source,candidate)
        open_cmd=['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" "$4"',
                  'scheduler-open',port,session,candidate,'apk' if kind=='securitycenter' else 'jar']
        decoded=session/'decoded'
        if kind=='securitycenter':
            # The upstream code-only open uses -r. Manifest version/provider
            # edits require the current archive's actual resource decode too.
            # Overlap both read-only decodes of candidate in parallel.
            res=work/'resources'
            res_cmd=['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_resolve_apktool\n"${APK_PATCHER_APKTOOL_COMMAND[@]}" d -f -s -o "$2" "$3"',
                     'scheduler-resources',port,res,candidate]
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as subpool:
                f_open=subpool.submit(run,open_cmd,work/'decode.log')
                f_res=subpool.submit(run,res_cmd,work/'decode-resources.log')
                f_open.result();f_res.result()
            for name in ['AndroidManifest.xml','apktool.yml']:shutil.copyfile(res/name,decoded/name)
            shutil.copytree(res/'res',decoded/'res',dirs_exist_ok=True)
            for name in ['resources.arsc','unknown/res']:
                f=decoded/name
                if f.is_dir():shutil.rmtree(f)
                elif f.exists():f.unlink()
        else:
            run(open_cmd,work/'decode.log')
        patch_cmd=[sys.executable,HERE/'patches/patch_decoded.py','--kind',kind,'--decoded',decoded,
                   '--session',session,'--record',work/'patch.json']
        if kind=='securitycenter':patch_cmd.append('--require-gamebooster-brightness')
        run(patch_cmd,work/'patch.log')
        report=json.loads((work/'patch.json').read_text(encoding='utf-8'))
        patched_candidate=None
        if report['status']=='patched':
            if kind=='securitycenter':
                # aapt2 needs the private-resource qualifier in this decoded
                # compiler input; original resources.arsc stays in the APK.
                run([sys.executable,HERE/'patches/resource_compile.py','--decoded',decoded,
                     '--record',work/'resource-compile.json'],work/'resource-compile.log')
            run(['bash',port/'tools/apk_patcher.sh','finalize',session],work/'finalize.log')
            patched_candidate=candidate
        archive_entry={'kind':kind,'input':str(source),'work':str(work),'status':report['status'],
                       'entries':report['required_entries'],'new_signature':False}
        # A native image removes precisely the companions hidden by r8.
        paths=[source.with_name(source.name+s) for s in ['.fsv_meta','.prof','.prof.fsv_meta']]
        for arch in ('arm','arm64'):
            paths.extend((source.parent/'oat'/arch).glob(source.stem+'.*'))
        carrier_deleted=[f.relative_to(project).as_posix() for f in paths if f.is_file() or f.is_symlink()]
        return ('ok',kind,relative,patched_candidate,archive_entry,carrier_deleted)
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(2,len(CARRIERS))) as pool:
        carrier_results=list(pool.map(_prepare_carrier,CARRIERS.items()))
    for status_tag,kind,relative,patched_candidate,archive_entry,carrier_deleted in carrier_results:
        if status_tag=='missing':
            warnings.append('Missing current carrier; skipped '+relative);continue
        if patched_candidate is not None:
            add(patched_candidate,relative)
        archives.append(archive_entry)
        deleted.extend(carrier_deleted)
    if feature:
        source=Path(feature)
        if not source.is_absolute():source=project/source
        source=member(project,source.relative_to(project).as_posix())
        if source.is_file():
            before=source.read_bytes()
            data,status=power_feature(before)
            if data!=before:
                f=record/'device-feature-current.xml';f.write_bytes(data);add(f,source.relative_to(project).as_posix())
        else:status='missing device feature file; skipped';warnings.append(status)
    else:status='no source device feature path; skipped';warnings.append(status)
    feature_report={'input':source.relative_to(project).as_posix() if feature else None,'status':status}
    new_directories=set()
    for _,relative,_,_ in payload:
        directory=member(project,relative).parent
        while directory!=project:
            if not directory.exists():new_directories.add(directory.relative_to(project).as_posix())
            directory=directory.parent
    (record/'new-directories.txt').write_text('\n'.join(sorted(new_directories))+'\n',encoding='utf-8')
    with (record/'payload.tsv').open('w',encoding='utf-8',newline='\n') as f:
        for row in payload:f.write('\t'.join(row)+'\n')
    (record/'remove.txt').write_text('\n'.join(sorted(set(deleted)))+'\n',encoding='utf-8')
    (record/'prepare.json').write_text(json.dumps({'payload':payload,'remove':sorted(set(deleted)),
        'archives':archives,'feature':feature_report,'qesd_existing_manifests':manifests,'warnings':warnings,
        'policy':'generator only; existing framework merger and Maga stage required'},indent=2),encoding='utf-8')
    for warning in warnings:print('Warning: '+warning)
    print('Prepared native scheduler payload and current-input patches')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--project',type=Path,required=True)
    p.add_argument('--port',type=Path,required=True);p.add_argument('--record',type=Path,required=True)
    p.add_argument('--feature',default='');a=p.parse_args()
    try:prepare(a.project,a.port,a.record,a.feature)
    except (ValueError,RuntimeError,OSError,ET.ParseError) as e:p.exit(1,str(e)+'\n')
if __name__=='__main__':main()
