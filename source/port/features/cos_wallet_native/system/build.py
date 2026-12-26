"""Build only isolated candidates from the current ROM, using the shared APK workflow."""
from pathlib import Path
import argparse,base64,concurrent.futures,json,os,shutil,subprocess,sys,threading,time,zipfile
ROOT=Path(__file__).resolve().parent
CARRIERS={'Settings':'system_ext/priv-app/Settings/Settings.apk','framework':'system/system/framework/framework.jar','services':'system/system/framework/services.jar','MITSMClient':'product/app/MITSMClient/MITSMClient.apk','SystemUI':'system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk','miui-services':'system_ext/framework/miui-services.jar','SecureElement':'system/system/app/SecureElement/SecureElement.apk'}
SOURCES={'SecureElement':'WalletSigners','MITSMClient':'TsmBridge','services':'RuntimePermissions','Settings':'FragmentAlias','framework':'EidDeclaration','miui-services':'WalletGesture','SystemUI':'WalletGesture'}

def _win_physical_ram_mib():
 try:
  import win_native_compat
  return win_native_compat.total_physical_memory_mib()
 except Exception:
  return 16384

def _build_java_tool_options():
 preserved=[tok for tok in os.environ.get('JAVA_TOOL_OPTIONS','').split() if tok.startswith('-D')]
 if not any(tok.startswith('-Dfile.encoding=') for tok in preserved):
  preserved.insert(0,'-Dfile.encoding=UTF-8')
 return ' '.join(preserved+['-Xmx1280m','-XX:+UseParallelGC','-XX:TieredStopAtLevel=1','-XX:ActiveProcessorCount=4'])

def build(port,project,output):
 port=Path(port).resolve(strict=True);project=Path(project).resolve(strict=True);output=Path(output).resolve()
 if output==project or project in output.parents:raise RuntimeError('Build output cannot be inside input ROM')
 if output.exists() and any(output.iterdir()):raise RuntimeError('Use a fresh build output; cached code inputs are not reused')
 output.mkdir(parents=True,exist_ok=True)
 os.environ['COS_WALLET_PORT']=str(port);os.environ['PYTHONDONTWRITEBYTECODE']='1';os.environ['JAVA_TOOL_OPTIONS']=_build_java_tool_options()
 sys.path.insert(0,str(port/'tools'));sys.path.insert(0,str(ROOT))
 from native_smali import build_helpers,widen_strings,class_owners
 from patch import patch
 commands=[];lock=threading.Lock()
 def run(label,cmd):
  cmd=list(map(str,cmd));start=time.monotonic()
  with (output/(label+'.log')).open('w') as log:r=subprocess.run(cmd,cwd=port,stdout=log,stderr=subprocess.STDOUT)
  with lock:
   commands.append({'label':label,'command':cmd,'exit_code':r.returncode,'seconds':round(time.monotonic()-start,2)})
   (output/'commands.json').write_text(json.dumps(commands,indent=2))
  if r.returncode:raise RuntimeError(label+': '+(output/(label+'.log')).read_text()[-4000:])
 generated=output/'WalletSigners.java'
 text=(ROOT/'src/WalletSigners.java.in').read_text()
 for key,filename in [('FIN','FinShell.der'),('TAS','Tas.der')]:text=text.replace('@'+key+'@',base64.b64encode((ROOT/'certs'/filename).read_bytes()).decode())
 generated.write_text(text)
 unique_sources=[generated]+[ROOT/'src'/(cls+'.java') for cls in dict.fromkeys(SOURCES.values()) if cls!='WalletSigners']
 all_helpers_decoded=build_helpers(port,unique_sources,output/'helpers-all')
 carrier_payloads={}
 all_helper_smalis=sorted(all_helpers_decoded.glob('smali*/**/*.smali'))
 for name in CARRIERS:
  cls=SOURCES[name]
  dest_decoded=output/('helpers-'+name)/'decoded'
  copied=0
  for src in all_helper_smalis:
   if src.stem==cls or src.stem.startswith(cls+'$'):
    dst=dest_decoded/src.relative_to(all_helpers_decoded)
    dst.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(src,dst)
    copied+=1
  if not copied:raise RuntimeError('Missing compiled helper smali for '+name+' ('+cls+')')
  carrier_payloads[name]=dest_decoded
 def build_carrier(item):
  name,rel=item
  source=project/rel
  if source.is_symlink() or not source.is_file():raise RuntimeError('Missing regular current-ROM carrier '+str(source))
  root=output/name;root.mkdir();session=root/'session';session.mkdir();candidate=root/source.name;shutil.copyfile(source,candidate)
  run('open-'+name,['bash','-c','set -euo pipefail; source "$1/tools/apk_patcher.sh"; apk_patcher_open "$2" "$3" "$4"','open',port,session,candidate,'jar' if source.suffix=='.jar' else 'apk'])
  (session/'changed.entries').write_text('')
  payload=carrier_payloads[name]
  anchors=patch(name,session,payload,root/'patch')
  widen_strings(session,root/'patch');run('finalize-'+name,['bash',port/'tools/apk_patcher.sh','finalize',session]);class_owners(candidate)
  return rel,str(candidate),{'name':name,'source':str(source),'candidate':str(candidate),'current_rom_each_run':True,'old_dex_replacement':False,'anchors':anchors}
 workers=min(len(CARRIERS),4,max(2,(os.cpu_count() or 4)//2))
 if os.name=='nt':
  ram_mib=_win_physical_ram_mib()
  if ram_mib<=10240:workers=1
  elif ram_mib<=20480:workers=min(len(CARRIERS),4)
 with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
  built=list(pool.map(build_carrier,CARRIERS.items()))
 results={rel:cand for rel,cand,_ in built}
 info=[row for _,_,row in built]
 (output/'manifest.json').write_text(json.dumps({'artifacts':results,'inputs':info,'signature_workflow':'shared apk_patcher.sh; retained META-INF and original Signing Block; no resign','live_validation':False},indent=2))
 return results

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--port',type=Path,required=True);p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 try:print(json.dumps(build(a.port,a.project,a.output),indent=2))
 except (RuntimeError,OSError,subprocess.CalledProcessError) as e:print(str(e),file=sys.stderr);raise SystemExit(1)
