#!/usr/bin/env python3
import argparse,json,os,subprocess,sys
from pathlib import Path
from elftools.elf.elffile import ELFFile
from verify_extension_abi import verify
from generate_contract import runtime_path,load_entry_symbols
from verify_client_lifecycle import verify as verify_client_lifecycle

def checked_path(path,label,directory=False):
    path=path.absolute()
    for item in (path,*path.parents):
        if item.is_symlink():raise ValueError(label+' path contains a symbolic link')
    if directory:
        if not path.is_dir():raise ValueError(label+' directory is missing')
    elif not path.is_file():raise ValueError(label+' regular file is missing')
    return path

p=argparse.ArgumentParser();p.add_argument('--sensor',type=Path,required=True);p.add_argument('--sensor-api',type=Path);p.add_argument('--extension',type=Path,required=True);p.add_argument('--cwb',type=Path,required=True);p.add_argument('--ndk',type=Path,required=True);p.add_argument('--libcxx',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--extension-runtime-path',type=runtime_path,default='/system_ext/lib64/op13fusion/libop13fusion_sensorserviceextimpl.so');p.add_argument('--cwb-runtime-path',type=runtime_path,default='/system_ext/lib64/op13fusion/libop13fusion_cwb_client.so');p.add_argument('--roi-backend',choices=['native-sampling','hardware-cwb'],default='hardware-cwb');p.add_argument('--entry-symbols',type=Path);a=p.parse_args()
root=Path(__file__).resolve().parent
if a.output.resolve()==root or a.output.is_symlink():p.error('Output must be a separate regular directory')
try:
    a.sensor=checked_path(a.sensor,'sensor');a.extension=checked_path(a.extension,'extension');a.cwb=checked_path(a.cwb,'CWB');a.libcxx=checked_path(a.libcxx,'libc++');a.ndk=checked_path(a.ndk,'NDK',True)
    for item in (a.output.absolute(),*a.output.absolute().parents):
        if item.is_symlink():raise ValueError('Output path contains a symbolic link')
    with a.libcxx.open('rb') as f:
        elf=ELFFile(f)
        if elf['e_machine']!='EM_AARCH64' or elf.elfclass!=64:raise ValueError('libc++ is not ELF64 AArch64')
        needed=[t.soname for t in elf.get_section_by_name('.dynamic').iter_tags() if t.entry.d_tag=='DT_SONAME']
        if needed!=['libc++.so']:raise ValueError('Current libc++ SONAME must be libc++.so')
        if not any('_ZNSt3__1' in s.name and s['st_shndx']!='SHN_UNDEF' for s in elf.get_section_by_name('.dynsym').iter_symbols()):raise ValueError('Current libc++ __1 ABI namespace missing')
except ValueError as e:p.error(str(e))
a.output.mkdir(parents=True,exist_ok=True)
try:extension_contract=verify(a.sensor,a.extension,load_entry_symbols(a.entry_symbols))
except (ValueError,OSError) as e:p.error(str(e))
(a.output/'extension-contract.json').write_text(json.dumps(extension_contract,indent=2)+'\n')
try:client_contract=verify_client_lifecycle(a.sensor)
except (ValueError,OSError) as e:p.error(str(e))
(a.output/'client-lifecycle-contract.json').write_text(json.dumps(client_contract,indent=2)+'\n')
if a.sensor_api:
    from event_preflight import verify_event_contract
    try:
        a.sensor_api=checked_path(a.sensor_api,'sensor API')
        event_contract=verify_event_contract(a.sensor,a.extension,a.sensor_api,load_entry_symbols(a.entry_symbols))
    except (ValueError,OSError) as e:p.error(str(e))
    (a.output/'event-contract.json').write_text(json.dumps(event_contract,indent=2)+'\n')
command=[sys.executable,str(root/'generate_contract.py'),'--sensor',str(a.sensor),'--cwb',str(a.cwb),'--output',str(a.output),'--extension-runtime-path',a.extension_runtime_path,'--cwb-runtime-path',a.cwb_runtime_path,'--roi-backend',a.roi_backend]
if a.entry_symbols:command.extend(['--entry-symbols',str(a.entry_symbols)])
subprocess.run(command,check=True)
host_tag='windows-x86_64' if os.name=='nt' else 'linux-x86_64'
llvm_bin=a.ndk/'toolchains/llvm/prebuilt'/host_tag/'bin'
cands=([llvm_bin/'aarch64-linux-android33-clang++.exe',llvm_bin/'aarch64-linux-android33-clang++.cmd']
       if os.name=='nt' else [llvm_bin/'aarch64-linux-android33-clang++'])
compiler=next((c for c in cands if c.is_file()),cands[0])
command=[str(compiler),'-shared','-fPIC','-O2','-Wall','-Wextra','-Werror','-std=c++17','-D_LIBCPP_ABI_NAMESPACE=__1','-nostdlib++','-mbranch-protection=standard','-Wl,-soname,libop13fusionbootstrap.so','-Wl,-z,now','-Wl,-z,global','-Wl,-z,relro','-Wl,-z,max-page-size=16384','-Wl,--no-undefined','-I',str(a.output),'-o',str(a.output/'libop13fusionbootstrap.so'),str(root/'fusion_bootstrap.cpp'),'-lbinder_ndk','-llog','-ldl',str(a.libcxx)]
result=subprocess.run(command,text=True,encoding='utf-8',errors='replace',capture_output=True)
inspection=None
if result.returncode==0:
    with (a.output/'libop13fusionbootstrap.so').open('rb') as f:
        elf=ELFFile(f);segments=[s for s in elf.iter_segments() if s['p_type']=='PT_LOAD']
        inspection={'load_alignment':[s['p_align'] for s in segments],
                    'needed':[t.needed for t in elf.get_section_by_name('.dynamic').iter_tags() if t.entry.d_tag=='DT_NEEDED'],
                    'flags1':[t.entry.d_val for t in elf.get_section_by_name('.dynamic').iter_tags() if t.entry.d_tag=='DT_FLAGS_1']}
        if any(s['p_align']<16384 or s['p_vaddr']%16384!=s['p_offset']%16384 for s in segments):raise RuntimeError('Built ELF does not support 16 KiB load pages')
        if 'libc++.so' not in inspection['needed'] or 'libc++_shared.so' in inspection['needed']:raise RuntimeError('Built ELF has wrong C++ runtime dependency')
        if len(inspection['flags1'])!=1 or not inspection['flags1'][0]&2:raise RuntimeError('Built ELF is not in the global symbol group')
(a.output/'build.log').write_text(result.stdout+result.stderr)
(a.output/'build-result.json').write_text(json.dumps({'command':command,'exit':result.returncode,'device_operations':False,'runtime_verified':False,'source_reconstruction':True,'libcxx_namespace':'__1','current_libcxx':str(a.libcxx),'bti_resume':'near-file-backed-direct-B-far-entry-BTI','inspection':inspection},indent=2)+'\n')
print(result.stdout+result.stderr)
raise SystemExit(result.returncode)
