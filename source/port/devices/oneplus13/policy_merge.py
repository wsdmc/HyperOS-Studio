"""Run original Maga; clean successful workspaces and retain failed diagnostics."""
from pathlib import Path
from contextlib import contextmanager
import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import sys
from policy_state import collect_policy_identity, invalidate_policy_record, write_policy_state, require_compiled_variants
from source_inputs import prepare_xiaomi_runtime, configure_environment

HERE=Path(__file__).resolve().parent
DEVICE=HERE
PORT=HERE.parents[1]
LAYOUT=('system/system/etc/selinux','system_ext/etc/selinux','product/etc/selinux','vendor/etc/selinux','odm/etc/selinux')


def policy_heap(raw):
    """Accept one heap size, never additional JVM options (512 MiB to 16 GiB)."""
    match=re.fullmatch(r'([1-9][0-9]{0,4})([mMgG])',raw)
    if not match:
        raise ValueError('OP13_POLICY_HEAP must be a size such as 2g or 2048m')
    amount=int(match.group(1));unit=match.group(2).lower()
    mib=amount*(1024 if unit=='g' else 1)
    if not 512<=mib<=16384:
        raise ValueError('OP13_POLICY_HEAP must be between 512m and 16g')
    return str(amount)+unit


def java_environment():
    # Java's native filename encoding follows locale, including -D path values.
    env=os.environ.copy();env['LC_ALL']='C.UTF-8'
    return env


def resolve_json_jar():
    rt=os.environ.get('OP13_RUNTIME_ROOT')
    candidates=[]
    if rt:candidates.append(Path(rt)/'tools/java/com.android.json.jar')
    candidates.extend((PORT/'host_tools/java/com.android.json.jar',Path('/usr/share/java/com.android.json.jar')))
    for cand in candidates:
        if cand.is_file():return cand
    return Path('/usr/share/java/com.android.json.jar')


def resolve_native_policy_tools():
    rt=Path(os.environ['OP13_RUNTIME_ROOT']) if os.environ.get('OP13_RUNTIME_ROOT') else None
    secilc=shutil.which('secilc')
    if not secilc and rt and (rt/'tools/bin/secilc.exe').is_file():
        secilc=str(rt/'tools/bin/secilc.exe')
    policytool=shutil.which('policytool')
    if not policytool and rt and (rt/'tools/bin/policytool.exe').is_file():
        policytool=str(rt/'tools/bin/policytool.exe')
    if not secilc or not policytool:
        raise RuntimeError('Missing native secilc or policytool in Windows runtime')
    return secilc,policytool


def resolve_project_metadata_paths(project,parts=('system','system_ext','product','vendor','odm')):
    dna=project/'DNA_config'
    normal=project/'config'
    if dna.is_dir() and not dna.is_symlink():
        cfg,ctx_t,fsc_t=dna,'{part}_contexts.txt','{part}_fsconfig.txt'
    elif normal.is_dir() and not normal.is_symlink():
        cfg,ctx_t,fsc_t=normal,'{part}_file_contexts','{part}_fs_config'
    else:
        raise RuntimeError('Policy metadata profile missing DNA_config or config in '+str(project))
    cfg=cfg.resolve(strict=True)
    result={}
    for part in parts:
        result[(part,'contexts')]=cfg/ctx_t.format(part=part)
        result[(part,'fsconfig')]=cfg/fsc_t.format(part=part)
    return result


def host_worker_command(host,job,target,source,heap,*,secilc_bin=None,policytool_bin=None):
    """Bind one JVM to this job's exact canonical target and source roots."""
    target=target.resolve(strict=True);source=source.resolve(strict=True)
    cmd=['java','-Dfile.encoding=UTF-8','-Xmx'+policy_heap(heap),
         '-Dop13.policy.target='+str(target),'-Dop13.policy.source='+str(source)]
    if secilc_bin:cmd.append('-Dop13.policy.secilc='+str(secilc_bin))
    if policytool_bin:cmd.append('-Dop13.policy.policytool='+str(policytool_bin))
    cmd+=['-cp',str(host/'classes')+os.pathsep+str(resolve_json_jar()),
          'dev.rompolicy.merge.HostWorker',str(job),str(host/'bin'),'merge']
    return cmd

@contextmanager
def maga_workspace(parent,record):
    """Keep the original failed workspace; remove only successful temporary work."""
    parent=Path(parent);record=Path(record)
    root=parent.resolve(strict=True)
    if not parent.is_absolute() or parent!=root or not root.is_dir():
        raise ValueError('Maga workspace parent must be a canonical absolute directory')
    path=Path(tempfile.mkdtemp(prefix='op13-maga-',dir=root))
    cleanup_started=False
    try:
        yield path
        if path.is_symlink() or path.resolve(strict=True).parent!=root:
            raise ValueError('Maga workspace changed during execution')
        cleanup_started=True
        if os.name=='nt':
            def _rm_ro(func,fpath,_exc):
                try:os.chmod(fpath,0o666)
                except OSError:pass
                func(fpath)
            shutil.rmtree(path,onerror=_rm_ro)
        else:
            shutil.rmtree(path)
    except BaseException as exc:
        report=record/'policy-failed-workspace.json'
        state={'workspace':str(path),'candidate':str(path/'target'),
               'job_reports':str(path),'stage_logs':str(record),
               'failure_type':type(exc).__name__,'failure':str(exc),
               'cleanup_started':cleanup_started,'cleanup_may_be_partial':cleanup_started,
               'at':time.strftime('%Y-%m-%dT%H:%M:%S%z')}
        try:
            record.mkdir(parents=True,exist_ok=True)
            report.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        except BaseException:
            # Diagnostics must never hide the merge failure or a Ctrl-C.
            pass
        try:
            status='Maga cleanup failed; remaining workspace may be partial at ' if cleanup_started else 'Maga failed; workspace retained at '
            print(status+str(path)+
                  '; candidate: '+str(path/'target')+'; stage logs: '+str(record)+
                  '; workspace report: '+str(report),file=sys.stderr,flush=True)
        except BaseException:
            pass
        raise


_CIL_SCAN_RE=re.compile(r';[^\n]*|"(?:\\[\s\S]|[^"\\])*"?|[()]')
_DONTAUDIT_HEAD_RE=re.compile(r'\(\s*dontauditx?(?=\s|\))')


def remove_dontaudit(text):
    """Remove balanced CIL audit expressions, including multiline rules."""
    removed=[];spans=[];stack=[]
    for match in _CIL_SCAN_RE.finditer(text):
        tok=match.group(0);c=tok[0]
        if c==';':continue
        if c=='"':
            if len(tok)<2 or tok[-1]!='"':raise RuntimeError('Unbalanced CIL input')
            continue
        if c=='(':
            stack.append(match.start())
        else:
            if not stack:raise RuntimeError('Unbalanced CIL expression')
            start=stack.pop();end=match.end()
            if _DONTAUDIT_HEAD_RE.match(text,start,end):
                spans.append((start,end));removed.append(text[start:end])
    if stack:raise RuntimeError('Unbalanced CIL input')
    if not spans:return text,removed
    merged_spans=[]
    for start,end in sorted(spans):
        if merged_spans and start<merged_spans[-1][1]:
            if end>merged_spans[-1][1]:merged_spans[-1]=(merged_spans[-1][0],end)
        else:
            merged_spans.append((start,end))
    chunks=[];pos=0
    for start,end in merged_spans:
        chunks.append(text[pos:start]);pos=end
    chunks.append(text[pos:])
    return ''.join(chunks),removed

def sync_metadata(project,target,temporary,changed,deleted):
    """Use the upstream metadata merge, including system's inner image path."""
    tool=PORT/'tools/partition_metadata.py'
    paths=resolve_project_metadata_paths(project)
    def path(part,kind):return paths[(part,kind)]
    for part,rel in zip(('system','system_ext','product','vendor','odm'),LAYOUT):
        # Translate only on-partition paths, not /data, /dev or another partition.
        source=target/rel/('plat_file_contexts' if part=='system' else part+'_file_contexts')
        if source.is_file():
            rows=[]
            for line in source.read_text().splitlines():
                fields=line.split()
                if not fields or fields[0].startswith('#'):continue
                key=fields[0]
                if part=='system':
                    if key=='/system' or key.startswith('/system/') or key.startswith('/system('):
                        fields[0]='/system/system'+key[len('/system'):]
                    else:continue
                elif not (key=='/'+part or key.startswith('/'+part+'/') or key.startswith('/'+part+'(')):continue
                rows.append(' '.join(fields))
            if rows:
                patch=temporary/(part+'-contexts.patch');patch.write_text('\n'.join(rows)+'\n')
                subprocess.run([sys.executable,str(tool),'merge','--kind','contexts','--patch',str(patch),'--target',str(path(part,'contexts'))],check=True)
        # New policy/context files also need explicit inode metadata.
        rows=[]
        for item in changed:
            if item.startswith(part+'/'):
                rows.append(item+' 0 0 0644')
        if rows:
            patch=temporary/(part+'-fsconfig.patch');patch.write_text('\n'.join(rows)+'\n')
            subprocess.run([sys.executable,str(tool),'merge','--kind','fsconfig','--patch',str(patch),'--target',str(path(part,'fsconfig'))],check=True)
    for item in deleted:
        part,relative=item.split('/',1)
        port_arg=PORT.as_posix() if os.name=='nt' else str(PORT)
        proj_arg=project.as_posix() if os.name=='nt' else str(project)
        subprocess.run(['bash','-c','set -euo pipefail\nsource "$1/tools/tools.sh"\ninit_port_env "$2"\nremove_path_if_exists "$2/$3"\nremove_part_metadata_prefix "$4" "$5"','op13',port_arg,proj_arg,item,part,relative],check=True)

def merge_stages(source_root, delta, *, include_references, camera_installed, native_policy, xiaomi_source=None):
    """Install current native declarations before any reference label validation."""
    stages = []
    if include_references:
        stages = [('01-xiaomi-release', xiaomi_source if xiaomi_source is not None else source_root/'xiaomi-release', None),
                  ('02-c16-hyperos4', source_root/'c16-hyperos4', None),
                  ('03-dna-origin', source_root/'dna-origin', None),
                  ('04-camera-rule', delta, DEVICE/'sources/rules/camera.rule'),
                  ('05-companion-rule', delta, DEVICE/'sources/rules/companion-without-ksu.rule')]
    elif camera_installed:
        stages = [('04-camera-rule', delta, DEVICE/'sources/rules/camera.rule')]
    # Native installs its real contexts before final policy. The first Maga
    # reference pass validates those contexts, so its types/rules must exist
    # first. Reuse the complete source and original merger; do not invent types
    # or remove labels. Keep the final delta replay after references.
    if stages and native_policy:
        stages.insert(0, ('00-current-native', delta, None))
    stages.append(('06-runtime-delta', delta, None))
    return stages


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',type=Path,required=True)
    parser.add_argument('--record',type=Path,required=True)
    parser.add_argument('--runtime-record',type=Path,required=True)
    parser.add_argument('--include-reference-sources',action='store_true')
    parser.add_argument('--native-policy',type=Path)
    args=parser.parse_args();args.project=args.project.resolve(strict=True);args.record=args.record.absolute()
    try:heap=policy_heap(os.environ.get('OP13_POLICY_HEAP','5g'))
    except ValueError as exc:parser.error(str(exc))
    configure_environment(os.environ,args.project,args.record)
    invalidate_policy_record(args.record/'policy-installed.json',args.project,'Policy merge started; previous success is no longer current')
    original_identity=collect_policy_identity(args.project)
    tools=DEVICE/'policy_tools';source_root=DEVICE/'sources/policy'
    with maga_workspace(args.project.parent,args.record) as temp:
        temp=Path(temp);host=temp/'host';target=temp/'target'
        shutil.copytree(tools,host)
        current_xiaomi=os.environ.get('OP13_XIAOMI_ROOT')
        native_secilc=native_policytool=None
        if os.name=='nt':
            native_secilc,native_policytool=resolve_native_policy_tools()
            if current_xiaomi:
                (args.record/'current-xiaomi-compiler.json').write_text(
                    json.dumps({'mode':'windows-native','secilc':native_secilc,'policytool':native_policytool},indent=2)+'\n',
                    encoding='utf-8')
        elif current_xiaomi:
            compiler_inputs=prepare_xiaomi_runtime(current_xiaomi,host/'xiaomi-runtime')
            (args.record/'current-xiaomi-compiler.json').write_text(json.dumps(compiler_inputs,indent=2)+'\n')
        originals=set()
        for rel in LAYOUT:
            shutil.copytree(args.project/rel,target/rel)
            originals.update(p.relative_to(args.project).as_posix() for p in (args.project/rel).rglob('*') if p.is_file())
        # Relocate only the documented host paths. Rule parsing/merging stays original.
        host_posix=host.as_posix()
        for path in (host/'src').rglob('*.java'):
            text=path.read_text(encoding='utf-8')
            text=text.replace('/root/oneplus13-hyperos4-work/maga-upstream-host',host_posix)
            path.write_text(text,encoding='utf-8')
        (host/'classes').mkdir(exist_ok=True)
        cmd=['javac','-encoding','UTF-8','-cp',str(resolve_json_jar()),'-d',str(host/'classes')]+list(map(str,(host/'src').rglob('*.java')))
        subprocess.run(cmd,check=True,env=java_environment())
        if os.name=='nt':
            wrapper=Path(native_secilc)
        else:
            wrapper=host/'bin/libsecilc.so'
            wrapper.write_text('#!/usr/bin/env bash\nset -euo pipefail\nruntime="'+str(host/'xiaomi-runtime')+'"\nexec /usr/bin/qemu-aarch64 -L "$runtime" -E LD_LIBRARY_PATH="$runtime/system/lib64/bootstrap" "$runtime/system/bin/secilc" "$@"\n');wrapper.chmod(0o755)
        delta=temp/'runtime-source';(delta/'vendor/etc/selinux').mkdir(parents=True)
        if (args.runtime_record/'runtime-policy.cil').is_file():
            shutil.copyfile(args.runtime_record/'runtime-policy.cil',delta/'vendor/etc/selinux/vendor_sepolicy.cil')
        else:
            assets=DEVICE/'runtime_repairs/assets'
            (delta/'vendor/etc/selinux/vendor_sepolicy.cil').write_text((assets/'kernel-ready-property.cil').read_text()+'\n'+(assets/'qguard-runtime-linker.cil').read_text()+'\n(typepermissive qsguard)\n')
        if args.native_policy:
            native=args.native_policy.resolve(strict=True).read_text()
            cil=delta/'vendor/etc/selinux/vendor_sepolicy.cil'
            cil.write_text(cil.read_text()+'\n'+native)
        shutil.copyfile(args.project/'vendor/etc/selinux/plat_sepolicy_vers.txt',delta/'vendor/etc/selinux/plat_sepolicy_vers.txt')
        context_source=args.runtime_record/'runtime-property-contexts.txt'
        if not context_source.is_file():context_source=DEVICE/'runtime_repairs/assets/kernel-ready-property-contexts.txt'
        shutil.copyfile(context_source,delta/'vendor/etc/selinux/vendor_property_contexts')
        stages=merge_stages(source_root, delta, include_references=args.include_reference_sources,
                            camera_installed=(args.project/'system/system/etc/init/camera-c17.rc').is_file(),
                            native_policy=bool(args.native_policy),
                            xiaomi_source=Path(current_xiaomi) if current_xiaomi else None)
        records=[];all_validation={}
        target=target.resolve(strict=True)
        initial_target=None
        if len(stages)>1:
            initial_target=temp/'initial-target'
            shutil.copytree(target,initial_target)
        def _execute_stages(*,allow_defer):
            nonlocal records,all_validation,target
            stage_records=[];final_validation={}
            for stage_idx,(name,source,extra) in enumerate(stages):
                source=source.resolve(strict=True)
                job=temp/name
                if job.exists():shutil.rmtree(job)
                job.mkdir()
                is_final_stage=(stage_idx==len(stages)-1)
                defer=allow_defer and (not is_final_stage)
                request={'target':str(target),'source':str(source),'live':False,'permissive':True,'hardware':True,'format':'auto','write_scope':'all','repair_debug':True,'validate_only':False,'policy_version':'33','ephemeral_workspace':True,'skip_roundtrip':not is_final_stage,'defer_compile':defer}
                if extra:request['extra']=str(extra)
                (job/'request.json').write_text(json.dumps(request))
                cmd=host_worker_command(host,job,target,source,heap,secilc_bin=native_secilc,policytool_bin=native_policytool)
                log=args.record/(name+'.log')
                print('Maga source: '+name,flush=True)
                with log.open('w') as f:proc=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,env=java_environment())
                if proc.returncode:raise RuntimeError(name+' failed: '+log.read_text(errors='replace')[-2200:])
                validation=json.loads((job/'validation.json').read_text())
                if not defer:
                    require_compiled_variants(validation,target)
                    final_validation=validation
                for file in ('audit.jsonl','validation.json','summary.json','discovery.json'):
                    if (job/file).is_file():shutil.copyfile(job/file,args.record/(name+'-'+file))
                stage_records.append({'stage':name,'source':str(source),'extra':str(extra) if extra else None,'exit':0,'log':str(log),'validation':validation})
            records=stage_records;all_validation=final_validation
        if len(stages)>1:
            try:
                _execute_stages(allow_defer=True)
            except Exception as exc:
                print('Deferred Maga compile requires per-stage conflict resolution ('+str(exc).splitlines()[0][:180]+'); retrying stage-by-stage...',flush=True)
                shutil.rmtree(target);shutil.copytree(initial_target,target);target=target.resolve(strict=True)
                _execute_stages(allow_defer=False)
            finally:
                if initial_target is not None:shutil.rmtree(initial_target,ignore_errors=True)
        else:
            _execute_stages(allow_defer=False)
        # Source merges can reintroduce path spellings and historical stale
        # executable labels. Reconcile against the actual donor and input inode
        # metadata before compiling or publishing the final candidate.
        reconciler=PORT/'common/fix_vendor_avc/reconcile_file_contexts.py'
        spec=__import__('importlib.util',fromlist=['util']).spec_from_file_location('final_context_reconcile',reconciler)
        context_module=__import__('importlib.util',fromlist=['util']).module_from_spec(spec)
        spec.loader.exec_module(context_module)
        resolved_meta=resolve_project_metadata_paths(args.project.resolve(),('vendor','odm'))
        metadata_paths=[resolved_meta[('vendor','contexts')],resolved_meta[('odm','contexts')]]
        base_root=Path(os.environ.get('SELINUX_CONTEXT_BASE_ROOT',
                                     os.environ.get('OP13_COLOROS_ROOT','/mnt/e/MIO/OnePlus13-ColorOS17')))
        reconciliation=[]
        for relative in LAYOUT:
            for file in (target/relative).glob('*file_contexts'):
                report={'file':file.relative_to(target).as_posix()}
                original=file.read_text(encoding='utf-8')
                fixed=context_module.reconcile_file_context_conflicts(
                    original,args.project.resolve(),base_root,metadata_paths,report)
                if fixed!=original:file.write_text(fixed,encoding='utf-8',newline='\n')
                reconciliation.append(report)
        (args.record/'file-context-reconciliation.json').write_text(
            json.dumps(reconciliation,ensure_ascii=False,indent=2)+'\n')
        if (args.project/'system/system/etc/init/camera-c17.rc').is_file():
            camera_spec=__import__('importlib.util',fromlist=['util']).spec_from_file_location(
                'final_camera_contexts',DEVICE/'camera_c17/install.py')
            camera=__import__('importlib.util',fromlist=['util']).module_from_spec(camera_spec)
            camera_spec.loader.exec_module(camera)
            camera.reconcile_data_contexts(target,PORT,args.record/'camera-data-context-final.json')
            # Verify the post-reference data labels/types through the same
            # provider API consumed by the existing upstream bundle stage.
            command=[sys.executable,str(DEVICE/'camera_c17/generate_policy.py'),
                     '--project',str(target),'--output',str(temp/'camera-post-reference.cil')]
            subprocess.run(command,check=True)
        # Check wallet access symbols after reference merges; policy still compiled by Maga.
        if (args.project/'system/system/etc/cos-wallet-native.json').is_file():
            command=[sys.executable,str(PORT/'features/cos_wallet_native/generate_policy.py'),
                     '--project',str(target),'--output',str(temp/'wallet-post-reference.cil')]
            subprocess.run(command,check=True)
        if (args.project/'vendor/bin/scheduler-uniperf-r1').is_file():
            command=[sys.executable,str(DEVICE/'scheduler_native/policy/generate.py'),
                     '--project',str(target),'--output',str(temp/'scheduler-post-reference.cil')]
            subprocess.run(command,check=True)
        removed=[]
        for file in (target/'vendor/etc/selinux').glob('*.cil'):
            text,rules=remove_dontaudit(file.read_text(encoding='utf-8'))
            removed.extend({'file':file.relative_to(target).as_posix(),'rule':rule} for rule in rules)
            file.write_text(text,encoding='utf-8',newline='\n')
        # Dontaudit removal cannot invalidate symbols; compile final installed inputs explicitly.
        def _compile_final_variant(item):
            variant,row=item
            inputs=[target/path for path in row['inputs']]
            cmd=[str(wrapper),'-m','-M','true','-G','-N','-c','33','-o',str(temp/(variant+'.policy')),'-f',str(temp/(variant+'.contexts'))]+list(map(str,inputs))
            log=args.record/('final-'+variant+'.log')
            with log.open('w') as f:proc=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT)
            if proc.returncode:raise RuntimeError('Final '+variant+' compile failed: '+log.read_text(errors='replace')[-2200:])
            return {'variant':variant,'exit':0,'inputs':row['inputs'],'log':str(log)}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,min(2,len(all_validation)))) as pool:
            final=list(pool.map(_compile_final_variant,all_validation.items()))
        if collect_policy_identity(args.project)!=original_identity:
            raise RuntimeError('Current policy or metadata changed while compiling; refusing to install stale candidate')
        changed=[]
        for rel in LAYOUT:
            for path in (target/rel).rglob('*'):
                if not path.is_file():continue
                dest=args.project/path.relative_to(target);data=path.read_bytes()
                if dest.is_file() and dest.read_bytes()==data:continue
                info=dest.stat() if dest.is_file() else None
                dest.parent.mkdir(parents=True,exist_ok=True)
                fd,name=tempfile.mkstemp(prefix='.op13-policy-',dir=dest.parent)
                with os.fdopen(fd,'wb') as f:f.write(data)
                os.chown(name,info.st_uid if info else 0,info.st_gid if info else 0);os.chmod(name,info.st_mode&0o7777 if info else 0o644);os.replace(name,dest)
                changed.append(dest.relative_to(args.project).as_posix())
        deleted=set(item for item in originals if not (target/item).is_file())
        if any(item.endswith('.cil') for item in changed):
            # Even an already-merged source can change via final dontaudit removal.
            # Never allow a stale binary to bypass the final split CIL inputs.
            for item in originals:
                if Path(item).name in ('precompiled_sepolicy','precompiled_sepolicy_debug'):
                    deleted.add(item)
        deleted=sorted(deleted)
        sync_metadata(args.project,target,temp,[item for item in changed if item not in originals],deleted)
        compiler_desc='Bundled Windows-native secilc' if os.name=='nt' else 'Bundled original Xiaomi secilc via QEMU'
        state={'compiled':True,'project_written':True,'project':str(args.project.resolve()),'compiler':compiler_desc,'merge':'Original Maga semantics, original -G -N; no claim of neverallow checks','stages':records,'final':final,'vendor_dontaudit_removed':removed,'changed_paths':changed,'deleted_cache_paths':deleted,'metadata_synchronized':True,'automatic_backups_created':False,'temporary_maga_snapshots_removed':True,'new_user_app_grants':'No extra user-app grants beyond original Maga merge; audit contains source expansions.','at':time.strftime('%Y-%m-%dT%H:%M:%S%z')}
        state['policy_input_identity']=collect_policy_identity(args.project)
        state['policy_identity_kind']='local_stat_v1; freshness only, no digest'
        write_policy_state(args.record/'policy-installed.json',args.project,state)
        print('Original Maga policy installed; temporary source/target snapshots will be removed.')
if __name__=='__main__':main()
