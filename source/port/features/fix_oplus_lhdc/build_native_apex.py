"""Build a lifecycle-triggered ROM LHDC V5 APEX from the current input.

The retired cold constructor route is never executed. The old module's
filesystem/AVB/ZIP helpers are reused, with original inner and outer APK signing
blocks retained. No file digest or delivered-image readback is performed.
"""
from pathlib import Path, PurePosixPath
import argparse,importlib.util,json,os,re,shutil,subprocess,sys,tempfile,time
HERE=Path(__file__).resolve().parent
PORT=HERE.parents[1]

def _msys_path(path):
 raw=str(os.fspath(path))
 if os.name!='nt':return raw
 norm=raw.replace('\\','/')
 if norm.startswith('//?/'):norm=norm[4:]
 m=re.match(r'^([A-Za-z]):(/.*)?$',norm)
 return f'/cygdrive/{m.group(1).lower()}{m.group(2) or ""}' if m else norm

def _resolve_ndk_clangxx(ndk,api=29):
 host_tag='windows-x86_64' if os.name=='nt' else 'linux-x86_64'
 bin_dir=ndk/'toolchains/llvm/prebuilt'/host_tag/'bin'
 stem=f'aarch64-linux-android{api}-clang++'
 cands=([bin_dir/(stem+'.exe'),bin_dir/(stem+'.cmd')] if os.name=='nt' else [bin_dir/stem])
 return next((c for c in cands if c.is_file()),cands[0])

def safe_file(path):
 path=Path(os.path.abspath(path))
 for item in (path,*path.parents):
  if item.is_symlink():raise ValueError('Symlink path rejected: '+str(item))
  if item!=path and item.exists() and not item.is_dir():raise ValueError('Parent path is not a directory')
 if not path.is_file() or path.stat().st_nlink!=1:raise ValueError('Expected independent regular file: '+str(path))
 return path

def fresh_path(path,source):
 path=Path(os.path.abspath(path))
 for item in (path,*path.parents):
  if item.is_symlink():raise ValueError('Symlink output rejected: '+str(item))
  if item!=path and item.exists() and not item.is_dir():raise ValueError('Output parent is not a directory')
 if path.exists():raise ValueError('Output/record already exists: '+str(path))
 if path==source or source.is_relative_to(path) or path.is_relative_to(source):raise ValueError('Output overlaps current input')
 bad_chars = '"\'' if os.name=='nt' else '\\"\''
 if any(char.isspace() or char in bad_chars for char in str(path)):
  raise ValueError('debugfs output path contains unsupported whitespace or quotes')
 return path

def original_inode(stat_text):
 """Retain current regular-file owner, mode and SELinux context."""
 if re.search(r'Type:\s+regular\b',stat_text) is None:raise ValueError('Current APK is not a regular payload inode')
 values={}
 for key,pattern in [('mode',r'Mode:\s+(0[0-7]+)\b'),('uid',r'User:\s+(\d+)\b'),
                     ('gid',r'Group:\s+(\d+)\b'),('links',r'Links:\s+(\d+)\b')]:
  match=re.search(pattern,stat_text)
  if match is None:raise ValueError('Current APK inode metadata missing: '+key)
  values[key]=int(match[1],8 if key=='mode' else 10)
 if values['links']!=1:raise ValueError('Hardlinked APK payload rejected')
 flags=re.search(r'Flags:\s+(0x[0-9a-fA-F]+)\b',stat_text)
 if flags is None or int(flags[1],16) not in (0,0x80000):
  raise ValueError('Current payload inode has unsupported flags')
 attribute_names=re.findall(r'^\s+([A-Za-z0-9_.-]+)\s+\(\d+\)\s+=',stat_text,re.M)
 if attribute_names!=['security.selinux']:
  raise ValueError('Current payload inode has unknown extended attributes')
 xattr=re.search(r'security\.selinux\s+\((\d+)\)\s+=\s+"([^"\n]*)"',stat_text)
 if xattr is None or not xattr[2].endswith(r'\000'):raise ValueError('Current APK SELinux context is unknown')
 context=xattr[2][:-4]
 if not re.fullmatch(r'u:object_r:[A-Za-z0-9_]+:s0',context) or int(xattr[1])!=len(context)+1:
  raise ValueError('Current APK SELinux context is malformed')
 values['context']=context
 return values
def run(cmd,record,allowed=(0,)):
 start=time.monotonic()
 proc=subprocess.run([str(x) for x in cmd],text=True,encoding='utf-8',errors='replace',stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 record.append({'command':[str(x) for x in cmd],'exit_code':proc.returncode,'seconds':round(time.monotonic()-start,2),'output':proc.stdout})
 if proc.returncode not in allowed:raise RuntimeError(proc.stdout or 'Command failed')
 return proc.stdout
def module():
 name='lhdc_apex_storage'
 spec=importlib.util.spec_from_file_location(name,HERE/'repack_bt_apex.py')
 mod=importlib.util.module_from_spec(spec);sys.modules[name]=mod;spec.loader.exec_module(mod)
 return mod
def declare_bridge_jni(manifest,read_varint):
 """Add the bridge to APEX JNI exports, preserving all other protobuf bytes.

 jniLibs is repeated string field 9 in ApexManifest. App classloader namespaces
 only link those names to the APEX namespace; merely storing a library in lib64
 does not make System.loadLibrary able to find it.
 """
 names=[];package_names=[];offset=0
 while offset<len(manifest):
  tag,offset=read_varint(manifest,offset)
  field,wire=tag>>3,tag&7
  if field==0:raise ValueError('APEX manifest contains an invalid field number')
  if wire==0:
   if field in (1,9):raise ValueError('APEX name/jniLibs field must be a string')
   _,offset=read_varint(manifest,offset)
  elif wire in (1,5):
   if field in (1,9):raise ValueError('APEX name/jniLibs field must be a string')
   offset+=8 if wire==1 else 4
  elif wire==2:
   length,offset=read_varint(manifest,offset);end=offset+length
   if end>len(manifest):raise ValueError('APEX manifest field is truncated')
   if field==9:names.append(manifest[offset:end].decode('ascii'))
   if field==1:package_names.append(manifest[offset:end].decode('ascii'))
   offset=end
  else:raise ValueError('APEX manifest uses an unsupported protobuf wire type')
  if offset>len(manifest):raise ValueError('APEX manifest field is truncated')
 if package_names!=['com.android.bt']:
  raise ValueError('APEX package name must occur exactly once as com.android.bt')
 if names.count('libbluetooth_jni.so')!=1:
  raise ValueError('Official Bluetooth JNI export must occur exactly once')
 if len(names)!=len(set(names)):raise ValueError('APEX contains duplicate JNI exports')
 bridge='librom_lhdc.so'
 if bridge not in names:
  encoded=bridge.encode('ascii')
  manifest+=bytes((9<<3|2,len(encoded)))+encoded
  names.append(bridge)
 return manifest,names
def native_libraries(out,ndk,record):
 out.mkdir(parents=True,exist_ok=True)
 cc=_resolve_ndk_clangxx(ndk,29)
 run([cc,'-shared','-std=c++17','-O2','-fPIC','-fvisibility=hidden','-fno-exceptions','-fno-rtti',
      '-mbranch-protection=standard','-Wall','-Wextra','-Werror','-Wl,-z,now','-Wl,-z,relro',
      '-Wl,-z,max-page-size=16384','-Wl,-soname,librom_lhdc.so',HERE/'source/lhdc_native.cpp',
      '-static-libstdc++','-llog','-ldl','-o',out/'librom_lhdc.so'],record)
 source=PORT/'devices/oneplus13/sources/op13-hyperos-fix/app/src/main/jniLibs/arm64-v8a'
 for name in ('liblhdcv5.so','liblhdcv5BT_enc.so'):shutil.copy2(source/name,out/name)
 # Its undefined symbols are all provided by libc/libm/liblog; the old GNU
 # C++ dependency has no consumers and is not public in the APEX namespace.
 symbols=run(['readelf','--dyn-syms','--wide',out/'liblhdcv5.so'],record)
 imports={line.split()[7].split('@')[0] for line in symbols.splitlines() if ' UND ' in line and len(line.split())>7}
 allowed={'__cxa_atexit','__cxa_finalize','memcpy','printf','puts','__android_log_print','__stack_chk_fail',
          'memset','sin','sincos','__memcpy_chk','putchar','expf','cosf','sinf','fmodf','asinf'}
 if not imports<=allowed:raise ValueError('LHDC backend introduces new ABI imports: '+str(imports-allowed))
 run(['patchelf','--remove-needed','libstdc++.so',out/'liblhdcv5.so'],record)
 return {p.name:p for p in out.glob('*.so')}
def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--stock-apex',type=Path,required=True)
 p.add_argument('--output',type=Path,required=True)
 p.add_argument('--record',type=Path,required=True)
 p.add_argument('--ndk',type=Path,required=True)
 default_zipalign = (Path(shutil.which('zipalign') or (Path(os.environ['OP13_RUNTIME_ROOT'])/'tools/bin/zipalign.exe' if os.environ.get('OP13_RUNTIME_ROOT') else PORT/'host_tools/sdk-build-tools/zipalign'))
                     if os.name=='nt' else PORT/'host_tools/sdk-build-tools/zipalign')
 p.add_argument('--zipalign',type=Path,default=default_zipalign)
 a=p.parse_args()
 a.stock_apex=safe_file(a.stock_apex)
 a.output=fresh_path(a.output,a.stock_apex)
 a.record=fresh_path(a.record,a.stock_apex)
 if a.output==a.record or a.record.is_relative_to(a.output):
  raise ValueError('Output file overlaps record directory')
 source_bytes=a.stock_apex.read_bytes();source_stat=a.stock_apex.stat()
 source_xattrs={key:os.getxattr(a.stock_apex,key) for key in os.listxattr(a.stock_apex)}
 for command in ('debugfs','e2fsck','resize2fs','truncate','patchelf','readelf'):
  if shutil.which(command) is None:raise ValueError('Missing current LHDC build tool: '+command)
 for source in (_resolve_ndk_clangxx(a.ndk,29),
                a.zipalign,HERE/'tools/avbtool',HERE/'keys/com.android.bt.avb.pem',
                PORT/'devices/oneplus13/sources/op13-hyperos-fix/app/src/main/jniLibs/arm64-v8a/liblhdcv5.so',
                PORT/'devices/oneplus13/sources/op13-hyperos-fix/app/src/main/jniLibs/arm64-v8a/liblhdcv5BT_enc.so'):
  safe_file(source)
 a.record.mkdir(parents=True,exist_ok=True);a.output.parent.mkdir(parents=True,exist_ok=True)
 report={'input_apex':str(a.stock_apex),'input_mode':'current_apex','output':str(a.output),'commands':[],'status':'building','new_apk_signature':False}
 commands=report['commands'];store=module()
 # Log every reused filesystem/AVB helper subprocess with its true exit.
 def storage_run(argv,check=True,capture=True,allowed_returncodes=(0,)):
  proc=subprocess.run([str(x) for x in argv],text=True,encoding='utf-8',errors='replace',stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  commands.append({'command':[str(x) for x in argv],'exit_code':proc.returncode,'output':proc.stdout+proc.stderr})
  if check and proc.returncode not in allowed_returncodes:raise RuntimeError(proc.stdout+proc.stderr)
  return proc
 store.run=storage_run
 try:
  with tempfile.TemporaryDirectory(prefix='rom-lhdc-',dir=a.record) as tmp:
   work=Path(tmp)
   libs=native_libraries(work/'lib64',a.ndk,commands)
   infos,contents=store.zip_members(a.stock_apex)
   signing=store.read_preserved_signing_block(a.stock_apex)
   original_manifest=contents[store.unique_member_index(infos,store.MANIFEST_MEMBER)]
   name=store.apex_manifest_name(original_manifest)
   if name!='com.android.bt':raise ValueError('Donor is not Bluetooth APEX')
   manifest,jni_exports=declare_bridge_jni(original_manifest,store.read_varint)
   report['jni_exports']=jni_exports
   payload=work/'payload.img';payload.write_bytes(contents[store.unique_member_index(infos,store.PAYLOAD_MEMBER)])
   manifest_metadata=original_inode(store.read_debugfs_stat('debugfs',payload,'/apex_manifest.pb'))
   report['original_manifest_metadata']=manifest_metadata
   inner_manifest=work/'apex_manifest.pb'
   run(['debugfs','-R','dump /apex_manifest.pb '+_msys_path(inner_manifest),_msys_path(payload)],commands)
   if inner_manifest.read_bytes()!=original_manifest:
    raise ValueError('Donor inner and outer APEX manifests differ')
   inner_manifest.write_bytes(manifest)
   def listing(path):
    return run(['debugfs','-R','ls -p '+path,_msys_path(payload)],commands)
   folders=[]
   for line in listing('/app').splitlines():
    row=line.split('/')
    if len(row)>5 and row[5].startswith('Bluetooth'):folders.append('/app/'+row[5])
   apks=[]
   for folder in folders:
    for line in listing(folder).splitlines():
     row=line.split('/')
     if len(row)>5 and row[5].endswith('.apk'):apks.append(folder+'/'+row[5])
   if len(apks)!=1:raise ValueError('Bluetooth APK not unique in APEX app tree')
   apk_path=apks[0];apk=work/'Bluetooth.apk';jni=work/'libbluetooth_jni.so'
   apk_metadata=original_inode(store.read_debugfs_stat('debugfs',payload,apk_path))
   report['original_apk_metadata']=apk_metadata
   run(['debugfs','-R','dump '+apk_path+' '+_msys_path(apk),_msys_path(payload)],commands)
   run(['debugfs','-R','dump /lib64/libbluetooth_jni.so '+_msys_path(jni),_msys_path(payload)],commands)
   original_jni=jni.read_bytes()
   needed=run(['patchelf','--print-needed',jni],commands).splitlines()
   if any('lhdc_cold' in x or 'rom_lhdc' in x for x in needed):raise ValueError('Unsupported cold DT_NEEDED bridge; current JNI dependency chain must be preserved')
   contract=store.parse_bridge_contract(HERE/'source/lhdc_native.cpp')
   abi=store.validate_v5_abi(jni.read_bytes(),jni.name,contract)
   report['native_contract']={'matching_stub_clusters':1,'matching_interface_tables':1,'stock_jni_unchanged':True}
   lifecycle=a.record/'bluetooth-lifecycle.json'
   _bp=(lambda x:Path(x).as_posix()) if os.name=='nt' else (lambda x:x)
   run(['bash',_bp(HERE/'patch_bluetooth_lifecycle.sh'),_bp(apk),_bp(lifecycle)],commands)
   report['bluetooth_patch']=json.loads(lifecycle.read_text())
   if not report['bluetooth_patch'].get('fresh_reopen_passed'):
    raise ValueError('Current Bluetooth APK fresh reopen failed')
   presence={filename:store.read_debugfs_stat_optional('debugfs',payload,'/lib64/'+filename)
             for filename in libs}
   if any(presence.values()) and not all(presence.values()):raise ValueError('Partial existing LHDC library set rejected')
   if all(presence.values()):
    if manifest!=original_manifest or report['bluetooth_patch']['changed_entries']:
     raise ValueError('Partial existing LHDC manifest/APK lifecycle state rejected')
    for filename,expected in libs.items():
     store.validate_payload_stat(presence[filename],filename)
     existing=work/('current-'+filename)
     run(['debugfs','-R','dump /lib64/'+filename+' '+_msys_path(existing),_msys_path(payload)],commands)
     if existing.read_bytes()!=expected.read_bytes():raise ValueError('Unknown existing owned LHDC library: '+filename)
    now=a.stock_apex.stat()
    if a.stock_apex.read_bytes()!=source_bytes or (now.st_dev,now.st_ino,now.st_mode,now.st_uid,now.st_gid,now.st_mtime_ns)!=(
        source_stat.st_dev,source_stat.st_ino,source_stat.st_mode,source_stat.st_uid,source_stat.st_gid,source_stat.st_mtime_ns):
     raise ValueError('Input changed during lifecycle check')
    if {key:os.getxattr(a.stock_apex,key) for key in os.listxattr(a.stock_apex)}!=source_xattrs:
     raise ValueError('Input xattrs changed during lifecycle check')
    shutil.copy2(a.stock_apex,a.output)
    os.chown(a.output,source_stat.st_uid,source_stat.st_gid)
    shutil.copystat(a.stock_apex,a.output,follow_symlinks=False)
    report.update(status='built',already_patched=True,bytes=a.output.stat().st_size,
                  libraries=list(libs),apk_path=apk_path,constructor_thread=False,
                  source_unchanged=True,stock_jni_dt_needed_unchanged=True,
                  inner_outer_manifest_checked=True,outer_signing_block_preserved=True,
                  runtime_verified=False)
    return
   if manifest==original_manifest or not report['bluetooth_patch']['changed_entries']:
    raise ValueError('Partial existing LHDC lifecycle/export without libraries rejected')
   # Only source payload is inspected. Work payload must be writable ext4 for
   # additions and existing fs-verity/oat files are removed before repacking.
   store.PAYLOAD_GROWTH_BYTES = 128 * 1024 * 1024  # Original payload has no spare inodes; allocate another ext group.
   store.grow_payload(payload,str(HERE/'tools/avbtool'),'debugfs','e2fsck','resize2fs','truncate')
   manifestcontext=work/'system_file.context';manifestcontext.write_bytes(manifest_metadata['context'].encode('ascii')+b'\0')
   store.delete_if_present('debugfs',payload,'/apex_manifest.pb')
   store.debugfs_write('debugfs',payload,'write '+_msys_path(inner_manifest)+' /apex_manifest.pb')
   for field,value in (('uid',str(manifest_metadata['uid'])),('gid',str(manifest_metadata['gid'])),
                       ('mode',f"0{0o100000|manifest_metadata['mode']:o}")):
    store.debugfs_write('debugfs',payload,'set_inode_field /apex_manifest.pb '+field+' '+value)
   store.debugfs_write('debugfs',payload,'ea_set -f '+_msys_path(manifestcontext)+' /apex_manifest.pb security.selinux')
   if original_inode(store.read_debugfs_stat('debugfs',payload,'/apex_manifest.pb'))!=manifest_metadata:
    raise ValueError('Current manifest inode metadata was not retained')
   context=work/'system_lib_file.context';context.write_bytes(b'u:object_r:system_lib_file:s0\0')
   for filename,source in libs.items():
    target='/lib64/'+filename
    store.delete_if_present('debugfs',payload,target)
    output=store.debugfs_write('debugfs',payload,'write '+_msys_path(source)+' '+target)
    if 'Allocated inode:' not in output:raise RuntimeError('Could not write '+target)
    store.set_payload_metadata('debugfs',payload,target,context)
   # Replace only the APK inode and retain its original owner/mode/context.
   store.delete_if_present('debugfs',payload,apk_path)
   store.debugfs_write('debugfs',payload,'write '+_msys_path(apk)+' '+apk_path)
   for field,value in (('uid',str(apk_metadata['uid'])),('gid',str(apk_metadata['gid'])),
                       ('mode',f"0{0o100000|apk_metadata['mode']:o}")):
    store.debugfs_write('debugfs',payload,'set_inode_field '+apk_path+' '+field+' '+value)
   apkcontext=work/'apk.context';apkcontext.write_bytes(apk_metadata['context'].encode('ascii')+b'\0')
   store.debugfs_write('debugfs',payload,'ea_set -f '+_msys_path(apkcontext)+' '+apk_path+' security.selinux')
   if original_inode(store.read_debugfs_stat('debugfs',payload,apk_path))!=apk_metadata:
    raise ValueError('Current APK inode metadata was not retained')
   for filename in libs:
    store.validate_payload_stat(store.read_debugfs_stat('debugfs',payload,'/lib64/'+filename),filename)
   verified_manifest=work/'verified-apex_manifest.pb'
   run(['debugfs','-R','dump /apex_manifest.pb '+_msys_path(verified_manifest),_msys_path(payload)],commands)
   if verified_manifest.read_bytes()!=manifest:raise ValueError('Prepared inner APEX manifest differs')
   report['inner_outer_manifest_checked']=True
   verified_jni=work/'verified-libbluetooth_jni.so'
   run(['debugfs','-R','dump /lib64/libbluetooth_jni.so '+_msys_path(verified_jni),_msys_path(payload)],commands)
   if verified_jni.read_bytes()!=original_jni:raise ValueError('Prepared JNI differs from current input')
   report['stock_jni_bytes_unchanged']=True
   removed=[]
   # Precompiled code cannot be retained after changing the DEX checksum.
   def remove_generated(folder):
    for line in listing(folder).splitlines():
     row=line.split('/')
     if len(row)<=5 or row[5] in ('.','..'):continue
     path=folder+'/'+row[5]
     if row[2].startswith('04'):
      remove_generated(path)
      store.debugfs_write('debugfs',payload,'rmdir '+path);removed.append(path)
     else:
      store.delete_if_present('debugfs',payload,path);removed.append(path)
   apk_parent=PurePosixPath(apk_path).parent.as_posix()
   for line in listing(apk_parent).splitlines():
    row=line.split('/')
    if len(row)<=5:continue
    path=apk_parent+'/'+row[5]
    if row[5]=='oat':
     remove_generated(path);store.debugfs_write('debugfs',payload,'rmdir '+path);removed.append(path)
    elif row[5].endswith(('.prof','.bprof','.fsv_sig','.fsv_meta','.dm')):
     store.delete_if_present('debugfs',payload,path);removed.append(path)
   report['removed_generated']=removed
   run(['e2fsck','-fy',_msys_path(payload)],commands,allowed=(0,1))
   run(['resize2fs','-M',_msys_path(payload)],commands)
   run(['e2fsck','-fn',_msys_path(payload)],commands)
   stats=run(['debugfs','-R','stats',_msys_path(payload)],commands)
   block_count=int(re.search(r'Block count:\s+(\d+)',stats)[1])
   block_size=int(re.search(r'Block size:\s+(\d+)',stats)[1])
   with payload.open('r+b') as out:out.truncate(block_count*block_size)
   avb=str(HERE/'tools/avbtool');key=HERE/'keys/com.android.bt.avb.pem'
   public=store.extract_avb_public_key(avb,key,work/'apex_pubkey')
   store.sign_payload(payload,avb,key,name)
   store.repack_zip(infos,contents,payload,work/'unaligned.apex',a.output,str(a.zipalign),
                    replacements={store.PUBKEY_MEMBER:public,store.MANIFEST_MEMBER:manifest},signing_block=signing)
   now=a.stock_apex.stat()
   if a.stock_apex.read_bytes()!=source_bytes or (now.st_dev,now.st_ino,now.st_mode,now.st_uid,now.st_gid,now.st_mtime_ns)!=(
       source_stat.st_dev,source_stat.st_ino,source_stat.st_mode,source_stat.st_uid,source_stat.st_gid,source_stat.st_mtime_ns):
    raise ValueError('Current input changed during isolated LHDC build')
   if {key:os.getxattr(a.stock_apex,key) for key in os.listxattr(a.stock_apex)}!=source_xattrs:
    raise ValueError('Current input xattrs changed during isolated LHDC build')
   os.chown(a.output,source_stat.st_uid,source_stat.st_gid)
   shutil.copystat(a.stock_apex,a.output,follow_symlinks=False)
   report.update(status='built',bytes=a.output.stat().st_size,
                 libraries=list(libs),apk_path=apk_path,constructor_thread=False,
                 stock_jni_dt_needed_unchanged=True,outer_signing_block_preserved=True,
                 payload_avb='project AVB key, matching apex_pubkey; original outer APK signatures preserved, not regenerated',
                 payload_avb_verified=False,outer_content_signatures_regenerated=False,
                 verification='native encoder QEMU probe recorded separately; no delivered IMG readback',
                 source_unchanged=True,runtime_verified=False)
 except Exception as e:
  report.update(status='failed',error=str(e));raise
 finally:
  (a.record/'build-native-apex.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':
 try:main()
 except (OSError,RuntimeError,ValueError) as e:
  print('LHDC build failed: '+str(e),file=sys.stderr);raise SystemExit(1)
