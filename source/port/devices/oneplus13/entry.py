"""OnePlus13 mixed-ROM automation. Sources, repairs and IMG packing share one entry."""
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from policy_state import invalidate_policy_record
from source_inputs import configure_environment, read_selection, record_directory

HERE=Path(__file__).resolve().parent
PORT=HERE.parents[1]
RETIRED={'features/fix_oplus_fingerprint_protocol','common/fix_settings_haptic','features/fix_linear_haptic','features/fix_oplus_lhdc'}
GROUPS={
 'base':['common/merge_mi_ext','common/fix_pangu','common/fuck_oplus_hybridzram','common/disable_mi_vulkan','common/disable_odm_imports','common/fix_sn','common/fix_launcher','common/fix_device_identity'],
 'display':['common/coloros_display','common/fix_boot_refresh_rate','devices/oneplus13/fix_refresh_rate_switch','features/fix_oplus_ltpo'],
 'display-stack':['features/oplus_displayfeature_bridge'],
 'services':['common/fix_mi_account','common/fix_face_unlock','features/fix_nci_nfc','common/fix_wechat_safe_mode','common/fix_modem_xts','features/fuck_audio_appname','features/enable_linear_motor_only'],
 'usb':['common/fix_mtp','common/fix_mi_mtp_kill_self'],
 'runtime':['common/qcrilmsgtunnel','features/enable_linear_motor_only','devices/oneplus13/runtime_repairs','common/fix_cne_datacall','devices/oneplus13/ssr_shell_temp'],
 'tango':['features/oplus_tango_bridge'],
 'scheduler':['devices/oneplus13/scheduler_native'],
 'voice':['devices/oneplus13/voice_wakeup'],
 'camera':['devices/oneplus13/camera_c17'],
 'xiaomi-camera':['devices/oneplus13/xiaomi_camera'],
 'dolby':['features/dolby_native'],
 'wallet':['features/cos_wallet_native'],
 'privacy':['common/pui_package_installer','common/privacy_cloud_patch','common/disable_privapp_allowlist'],
 'native-runtime':['devices/oneplus13/native_runtime'],
 'health':['features/fix_oplus_health_current'],
 'log-repairs':['devices/oneplus13/log_repairs','devices/oneplus13/native_ui'],
 'upstream-policy':['common/fix_vendor_avc'],
}

PHASE_ORDER=('base','display','services','runtime','tango','native','voice','display-stack',
             'scheduler','camera','xiaomi-camera','dolby','wallet','privacy',
             'native-runtime','health','log-repairs','usb','upstream-policy','policy')
DEFAULT_PHASES=('runtime','tango','native','voice','display-stack','scheduler','camera',
                'xiaomi-camera','dolby','wallet','privacy','native-runtime','health','log-repairs','usb','policy')
LOG_EXPERIMENTS=('framework-ui-logs',)

def configured_log_experiments():
    selected=json.loads((HERE/'config/log_repairs.json').read_text())['enabled_experiments']
    if (not isinstance(selected,list) or any(not isinstance(value,str) for value in selected)
            or len(selected)!=len(set(selected)) or set(selected)-set(LOG_EXPERIMENTS)):
        raise ValueError('Invalid log repair experiment configuration')
    return selected

def plan_phases(selected, *, all_phases=False, references=False):
    """Normalize every selection to the final carrier/policy seam."""
    phases=set(PHASE_ORDER if all_phases else selected or DEFAULT_PHASES)
    if 'display' in phases:phases.add('display-stack')
    if 'services' in phases:phases.add('usb')
    policy_owners={'runtime','tango','native','display-stack','scheduler','camera','xiaomi-camera',
                   'dolby','wallet','privacy','native-runtime','health','log-repairs'}
    if phases & policy_owners:phases.update(('upstream-policy','policy'))
    elif references:phases.add('upstream-policy')
    return [phase for phase in PHASE_ORDER if phase in phases]

def default_record(project):
    project=Path(project).resolve(strict=True)
    parent=project.parent/'op13-records'
    record=parent/(time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid())+'-'+str(time.time_ns()))
    for path in (project,PORT.resolve()):
        if record.is_relative_to(path) or path.is_relative_to(record):
            raise ValueError('Default record overlaps project or port; supply an external --record')
    selection=read_selection(project)
    sources=(selection['base'],selection['donor']) if selection else ()
    return record_directory(record,project,*sources)


def checked_record_file(path):
    path=Path(os.path.abspath(path))
    if any(item.is_symlink() for item in (path,*path.parents)):
        raise ValueError('Native policy record must not traverse a symlink: '+str(path))
    if path.exists() and (not path.is_file() or path.stat().st_nlink!=1):
        raise ValueError('Unsafe native policy record: '+str(path))
    return path


def project_binding(project):
    project=Path(project).resolve(strict=True)
    info=project.stat()
    selection=read_selection(project)
    return {'project':str(project),'device':info.st_dev,'inode':info.st_ino,
            'sources':selection}


def load_native_phase_records(record, project):
    binding=project_binding(project)
    sources=binding['sources']
    source_roots=(sources['base'],sources['donor']) if sources else ()
    record=record_directory(record,project,*source_roots)
    selected=checked_record_file(record/'selected-inputs.json')
    if selected.is_file():
        saved=json.loads(selected.read_text())
        selected_sources={key:saved[key] for key in ('schema','base','donor')}
        if selected_sources!=sources:
            raise ValueError('Native policy record belongs to different ROM inputs')
    path=checked_record_file(record/'native-phase-records.json')
    if not path.is_file():
        return {'schema':1,'binding':binding,'phases':{}}
    state=json.loads(path.read_text())
    if state.get('schema')!=1 or state.get('binding')!=binding or not isinstance(state.get('phases'),dict):
        raise ValueError('Native policy record belongs to a different project or ROM inputs')
    return state


def phase_native_policy(kind, output, project):
    output=Path(output)
    name='native-result.json' if kind=='native' else 'preflight.json'
    result=checked_record_file(output/name)
    if not result.is_file():
        raise ValueError('Successful '+kind+' result missing: '+str(result))
    result=json.loads(result.read_text())
    if kind=='native':
        if result.get('project')!=str(Path(project).resolve(strict=True)):
            raise ValueError('Native result belongs to a different project')
        if result.get('status')!='native_installed_pending_final_policy':
            return None
    elif result.get('status')=='skipped':
        return None
    elif result.get('status')!='prepared' or not result.get('selected'):
        raise ValueError('Successful native-runtime preflight missing selected modules')
    policy=checked_record_file(output/'native-policy.cil')
    if not policy.is_file() or not policy.stat().st_size:
        raise ValueError('Successful '+kind+' policy missing: '+str(policy))
    return policy


def record_native_phase(record, project, kind, output, status):
    state=load_native_phase_records(record,project)
    output=Path(os.path.abspath(output))
    if not output.is_relative_to(Path(record).resolve()):
        raise ValueError('Native phase output must remain in its pipeline record')
    if status=='succeeded':
        phase_native_policy(kind,output,project)
    state['phases'][kind]={'status':status,'output':str(output)}
    path=checked_record_file(Path(record)/'native-phase-records.json')
    fd,name=tempfile.mkstemp(prefix='.native-phases-',dir=record)
    try:
        with os.fdopen(fd,'w') as stream:
            stream.write(json.dumps(state,indent=2)+'\n')
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def selected_native_policies(record, project):
    state=load_native_phase_records(record,project)
    candidates=[]
    for kind in ('native','native-runtime'):
        phase=state['phases'].get(kind)
        if phase is not None:
            if phase.get('status')!='succeeded':continue
            output=Path(phase['output'])
            if not output.is_relative_to(Path(record).resolve()):
                raise ValueError('Native phase output escapes its pipeline record')
            if kind=='native' and output!=Path(record).resolve()/'native':
                raise ValueError('Native output does not belong to its pipeline record')
        elif kind=='native':
            output=Path(record)/'native'
            if not checked_record_file(output/'native-result.json').is_file():continue
        else:
            continue
        candidate=phase_native_policy(kind,output,project)
        if candidate is not None:
            if phase is None and state['binding']['sources'] is not None and not checked_record_file(Path(record)/'selected-inputs.json').is_file():
                raise ValueError('Native result has no selected ROM input evidence')
            candidates.append(candidate)
    return candidates


def combined_native_policy(record, candidates):
    existing=[path for path in candidates if path.is_file() and path.stat().st_size]
    output=checked_record_file(record/'selected-native-policy.cil')
    if not existing:
        return None
    output.write_text('\n'.join(path.read_text() for path in existing)+'\n')
    return output

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('apply','inventory','pack'))
    p.add_argument('--project',type=Path,default=Path('/root/oneplus13-hyperos4-work/project'))
    p.add_argument('--base',type=Path,help='Selected unpacked ColorOS input (paired with --donor)')
    p.add_argument('--donor',type=Path,help='Selected unpacked Xiaomi input; also read from assembled project manifest')
    p.add_argument('--record',type=Path,help='Pipeline record outside project/port; defaults beside the project under op13-records')
    p.add_argument('--phase',choices=tuple(GROUPS)+('native','policy',),action='append')
    p.add_argument('--out',type=Path)
    p.add_argument('--all',action='store_true',help='Run every supported OnePlus13 phase before policy')
    p.add_argument('--references',action='store_true',help='Merge bundled Xiaomi/C16/DNA/camera/companion references after upstream AVC')
    p.add_argument('--security-patch-date',help='Optional custom YYYY-MM-DD security patch date across system/product/vendor')
    p.add_argument('--log-repairs-record',type=Path,help='Fresh log-repair directory outside project/port; parent must exist')
    experiment_options=p.add_mutually_exclusive_group()
    experiment_options.add_argument('--log-repairs-experiment',choices=LOG_EXPERIMENTS,action='append',default=None)
    experiment_options.add_argument('--no-log-repairs-experiments',action='store_true',help='Disable device-configured experiments for this execution')
    args=p.parse_args()
    requested_experiments=args.log_repairs_experiment
    args.log_repairs_experiment=[] if args.no_log_repairs_experiments else (requested_experiments if requested_experiments is not None else configured_log_experiments())
    if args.action=='inventory':
        print(json.dumps({'groups':GROUPS,'retired':sorted(RETIRED),'policy_sources':'sources/policy + sources/rules','not_implemented':['TEE private interfaces'],'native':'native_integration.py: current project code + semantic hardware patches + current resources','native_runtime':'Original Millet and 30C board KO; verified current kernel capability required','log_repairs':{'default':8,'experiments':LOG_EXPERIMENTS,'withdrawn':('audio-hal','audio-apex','charger-max-w-power','touchfeature-powerkeeper','touchfeature-framework'),'placement':'after every carrier writer, before upstream and final policy'}, 'rom_residual_bad_patches':'Current carrier code preserved; only recognized owned repairs are migrated'},ensure_ascii=False,indent=2));return
    if args.record is None:args.record=default_record(args.project)
    selected_native_policies(args.record,args.project)
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',ACCOUNT_SOURCE_ROOT=str(HERE/'sources/account'),PORT_BASE_IDENTITY_FILE=str(HERE/'sources/hardware/base-identity-original.prop'))
    configure_environment(env,args.project,args.record,args.base,args.donor)
    args.record=Path(os.path.abspath(args.record))
    args.record.mkdir(parents=True,exist_ok=True)
    for stale in ('OP13_LOG_REPAIRS_RECORD_ROOT','OP13_NATIVE_RUNTIME_RECORD','OP13_NATIVE_UI_RECORD',
                  'DEVICE_DISPLAY_NAME','DEVICE_IDENTITY_PROP'):
        env.pop(stale,None)
    if args.all and args.phase:p.error('--all and --phase are mutually exclusive')
    selected=args.phase
    if requested_experiments:
        selected=list(selected or DEFAULT_PHASES)+['log-repairs']
    phases=plan_phases(selected,all_phases=args.all,references=args.references)
    if 'log-repairs' not in phases:args.log_repairs_experiment=[]
    env['OP13_LOG_REPAIRS_EXPERIMENTS']=','.join(dict.fromkeys(args.log_repairs_experiment))
    if args.log_repairs_record:env['OP13_LOG_REPAIRS_RECORD_ROOT']=str(args.log_repairs_record.resolve())
    if args.action=='apply' and 'native-runtime' in phases:
        native_record=Path(tempfile.mkdtemp(prefix='native-runtime-',dir=args.record))
        env['OP13_NATIVE_RUNTIME_RECORD']=str(native_record/'output')
    runtime=args.record/'runtime';policy=args.record/'policy';native=args.record/'native'
    if args.action=='apply':
        invalidate_policy_record(policy/'policy-installed.json',args.project,'ROM patch execution started; run final policy before packing')
        prop_files=('system/system/build.prop','system_ext/etc/build.prop',
                    'product/etc/build.prop','vendor/build.prop','odm/etc/build.prop','odm/build.prop')
        prop_command=[sys.executable,str(PORT/'tools/normalize_props.py'),'--root',str(args.project)]
        for prop_file in prop_files:prop_command+=['--file',prop_file]
        subprocess.run(prop_command+['--report',str(args.record/'prop-normalization.json'),'--apply'],check=True,env=env)
        custom_patch_date=(args.security_patch_date or os.environ.get('OP13_SECURITY_PATCH_DATE','')).strip() or None
        env.pop('OP13_SECURITY_PATCH_DATE',None)
        sp_command=[sys.executable,'-B',str(HERE/'security_patch.py'),'--project',str(args.project),
                    '--record',str(args.record/'security-patch.json'),'--apply']
        if custom_patch_date is not None:sp_command+=['--target-date',custom_patch_date]
        subprocess.run(sp_command,check=True,env=env)
        if 'scheduler' in phases:
            # Existing source domains must precede native scheduler contexts.
            # Reuse the established reference merge only when they are missing.
            import runpy
            provider=runpy.run_path(str(HERE/'scheduler_native/policy/generate.py'))
            missing,_=provider['missing_original_types'](args.project)
            if missing:
                bootstrap=args.record/'scheduler-reference-bootstrap'
                cmd=[sys.executable,str(HERE/'policy_merge.py'),'--project',str(args.project),'--record',str(bootstrap),'--runtime-record',str(runtime),'--include-reference-sources']
                bootstrap_native=combined_native_policy(args.record,selected_native_policies(args.record,args.project))
                if bootstrap_native:cmd+=['--native-policy',str(bootstrap_native)]
                subprocess.run(cmd,check=True,env=env)
                missing,_=provider['missing_original_types'](args.project)
                if missing:raise RuntimeError('Original scheduler policy dependency missing after reference import: '+', '.join(missing))
        for phase in phases:
            if phase=='native':
                if native.exists() and not (native/'native-result.json').is_file():
                    shutil.rmtree(native)
                record_native_phase(args.record,args.project,'native',native,'running')
                subprocess.run([sys.executable,str(HERE/'native_integration.py'),'--project',str(args.project),'--record',str(native)],check=True,env=env)
                record_native_phase(args.record,args.project,'native',native,'succeeded')
            elif phase=='policy':
                cmd=[sys.executable,str(HERE/'policy_merge.py'),'--project',str(args.project),'--record',str(policy),'--runtime-record',str(runtime)]
                merged=combined_native_policy(args.record,selected_native_policies(args.record,args.project))
                if merged:cmd+=['--native-policy',str(merged)]
                if args.references:cmd+=['--include-reference-sources']
                subprocess.run(cmd,check=True,env=env)
            else:
                cmd=[sys.executable,str(HERE/'run_port_modules.py'),phase,'--project',str(args.project),'--port',str(PORT),'--record-dir',str(runtime)]
                if phase=='native-runtime':
                    record_native_phase(args.record,args.project,phase,env['OP13_NATIVE_RUNTIME_RECORD'],'running')
                subprocess.run(cmd,check=True,env=env)
                if phase=='native-runtime':
                    record_native_phase(args.record,args.project,phase,env['OP13_NATIVE_RUNTIME_RECORD'],'succeeded')
        (args.record/'entry-result.json').write_text(json.dumps({'status':'selected_phases_completed','phases':phases,'project':str(args.project),'log_repairs_experiments':args.log_repairs_experiment,'native_runtime_record':env.get('OP13_NATIVE_RUNTIME_RECORD'),'log_repairs_record':env.get('OP13_LOG_REPAIRS_RECORD_ROOT'),'automatic_backups_created':False,'image_packed':False},indent=2))
    else:
        if not args.out:p.error('pack requires --out')
        subprocess.run([sys.executable,str(HERE/'pack_partitions.py'),'--project',str(args.project),'--out',str(args.out),'--policy-record',str(policy/'policy-installed.json'),'--record-dir',str(args.record/'pack'),'--security-patch-record',str(args.record/'security-patch.json')],check=True,env=env)
if __name__=='__main__':main()
