"""Apply Android inode metadata, then build real EROFS partition images.

Image construction is distinct from SELinux/boot readiness. Never marks an
unvalidated policy as flashable. No content digests or image decode validation.
"""
from __future__ import annotations
import argparse
import ctypes
import ctypes.util
import errno
from functools import cache
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import time

from policy_state import collect_policy_identity
from security_patch import run as security_patch

WORK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work')
PROJECT = Path('/root/oneplus13-hyperos4-work/project')
DEFAULT_OUT = Path('/mnt/e/MIO/out/OnePlus13_HyperOS4_OS4.0.27.0.XEOCNXM_20261102')
PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')


def baseline_version(project: Path) -> str | None:
    """Describe the current product, never a historical hardcoded donor."""
    for relative in ('product/etc/build.prop', 'product/build.prop'):
        path = project / relative
        if not path.is_file() or path.is_symlink():
            continue
        lines = path.read_text(encoding='utf-8').splitlines()
        for key in ('ro.product.build.version.incremental', 'ro.build.version.incremental'):
            values = {line.split('=', 1)[1].strip() for line in lines
                      if line.startswith(key + '=') and line.split('=', 1)[1].strip()}
            if len(values) == 1:
                return values.pop()
    return None


def _cygwin_path(path: Path) -> str:
    if os.name != 'nt':
        return str(path)
    try:
        import win_native_compat
        return win_native_compat.posix_path_for_cygwin(path)
    except ImportError:
        pass
    raw = str(path)
    if raw.startswith('\\\\?\\UNC\\') or raw.startswith('//?/UNC/'):
        raw = '\\\\' + raw[8:]
    elif raw.startswith('\\\\?\\') or raw.startswith('//?/'):
        raw = raw[4:]
    norm = raw.replace('\\', '/')
    match = re.match(r'^([A-Za-z]):(/.*)?$', norm)
    if match:
        return f'/cygdrive/{match.group(1).lower()}{match.group(2) or ""}'
    return norm


def _resolve_config_profile(project: Path) -> tuple[Path, str, str]:
    dna = project / 'DNA_config'
    normal = project / 'config'
    if dna.is_dir() and not dna.is_symlink():
        return dna.resolve(strict=True), '{part}_fsconfig.txt', '{part}_contexts.txt'
    if normal.is_dir() and not normal.is_symlink():
        return normal.resolve(strict=True), '{part}_fs_config', '{part}_file_contexts'
    raise RuntimeError('Missing DNA_config or config metadata profile: ' + str(project))


def _prepare_canned_fsconfig(project: Path, part: str, fsconfig_file: Path, logs_dir: Path) -> Path:
    """Ensure mkfs.erofs --fs-config-file has an explicit '/' root inode entry."""
    text = fsconfig_file.read_text(encoding='utf-8')
    for line in text.splitlines():
        fields = line.split()
        if fields and not fields[0].startswith('#') and fields[0] == '/':
            return fsconfig_file
    root_uid, root_gid, root_mode, root_caps = fs_entries(project, part)['']
    cap_suffix = f' capabilities={hex(root_caps)}' if root_caps else ''
    canned = logs_dir / f'{part}-canned.fs_config'
    canned.write_text(f'/ {root_uid} {root_gid} {root_mode:04o}{cap_suffix}\n' + text, encoding='utf-8')
    return canned


@cache
def metadata_paths(project: Path, part: str) -> tuple[Path, Path]:
    """Resolve both profiles through the repository's authoritative helpers."""
    if part not in PARTS:
        raise RuntimeError("Unsupported partition: " + part)
    cfg, fsc_t, ctx_t = _resolve_config_profile(project)
    return cfg / fsc_t.format(part=part), cfg / ctx_t.format(part=part)


def fs_options_path(project: Path, part: str) -> Path:
    """Read the source filesystem options from the selected metadata profile."""
    if part not in PARTS:
        raise RuntimeError("Unsupported partition: " + part)
    cfg, _, _ = _resolve_config_profile(project)
    path = cfg / f'{part}_fs_options'
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(project):
        raise RuntimeError("Missing or unsafe source filesystem options: " + str(path))
    return path


def source_uuid(project: Path, part: str) -> str:
    options = fs_options_path(project, part).read_text()
    matches = re.findall(r'Filesystem UUID:\s*([0-9a-fA-F-]{36})', options)
    if len(matches) != 1 or not re.fullmatch(
            r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', matches[0]):
        raise RuntimeError('Source UUID must occur exactly once: ' + part)
    return matches[0]


def validate_policy_record(project: Path, path: Path) -> dict:
    """Require successful policy installation and unchanged local inputs."""
    if path.is_symlink() or not path.is_file():
        raise RuntimeError('Final packaging requires an installed compiled policy record.')
    record = json.loads(path.read_text())
    if not isinstance(record, dict) or record.get('compiled') is not True or record.get('project_written') is not True:
        raise RuntimeError('Merged SELinux is not yet compiled and installed.')
    bound = record.get('project')
    if not isinstance(bound, str) or Path(bound).resolve() != project:
        raise RuntimeError('Merged SELinux record belongs to a different project.')
    identity = record.get('policy_input_identity')
    kind = record.get('policy_identity_kind')
    fields = {'st_dev', 'st_ino', 'st_size', 'st_mtime_ns'}
    if kind != 'local_stat_v1; freshness only, no digest' or not isinstance(identity, dict) or not identity:
        raise RuntimeError('Merged SELinux has no current input identity; rerun policy before packaging.')
    for relative, info in identity.items():
        if not isinstance(relative, str) or not isinstance(info, dict) or set(info) != fields or any(
                type(value) is not int for value in info.values()):
            raise RuntimeError('Merged SELinux input identity is invalid; rerun policy before packaging.')
    try:
        current = collect_policy_identity(project)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise RuntimeError('Cannot verify merged SELinux inputs; rerun policy before packaging: ' + str(exc)) from exc
    if current != identity:
        raise RuntimeError('Merged SELinux inputs changed since installation; rerun policy before packaging.')
    return record


def preflight_partitions(project: Path, parts: list[str], *, metadata_only: bool = False) -> dict:
    if len(parts) != len(set(parts)):
        raise RuntimeError('Requested partitions must be distinct.')
    uuids = {}
    for part in parts:
        tree = project / part
        if tree.is_symlink() or not tree.is_dir():
            raise RuntimeError('Partition tree is missing or unsafe: ' + part)
        for path in metadata_paths(project, part):
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(project):
                raise RuntimeError('Missing or unsafe partition metadata: ' + str(path))
        fs_entries(project, part)
        if not metadata_only:
            uuids[part] = source_uuid(project, part)
    return uuids


def fs_entries(project: Path, part: str):
    result = {}
    for number, line in enumerate(metadata_paths(project, part)[0].read_text().splitlines(), 1):
        fields = line.split()
        if not fields or fields[0].startswith('#'):
            continue
        if len(fields) < 4:
            raise RuntimeError(f'{part} fs_config line {number}: fewer than four fields')
        path = fields[0].rstrip('/')
        if not path:
            continue
        if path == part:
            rel = ''
        elif path.startswith(part+'/'):
            rel = path[len(part)+1:]
        else:
            raise RuntimeError(f'Unexpected metadata partition prefix: {path}')
        if '..' in Path(rel).parts or Path(rel).is_absolute():
            raise RuntimeError('Unsafe metadata path: '+path)
        caps = 0
        for field in fields[4:]:
            if field.startswith('capabilities='):
                caps = int(field.split('=', 1)[1], 0)
        value = (int(fields[1]), int(fields[2]), int(fields[3], 8), caps)
        if rel in result and result[rel] != value:
            raise RuntimeError('Conflicting fs_config entries for '+path)
        result[rel] = value
    if '' not in result:
        raise RuntimeError('Partition root missing from fs_config: '+part)
    return result


class ContextLookup:
    class Option(ctypes.Structure):
        _fields_ = [('type', ctypes.c_int), ('value', ctypes.c_char_p)]

    def __init__(self, filename: Path):
        self._win_mode = (os.name == 'nt')
        self._dll_dirs = []
        if self._win_mode:
            dll_str = shutil.which('selabel_lookup.dll')
            rt = Path(os.environ['OP13_RUNTIME_ROOT']) if os.environ.get('OP13_RUNTIME_ROOT') else None
            if not dll_str and rt and (rt / 'tools/bin/selabel_lookup.dll').is_file():
                dll_str = str(rt / 'tools/bin/selabel_lookup.dll')
            if not dll_str:
                raise OSError(errno.ENOENT, 'Missing selabel_lookup.dll for Windows SELinux context validation')
            dll_path = Path(dll_str).resolve()
            if hasattr(os, 'add_dll_directory'):
                self._dll_dirs.append(os.add_dll_directory(str(dll_path.parent)))
                if rt and (rt / 'usr/bin').is_dir():
                    self._dll_dirs.append(os.add_dll_directory(str(rt / 'usr/bin')))
            self.lib = ctypes.CDLL(str(dll_path), use_errno=True)
            self.lib.op13_selabel_open.argtypes = [ctypes.c_char_p]
            self.lib.op13_selabel_open.restype = ctypes.c_void_p
            self.lib.op13_selabel_lookup.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
            ]
            self.lib.op13_selabel_lookup.restype = ctypes.c_int
            self.lib.op13_selabel_close.argtypes = [ctypes.c_void_p]
            self.lib.op13_selabel_close.restype = None
            try:
                encoded_filename = str(filename).encode('mbcs')
            except UnicodeEncodeError:
                encoded_filename = str(filename).encode('utf-8')
            self.handle = self.lib.op13_selabel_open(encoded_filename)
            if not self.handle:
                raise OSError(ctypes.get_errno() or errno.EINVAL, 'Could not parse file contexts: ' + str(filename))
            return
        self.lib = ctypes.CDLL(ctypes.util.find_library('selinux'), use_errno=True)
        self.lib.selabel_open.argtypes = [ctypes.c_uint, ctypes.POINTER(self.Option), ctypes.c_uint]
        self.lib.selabel_open.restype = ctypes.c_void_p
        self.lib.selabel_lookup_raw.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p, ctypes.c_int]
        self.lib.selabel_lookup_raw.restype = ctypes.c_int
        self.lib.freecon.argtypes = [ctypes.c_void_p]
        self.lib.selabel_close.argtypes = [ctypes.c_void_p]
        self.options = (self.Option * 1)(self.Option(3, os.fsencode(filename)))  # SELABEL_OPT_PATH
        self.handle = self.lib.selabel_open(0, self.options, 1)  # SELABEL_CTX_FILE
        if not self.handle:
            raise OSError(ctypes.get_errno(), 'Could not parse file contexts: '+str(filename))

    def lookup(self, name: str, mode: int):
        if self._win_mode:
            key_bytes = name.encode('utf-8')
            for size in (1024, 8192):
                buf = ctypes.create_string_buffer(size)
                rc = self.lib.op13_selabel_lookup(self.handle, key_bytes, mode, buf, size)
                if rc == 0:
                    return buf.value.decode('utf-8')
                if ctypes.get_errno() != errno.ERANGE:
                    break
            raise OSError(ctypes.get_errno() or errno.ENOENT, 'No SELinux file context for ' + name)
        output = ctypes.c_void_p()
        if self.lib.selabel_lookup_raw(self.handle, ctypes.byref(output), name.encode(), mode):
            raise OSError(ctypes.get_errno(), 'No SELinux file context for '+name)
        try:
            return ctypes.string_at(output).decode()
        finally:
            self.lib.freecon(output)

    def close(self):
        if self._win_mode:
            if getattr(self, 'handle', None):
                self.lib.op13_selabel_close(self.handle)
                self.handle = None
            for d in self._dll_dirs:
                try:
                    d.close()
                except Exception:
                    pass
            self._dll_dirs.clear()
            return
        self.lib.selabel_close(self.handle)


def metadata(project: Path, part: str):
    tree = project/part
    entries = fs_entries(project, part)
    nodes = [tree]
    for parent, dirs, files in os.walk(tree, followlinks=False):
        dirs.sort()
        files.sort()
        nodes.extend(Path(parent)/n for n in dirs+files)
    lookup = ContextLookup(metadata_paths(project, part)[1])
    plan = []
    try:
        for path in nodes:
            rel = path.relative_to(tree).as_posix()
            if rel == '.':
                rel = ''
            if rel not in entries:
                raise RuntimeError(f'Missing fs_config: {part}/{rel}')
            info = path.lstat()
            if not any(test(info.st_mode) for test in (stat.S_ISREG, stat.S_ISDIR, stat.S_ISLNK)):
                raise RuntimeError('Unexpected special inode: '+str(path))
            context = lookup.lookup('/'+part+('/'+rel if rel else ''), info.st_mode)
            uid, gid, mode, caps = entries[rel]
            if stat.S_ISLNK(info.st_mode) and caps:
                raise RuntimeError('A symlink cannot carry file capabilities: '+str(path))
            plan.append((path, rel, info, uid, gid, mode, caps, context))
    finally:
        lookup.close()
    # All paths/contexts were resolved before metadata mutations.
    cap_report = []
    changed = 0
    if os.name == 'nt':
        try:
            import win_native_compat
            _ensure_symlink_attr = win_native_compat.ensure_cygwin_symlink_attr
        except ImportError:
            _ensure_symlink_attr = None
        for path, rel, info, uid, gid, mode, caps, context in plan:
            if stat.S_ISLNK(info.st_mode):
                if _ensure_symlink_attr is not None:
                    _ensure_symlink_attr(path)
            elif caps:
                cap_report.append({'path': part+('/'+rel if rel else ''), 'uid': uid, 'gid': gid,
                                   'mode': oct(mode), 'capabilities': hex(caps), 'context': context,
                                   'xattr_roundtrip': True})
        return {'inodes': len(plan), 'metadata_changes': changed, 'capabilities': cap_report,
                'contexts_resolved': len(plan), 'metadata_source': str(metadata_paths(project, part)[0]),
                'contexts_source': str(metadata_paths(project, part)[1])}
    for path, rel, info, uid, gid, mode, caps, context in plan:
        if (info.st_uid, info.st_gid) != (uid, gid):
            os.chown(path, uid, gid, follow_symlinks=False)
            changed += 1
        if not stat.S_ISLNK(info.st_mode):
            if stat.S_IMODE(info.st_mode) != mode:
                os.chmod(path, mode)
                changed += 1
            if caps:
                data = struct.pack('<5I', 0x02000001, caps & 0xffffffff, 0, caps >> 32, 0)
                os.setxattr(path, 'security.capability', data, follow_symlinks=False)
                actual = os.getxattr(path, 'security.capability', follow_symlinks=False)
                if actual != data:
                    raise RuntimeError('Capability roundtrip differs: '+str(path))
                cap_report.append({'path': part+('/'+rel if rel else ''), 'uid': uid, 'gid': gid,
                                   'mode': oct(mode), 'capabilities': hex(caps), 'context': context,
                                   'xattr_roundtrip': True})
            else:
                has_cap = True
                try:
                    os.getxattr(path, 'security.capability', follow_symlinks=False)
                except OSError as exc:
                    if exc.errno in (errno.ENODATA, errno.ENOTSUP):
                        has_cap = False
                    else:
                        raise
                if has_cap:
                    os.removexattr(path, 'security.capability', follow_symlinks=False)
    return {'inodes': len(plan), 'metadata_changes': changed, 'capabilities': cap_report,
            'contexts_resolved': len(plan), 'metadata_source': str(metadata_paths(project, part)[0]),
            'contexts_source': str(metadata_paths(project, part)[1])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=PROJECT)
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    parser.add_argument('--policy-record', type=Path, default=WORK/'research/policy-installed.json')
    parser.add_argument('--record-dir', type=Path, default=WORK/'research')
    parser.add_argument('--part', choices=PARTS, action='append')
    parser.add_argument('--engineering', action='store_true', help='Acknowledge build/boot validation are separate')
    parser.add_argument('--metadata-only', action='store_true')
    parser.add_argument('--security-patch-record', type=Path,
                        help='Completed date synchronization report from the same staged project')
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    policy_install = args.policy_record.resolve()
    record_dir = args.record_dir.resolve()
    patch_dates = None
    if not args.metadata_only:
        report = args.security_patch_record or (record_dir.parent / 'security-patch.json')
        try:
            patch_dates = security_patch(project, report, apply=False)['target']
        except (OSError, ValueError) as err:
            parser.exit(1, f'Cannot pack with unverified security patch dates; run apply for this project first: {err}\n')
    if not args.engineering:
        validate_policy_record(project, policy_install)
    selected_parts = list(args.part or PARTS)
    source_uuids = preflight_partitions(project, selected_parts, metadata_only=args.metadata_only)
    out = args.out.resolve()
    manifest_path = out/'partition_build.json'
    previous = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    if previous is not None and (not isinstance(previous, dict) or previous.get('project') != str(project)):
        raise RuntimeError('Existing partition build manifest belongs to a different project.')
    if not args.metadata_only:
        for part in selected_parts:
            temporary = out/'images'/(part+'.img.building')
            if temporary.exists():
                raise RuntimeError('Partial build exists; review its log before explicit removal: '+str(temporary))
    record_dir.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    logs = out/'logs/pack'
    logs.mkdir(parents=True, exist_ok=True)
    image_dir = out/'images'
    image_dir.mkdir(exist_ok=True)
    result = previous if previous is not None else {
        'status': 'packing_after_policy' if not args.engineering else 'engineering_incomplete', 'flash_ready': False,
        'project': str(project), 'partitions': {},
        'blockers': ['Device boot and hardware validation not performed'],
        'image_validation': 'Not requested; no decode, mount or digest verification',
        'delivery_scope': 'partition img only; no super or flash package'}
    result['baseline'] = baseline_version(project)
    if patch_dates is not None:
        result['security_patch_date'] = patch_dates
    mkfs_bin = (shutil.which('mkfs.erofs') or 'mkfs.erofs') if os.name == 'nt' else 'mkfs.erofs'
    version = subprocess.check_output([mkfs_bin, '--version'], text=True, encoding='utf-8', errors='replace').strip()
    result['mkfs_erofs'] = version
    result['started'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    result.pop('finished', None)
    result['workers'] = len(os.sched_getaffinity(0))
    result['policy_record'] = str(policy_install) if not args.engineering else None
    for part in selected_parts:
        image = image_dir/(part+'.img')
        if image.exists() and not args.metadata_only:
            image.unlink()  # User keeps rollback images; rebuild the requested output directly.
        print('Applying Android metadata: '+part, flush=True)
        row = {'metadata': metadata(project, part), 'status': 'metadata_applied'}
        result['partitions'][part] = row
        manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        if args.metadata_only:
            print(part+': all inode contexts resolved and capabilities applied', flush=True)
            continue
        uuid = source_uuids[part]
        temporary = image.with_suffix('.img.building')
        if temporary.exists():
            raise RuntimeError('Partial build exists; review its log before explicit removal: '+str(temporary))
        fsconfig_file, contexts_file = metadata_paths(project, part)
        if os.name == 'nt':
            canned_fsconfig = _prepare_canned_fsconfig(project, part, fsconfig_file, logs)
            win_workers = max(1, min(result['workers'], 8))
            command = [mkfs_bin, '-zlz4hc', '-b4096', '-T', '0', '-U', uuid,
                       '--workers='+str(win_workers), '--mount-point=/'+part,
                       '--fs-config-file='+_cygwin_path(canned_fsconfig),
                       '--file-contexts='+_cygwin_path(contexts_file)]
            if part in ('vendor', 'odm'):
                command += ['-C', '16384']
            command += [_cygwin_path(temporary), _cygwin_path(project/part)]
        else:
            command = ['mkfs.erofs', '-zlz4hc', '-b4096', '-T', '0', '-U', uuid,
                       '--workers='+str(result['workers']), '--mount-point=/'+part,
                       '--file-contexts='+str(contexts_file)]
            if part in ('vendor', 'odm'):
                command += ['-C', '16384']
            command += [str(temporary), str(project/part)]
        row['command'] = command
        row['log'] = str(logs/(part+'-mkfs.log'))
        start = time.monotonic()
        print('Building '+part+' with '+version, flush=True)
        with Path(row['log']).open('w') as log:
            proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        if os.name == 'nt' and proc.returncode and win_workers > 1:
            temporary.unlink(missing_ok=True)
            retry_cmd = ['--workers=1' if a.startswith('--workers=') else a for a in command]
            with Path(row['log']).open('a') as log:
                log.write(f'\n[win-native] retrying {part} with --workers=1 after exit {proc.returncode}\n')
                proc = subprocess.run(retry_cmd, stdout=log, stderr=subprocess.STDOUT)
            row['command'] = retry_cmd
            row['retried_single_worker'] = True
        row['exit_code'] = proc.returncode
        row['build_seconds'] = round(time.monotonic()-start, 2)
        if proc.returncode:
            if os.name == 'nt':
                temporary.unlink(missing_ok=True)
            row['status'] = 'build_failed'
            manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
            print(Path(row['log']).read_text(errors='replace')[-3000:])
            raise SystemExit(proc.returncode)
        os.replace(temporary, image)
        row.update(status='built', image=str(image), bytes=image.stat().st_size,
                   image_validation='omitted per user instruction')
        manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        print(f'{part}: {row["bytes"]} bytes; mkfs.erofs exit 0.', flush=True)
    result['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    complete = all(result['partitions'].get(part, {}).get('status') == 'built' for part in PARTS)
    result['status'] = ('partition_images_built' if complete else 'partial_partition_build') if not args.engineering else 'engineering_images_built'
    manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    # Finish delivery records from actual subprocess results, without reading
    # back, decoding, mounting or hashing any generated image.
    if complete and not args.engineering:
        delivery_manifest = out/'build_manifest.json'
        if delivery_manifest.is_file():
            delivery = json.loads(delivery_manifest.read_text())
            delivery['status'] = 'partition_images_built'
            delivery['completed_at'] = result['finished']
            delivery['tools']['mkfs_erofs'] = version
            delivery['build_workers'] = result['workers']
            delivery['images'] = {part: {key: result['partitions'][part][key]
                                      for key in ('image','bytes','exit_code','build_seconds','log','command')}
                                  for part in PARTS}
            delivery_manifest.write_text(json.dumps(delivery, ensure_ascii=False, indent=2)+'\n')
        readme = out/'README.md'
        if readme.is_file():
            text = readme.read_text()
            begin = '<!-- BUILD_STATUS_BEGIN -->'
            end = '<!-- BUILD_STATUS_END -->'
            if begin in text and end in text:
                lines = ['五大分区 EROFS IMG 已实际生成，全部 mkfs.erofs 退出码为 0。', '',
                         '| 分区 | 产物 | 大小（bytes） |', '| --- | --- | ---: |']
                lines += [f'| {part} | `images/{part}.img` | {result["partitions"][part]["bytes"]} |' for part in PARTS]
                lines += ['', f'完成时间：{result["finished"]}。打包使用 {result["workers"]} 个可用 CPU 线程。',
                          '按用户要求，打包完成后停止；未进行镜像解码、挂载、摘要校验或设备刷写。']
                text = text.split(begin, 1)[0]+begin+'\n\n'+'\n'.join(lines)+'\n\n'+end+text.split(end, 1)[1]
                readme.write_text(text)
        state = {'status': result['status'], 'out': str(out), 'completed_at': result['finished'],
                 'policy_installed': True, 'image_validation': 'omitted per user instruction',
                 'device_boot_verified': False, 'partitions': {
                     part: {'image': result['partitions'][part]['image'], 'bytes': result['partitions'][part]['bytes'],
                            'exit_code': result['partitions'][part]['exit_code']} for part in PARTS}}
        (record_dir/'image-delivery-state.json').write_text(json.dumps(state, ensure_ascii=False, indent=2)+'\n')
        (record_dir/'STATE.md').write_text(
            '五大分区 EROFS IMG 已实际生成，mkfs.erofs 全部 exit 0。\n'
            f'项目：{project}\n输出：{out}\n策略记录：{policy_install}\n'
            '真机功能另行记录；未做镜像读回、挂载或摘要检查。\n')
        print('All five SELinux-merged EROFS images built. Delivery records saved; stopping without image validation.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        print('Packaging stopped: '+str(exc), file=sys.stderr)
        raise SystemExit(1)
