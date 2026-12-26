"""Review the two UI APKs, publish only original-signer returns, and apply Settings."""
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def save(path, data):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write('\n')
    Path(f.name).replace(path)


def truth(path):
    check(path.absolute() == path.resolve(strict=False), 'Unexpected symlink or traversal: '+str(path))
    if not path.exists():
        return None
    s = path.stat()
    return (s.st_dev,s.st_ino,s.st_size,s.st_uid,s.st_gid,s.st_mode,s.st_mtime_ns,s.st_ctime_ns)


def nested(x,y):
    return x == y or x in y.parents or y in x.parents


def _apk_has_live_clock_marker(apk_path, target):
    import struct, zipfile
    def _uleb(raw, pos):
        val, shift = 0, 0
        while True:
            b = raw[pos]; pos += 1
            val |= (b & 0x7f) << shift
            if not (b & 0x80): return val, pos
            shift += 7
    with zipfile.ZipFile(apk_path) as zf:
        for name in zf.namelist():
            if not (name.startswith('classes') and name.endswith('.dex')):
                continue
            raw = zf.read(name)
            if target == 'aod':
                if b'Op13ClockOverlap;' in raw and b'afterCalculate' in raw:
                    return True
                continue
            if b'DepthAvoidEvaluator;' not in raw and b'forEachCheckUnPixelInRect' not in raw:
                continue
            str_sz, str_off = struct.unpack_from('<II', raw, 56)
            typ_sz, typ_off = struct.unpack_from('<II', raw, 64)
            mth_sz, mth_off = struct.unpack_from('<II', raw, 88)
            cls_sz, cls_off = struct.unpack_from('<II', raw, 96)
            def _s(idx):
                off = struct.unpack_from('<I', raw, str_off + 4 * idx)[0]
                _, p = _uleb(raw, off)
                return raw[p:raw.find(b'\x00', p)]
            def _t(idx): return _s(struct.unpack_from('<I', raw, typ_off + 4 * idx)[0])
            for i in range(cls_sz):
                c_idx, _, _, _, _, _, data_off, _ = struct.unpack_from('<IIIIIIII', raw, cls_off + 32 * i)
                if not data_off or b'DepthAvoidEvaluator;' not in _t(c_idx):
                    continue
                sf, p = _uleb(raw, data_off)
                inf, p = _uleb(raw, p)
                dm, p = _uleb(raw, p)
                vm, p = _uleb(raw, p)
                for _ in range(sf + inf):
                    _, p = _uleb(raw, p); _, p = _uleb(raw, p)
                for cnt in (dm, vm):
                    m_idx = 0
                    for _ in range(cnt):
                        d, p = _uleb(raw, p); _, p = _uleb(raw, p); code_off, p = _uleb(raw, p)
                        m_idx += d
                        if not code_off: continue
                        _, _, n_idx = struct.unpack_from('<HHI', raw, mth_off + 8 * m_idx)
                        if _s(n_idx) == b'forEachCheckUnPixelInRect':
                            insns_sz = struct.unpack_from('<I', raw, code_off + 12)[0]
                            if insns_sz >= 5:
                                w0, _, w2, m_call = struct.unpack_from('<HHHH', raw, code_off + 16)
                                # Guard starts with `if-lez` (0x3d) followed by `invoke-static getProcessName` (0x71)
                                if (w0 & 0xff) == 0x3d and (w2 & 0xff) == 0x71:
                                    _, _, cn_idx = struct.unpack_from('<HHI', raw, mth_off + 8 * m_call)
                                    if _s(cn_idx) == b'getProcessName':
                                        return True
    return False


def _resolve_ui_host_tools(a, tx):
    if os.name == 'nt':
        rt = Path(os.environ['OP13_RUNTIME_ROOT']) if os.environ.get('OP13_RUNTIME_ROOT') else None
        align_s = shutil.which('zipalign') or (str(rt / 'tools/bin/zipalign.exe') if rt and (rt / 'tools/bin/zipalign.exe').is_file() else '')
        aapt_s = shutil.which('aapt2') or (str(rt / 'tools/bin/aapt2.exe') if rt and (rt / 'tools/bin/aapt2.exe').is_file() else '')
        check(bool(align_s) and bool(aapt_s), 'Missing Windows zipalign or aapt2')
        return tx.regular(Path(align_s)), tx.regular(Path(aapt_s))
    return (tx.regular(a.port / 'host_tools/sdk-build-tools/zipalign'),
            tx.regular(a.port / 'devices/oneplus13/camera_c17/tools/aapt2'))


def live_rom_clock_apks(a, root, tx, driver, record, state, selected, path):
    align_bin, aapt_bin = _resolve_ui_host_tools(a, tx)
    tools = {
        'features': root,
        'apktool': tx.regular(a.port / 'host_tools/apktool_3.0.3.jar'),
        'align': align_bin,
        'aapt': aapt_bin,
        'signer': tx.regular(a.port / 'host_tools/android-build-tools/lib/apksigner.jar'),
    }
    sys.path.insert(0, str(a.port / 'tools'))
    from native_smali import record as smali_record, widen_strings
    dyn_clock = load('op13_native_ui_clock_dynamic', a.port / 'devices/oneplus13/taiyi_8750/patch_clock_dynamic.py')
    live_root = record / 'apk-live'
    live_root.mkdir(mode=0o700)
    mutations = []
    any_written = False
    for t in selected:
        rel = tx.TARGETS[t]
        cur = path(rel)
        t_work = live_root / t
        t_work.mkdir(mode=0o700)
        cur_ver = driver.badging(tools, cur)
        need_max_ver = (t == 'aod')
        already = _apk_has_live_clock_marker(cur, t) and (not need_max_ver or cur_ver['versionCode'] == 2147483647)
        apk_written = False
        locator_mode = 'fast_verified'
        if not already:
            session = t_work / 'session'
            session.mkdir(mode=0o700)
            candidate = t_work / Path(rel).name
            shutil.copyfile(cur, candidate)
            s = cur.stat()
            os.chown(candidate, s.st_uid, s.st_gid)
            shutil.copystat(cur, candidate)
            port_arg = a.port.as_posix() if os.name == 'nt' else str(a.port)
            proj_arg = a.project.as_posix() if os.name == 'nt' else str(a.project)
            sess_arg = session.as_posix() if os.name == 'nt' else str(session)
            cand_arg = candidate.as_posix() if os.name == 'nt' else str(candidate)
            cur_arg = cur.as_posix() if os.name == 'nt' else str(cur)
            patcher_arg = (a.port / 'tools/apk_patcher.sh').as_posix() if os.name == 'nt' else str(a.port / 'tools/apk_patcher.sh')
            subprocess.run(
                ['bash', '-c', 'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk\n',
                 'native-ui-open', port_arg, sess_arg, cand_arg],
                check=True,
            )
            changes, locator_mode = dyn_clock.plan_clock_changes(session / 'decoded', t)
            for smali_path, after in changes:
                before = smali_path.read_text(encoding='utf-8') if smali_path.exists() else ''
                smali_record(session, smali_path, before, after, t_work / 'patch-report')
            remaining, _ = dyn_clock.plan_clock_changes(session / 'decoded', t)
            check(not remaining, 'Post-patch verification failed for ' + t)
            if need_max_ver:
                dyn_clock.ensure_session_max_version(session)
            widen_strings(session, t_work / 'jumbo-report')
            subprocess.run(['bash', patcher_arg, 'finalize', sess_arg], check=True)
            check(_apk_has_live_clock_marker(candidate, t), 'Reopened DEX marker verification failed for ' + t)
            subprocess.run(
                ['bash', '-c', 'set -euo pipefail\nsource "$1/tools/tools.sh"\ninit_port_env "$2"\nreplace_file_if_different "$3" "$4"\n',
                 'native-ui-install', port_arg, proj_arg, cand_arg, cur_arg],
                check=True,
            )
            mutations.append(str(cur))
            apk_written = True
            any_written = True
        crumbs = driver.sibling_paths(cur, a.project)
        if crumbs:
            stale_list = t_work / 'stale.txt'
            stale_list.write_text(''.join(item + '\n' for item in crumbs), encoding='utf-8')
            subprocess.run(
                ['bash', '-c',
                 'set -euo pipefail\nsource "$1/tools/tools.sh"\ninit_port_env "$2"\n'
                 'while IFS= read -r item; do\n'
                 '  remove_path_if_exists "$project_dir/$item"\n'
                 '  remove_part_metadata_prefix "${item%%/*}" "${item#*/}"\n'
                 'done < "$3"\n',
                 'native-ui-clean',
                 a.port.as_posix() if os.name == 'nt' else str(a.port),
                 a.project.as_posix() if os.name == 'nt' else str(a.project),
                 stale_list.as_posix() if os.name == 'nt' else str(stale_list)],
                check=True,
            )
            mutations.extend(str(path(item)) for item in crumbs)
        ver = driver.badging(tools, cur)
        if need_max_ver:
            check(ver['versionCode'] == 2147483647, f'Expected max versionCode 2147483647 for {t}, got {ver["versionCode"]}')
        else:
            check(ver['versionCode'] == cur_ver['versionCode'], f'Expected preserved stock versionCode {cur_ver["versionCode"]} for {t}, got {ver["versionCode"]}')
        state['apk'][t] = {
            'status': 'published_live_rom_patch' if apk_written else 'already_applied_in_native',
            'locator_mode': locator_mode,
            'version': ver,
            'apk_written': apk_written,
            'stale_removed': crumbs,
        }
        print(f'{t}: 时钟遮挡实时补丁状态={"已实时写入" if apk_written else "已在 native 阶段写入"} (versionCode={ver["versionCode"]})', flush=True)
    state['apk_status'] = 'published_live_rom_patch' if any_written else 'already_applied_in_native'
    state['apk_project_mutations'] = mutations


def tx_apks(a, root, tx, driver, record, state):
    selected = []
    observed = {}
    def observe(path):
        value = truth(path)
        if path in observed:
            check(observed[path] == value, 'Concurrent change to input: '+str(path))
        else:
            observed[path] = value
    def path(rel):
        return tx.child(a.project, rel, False)
    for t,rel in tx.TARGETS.items():
        cur = path(rel)
        observe(cur)
        if not cur.exists():
            state['apk'][t] = {'status':'target_absent'}
            print(f'{t}: target_absent',flush=True)
            continue
        selected.append(t)
        observe(tx.regular(tx.child(a.reference,rel)))
        for s in driver.sibling_paths(cur, a.project):
            observe(path(s))
    if not selected:
        state['apk_status']='target_absent'
        return
    # Bind relevant metadata and external destinations before building an installable preview.
    for part in sorted({tx.TARGETS[t].split('/')[0] for t in selected}):
        for m in tx.api(a, 'metadata-paths', a.project, part).splitlines():
            observe(Path(m))
    if not a.signed_dir and a.apk_mode == 'rom-preinstall':
        live_rom_clock_apks(a, root, tx, driver, record, state, selected, path)
        return
    work = record/'apk-stage'
    args = [sys.executable,'-B',str(root/'rom-transaction/stage.py'),'--project',str(a.project),
            '--port',str(a.port),'--features-root',str(root),'--reference-project',str(a.reference),
            '--work',str(work)]
    for t in selected:
        args += ['--target', t]
    if a.signed_dir:
        args += ['--signed-dir', str(a.signed_dir)]
    proc = subprocess.run(args, check=False)
    manifest = tx.read_json(work/'report.json')
    check(not proc.returncode, manifest.get('error','APK stage failed (exit '+str(proc.returncode)+')'))
    check(manifest['selected']==selected and set(manifest['targets'])==set(selected) and
          manifest['status'] in ('review_only','ready','unchanged'), 'Invalid staged operation')
    carrier = tx.read_json(work/'carrier/report.json')
    signer = {'signer':a.port/'host_tools/android-build-tools/lib/apksigner.jar'}
    _, aapt_bin = _resolve_ui_host_tools(a, tx)
    aapt = {'aapt':aapt_bin}
    for t in selected:
        row = manifest['targets'][t]
        pending = work/row['candidate']
        actual = driver.badging(aapt,pending)
        check(actual==row['stage_version'] and actual['package']==driver.PACKAGES[t]
              and (not carrier['targets'][t]['changed_entries'] or actual['versionCode']==2147483647),
              'Independent final APK version/package differs: '+t)
        state['apk'][t]={'status':'awaiting_verified_oem_signature','candidate':str(pending),
                         'candidate_version':actual,'original_version':row['original_version'],
                         'candidate_signature_valid':row['candidate_signature']['valid'],
                         'source_signature_valid':row['current_signature']['valid'],'apk_written':False}
        print(f'{t}: 审计候选 versionCode={actual["versionCode"]}, versionName={actual["versionName"]}',flush=True)
    state['candidate_record']=str(work/'report.json')
    # A default run must never write APKs, their sidecars, product metadata or cached ART.
    if not a.signed_dir and (a.apk_mode=='signed-review' or manifest['status']=='review_only'):
        state['apk_status']='awaiting_verified_oem_signature'
        state['apk_project_mutations']=[]
        print('时钟遮挡待签未启用：apk_status=awaiting_verified_oem_signature；保留当前 APK 和应用缓存。',flush=True)
        check(not a.require_ready, '要求可预装的签名产物；当前未收到通过原厂签名及完整内容双重核验的回件。')
        return
    check(manifest['status'] in ('ready','unchanged') and carrier['status']==('verified_signed' if a.signed_dir else 'candidate_only'),
          'All selected APKs must have a verified same-signer return')
    ready = work/'ready'
    delta = manifest['operations']
    all_files = set(delta['write_files'])
    all_dirs = set(delta['create_directories'])
    stale = set(delta['remove_files_with_matching_metadata'])
    allow_files,allow_stale = set(),set()
    # Verify again against the immutable copy promoted by the carrier, and against
    # freshly read current/donor signing identities. No stale report is authorization.
    for t in selected:
        rel = tx.TARGETS[t]
        cur = path(rel)
        row = carrier['targets'][t]
        checked = tx.regular(tx.child(work/'carrier/verified',rel)) if a.signed_dir else cur
        expected = tx.regular(tx.child(work/'carrier/unsigned',rel))
        from apkio import compare
        compare(expected,checked)
        refsig = driver.sig(signer,tx.child(a.reference,rel))
        returnsig = driver.sig(signer,checked)
        authorized = ((row['release_eligible'] and row['signed_return_verified']) if a.signed_dir else
                      (row['already_patched'] and row['source_signature']['valid'] and rel not in all_files))
        check(tx.signed(refsig) and tx.signed(returnsig) and returnsig['cert_sha256']==refsig['cert_sha256']
              and authorized, 'Invalid release authority: '+rel)
        # Stage can legitimately keep an already-valid, identical payload under its current signature.
        actual = tx.regular(tx.child(ready,rel)) if rel in all_files else cur
        actualsig=driver.sig(signer,actual)
        check(tx.signed(actualsig) and actualsig['cert_sha256']==refsig['cert_sha256'],
              'No independently valid same-donor-signer APK to publish: '+rel)
        compare(expected,actual)
        check(driver.badging(aapt,actual)==state['apk'][t]['candidate_version'], 'Signed version mismatch')
        allow_files.add(rel)
        if rel in all_files:
            allow_stale.update(tx.sidecars(a, row, True))
        state['apk'][t].update(status='verified_original_signer',signed_version=driver.badging(aapt,actual),
                               actual_donor_certificate=refsig['cert_sha256'],actual_final_certificate=actualsig['cert_sha256'])
    for t in selected:
        for m in tx.api(a,'metadata-paths',a.project,tx.TARGETS[t].split('/')[0]).splitlines():
            allow_files.add(Path(m).relative_to(a.project).as_posix())
    check(all_files<=allow_files and not all_dirs and stale==allow_stale,
          'Ready operations exceed package-matched cache/metadata/resource scope')
    for p in observed:
        observe(p)
    if manifest['status']=='unchanged':
        check(not (all_files or all_dirs or stale),'Invalid unchanged stage')
        state.update(apk_status='already_applied',apk_project_mutations=[])
        return
    check(tx.read_json(ready/'operations.json')==delta, 'Ready delta and stage disagree')
    _p = (lambda x: Path(x).as_posix()) if os.name == 'nt' else str
    rows=[]
    for rel in sorted(stale):
        rows.append(('remove','-',_p(path(rel))))
    # Apply desired metadata before removing cache files so an interrupted write is also retryable.
    for rel in sorted(all_files):
        incoming=tx.regular(tx.child(ready,rel))
        dest=path(rel)
        if dest.exists():
            s=dest.stat()
            os.chown(incoming,s.st_uid,s.st_gid)
            shutil.copystat(dest,incoming)
        else:
            os.chown(incoming,0,0)
            incoming.chmod(0o644)
        rows.append(('file',_p(incoming),_p(dest)))
    # Ordering is metadata, package-matched cache unlinks, APKs.
    meta = {_p(Path(m)) for t in selected for m in tx.api(a,'metadata-paths',a.project,tx.TARGETS[t].split('/')[0]).splitlines()}
    rows.sort(key=lambda row: 0 if row[0]=='dir' else 1 if row[2] in meta else 2 if row[0]=='remove' else 4 if row[2].endswith('.apk') else 3)
    check(all(not any(c in v for c in '\t\n\r') for row in rows for v in row),'Invalid path in transaction')
    ops = record/'publish.tsv'
    ops.write_text(''.join('\t'.join(row)+'\n' for row in rows), encoding='utf-8', newline='\n')
    state['apk_status']='committing_verified_returns'
    save(record/'result.json',state)
    if rows:
        subprocess.run(['bash',_p(HERE/'commit.sh'),_p(a.port),_p(a.project),_p(ready),_p(ops),_p(a.reference)],check=True)
    for rel in all_files:
        check(driver.identical(path(rel),tx.child(ready,rel)), 'Post-write mismatch: '+rel)
    for rel in stale:
        check(not path(rel).exists(),'Stale optimized companion: '+rel)
    for t in selected:
        check(tx.signed(driver.sig(signer,path(tx.TARGETS[t]))),'Written APK does not verify: '+t)
        state['apk'][t]['apk_written']=tx.TARGETS[t] in all_files
    state.update(apk_status='published_verified_returns',apk_project_mutations=[r[2] for r in rows])


def run(a):
    if a.apk_mode is None:
        a.apk_mode='signed-review' if a.signed_dir else 'rom-preinstall'
    check(not a.signed_dir or a.apk_mode=='signed-review',
          '--signed-dir selects signed-review; it cannot be combined with an explicit rom-preinstall')
    for key in ('port','project','reference','signed_dir'):
        p=getattr(a,key)
        if p is not None:
            p=p.absolute()
            check(p.is_dir() and p==p.resolve(strict=True),'Invalid directory: '+str(p))
            setattr(a,key,p)
    root=HERE
    check(not nested(a.project,a.reference), 'Current stage and immutable original must differ')
    record=a.record.absolute()
    check(not record.exists() and record.parent.is_dir() and record.resolve()==record and
          not any(nested(record,p) for p in (root,a.project,a.port,a.reference,a.signed_dir) if p),
          'Record must be a fresh directory outside inputs')
    record.mkdir(mode=0o700)
    state={'schema':1,'status':'preparing','apk_mode':a.apk_mode,'apk':{},'settings':'not_run',
           'project':str(a.project),'signed_dir':str(a.signed_dir) if a.signed_dir else None,'device_tested':False}
    try:
        sys.path.insert(0,str(root/'carrier'))
        import driver
        tx=load('native_ui_tx',root/'rom-transaction/stage.py')
        if os.name == 'nt':
            lock_path = record.parent / '.native-ui.lock'
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
        else:
            fd=os.open(a.project,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX)
            # Both stages are intentionally independent. Settings must run even when a signed return is rejected.
            failures=[]
            try:
                tx_apks(a,root,tx,driver,record,state)
            except Exception as err:
                state.setdefault('apk_status','failed'); state['apk_error']=str(err); failures.append('APK: '+str(err))
            try:
                fw=tx.child(a.project,'system/system/framework/framework.jar',False)
                if fw.is_file():
                    subprocess.run([sys.executable,'-B',str(root/'settings-client/apply_settings_framework.py'),
                                    '--port',str(a.port),'--project',str(a.project),'--record',str(record/'settings')],check=True)
                    state['settings']=tx.read_json(record/'settings/result.json')['state']
                else:
                    state['settings']='target_absent'
            except Exception as err:
                state['settings']='failed'; state['settings_error']=str(err); failures.append('Settings: '+str(err))
            check(not failures,'; '.join(failures))
            state['status']=('partial_pending' if state.get('apk_status')=='awaiting_verified_oem_signature' else 'completed')
        finally:
            os.close(fd)
    except Exception as err:
        state.update(status='failed',error=str(err))
        raise
    finally:
        save(record/'result.json',state)
        print(f'apk_status={state.get("apk_status","failed")}；Settings={state["settings"]}；总状态={state["status"]}',flush=True)
    print('原生界面记录：'+str(record/'result.json'),flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ('port','project','reference','record'):
        cli.add_argument('--'+k,type=Path,required=True)
    cli.add_argument('--signed-dir',type=Path)
    cli.add_argument('--apk-mode',choices=('rom-preinstall','signed-review'),
                     help='ROM assembly and offline review both report pending candidates without installing them.')
    cli.add_argument('--require-ready',action='store_true',help='Return nonzero if APKs remain unsigned.')
    try:
        run(cli.parse_args())
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as err:
        cli.exit(1,'原生界面适配失败：'+str(err)+'\n')
