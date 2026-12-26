#!/usr/bin/env python3
"""Prepare fixed app/models and current-ROM RM/PAL outputs before installation."""
from __future__ import annotations
import argparse
import datetime
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import sys
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
from rm_patch import expected_rm, validate_rm

TARGETS = {
    'product/app/VoiceTrigger/VoiceTrigger.apk': ('VoiceTrigger.apk', 45356709),
    'odm/etc/XiaoAiTongXueMi.udm': ('XiaoAiTongXueMi.udm', 29302840),
    'odm/etc/UserDefinedMi.udm': ('UserDefinedMi.udm', 155804),
}
PROPERTIES = {
    'ro.vendor.audio.soundtrigger.permian': '1',
    'ro.vendor.audio.soundtrigger.wakeupword': '3',
    'ro.vendor.audio.soundtrigger.sva-7.0': '1',
}
PAYLOAD_TARGETS = set(TARGETS) | {'odm/etc/resourcemanager.xml', 'vendor/lib64/libar-pal.so',
                                   'vendor/build.prop', 'vendor/etc/build.prop'}

APK_TARGET = 'product/app/VoiceTrigger/VoiceTrigger.apk'
SIDECAR_SUFFIXES = ('.fsv_meta', '.prof', '.bprof', '.prof.fsv_meta', '.bprof.fsv_meta')
OAT_ARCHITECTURES = ('arm', 'arm64', 'x86', 'x86_64', 'riscv64')
OAT_SUFFIXES = ('.odex', '.vdex', '.art', '.odex.fsv_meta', '.vdex.fsv_meta', '.art.fsv_meta')
def stale_targets(dex_members):
    members = set(dex_members)
    require('classes.dex' in members and all(re.fullmatch(r'classes(?:[2-9]|[1-9][0-9]+)?\.dex', name)
            for name in members), 'Invalid actual APK DEX members')
    stems = {'VoiceTrigger'} | {'VoiceTrigger-' + name[:-4] for name in members if name != 'classes.dex'}
    return {APK_TARGET + suffix for suffix in SIDECAR_SUFFIXES} | {
        f'product/app/VoiceTrigger/oat/{arch}/{stem}{suffix}'
        for arch in OAT_ARCHITECTURES for stem in stems for suffix in OAT_SUFFIXES}


def stale_plan(project, apk_active, dex_members):
    paths = sorted(stale_targets(dex_members)) if apk_active else []
    existing = []
    for relative in paths:
        path = safe_path(project, relative, missing=True)
        if path.exists():
            existing.append(relative)
    return {'paths': paths, 'existing_paths': existing, 'dex_members': sorted(set(dex_members)),
            'scope': 'Exact VoiceTrigger APK sidecars and actual current/fixed DEX oat artifacts only',
            'unknown_and_other_stems_preserved': True}


def validate_stale_cleanup(report):
    cleanup = report['stale_cleanup']
    active = any(item['target'] == APK_TARGET for item in report['files'])
    members = set(report['patches']['fixed_apk']['dex_members'])
    if active:
        members.update(report['patches']['input_apk']['dex_members'])
    expected = sorted(stale_targets(members)) if active else []
    require(cleanup['dex_members'] == sorted(members) and cleanup['paths'] == expected,
            'Stale cleanup differs from actual current/fixed APK DEX contract')
    return expected


def require(value, message):
    if not value:
        raise ValueError(message)


def safe_path(root, relative, missing=False, directory=False):
    rel = PurePosixPath(relative)
    require(bool(rel.parts) and not rel.is_absolute() and str(rel) == relative and '..' not in rel.parts and
            not any(c in relative for c in '\\\t\r\n'), 'Unsafe relative path: ' + relative)
    path = root
    for component in rel.parts:
        path = path / component
        require(not path.is_symlink(), 'Symbolic link is unsupported: ' + str(path))
        if path != root / relative and path.exists():
            require(path.is_dir(), 'Parent is not a directory: ' + str(path))
    require(path.resolve().is_relative_to(root.resolve()), 'Path escaped root: ' + relative)
    if path.exists():
        require(path.is_dir() if directory else path.is_file(), 'Wrong target file type: ' + relative)
    else:
        require(missing, 'Required input missing: ' + relative)
    return path


def apk_identity(data):
    """Read package and Android versionCode from binary XML without tools."""
    require(len(data) >= 8 and struct.unpack_from('<H', data)[0] == 3, 'APK manifest is not binary XML')
    header, total = struct.unpack_from('<HI', data, 2)
    require(total == len(data) and header >= 8, 'Invalid binary XML size')
    resources, versions, packages, strings, pos = [], [], [], [], header
    while pos < total:
        require(pos + 8 <= total, 'Truncated XML chunk')
        kind, head, size = struct.unpack_from('<HHI', data, pos)
        require(8 <= head <= size and pos + size <= total, 'Invalid XML chunk')
        if kind == 1:
            require(head >= 28, 'Invalid XML string pool')
            count, _styles, flags, start, _style_start = struct.unpack_from('<5I', data, pos+8)
            require(head+count*4 <= size and start < size, 'String pool index out of range')
            def length(offset, wide):
                unit = 2 if wide else 1
                require(offset+unit <= pos+size, 'Truncated string length')
                value = struct.unpack_from('<H', data, offset)[0] if wide else data[offset]
                offset += unit
                mask = 0x8000 if wide else 0x80
                if value & mask:
                    require(offset+unit <= pos+size, 'Truncated long string length')
                    tail = struct.unpack_from('<H', data, offset)[0] if wide else data[offset]
                    value = ((value & (mask-1)) << (16 if wide else 8)) | tail
                    offset += unit
                return value, offset
            strings = []
            for i in range(count):
                offset = pos+start+struct.unpack_from('<I', data, pos+head+i*4)[0]
                require(pos+start <= offset < pos+size, 'String offset out of range')
                if flags & 0x100:
                    _units, offset = length(offset, False)
                    size_bytes, offset = length(offset, False)
                    require(offset+size_bytes < pos+size and data[offset+size_bytes] == 0, 'Unterminated UTF8 string')
                    strings.append(data[offset:offset+size_bytes].decode('utf8'))
                else:
                    units, offset = length(offset, True)
                    require(offset+units*2+2 <= pos+size and data[offset+units*2:offset+units*2+2] == b'\0\0', 'Unterminated UTF16 string')
                    strings.append(data[offset:offset+units*2].decode('utf-16le'))
        elif kind == 0x180:
            require((size - head) % 4 == 0, 'Invalid XML resource map')
            resources = list(struct.unpack_from('<' + 'I' * ((size-head)//4), data, pos+head))
        elif kind == 0x102:
            require(size >= 36, 'Invalid XML element')
            element = struct.unpack_from('<I', data, pos+20)[0]
            require(element < len(strings), 'XML element name out of range')
            start, width, count = struct.unpack_from('<HHH', data, pos+24)
            require(width == 20, 'Unsupported XML attribute layout')
            for i in range(count):
                offset = pos + 16 + start + i * width
                require(offset+20 <= pos+size, 'XML attribute out of range')
                namespace, name, raw = struct.unpack_from('<III', data, offset)
                require(name < len(strings), 'XML attribute name out of range')
                if strings[element] == 'manifest' and strings[name] == 'package':
                    value_size, reserved, value_type, value = struct.unpack_from('<HBBI', data, offset+12)
                    index = raw if raw != 0xffffffff else value
                    require(namespace == 0xffffffff and value_size == 8 and reserved == 0 and
                            value_type == 3 and index < len(strings), 'Invalid manifest package')
                    packages.append(strings[index])
                if name < len(resources) and resources[name] == 0x0101021b:
                    value_size, reserved, value_type, value = struct.unpack_from('<HBBI', data, offset+12)
                    require(namespace != 0xffffffff and raw == 0xffffffff and value_size == 8 and
                            reserved == 0 and value_type == 0x10, 'Invalid versionCode attribute')
                    versions.append(value)
        pos += size
    require(len(versions) == 1 and len(packages) == 1 and pos == total, 'Missing or duplicate APK identity')
    return packages[0], versions[0]


def validate_apk(data, fixed=False):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)) and 'AndroidManifest.xml' in names and
                'classes.dex' in names, 'Unsupported VoiceTrigger archive')
        package, version = apk_identity(archive.read('AndroidManifest.xml'))
        require(package == 'com.miui.voicetrigger', 'Unexpected APK package: ' + package)
        if fixed:
            require(version == 2147483647 and len(names) == 2124 and 'classes2.dex' in names,
                    'Fixed APK contract differs')
        dex_members = sorted(name for name in names if re.fullmatch(r'classes(?:[2-9]|[1-9][0-9]+)?\.dex', name))
        return {'package': package, 'version_code': version, 'members': len(names), 'dex_members': dex_members}


def load_pal_patcher():
    path = safe_path(HERE, 'native/patch_pal.py')
    spec = importlib.util.spec_from_file_location('voice_wakeup_pal', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    sys.path.insert(0, str(path.parent))
    spec.loader.exec_module(module)
    require(callable(getattr(module, 'analyse_and_patch', None)), 'PAL patcher API missing')
    return module.analyse_and_patch


def validate_property_file(path):
    """Allow Android import lines; reject malformed or duplicate assignments."""
    keys = set()
    for number, line in enumerate(path.read_text(encoding='utf8').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if re.fullmatch(r'import[ \t]+\S+(?:[ \t]+\S+)?', line):
            continue
        require('=' in line, f'Malformed build.prop line {number}')
        key, _value = (field.strip() for field in line.split('=', 1))
        require(re.fullmatch(r'[A-Za-z0-9_.-]+', key) and key not in keys,
                f'Invalid or duplicate build.prop key at line {number}: {key}')
        keys.add(key)


def validate_plan(project, staging, manifest_target):
    """Validate every prepared source and destination before the first write."""
    report = json.loads((staging/'manifest.json').read_text(encoding='utf8'))
    require(report['project'] == str(project), 'Plan belongs to another project')
    cleanup = report['stale_cleanup']
    planned = validate_stale_cleanup(report)
    declared = (staging/'remove.tsv').read_text(encoding='utf8').splitlines()
    require(declared == cleanup['existing_paths'] and set(declared) <= set(planned),
            'Stale cleanup plan differs')
    for relative in planned:
        safe_path(project, relative, missing=True)
    expected_payload = {item['target']: item['bytes'] for item in report['files']}
    require(len(expected_payload) == len(report['files']) and set(expected_payload) <= PAYLOAD_TARGETS,
            'Duplicate or unexpected prepared target')
    expected_metadata = {item['target'] for item in report['metadata']}
    require(len(expected_metadata) == len(report['metadata']), 'Duplicate metadata destination')
    for kind, expected in (('payload', set(expected_payload)), ('metadata', expected_metadata)):
        seen = set()
        for row in (staging/(kind+'.tsv')).read_text(encoding='utf8').splitlines():
            fields = row.split('\t')
            require(len(fields) == 5, 'Malformed prepared manifest row')
            source, target, uid, gid, mode = fields
            require(target in expected and target not in seen, 'Unexpected or duplicate destination: '+target)
            seen.add(target)
            require(uid.isdecimal() and gid.isdecimal() and re.fullmatch(r'[0-7]{1,4}', mode),
                    'Invalid inode metadata: '+target)
            source_path = Path(source)
            require(source_path.is_absolute() and source_path.is_relative_to(staging), 'Prepared source outside staging')
            safe_path(staging, source_path.relative_to(staging).as_posix())
            relative = target if kind == 'payload' else Path(target).relative_to(project).as_posix()
            safe_path(project, relative, missing=kind == 'payload')
            safe_path(project, str(PurePosixPath(relative).parent), directory=True)
            if kind == 'payload':
                require(source_path.stat().st_size == expected_payload[target], 'Prepared payload length changed: '+target)
        require(seen == expected, 'Incomplete prepared '+kind+' manifest')
    require(manifest_target.is_absolute() and manifest_target.is_relative_to(project), 'Result manifest outside project')
    safe_path(project, manifest_target.relative_to(project).as_posix(), missing=True)
    safe_path(project, manifest_target.parent.relative_to(project).as_posix(), directory=True)


def _lookup_fsconfig_inode(project: Path, relative: str) -> tuple[int, int, str]:
    part = relative.split('/', 1)[0]
    dna = project / 'DNA_config' / f'{part}_fsconfig.txt'
    normal = project / 'config' / f'{part}_fs_config'
    fsc = dna if dna.is_file() else (normal if normal.is_file() else None)
    if fsc is not None:
        for line in fsc.read_text(encoding='utf-8', errors='replace').splitlines():
            fields = line.split()
            if len(fields) >= 4 and not fields[0].startswith('#') and fields[0].rstrip('/') == relative:
                if fields[1].isdecimal() and fields[2].isdecimal() and re.fullmatch(r'[0-7]{3,4}', fields[3]):
                    return int(fields[1]), int(fields[2]), f'{int(fields[3], 8):04o}'
    return 0, 0, '0644'


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def prepare(project, staging):
    project = project.resolve(strict=True)
    staging = staging.resolve(strict=True)
    require(project.is_dir() and staging.is_dir() and not any(staging.iterdir()), 'Fresh empty staging directory required')
    require(staging.is_relative_to(project) and staging != project, 'Staging must remain inside the current project')
    safe_path(project, staging.relative_to(project).as_posix(), directory=True)
    require(not staging.is_relative_to(HERE) and not HERE.is_relative_to(staging), 'Staging overlaps module')
    require(not any(c in str(project)+str(staging) for c in '\t\r\n'), 'Paths must not contain tab or newline')
    warnings, outputs, details = [], {}, {}
    for relative, (name, size) in TARGETS.items():
        fixed = safe_path(HERE, 'assets/' + name).read_bytes()
        require(len(fixed) == size, 'Fixed asset length changed: ' + name)
        if name.endswith('.apk'):
            details['fixed_apk'] = validate_apk(fixed, fixed=True)
        path = safe_path(project, relative, missing=True)
        if name.endswith('.apk') and not path.exists():
            warnings.append('缺少现有 VoiceTrigger.apk，只跳过应用替换')
            continue
        if path.exists() and name.endswith('.apk'):
            details['input_apk'] = validate_apk(path.read_bytes())
        outputs[relative] = fixed
    dex_members = set(details['fixed_apk']['dex_members'])
    if 'input_apk' in details:
        dex_members.update(details['input_apk']['dex_members'])
    cleanup = stale_plan(project, APK_TARGET in outputs, dex_members)
    rm_path = safe_path(project, 'odm/etc/resourcemanager.xml', missing=True)
    if rm_path.exists():
        before = rm_path.read_bytes().decode('utf8')
        after, state = expected_rm(before)
        details['rm'] = {'state': state, 'contract': validate_rm(after, before),
                         'current_rom_input': 'odm/etc/resourcemanager.xml'}
        outputs['odm/etc/resourcemanager.xml'] = after.encode('utf8')
    else:
        warnings.append('缺少现有 resourcemanager.xml，只跳过 RM 修补')
    pal_path = safe_path(project, 'vendor/lib64/libar-pal.so', missing=True)
    if pal_path.exists():
        before = pal_path.read_bytes()
        after, report = load_pal_patcher()(before)
        require(isinstance(after, bytes) and isinstance(report, dict) and
                report.get('state') in ('applied', 'already_patched'), 'PAL patcher result contract differs')
        details['pal'] = report
        outputs['vendor/lib64/libar-pal.so'] = after
    else:
        warnings.append('缺少现有 libar-pal.so，只跳过 PAL 修补')
    # Read every source and perform every transformation before creating outputs.
    files = []
    for relative, data in outputs.items():
        target = safe_path(project, relative, missing=True)
        safe_path(project, str(PurePosixPath(relative).parent), directory=True)
        path = staging / 'payload' / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.chmod(path, 0o644)
        current = target.stat() if target.exists() else None
        model = relative.endswith(('/XiaoAiTongXueMi.udm', '/UserDefinedMi.udm'))
        if current and not model:
            if os.name == 'nt':
                f_uid, f_gid, f_mode = _lookup_fsconfig_inode(project, relative)
            else:
                f_uid, f_gid, f_mode = current.st_uid, current.st_gid, f'{stat.S_IMODE(current.st_mode):04o}'
        else:
            f_uid, f_gid, f_mode = 0, 0, '0644'
        files.append({'target': relative, 'source': str(path), 'bytes': len(data),
                      'existed': current is not None,
                      'uid': f_uid,
                      'gid': f_gid,
                      'mode': f_mode,
                      'content_changed': not target.exists() or target.read_bytes() != data})
    manifest = {'schema': 1, 'module': 'voice_wakeup', 'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                'status': 'prepared_not_installed', 'project': str(project), 'files': files,
                'warnings': warnings, 'patches': details, 'properties': PROPERTIES,
                'stale_cleanup': cleanup,
                'fixed_assets_user_authorized': True, 'current_rom_pal_and_rm': True,
                'hashes_computed': False, 'device_access': False,
                'validation_boundary': 'Reuses confirmed r6 behavior; current ROM structural matching only. Unknown native structure fails before writes.',
                'limits': ['No bounded HAL-death auto reconnect', 'No cross-module callback epoch isolation',
                           'Future ROM runtime behavior is not established by this module preparation']}
    write_json(staging/'manifest.json', manifest)
    (staging/'payload.tsv').write_text(''.join(f"{f['source']}\t{f['target']}\t{f['uid']}\t{f['gid']}\t{f['mode']}\n" for f in files), encoding='utf8')
    (staging/'warnings.txt').write_text('\n'.join(warnings)+ ('\n' if warnings else ''), encoding='utf8')
    (staging/'remove.tsv').write_text(''.join(relative+'\n' for relative in cleanup['existing_paths']), encoding='utf8')
    (staging/'properties.tsv').write_text(''.join(f'{k}\t{v}\n' for k,v in PROPERTIES.items()), encoding='utf8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--staging', required=True, type=Path)
    parser.add_argument('--validate-property-path')
    parser.add_argument('--validate-output')
    parser.add_argument('--validate-stale-output')
    parser.add_argument('--validate-plan', type=Path)
    parser.add_argument('--validate-metadata-target', type=Path)
    parser.add_argument('--finish-plan')
    parser.add_argument('--mark-installed', action='store_true')
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    if args.validate_property_path:
        require(args.validate_property_path in ('vendor/build.prop', 'vendor/etc/build.prop'), 'Unexpected property target')
        validate_property_file(safe_path(project, args.validate_property_path))
    elif args.validate_stale_output:
        report = json.loads((args.staging/'manifest.json').read_text(encoding='utf8'))
        require(args.validate_stale_output in validate_stale_cleanup(report), 'Unexpected stale target')
        safe_path(project, args.validate_stale_output, missing=True)
    elif args.validate_output:
        require(args.validate_output in PAYLOAD_TARGETS, 'Unexpected payload target')
        safe_path(project, args.validate_output, missing=True)
    elif args.validate_plan:
        validate_plan(project, args.staging.resolve(strict=True), args.validate_plan)
    elif args.validate_metadata_target:
        report = json.loads((args.staging/'manifest.json').read_text(encoding='utf8'))
        require(str(args.validate_metadata_target) in {item['target'] for item in report['metadata']},
                'Unexpected metadata target')
        safe_path(project, args.validate_metadata_target.relative_to(project).as_posix())
    elif args.finish_plan is not None:
        report = json.loads((args.staging/'manifest.json').read_text(encoding='utf8'))
        report['property_target'] = args.finish_plan or None
        if args.finish_plan:
            require(args.finish_plan in ('vendor/build.prop', 'vendor/etc/build.prop'), 'Unexpected property target')
            path = safe_path(project, args.finish_plan)
            prepared = args.staging/'vendor-properties.prepared'
            current = path.stat()
            if os.name == 'nt':
                p_uid, p_gid, p_mode = _lookup_fsconfig_inode(project, args.finish_plan)
            else:
                p_uid, p_gid, p_mode = current.st_uid, current.st_gid, f'{stat.S_IMODE(current.st_mode):04o}'
            report['files'].append({'target': args.finish_plan, 'bytes': prepared.stat().st_size,
                                    'content_changed': path.read_bytes() != prepared.read_bytes(),
                                    'existed': True, 'uid': p_uid, 'gid': p_gid,
                                    'mode': p_mode,
                                    'prepared_with': 'tools.sh ensure_prop'})
        else:
            report['warnings'].append('Missing vendor build.prop; three property updates skipped')
        report['status'] = 'all_outputs_prepared_not_installed'
        # Staging paths are temporary implementation details, not reusable inputs.
        for item in report['files']:
            item.pop('source', None)
        write_json(args.staging/'manifest.json', report)
    elif args.mark_installed:
        report = json.loads((args.staging/'manifest.json').read_text(encoding='utf8'))
        report['status'] = 'installed_into_project_tree'
        write_json(args.staging/'manifest.json', report)
    else:
        prepare(project, args.staging)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, ImportError, zipfile.BadZipFile, struct.error, RuntimeError) as error:
        print('! 语音唤醒准备失败：' + str(error), file=sys.stderr)
        raise SystemExit(1)
