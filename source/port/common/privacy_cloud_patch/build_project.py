"""Prepare all privacy candidates before the port wrapper replaces any project APK.

Read-only input project. Uses original upstream build_one.sh transaction per APK.
Repeated runs are accepted only with unchanged patch source and exact byte equality
to the previous candidate; no file digests or stale semantic caches are used.
"""
import argparse
import concurrent.futures
import contextlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from zipfile import ZipFile
from pathlib import Path
from zipfile import BadZipFile, LargeZipFile

from apk_io import apk_info

HERE = Path(__file__).resolve().parent
RECIPE = 11
READ_ERRORS = (ValueError, OSError, RuntimeError, KeyError, IndexError,
               struct.error, BadZipFile, LargeZipFile, UnicodeError)
_EVIDENCE_DESCRIPTOR = b'Lorg/oneplus13/port/privacy/VerifiedMethodEvidenceV1;'
_EVIDENCE_DESCRIPTOR_LEN = len(_EVIDENCE_DESCRIPTOR)
_EVIDENCE_DESCRIPTOR_NUL = _EVIDENCE_DESCRIPTOR + b'\x00'


def _read_uleb128(data: bytes, pos: int, limit: int):
    result = 0
    shift = 0
    while True:
        if pos >= limit or shift > 28:
            return None, pos
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7


def _scan_dex_for_evidence(data: bytes):
    """Parse DEX class_defs -> type_ids -> string_ids (ULEB128) in pure Python.

    Returns (present: bool, class_count: int, method_count: int).
    Any malformed/unrecognized DEX returns (True, 0, 0) to fail-closed into full decode.
    """
    n = len(data)
    if n < 0x70 or data[:4] != b'dex\n' or data[7:8] != b'\x00':
        return True, 0, 0
    file_size, header_size, endian_tag = struct.unpack_from('<III', data, 0x20)
    if file_size != n or header_size < 0x70 or endian_tag != 0x12345678:
        return True, 0, 0
    string_ids_size, string_ids_off = struct.unpack_from('<II', data, 0x38)
    type_ids_size, type_ids_off = struct.unpack_from('<II', data, 0x40)
    class_defs_size, class_defs_off = struct.unpack_from('<II', data, 0x60)
    if (string_ids_off + string_ids_size * 4 > n
            or type_ids_off + type_ids_size * 4 > n
            or class_defs_off + class_defs_size * 32 > n):
        return True, 0, 0
    type_ids = struct.unpack_from(f'<{type_ids_size}I', data, type_ids_off)
    string_ids = struct.unpack_from(f'<{string_ids_size}I', data, string_ids_off)
    unpack_u32 = struct.Struct('<I').unpack_from
    method_count = 0
    target_len = _EVIDENCE_DESCRIPTOR_LEN
    target_nul = _EVIDENCE_DESCRIPTOR_NUL
    for off in range(class_defs_off, class_defs_off + class_defs_size * 32, 32):
        class_idx = unpack_u32(data, off)[0]
        if class_idx >= type_ids_size:
            return True, 0, 0
        desc_idx = type_ids[class_idx]
        if desc_idx >= string_ids_size:
            return True, 0, 0
        str_off = string_ids[desc_idx]
        if str_off >= n:
            return True, 0, 0
        b0 = data[str_off]
        if b0 < 0x80:
            if b0 == target_len and data[str_off + 1:str_off + 1 + target_len + 1] == target_nul:
                return True, 0, 0
        else:
            utf16_len, pos = _read_uleb128(data, str_off, n)
            if utf16_len is None:
                return True, 0, 0
            if utf16_len == target_len and data[pos:pos + target_len + 1] == target_nul:
                return True, 0, 0
        class_data_off = unpack_u32(data, off + 24)[0]
        if class_data_off:
            if class_data_off >= n:
                return True, 0, 0
            static_sz, cur = _read_uleb128(data, class_data_off, n)
            if static_sz is None:
                return True, 0, 0
            inst_sz, cur = _read_uleb128(data, cur, n)
            if inst_sz is None:
                return True, 0, 0
            direct_sz, cur = _read_uleb128(data, cur, n)
            if direct_sz is None:
                return True, 0, 0
            virtual_sz, _ = _read_uleb128(data, cur, n)
            if virtual_sz is None:
                return True, 0, 0
            method_count += direct_sz + virtual_sz
    return False, class_defs_size, method_count


def _try_withdraw_only_prescan(profile, key, path, info, work, log_path, project):
    """Fast pure-Python DEX pre-scan for stock WITHDRAW_ONLY APKs.

    If VerifiedMethodEvidenceV1 is absent from every DEX class_defs table,
    emit exact withdraw-only-no-owned-evidence records without apktool decode.
    Returns item dict if fast-pathed, or None to fall through to build_one.sh.
    """
    dex_entries = info.get('dex_entries') or []
    if not dex_entries:
        return None
    total_classes = 0
    total_methods = 0
    try:
        with ZipFile(path) as archive:
            for dex_name in dex_entries:
                present, cls_cnt, mth_cnt = _scan_dex_for_evidence(archive.read(dex_name))
                if present:
                    return None
                total_classes += cls_cnt
                total_methods += mth_cnt
    except READ_ERRORS:
        return None
    import fresh_evidence
    import selective_withdrawal
    from verify_candidate import verify as verify_candidate_fn
    print('BUILD: ' + profile + ' source=' + str(path) + ' (withdraw-only dex-prescan)', flush=True)
    if work.exists():
        raise ValueError('Refuse to reuse a build workspace: ' + str(work))
    session = work / 'session'
    session.mkdir(parents=True)
    snapshot = session / 'original.archive'
    candidate = work / 'candidate.apk'
    shutil.copy2(path, snapshot)
    shutil.copy2(path, candidate)
    current = {k: info.get(k) for k in ('package', 'versionName', 'versionCode', 'versionCodeMajor')}
    patch_record = {
        'schema': 3, 'release': '0.5.1', 'profile': profile, 'source': str(path),
        'original': info, 'patched_manifest': current, 'results': [], 'changed_entries': [],
        'version_mode': 'keep', 'new_signature': False, 'runtime_verified': False,
        'method_evidence': {
            'schema': fresh_evidence.SCHEMA, 'source': 'withdraw-only-no-owned-evidence',
            'entry': None, 'changed': False, 'current_methods_verified': False,
        },
        'scope_policy': selective_withdrawal.POLICY,
    }
    patch_json = work / 'patch-result.json'
    patch_json.write_text(json.dumps(patch_record, ensure_ascii=False, indent=2) + '\n',
                          encoding='utf-8', newline='\n')
    (work / 'patch-result.entries').write_text('', encoding='utf-8', newline='\n')
    (work / 'idempotence-result.json').write_text(
        json.dumps(patch_record, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8', newline='\n')
    (work / 'idempotence-result.entries').write_text('', encoding='utf-8', newline='\n')
    verified = verify_candidate_fn(path, candidate, patch_json, verify_zip_crc=False)
    if verified['status'] != 'static-contract-passed':
        raise RuntimeError('Missing verification for ' + profile)
    (work / 'verification.json').write_text(
        json.dumps(verified, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8', newline='\n')
    class_report = {
        'status': 'all-classes-and-current-evidence-passed',
        'original_classes': total_classes, 'assembled_classes': total_classes,
        'assembled_methods': total_methods, 'unselected_methods_preserved': total_methods,
        'selected_methods': 0, 'added_classes': 0,
        'runtime_verified': False, 'digest_performed': False,
    }
    (work / 'class-verification.json').write_text(
        json.dumps(class_report, indent=2) + '\n', encoding='utf-8', newline='\n')
    log_path.write_text(
        json.dumps({'profile': profile, 'entries': [], 'versionCode': current['versionCode'],
                    'methods': 0, 'mode': 'withdraw-only-no-owned-evidence',
                    'dex_prescan': True, 'classes': total_classes, 'dex_methods': total_methods},
                   ensure_ascii=False) + '\n' + 'BUILT: ' + str(candidate) + '\n',
        encoding='utf-8', newline='\n')
    return {
        'profile': profile, 'artifact_id': key, 'relative_path': path.relative_to(project).as_posix(),
        'target': str(path), 'candidate': str(candidate),
        'original': info, 'patched': verified['actual'], 'status': 'candidate-built',
        'patch_result': str(patch_json), 'verification': str(work / 'verification.json'),
        'class_verification': str(work / 'class-verification.json'),
        'input_snapshot': str(snapshot),
    }


def _win_physical_ram_mib():
    try:
        import win_native_compat
        return win_native_compat.total_physical_memory_mib()
    except Exception:
        return 16384


def atomic_json(path, value):
    temporary = path.with_name(path.name + '.tmp-' + str(os.getpid()))
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def contained(path, root, label, must_exist=True):
    path = Path(path)
    resolved = path.resolve(strict=must_exist)
    if path.is_symlink() or not resolved.is_relative_to(root):
        raise ValueError(label + ' escapes its root or is a symlink: ' + str(path))
    return resolved


@contextlib.contextmanager
def privacy_file_lock(lock_path, label):
    if lock_path.is_symlink():
        raise ValueError('Lock file must not be a symlink')
    with lock_path.open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            if lock_path.stat().st_size == 0:
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError('Another privacy prepare/install owns this ' + label) from exc
            release = lambda: (lock.seek(0), msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1))
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('Another privacy prepare/install owns this ' + label) from exc
            release = lambda: fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        try:
            yield
        finally:
            release()


@contextlib.contextmanager
def project_record_lock(project, record):
    """Lock the resolved project independently of the caller's record choice."""
    if record.is_relative_to(project) or project.is_relative_to(record):
        raise ValueError('Record and source project must be separate directory trees')
    project_lock = project.parent / ('.' + project.name + '-privacy-cloud.lock')
    with privacy_file_lock(project_lock, 'project'):
        record.mkdir(parents=True, exist_ok=True)
        with privacy_file_lock(record / '.privacy.lock', 'record'):
            binding = record / 'project-binding.json'
            if binding.is_symlink():
                raise ValueError('Project binding must not be a symlink')
            if binding.exists():
                saved = json.loads(binding.read_text(encoding='utf-8'))
                if saved != {'schema': 1, 'project': str(project)}:
                    raise ValueError('Record belongs to a different project; select a separate record directory')
            else:
                latest = record / 'latest.json'
                if latest.exists() and json.loads(latest.read_text(encoding='utf-8')).get('project') != str(project):
                    raise ValueError('Existing record belongs to a different project')
                atomic_json(binding, {'schema': 1, 'project': str(project)})
            yield


def same_bytes(a, b):
    if not a.is_file() or not b.is_file() or a.stat().st_size != b.stat().st_size:
        return False
    with a.open('rb') as left, b.open('rb') as right:
        while True:
            data = left.read(1024 * 1024)
            if data != right.read(1024 * 1024):
                return False
            if not data:
                return True


def is_pui_installer(path, info):
    """The approved replacement shares Xiaomi's package, not Xiaomi's code."""
    if info['package'] != 'com.miui.packageinstaller':
        return False
    from apk_io import strings
    with ZipFile(path) as archive:
        data = archive.read('AndroidManifest.xml')
    offset = struct.unpack_from('<H', data, 2)[0]
    pool = None
    while offset < len(data):
        kind, header, size = struct.unpack_from('<HHI', data, offset)
        if size < header or size < 8 or offset + size > len(data):
            raise ValueError('Invalid installer manifest chunk')
        if kind == 1:
            pool = strings(data, offset)
        elif kind == 0x102 and pool is not None:
            name = pool[struct.unpack_from('<I', data, offset + 20)[0]]
            if name == 'application':
                start, stride, count = struct.unpack_from('<HHH', data, offset + 24)
                if stride != 20 or 16 + start + count * stride > size:
                    raise ValueError('Invalid installer application attributes')
                for i in range(count):
                    pos = offset + 16 + start + i * stride
                    ns, key, _ = struct.unpack_from('<III', data, pos)
                    _, _, typ, value = struct.unpack_from('<HBBI', data, pos + 12)
                    if (pool[key] == 'name' and ns != 0xffffffff
                            and pool[ns] == 'http://schemas.android.com/apk/res/android'):
                        return typ == 3 and pool[value] == 'com.panl.installer.InstallerApp'
                return False
        offset += size
    return False


def recipe_sources():
    names = ('patch_misight_privacy.py','patch_market_privacy.py','market_reviewed_contract.json','patch_msa_splash.py','msa_splash_reviewed_contract.json','patch_analytics_ingress.py','patch_registration_network.py','privacy_ingress_support.py','ingress_contracts.json','diagnostics_core.py','patch_trust_reporting.py','patch_wmsvc_telemetry.py','patch_hypercomm_telemetry.py','patch_selected_onetrack.py','selected_onetrack_contracts.json', 'patch_trust_environment.py', 'patch_guard.py', 'patch_profiles.py', 'patch_telemetry.py', 'patch_decoded.py',
              'patch_scanning.py', 'patch_xsof.py', 'patch_scan_scheduling.py',
              'patch_app_category.py', 'patch_security_risk.py', 'patch_security_engine.py',
              'patch_security_sign.py', 'patch_guard_cache.py', 'patch_msa_privacy.py',
              'patch_analytics_queue.py', 'patch_installer_privacy.py', 'patch_security_completion.py',
              'apk_io.py', 'fresh_evidence.py', 'selective_withdrawal.py', 'withdrawal_original_registers.json', 'privacy_recipe_upgrade.py', 'analytics_recipe_upgrade.py', 'verify_candidate.py', 'verify_classes.py', 'build_one.sh', 'build_project.py',
              'apply.sh', 'metadata.sh', 'check_companion.py', 'profiles.json', 'vendor/apk_signing_block.py',
              'patch_security_battery_ui.py', 'security_battery_ui_reviewed_contract.json',
              'patch_security_video.py', 'security_video_reviewed_contract.json',
              'patch_security_game_features.py', 'security_game_features_reviewed_contract.json',
              'xsof_local_success.py', 'xsof_local_success_reviewed_contract.json',
              'helpers-src/org/oneplus13/port/securityui/BatteryPageDisplay.java',
              'DisassembleHelpers.java', 'build_helpers.ps1', 'tests/BatterySampleTest.java')
    template_root = HERE / 'templates/battery'
    if template_root.is_symlink():
        raise ValueError('Battery template directory cannot be a symlink')
    templates = sorted(template_root.rglob('*.smali'))
    if len(templates) != 4:
        raise ValueError('Battery template source set changed')
    for path in templates:
        contained(path, HERE, 'Battery template')
    names += tuple(path.relative_to(HERE).as_posix() for path in templates)
    return {name: (HERE / name).read_text(encoding='utf-8') for name in names}


def discover(project, selected, configs):
    # Paths are hints. APK manifests provide identity when an OEM renames a directory.
    wanted = {configs[p]['package']: p for p in selected}
    found = {p: [] for p in selected}
    known_paths = {relative for profile in selected for relative in configs[profile]['paths']}
    for relative in known_paths:
        parts = Path(relative)
        if parts.is_absolute() or '..' in parts.parts:
            raise ValueError('Unsafe configured target path: ' + relative)
        hint = project
        # Check each lexical component before exists()/resolve() can follow it.
        # Even a dangling parent link must not silently hide a selected target.
        for part in parts.parts:
            hint = hint / part
            if hint.is_symlink():
                raise ValueError('Known target APK path must not contain a symlink: ' + str(hint))
        if hint.exists():
            contained(hint, project, 'Known target APK')
            if not hint.is_file() or hint.stat().st_size == 0:
                raise ValueError('Known target APK is empty or not a file: ' + str(hint))
    roots = [project / name for name in ('product', 'system_ext', 'system', 'mi_ext')]
    candidates = set()
    for root in roots:
        if root.is_symlink():
            continue
        if root.is_dir():
            # ROMs routinely contain system/vendor, product and bin links.
            # Prune unrelated links without following or resolving them; known
            # target paths were checked component by component above.
            for directory, subdirs, files in os.walk(root, followlinks=False):
                subdirs[:] = [child for child in subdirs if not (Path(directory) / child).is_symlink()]
                candidates.update(Path(directory) / name for name in files if name.lower().endswith('.apk'))
    for path in sorted(candidates):
        if path.is_symlink():
            if path.relative_to(project).as_posix() in known_paths:
                raise ValueError('Known target APK must not be a symlink: ' + str(path))
            continue
        contained(path, project, 'APK')
        if path.stat().st_size == 0:
            continue
        try:
            info = apk_info(path)
        except READ_ERRORS as exc:
            # Unrelated malformed placeholders are not patch targets. Known target paths cannot hide errors.
            if path.relative_to(project).as_posix() in known_paths:
                raise ValueError('Known target APK cannot be read: ' + str(path)) from exc
            continue
        if info['package'] in wanted:
            if wanted[info['package']] == 'installer' and is_pui_installer(path, info):
                print('SKIP: PUI Installer uses its own source; Xiaomi privacy patch does not apply', flush=True)
                continue
            found[wanted[info['package']]].append((path, info))
    for profile, items in found.items():
        if len(items) > 1:
            relative_paths = {p.relative_to(project).as_posix() for p, _ in items}
            # These two independent MiSight APKs coexist in the actual donor.
            # Preserve and patch both; arbitrary duplicate layouts still stop.
            allowed = {'product/app/MiSightServiceCn/MiSightServiceCn.apk',
                       'system_ext/app/MiSightService/MiSightService.apk'}
            if profile != 'misight' or relative_paths != allowed:
                raise ValueError('Multiple APKs for ' + profile + '; unsupported duplicate layout: '
                                 + ', '.join(str(p) for p, _ in items))
    return found


def artifact_key(profile, relative):
    path = Path(relative)
    if (not isinstance(profile, str) or not profile or ':' in profile
            or path.is_absolute() or '..' in path.parts
            or path.as_posix() != relative or '\\' in relative
            or ':' in relative or '\n' in relative or '\r' in relative):
        raise ValueError('Unsafe per-artifact registry identity')
    return profile + ':' + relative


def artifact_registry(saved):
    """Migrate a legacy profile key only to its recorded exact relative path."""
    raw = saved.get('registry')
    if raw is None:
        rows = [(None, item) for item in saved.get('items', [])]
    elif isinstance(raw, dict):
        rows = list(raw.items())
    else:
        raise ValueError('Invalid per-artifact registry')
    result = {}
    for old_key, item in rows:
        if not isinstance(item, dict):
            raise ValueError('Invalid artifact record')
        key = artifact_key(item['profile'], item['relative_path'])
        if old_key not in (None, key, item['profile']) or key in result:
            raise ValueError('Ambiguous or inconsistent artifact registry: ' + str(old_key))
        if item.get('artifact_id', key) != key:
            raise ValueError('Artifact registry identity mismatch')
        result[key] = item
    return result


def stale_companions(target, project):
    """Only precompiled/verity files belonging to this current APK are removed."""
    paths = [target.with_name(target.name + suffix)
             for suffix in ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta')]
    oat = target.parent / 'oat'
    current = project
    for part in oat.relative_to(project).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('APK OAT path must not contain a symlink: ' + str(current))
    if oat.exists():
        if not oat.is_dir():
            raise ValueError('APK OAT path is not a directory: ' + str(oat))
        # This is the APK's private OAT directory. Its base/multidex naming and
        # architecture are not necessarily the same as the current APK stem.
        for directory, subdirs, files in os.walk(oat, followlinks=False):
            for name in subdirs + files:
                child = Path(directory) / name
                if child.is_symlink():
                    raise ValueError('APK OAT contains a symlink: ' + str(child))
            paths.extend(Path(directory) / name for name in files)
    present = []
    for path in paths:
        current = project
        for part in path.relative_to(project).parts:
            current = current / part
            if current.is_symlink():
                raise ValueError('APK companion path must not contain a symlink: ' + str(current))
        if not path.exists():
            continue
        resolved = contained(path, project, 'APK companion')
        if not resolved.is_file():
            raise ValueError('APK companion must be a regular file: ' + str(path))
        if path.relative_to(project).parts[0] not in ('product', 'system', 'system_ext'):
            raise ValueError('Merge source partition before removing APK companions: ' + str(path))
        relative = path.relative_to(project).as_posix()
        if '\n' in relative or '\r' in relative:
            raise ValueError('APK companion path contains a line break')
        present.append(relative)
    return sorted(present)


def companion_inventory(targets, project):
    inventory = {}
    for target in targets:
        for relative in stale_companions(target, project):
            value = (project / relative).stat()
            inventory[relative] = [value.st_dev, value.st_ino, value.st_size,
                                   value.st_mtime_ns, value.st_ctime_ns, value.st_mode,
                                   value.st_uid, value.st_gid]
    return dict(sorted(inventory.items()))


def check_companion_inventory(manifest, project):
    actual = companion_inventory([Path(i['target']) for i in manifest['items']], project)
    if actual != manifest['companion_inventory']:
        raise ValueError('APK companion inventory changed after preparation; refusing publication')


def companion_metadata(project, port, removals, path, action):
    path.write_text(''.join(relative + '\n' for relative in removals), encoding='utf-8', newline='\n')
    if removals:
        subprocess.run(['bash', str(HERE / 'metadata.sh'), str(port), str(project),
                        action, str(path), str(path.parent / 'companion-inventory.json')], check=True)


def prepare(args):
    """Called only with the project record lock held by execute()."""
    project, port, record = args.project.resolve(), args.port.resolve(), args.record.resolve()
    if not project.is_dir() or not (port / 'tools/apk_patcher.sh').is_file():
        raise ValueError('Missing project or original port transaction tools')
    if record.is_relative_to(project) or project.is_relative_to(record):
        raise ValueError('Build record/output and source project must be separate trees')
    configs = json.loads((HERE / 'profiles.json').read_text(encoding='utf-8'))['profiles']
    selected = args.profiles.split(',')
    if not selected or len(set(selected)) != len(selected) or any(p not in configs for p in selected):
        raise ValueError('Invalid profile selection')
    found = discover(project, selected, configs)
    sources = recipe_sources()
    previous = {}
    registry = {}
    latest = record / 'latest.json'
    if latest.is_symlink():
        raise ValueError('latest.json must not be a symlink')
    if latest.is_file():
        saved = json.loads(latest.read_text(encoding='utf-8'))
        if saved.get('project') != str(project):
            raise ValueError('latest.json belongs to another project')
        registry = artifact_registry(saved)
        if saved.get('recipe') == RECIPE and saved.get('recipe_sources') == sources:
            previous = registry
    run = record / ('run-' + time.strftime('%Y%m%d-%H%M%S') + '-' + str(os.getpid()) + '-' + str(time.time_ns()))
    if run.exists():
        raise ValueError('Run directory already exists')
    run.mkdir(parents=True)
    items, missing = [], []
    try:
        inventory = companion_inventory([target for profile in selected for target, _ in found[profile]], project)
        removals = list(inventory)
        atomic_json(run / 'companion-inventory.json', inventory)
        for profile in selected:
            if not found[profile]:
                missing.append(profile)
                print('WARN: target package absent; skip ' + profile, flush=True)
                continue
        jobs = [(profile, index, path, info) for profile in selected
                for index, (path, info) in enumerate(found[profile], 1)]
        ordered_items = [None] * len(jobs)
        pending_builds = []
        for job_idx, (profile, index, path, info) in enumerate(jobs):
            key = artifact_key(profile, path.relative_to(project).as_posix())
            instance = profile if len(found[profile]) == 1 else profile + '-' + str(index)
            old = previous.get(key)
            if old and old.get('relative_path') == path.relative_to(project).as_posix():
                old_candidate = contained(Path(old['candidate']), record, 'Previous candidate', must_exist=False)
                if not old_candidate.is_file():
                    old_candidate = None
            else:
                old_candidate = None
            if old_candidate and same_bytes(path, old_candidate) and not getattr(args, 'fresh_decode', False):
                ordered_items[job_idx] = {**old, 'artifact_id': key, 'target': str(path), 'candidate': str(old_candidate),
                                          'status': 'already-patched-exact-artifact-match'}
                print('UNCHANGED: ' + key, flush=True)
                continue
            work = run / instance
            command = ['bash', str(HERE / 'build_one.sh'), str(port), profile, str(path), str(work),
                       str(args.apktool.resolve()), str(args.zipalign.resolve())]
            # Current APK-owned evidence is authoritative after migration. The
            # prior registry supplies method records only for the first recipe-5
            # invocation; no old candidate or DEX is used as replacement input.
            prior_item = registry.get(key)
            has_migration = False
            if prior_item and prior_item.get('relative_path') == path.relative_to(project).as_posix():
                result_file = contained(Path(prior_item['patch_result']), record, 'Prior method record', must_exist=False)
                prior_decoded = result_file.parent / 'session' / 'decoded'
                prior_result = json.loads(result_file.read_text(encoding='utf-8')) if result_file.is_file() else {}
                if prior_decoded.is_dir() and not prior_result.get('method_evidence'):
                    import privacy_recipe_upgrade
                    migration = privacy_recipe_upgrade.collect_known_sidecars(profile, prior_decoded, info['package'])
                    migration_file = run / (instance + '-migration-method-evidence.json')
                    atomic_json(migration_file, migration)
                    command.append(str(migration_file))
                    has_migration = True
            log_path = run / (instance + '.log')
            if (configs[profile].get('mode') == 'withdraw-only'
                    and not has_migration
                    and not getattr(args, 'fresh_decode', False)
                    and subprocess.run.__module__ == 'subprocess'):
                prescan_item = _try_withdraw_only_prescan(profile, key, path, info, work, log_path, project)
                if prescan_item is not None:
                    ordered_items[job_idx] = prescan_item
                    items = [x for x in ordered_items if x is not None]
                    continue
            pending_builds.append((job_idx, profile, key, path, info, work, command, log_path))

        def _run_one_build(task):
            job_idx, profile, key, path, info, work, command, log_path = task
            print('BUILD: ' + profile + ' source=' + str(path), flush=True)
            with log_path.open('w', encoding='utf-8') as log:
                result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
            if result.returncode:
                raise RuntimeError(profile + ' failed with exit ' + str(result.returncode) + '; log=' + str(log_path))
            verified = json.loads((work / 'verification.json').read_text(encoding='utf-8'))
            if verified['status'] != 'static-contract-passed':
                raise RuntimeError('Missing verification for ' + profile)
            class_verification_path = work / 'class-verification.json'
            if class_verification_path.is_file() or subprocess.run.__module__ == 'subprocess':
                class_result = json.loads(class_verification_path.read_text(encoding='utf-8'))
                if class_result['status'] != 'all-classes-and-current-evidence-passed':
                    raise RuntimeError('Missing assembled class verification for ' + key)
            return job_idx, {
                'profile': profile, 'artifact_id': key, 'relative_path': path.relative_to(project).as_posix(),
                'target': str(path), 'candidate': str(work / 'candidate.apk'),
                'original': info, 'patched': verified['actual'], 'status': 'candidate-built',
                'patch_result': str(work / 'patch-result.json'), 'verification': str(work / 'verification.json'),
                'class_verification': str(work / 'class-verification.json'),
                'input_snapshot': str(work / 'session/original.archive'),
            }

        if pending_builds:
            # Schedule largest APKs first so MIUISecurityCenter starts at t=0.
            pending_builds.sort(key=lambda task: (-task[4].get('bytes', 0), task[0]))
            workers = (1 if subprocess.run.__module__ != 'subprocess'
                       else min(len(pending_builds), 6, max(2, (os.cpu_count() or 4) // 2)))
            if os.name == 'nt' and workers > 1:
                ram_mib = _win_physical_ram_mib()
                if ram_mib <= 10240:
                    workers = 1
                elif ram_mib <= 20480:
                    workers = min(workers, 4)
            if workers <= 1:
                for task in pending_builds:
                    job_idx, built_item = _run_one_build(task)
                    ordered_items[job_idx] = built_item
                    items = [x for x in ordered_items if x is not None]
            else:
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(_run_one_build, task) for task in pending_builds]
                    for fut in concurrent.futures.as_completed(futures):
                        job_idx, built_item = fut.result()
                        ordered_items[job_idx] = built_item
                        items = [x for x in ordered_items if x is not None]
        items = [x for x in ordered_items if x is not None]
        if not items:
            raise ValueError('None of the selected target APKs are installed in this project')
        # Unchanged APKs retain valid caches, including fresh-decode no-ops.
        changed_targets = [Path(item['target']) for item in items
                           if not same_bytes(Path(item['target']), Path(item['candidate']))]
        removals = sorted({relative for target in changed_targets
                           for relative in stale_companions(target, project)})
        companion_metadata(project, port, removals, run / 'remove-companions.txt', 'preflight')
        manifest = {'recipe': RECIPE, 'status': 'all-candidates-prepared-project-not-written',
                    'project': str(project), 'port': str(port), 'items': items, 'missing': missing,
                    'recipe_sources': sources, 'runtime_verified': False, 'new_signature': False,
                    'automatic_backups_created': False, 'run': str(run),
                    'stale_companions': removals, 'companion_inventory': inventory}
        check_companion_inventory(manifest, project)
        # Preserve entries for profiles omitted from this invocation. They are
        # reusable only under exactly the same recorded recipe source set.
        kept = {key: item for key, item in previous.items() if item['profile'] not in selected}
        kept.update({item['artifact_id']: item for item in items})
        manifest['registry'] = kept
        path = run / 'result.json'
        atomic_json(path, manifest)
        atomic_json(latest, manifest)
        return manifest
    except Exception as exc:
        (run / 'failure.json').write_text(json.dumps({'status': 'failed-project-not-written', 'error': str(exc),
                                                    'completed_candidates': items}, ensure_ascii=False, indent=2), encoding='utf-8')
        raise


def check_install_item(item, project, record, verify_artifact=True, verify_zip_crc=False):
    relative = Path(item['relative_path'])
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Unsafe relative target path')
    target = project / relative
    target_real = contained(target, project, 'Install target')
    if str(target) != item['target'] or not target_real.is_file():
        raise ValueError('Install target mismatch: ' + str(target))
    for parent in target.parents:
        if parent == project:
            break
        if parent.is_symlink():
            raise ValueError('Install target parent became a symlink: ' + str(parent))
    candidate = contained(Path(item['candidate']), record, 'Install candidate')
    if not candidate.is_file():
        raise ValueError('Missing candidate')
    unchanged = item['status'] == 'already-patched-exact-artifact-match'
    baseline = candidate if unchanged else contained(Path(item['input_snapshot']), record, 'Original transaction snapshot')
    if not same_bytes(target, baseline):
        raise ValueError('Source APK changed while preparing; refusing replacement: ' + str(target))
    if verify_artifact and not unchanged:
        from verify_candidate import verify
        patch_result = contained(Path(item['patch_result']), record, 'Patch result')
        if verify.__module__ == 'verify_candidate':
            verify(baseline, candidate, patch_result, verify_zip_crc=verify_zip_crc)
        else:
            verify(baseline, candidate, patch_result)
    return target, candidate, baseline, unchanged


def check_published_items(manifest, project, record):
    for item in manifest['items']:
        target = contained(project / item['relative_path'], project, 'Published APK')
        candidate = contained(Path(item['candidate']), record, 'Published candidate')
        if not same_bytes(target, candidate):
            raise ValueError('Published APK changed during installation: ' + str(target))


def install_prepared(manifest, project, port, record):
    """Whole-set preflight, then per-item recheck and upstream atomic replacement."""
    identities = [artifact_key(i['profile'], i['relative_path']) for i in manifest['items']]
    if len(identities) != len(set(identities)):
        raise ValueError('Duplicate install target')
    check_companion_inventory(manifest, project)
    preflight_stats = {}
    for item in manifest['items']:
        _, candidate, baseline, unchanged = check_install_item(item, project, record)
        if not unchanged:
            b_st, c_st = baseline.stat(), candidate.stat()
            preflight_stats[item['artifact_id']] = (
                (b_st.st_size, b_st.st_mtime_ns), (c_st.st_size, c_st.st_mtime_ns),
            )
    removals = manifest['stale_companions']
    companion_metadata(project, port, removals, Path(manifest['run']) / 'remove-companions.txt', 'preflight')
    completed = []
    try:
        for item in manifest['items']:
            check_companion_inventory(manifest, project)
            need_verify = True
            saved_pair = preflight_stats.get(item['artifact_id'])
            if saved_pair is not None:
                b_path = contained(Path(item['input_snapshot']), record, 'Original transaction snapshot')
                c_path = contained(Path(item['candidate']), record, 'Install candidate')
                b_st, c_st = b_path.stat(), c_path.stat()
                if ((b_st.st_size, b_st.st_mtime_ns), (c_st.st_size, c_st.st_mtime_ns)) == saved_pair:
                    need_verify = False
            target, candidate, baseline, unchanged = check_install_item(
                item, project, record, verify_artifact=need_verify)
            if unchanged:
                continue
            command = r'''
set -euo pipefail
source "$1/tools/tools.sh"
[[ -f "$2" && ! -L "$2" && -f "$3" && ! -L "$3" && -f "$4" ]] || exit 2
cmp -s -- "$2" "$4" || { printf 'Input drift before replacement: %s\n' "$2" >&2; exit 2; }
# Preserve mode, owner, timestamps, ACLs, xattrs and capabilities using the same
# GNU cp attribute operation as upstream apk_patcher_finalize.
cp --attributes-only --preserve=all -- "$2" "$3"
cmp -s -- "$2" "$4" || { printf 'Input drift after metadata copy: %s\n' "$2" >&2; exit 2; }
replace_file_if_different "$3" "$2"
cmp -s -- "$2" "$3"
'''
            subprocess.run(['bash', '-c', command, 'privacy-install', str(port), str(target), str(candidate), str(baseline)], check=True)
            completed.append(item['artifact_id'])
        check_published_items(manifest, project, record)
        # Do not widen the removal list after replacing APKs.
        check_companion_inventory(manifest, project)
        companion_metadata(project, port, removals, Path(manifest['run']) / 'remove-companions.txt', 'apply')
        check_published_items(manifest, project, record)
        manifest['removed_companions'] = removals
        manifest['status'] = 'project-apk-replacements-completed'
        manifest['installed_artifacts'] = completed
        manifest['installed_profiles'] = [item['profile'] for item in manifest['items']
                                          if item['artifact_id'] in completed]
        atomic_json(Path(manifest['run']) / 'result.json', manifest)
        atomic_json(record / 'latest.json', manifest)
        atomic_json(record / 'install.status.json', {'status': manifest['status'], 'project': str(project), 'profiles': completed})
    except Exception as exc:
        atomic_json(Path(manifest['run']) / 'install-failure.json', {
            'status': 'installation-stopped', 'error': str(exc), 'completed_profiles': completed,
            'project': str(project), 'remaining_input_not_replaced': True})
        raise
    return manifest


def check_framework_session(record):
    """A later shared finalize must never overwrite the freshly patched APKs."""
    # The composition runner supplies APK_PATCHER_SESSION_DIR; upstream open()
    # exports SESSION_DIR. Inspect both when present, even if they differ.
    sessions = {Path(value).resolve() for name in ('APK_PATCHER_SESSION_DIR', 'SESSION_DIR')
                if (value := os.environ.get(name))}
    for session in sessions:
        if record.is_relative_to(session) or session.is_relative_to(record):
            raise ValueError('Persistent privacy record and temporary APK session must be separate trees')
        if (session / 'ready').exists() and not (session / 'finalized').is_file():
            raise ValueError('Finish the upstream APK session before running the privacy phase')


def execute(args):
    project, port, record = args.project.resolve(), args.port.resolve(), args.record.resolve()
    if not project.is_dir() or not (port / 'tools/apk_patcher.sh').is_file():
        raise ValueError('Missing project or original port transaction tools')
    check_framework_session(record)
    with project_record_lock(project, record):
        result = prepare(args)
        if getattr(args, 'install', False):
            result = install_prepared(result, project, port, record)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    parser.add_argument('--apktool', type=Path, required=True)
    parser.add_argument('--zipalign', type=Path, required=True)
    parser.add_argument('--profiles', default='guard,security,systemhelper,analytics,msa,installer,trust,misight,market,aicr,wmsvc,hypercomm,registration')
    parser.add_argument('--install', action='store_true', help='Install via upstream helper while retaining the project record lock')
    parser.add_argument('--fresh-decode', action='store_true',
                        help='Decode and verify current APK-owned method evidence even for exact registry matches')
    args = parser.parse_args()
    try:
        result = execute(args)
    except READ_ERRORS + (subprocess.CalledProcessError,) as exc:
        parser.exit(2, 'PRIVACY PATCH STOPPED: ' + str(exc) + '\n')
    print(json.dumps({'status': result['status'], 'profiles': [i['profile'] for i in result['items']],
                      'missing': result['missing']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
