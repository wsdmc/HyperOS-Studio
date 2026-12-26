#!/usr/bin/env python3
"""Build current-ROM wallet patches for the explicitly selected unpacked project."""
from pathlib import Path
import argparse,concurrent.futures,json,os,re,subprocess,sys,zipfile
from support import module,resolve_aapt2,safe,metadata_paths,indexed_metadata,prepared_tree,install,stale_artifacts,remove_stale
from permissions import generate as permissions
from reusable_framework import framework_rows
from eid_policy import build_mapping
from account_input import PERMISSION as ACCOUNT_PERMISSION, declared_permissions, validate as validate_account

HERE=Path(__file__).resolve().parent

def file_row(path,source,provenance='generated'):
    return {'path':path,'source':str(source),'directory':False,
            'contexts':'/'+re.escape(path)+' u:object_r:system_file:s0',
            'fsconfig':path+' 0 0 0644','provenance':provenance}


def assert_permission_owner(aapt,rows,project=None):
    expected={'oplus.permission.OPLUS_COMPONENT_SAFE':('com.finshell.wallet',1),
              ACCOUNT_PERMISSION:('com.oplus.account',18)}
    owners={name:[] for name in expected}
    inactive_empty_apks=[]
    replacement_paths={row['path'] for row in rows}
    candidates=list(rows)
    if project is not None:
        replaced={row['path'] for row in rows}
        for partition in ['system/system','system_ext','product','vendor','odm']:
            for apk in (Path(project)/partition).rglob('*.apk'):
                relative=apk.relative_to(project).as_posix()
                if relative not in replaced:
                    safe(project,relative,True)
                    candidates.append({'path':relative,'source':str(apk),'directory':False})
    for row in candidates:
        if row['directory'] or not row['path'].endswith('.apk'):continue
        source=Path(row['source'])
        # Existing zero-byte APKs are disabled inputs; generated files must be valid.
        if project is not None and row['path'] not in replacement_paths and source.stat().st_size==0:
            inactive_empty_apks.append(row['path'])
            continue
        try:
            with zipfile.ZipFile(source) as archive:
                binary=archive.read('AndroidManifest.xml')
        except (zipfile.BadZipFile,KeyError) as exc:
            raise ValueError('Cannot inspect APK permission declarations: '+row['path']) from exc
        if not any(name.encode() in binary or name.encode('utf-16le') in binary for name in expected):continue
        tree=subprocess.run([str(aapt),'dump','xmltree',row['source'],'--file','AndroidManifest.xml'],
                            check=True,capture_output=True,text=True,encoding='utf-8',errors='replace').stdout
        package=re.search(r'(?m)^    A: package="([^"]+)"',tree)
        if package is None:raise ValueError('APK manifest package missing')
        declarations=declared_permissions(tree)
        for name,(wanted,level) in expected.items():
            if name not in declarations:continue
            if package[1]!=wanted or declarations[name]!=level:
                raise ValueError('Conflicting wallet/account permission owner: '+name+' at '+row['path'])
            owners[name].append(row['path'])
    for name,paths in owners.items():
        if len(paths)!=1:raise ValueError('Wallet/account permission must have exactly one owner: '+name)
    return {'owners':owners,'inactive_empty_apks':inactive_empty_apks}


def build(args):
    port=args.port.resolve(strict=True);project=args.project.resolve(strict=True);record=args.record.resolve()
    if record==project or record.is_relative_to(project):raise ValueError('Records must be outside input ROM')
    if record.exists() and any(record.iterdir()):raise ValueError('Use fresh records; current code must be decoded on every run')
    record.mkdir(parents=True,exist_ok=True)
    config=json.loads(args.config.read_text())
    if config.get('schema')!=1:raise ValueError('Unsupported wallet configuration')
    pm=module('wallet_build_metadata',port/'tools/partition_metadata.py')
    meta=metadata_paths(port,project)
    indexes={part:[indexed_metadata(pm,pm.read_lines(p),kind) for p,kind in zip(pair,('contexts','fsconfig'))] for part,pair in meta.items()}
    rows=[]
    prepared=Path(config['prepared_root'])
    if not prepared.is_absolute():prepared=HERE/prepared
    for app in config['prepared_apps']:
        rows+=prepared_tree(port,prepared,app['source'],app['target'])
    wallet=Path(config['reusable_wallet_apk'])
    if not wallet.is_absolute():wallet=HERE/wallet
    if wallet.is_symlink() or not wallet.is_file():raise ValueError('Missing once-patched NEW FinShell input: '+str(wallet))
    aapt=resolve_aapt2(port,config)
    badging=subprocess.run([str(aapt),'dump','badging',str(wallet)],check=True,capture_output=True,text=True,encoding='utf-8',errors='replace').stdout
    version=re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'",badging,re.M)
    if not version or version[1]!='com.finshell.wallet' or int(version[2])!=config['new_wallet_version_code'] or version[3]!=config['new_wallet_version']:
        raise ValueError('Reusable wallet package/version differs from approved NEW input')
    sys.path.insert(0,str(port/'tools'))
    from native_smali import class_owners
    owners=class_owners(wallet)
    expected={'Llocal/mio/walletnative/WalletCompat;','Llocal/mio/walletnative/WalletIdentity;'}
    if not expected.issubset(owners):raise ValueError('Reusable wallet lacks prepared native helpers')
    target=config['wallet_target'];rows.append(file_row(target,wallet,'approved_new_wallet_once_patched'))
    native=record/'wallet-native-libs';native.mkdir()
    with zipfile.ZipFile(wallet) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)):raise ValueError('Duplicate NEW wallet ZIP entries')
        libs=[n for n in names if n.startswith('lib/arm64-v8a/') and n.endswith('.so')]
        if not libs:raise ValueError('NEW wallet expected ARM64 libraries')
        for name in libs:
            if name.count('/')!=2:raise ValueError('Unsafe native library path')
            path=native/Path(name).name;path.write_bytes(archive.read(name))
            rows.append(file_row((Path(target).parent/'lib/arm64'/path.name).as_posix(),path,'new_wallet_apk_native_library'))
    framework=framework_rows(port,HERE,config,wallet,record)
    rows+=framework
    account=validate_account(aapt,config,rows,record)
    permission_owners=assert_permission_owner(aapt,rows,project)
    (record/'permission-owners.json').write_text(json.dumps(permission_owners,indent=2)+'\n')
    # Functions run in distinct subprocesses: patch modules have independent imports/env.
    def _run_component(component):
        output=record/component
        command=[sys.executable,HERE/component/'build.py','--port',port,'--project',project,'--output',output]
        with (record/(component+'.log')).open('w') as log:
            result=subprocess.run(list(map(str,command)),stdout=log,stderr=subprocess.STDOUT,
                                  env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',JAVA_TOOL_OPTIONS='-Xmx1800m -XX:ActiveProcessorCount=4'))
        if result.returncode:raise RuntimeError(component+' build failed: '+str(record/(component+'.log')))
        manifest=json.loads((output/'manifest.json').read_text())
        return manifest.get('artifacts') or {manifest['target']:manifest['candidate']}
    artifacts={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        for current in pool.map(_run_component,['nfc','system']):
            if set(artifacts)&set(current):raise ValueError('Carrier target overlap')
            artifacts.update(current)
    for rel,candidate in artifacts.items():
        part=rel.split('/')[0];c=indexes[part][0].get('/'+rel);f=indexes[part][1].get(rel)
        if c is None or f is None:raise ValueError('Current code carrier lacks metadata '+rel)
        row=file_row(rel,candidate,'current_rom_patched');row.update(contexts=c,fsconfig=f);rows.append(row)
    rows+=permissions(port,project,rows,record/'permissions',aapt)
    rows.append(build_mapping(project,HERE/'system/eid/signer.der',record/'eid'))
    state=record/'cos-wallet-native.json'
    state.write_text(json.dumps({'schema':1,'upstream_commit':config['upstream_commit'],'new_wallet_version':config['new_wallet_version'],
            'current_carriers':sorted(artifacts),'reusable_framework':config['reusable_framework'],'account':account,'runtime_verified':False,'rf_profiles_provisioned':False},indent=2)+'\n')
    rows.append(file_row('system/system/etc/cos-wallet-native.json',state))
    (record/'payload.json').write_text(json.dumps(rows,indent=2)+'\n')
    stale=stale_artifacts(project,[*artifacts,config['wallet_target'],config['reusable_framework']['target'],config['reusable_account']['target']])
    (record/'stale-plan.json').write_text(json.dumps(stale,indent=2)+'\n')
    result=install(port,project,rows,record/'install',args.apply)
    if args.apply:remove_stale(port,project,stale,record/'stale-result.json')
    (record/'build-result.json').write_text(json.dumps({'status':'built_and_installed_pending_policy' if args.apply else 'review_candidates_built',
            'artifacts':artifacts,'prepared_apps':config['prepared_apps'],'new_wallet':str(wallet),'reusable_framework':config['reusable_framework'],'account':account,'install':result,
            'selected_project_modified':bool(args.apply),'phone_modified':False,'img_modified':False},indent=2)+'\n')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ['port','project','config','record']:p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--apply',action='store_true');a=p.parse_args()
    try:print(json.dumps(build(a),indent=2))
    except (OSError,ValueError,RuntimeError,subprocess.CalledProcessError) as e:print(str(e),file=sys.stderr);raise SystemExit(1)
