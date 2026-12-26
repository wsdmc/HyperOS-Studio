"""Run selected upstream automation on the real mixed tree and record results."""
from __future__ import annotations
from contextlib import ExitStack
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from source_inputs import configure_environment, record_directory

HERE=Path(__file__).resolve().parent
PORT=HERE.parents[1]
PROJECT=Path(os.environ.get('OP13_PROJECT','/root/oneplus13-hyperos4-work/project'))
RETIRED_AUTOMATION={'common/fix_settings_haptic', 'features/fix_linear_haptic', 'features/fix_oplus_fingerprint_protocol', 'features/fix_oplus_lhdc'}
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
# Only these modules explicitly share an unfinished Settings decode.
SHARED_SETTINGS_MODULES={'common/fix_boot_refresh_rate','devices/oneplus13/fix_refresh_rate_switch','common/fix_face_unlock'}

def main():
 parser=argparse.ArgumentParser();parser.add_argument('group',choices=GROUPS);parser.add_argument('--module',action='append');parser.add_argument('--project',type=Path,default=PROJECT);parser.add_argument('--port',type=Path,default=PORT);parser.add_argument('--record-dir',type=Path);args=parser.parse_args()
 modules=args.module or GROUPS[args.group]
 if set(modules) & RETIRED_AUTOMATION:raise RuntimeError('User retired these animation/haptic/LHDC patches from automation')
 project=args.project.resolve(strict=True);port=args.port.resolve(strict=True)
 env=os.environ.copy();env.pop('DEVICE_DISPLAY_NAME',None);env.pop('DEVICE_IDENTITY_PROP',None);env.update(COLOROS_DISPLAY_RRO_MODE='preserve',COLOROS_FUSIONLIGHT_MODE='preserve',PYTHONDONTWRITEBYTECODE='1',PORT_TARGET_DISPLAY_ID='4630946756802996883',PORT_MAX_REFRESH_HZ='120',PORT_BASE_PLATFORM='sun',PORT_BASE_IDENTITY_FILE=env.get('PORT_BASE_IDENTITY_FILE',str(port/'devices/oneplus13/sources/hardware/base-identity-original.prop')),ACCOUNT_SOURCE_ROOT=str(port/'devices/oneplus13/sources/account'),OP13_COLOROS_ROOT=env.get('OP13_COLOROS_ROOT','/mnt/e/MIO/OnePlus13-ColorOS17'),OP13_OS3_ROOT=env.get('OP13_OS3_ROOT','/mnt/e/MIO/OS3'),OP13_C16_PORT_ROOT=env.get('OP13_C16_PORT_ROOT','/mnt/e/MIO/OnePlus13-ColorOS16-plantHyperOS4'))
 record=args.record_dir if args.record_dir else port/'devices/oneplus13/records'/time.strftime('%Y%m%d-%H%M%S')
 env.pop('OP13_NATIVE_UI_RECORD', None)
 if 'devices/oneplus13/native_ui' in modules:
  if args.record_dir is None:
   record=project.parent/'op13-records'/('module-run-'+str(os.getpid())+'-'+str(time.time_ns()))
  record=record_directory(record,project,port)
 configure_environment(env,project,record)
 record=Path(os.path.abspath(record))
 if 'devices/oneplus13/camera_c17' in modules:
  camera_config=json.loads((port/'devices/oneplus13/config/camera_c17.json').read_text())
  if camera_config.get('schema')!=1:raise RuntimeError('Unsupported camera source configuration')
  env.setdefault('OP13_CAMERA_OS4_ROOT',camera_config['os4_root'])
  env.setdefault('OP13_CAMERA_DONOR_ROOT',camera_config['donor_root'])
 env['DOLBY_NATIVE_CONFIG']=str(port/'devices/oneplus13/config/dolby_native.json')
 env['SELINUX_CONTEXT_BASE_ROOT']=env.get('SELINUX_CONTEXT_BASE_ROOT',env['OP13_COLOROS_ROOT'])
 if args.record_dir:env['OP13_RUNTIME_RECORD_DIR']=str(record)
 env['DISPLAYFEATURE_COLOR_PROP_FILE']=str(port/'devices/oneplus13/config/display_color.props')
 env['DISPLAYFEATURE_STACK_PROFILE']=str(port/'devices/oneplus13/config/display_stack.props')
 env['DISPLAYFEATURE_FUSION_PAYLOAD']=str(port/'devices/oneplus13/sources/display_fusion')
 env['DISPLAYFEATURE_FUSION_PANEL_IDS']='4630946756802996883 4630946983774026899'
 env['DISPLAYFEATURE_COLOROS_ROOT']=env.get('DISPLAYFEATURE_COLOROS_ROOT',env['OP13_COLOROS_ROOT'])
 if (port/'devices/oneplus13/config/nfc.props').exists():env['NFC_PROPERTIES_FILE']=str(port/'devices/oneplus13/config/nfc.props')
 if 'features/fix_oplus_health_current' in modules:
  if record == project or record.is_relative_to(project):
   raise RuntimeError('Health records must remain outside the ROM project')
  health_record = record/'health-current'
  if record == port or record.is_relative_to(port):
   health_record = project.parent/'records'/('health-current-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
  env['OP13_HEALTH_CURRENT_PROFILE_FILE']=str(port/'devices/oneplus13/config/health_current.props')
  env['OP13_HEALTH_CURRENT_RECORD_DIR']=str(health_record)
 record.mkdir(parents=True,exist_ok=True)
 if 'devices/oneplus13/voice_wakeup' in modules:
  subprocess.run([sys.executable,str(port/'tools/normalize_props.py'),'--root',str(project),
                  '--file','vendor/build.prop','--report',str(record/'voice-prop-normalization.json'),'--apply'],check=True,env=env)
 env['DISPLAYFEATURE_STACK_RECORD']=str(record/'display-stack'/time.strftime('%Y%m%d-%H%M%S'))
 env['DOLBY_NATIVE_RECORD']=str(record/'dolby-native')
 env['OP13_SCHEDULER_RECORD']=str(record/'scheduler-native')
 env['COS_WALLET_CONFIG']=str(port/'features/cos_wallet_native/config/wallet_native.json')
 env['COS_WALLET_RECORD']=str(record/'cos-wallet-native')
 # Privacy replay evidence belongs to this project across separate entry runs.
 env.setdefault('PRIVACY_PATCH_RECORD',str(project.parent/('.'+project.name+'-privacy-cloud-record')))
 env.pop('APK_PATCHER_SESSION_DIR',None)
 output=record/'module-logs';output.mkdir(exist_ok=True)
 result_path=record/'module-results.json'
 results=json.loads(result_path.read_text()) if result_path.exists() else []
 failed=False
 def finalize_settings(session, before_module):
  if session is None or not (Path(session)/'ready').is_file():return False
  session_arg=Path(session).as_posix() if os.name=='nt' else str(session)
  patcher_arg=(port/'tools/apk_patcher.sh').as_posix() if os.name=='nt' else str(port/'tools/apk_patcher.sh')
  command=['bash',patcher_arg,'finalize',session_arg]
  log_path=output/('settings-finalize-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(len(results))+'.log')
  with log_path.open('w') as log:result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,env=env)
  results.append({'module':'tools/apk_patcher.sh finalize','group':args.group,'exit_code':result.returncode,'log':str(log_path),'command':command,'before_module':before_module,'temporary_session_removed_on_exit':True,'new_signature':False})
  result_path.write_text(json.dumps(results,ensure_ascii=False,indent=2))
  return bool(result.returncode)
 with ExitStack() as sessions:
  session=None
  usb_prebuild_proc=None
  usb_prebuild_log=None
  usb_prebuild_dir=None
  if modules==['common/fix_mtp','common/fix_mi_mtp_kill_self']:
   usb_prebuild_dir=Path(sessions.enter_context(tempfile.TemporaryDirectory(prefix='op13-usb-prebuild-',dir=record)))
   usb_prebuild_log=sessions.enter_context((output/('usb-apk-prebuild-'+time.strftime('%Y%m%d-%H%M%S')+'.log')).open('w'))
   usb_prebuild_proc=subprocess.Popen(
    [sys.executable,'-B',str(port/'common/fix_mtp/stage_usb.py'),'--prebuild-apks','--project',str(project),'--port',str(port),'--work',str(usb_prebuild_dir)],
    stdout=usb_prebuild_log,stderr=subprocess.STDOUT,env=env)
  try:
   for module in modules:
    if module in SHARED_SETTINGS_MODULES:
     if session is None:
      session=sessions.enter_context(tempfile.TemporaryDirectory(prefix='op13-settings-',dir=record))
     env['APK_PATCHER_SESSION_DIR']=session
    else:
     # Commit the previous Settings decode before a standalone module can read
     # or replace its current carrier. A later shared patch gets a fresh decode.
     failed=finalize_settings(session,module)
     session=None
     env.pop('APK_PATCHER_SESSION_DIR',None)
     if failed:break
    stamp=time.strftime('%Y%m%d-%H%M%S');log_path=output/(module.replace('/','__')+'-'+stamp+'-'+str(len(results))+'.log')
    print('Applying '+module,flush=True)
    main_arg=(port/'port_main.sh').as_posix() if os.name=='nt' else str(port/'port_main.sh')
    proj_arg=project.as_posix() if os.name=='nt' else str(project)
    command=['bash',main_arg,'--project-dir',proj_arg,module]
    module_env=env
    if module=='devices/oneplus13/native_ui':
     # Create only the parent: the UI transaction exclusively creates its own output.
     attempt=Path(tempfile.mkdtemp(prefix='native-ui-',dir=record))
     module_env=dict(env, OP13_NATIVE_UI_RECORD=str(attempt/'output'))
    elif module=='common/fix_mi_mtp_kill_self' and usb_prebuild_proc is not None:
     if usb_prebuild_proc.wait()==0:
      module_env=dict(env, OP13_USB_APK_PREBUILD_DIR=str(usb_prebuild_dir))
     usb_prebuild_proc=None
    begin=time.monotonic()
    with log_path.open('w') as log:result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,env=module_env)
    lines=log_path.read_text(errors='replace').splitlines();print('\n'.join(lines[-12:]),flush=True)
    results.append({'module':module,'group':args.group,'exit_code':result.returncode,'seconds':round(time.monotonic()-begin,2),'log':str(log_path),'command':command,'automatic_backup_created':False})
    if module=='devices/oneplus13/native_ui':results[-1]['native_ui_record']=module_env['OP13_NATIVE_UI_RECORD']
    result_path.write_text(json.dumps(results,ensure_ascii=False,indent=2))
    if result.returncode:
     failed=True;print('Recorded failure; stopping dependent modules.',flush=True);break
   if not failed:failed=finalize_settings(session,None)
  finally:
   if usb_prebuild_proc is not None:
    if usb_prebuild_proc.poll() is None:
     usb_prebuild_proc.terminate()
    try:usb_prebuild_proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
     usb_prebuild_proc.kill();usb_prebuild_proc.wait()
 if failed:raise SystemExit(1)

if __name__=='__main__':main()
