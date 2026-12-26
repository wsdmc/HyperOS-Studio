#!/usr/bin/env python3
"""Source-driven Dolby patch using DolbyBuiltinPatcher's native Build stages."""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'upstream'))
from core import Build, PatchError, context_key, safe
from policy_sources import ensure_contexts

MANAGER = 'system_ext/priv-app/LunarisDolby/LunarisDolby.apk'
PARTS = ('system', 'system_ext', 'vendor', 'odm', 'product')


def metadata_paths(port, project):
    script = '''set -euo pipefail
source "$1/tools/tools.sh"
init_port_env "$2"
for part in system system_ext vendor odm product; do
    printf '%s\\t%s\\t%s\\n' "$part" "$(get_part_contexts_path "$part")" "$(get_part_fsconfig_path "$part")"
done
'''
    port_arg = port.as_posix() if os.name == 'nt' else str(port)
    proj_arg = project.as_posix() if os.name == 'nt' else str(project)
    proc = subprocess.run(['bash', '-c', script, 'dolby', port_arg, proj_arg],
                          check=True, text=True, capture_output=True)
    result = {}
    for line in proc.stdout.splitlines():
        fields = line.split('\t')
        if len(fields) != 3 or fields[0] not in PARTS:
            continue
        part, contexts, fsconfig = fields
        result[part] = {'file_contexts': Path(contexts), 'fs_config': Path(fsconfig)}
    if set(result) != set(PARTS):
        raise PatchError('tools.sh 未返回完整 metadata 路径')
    for entries in result.values():
        for p in entries.values():
            if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(project):
                raise PatchError('metadata 路径无效：' + str(p))
    return result


def read_config(path):
    config = json.loads(path.read_text())
    if config.get('schema') != 1:
        raise PatchError('不支持的杜比配置版本')
    for name in ('payload_zip', 'manager_apk'):
        p = Path(config[name])
        if not p.is_absolute():
            p = path.parent / p
        if p.is_symlink() or not p.is_file():
            raise PatchError('缺少合法本地来源：' + str(p))
        config[name] = str(p.resolve())
    return config


def prepare_metadata(build, port):
    """Preserve every existing inode entry; add only missing owned paths."""
    sys.path.insert(0, str(port / 'tools'))
    import partition_metadata as pm
    plans = []
    for part in PARTS:
        rows = [r for r in build.changes.values() if r['partition'] == part]
        if not rows:
            continue
        source = build.rom.metadata(part, 'file_contexts')
        original_c = pm.read_lines(source)
        original_f = pm.read_lines(build.rom.metadata(part, 'fs_config'))
        c_index = pm.keyed_patch(original_c, 'contexts')
        f_index = pm.keyed_patch(original_f, 'fsconfig')
        directory, prefix = build.rom.packing_prefix(part, 'file_contexts')
        if (directory, prefix) != build.rom.packing_prefix(part, 'fs_config'):
            raise PatchError('contexts/fsconfig 打包前缀不一致：' + part)
        required = {}
        for row in rows:
            target = build.rom.path(row['canonical'])
            pack = prefix + row['path'][len(directory):]
            key = '/' + pack
            if target.exists():
                if key not in c_index or pack not in f_index:
                    raise PatchError('既有目标缺少 metadata：' + row['canonical'])
                actual_label = c_index[key].split()[-1]
                if actual_label != row['label']:
                    raise PatchError('保留既有标签，拒绝覆盖冲突：' + row['canonical'])
                fields = f_index[pack].split()
                if len(fields) < 4:
                    raise PatchError('fsconfig 字段缺失：' + pack)
                row.update(uid=int(fields[1]), gid=int(fields[2]), mode=fields[3])
            else:
                row.update(uid=0, gid=0)
            required[pack] = (row['mode'], row['label'], target.exists())
            parent = target.parent
            while parent != build.rom.parts[part]:
                rel = parent.relative_to(build.rom.root).as_posix()
                name = prefix + rel[len(directory):]
                label = 'u:object_r:system_file:s0'
                if part in ('vendor', 'odm'):
                    label = 'u:object_r:vendor_configs_file:s0' if '/etc' in name else 'u:object_r:vendor_file:s0'
                elif part == 'system_ext' and '/lib64' in name:
                    label = 'u:object_r:system_lib_file:s0'
                required.setdefault(name, ('0755', label, parent.exists()))
                parent = parent.parent
        c_patch, f_patch = [], []
        for name, (mode, label, exists) in sorted(required.items()):
            if exists:
                if '/' + name not in c_index or name not in f_index:
                    raise PatchError('既有目录/文件缺少精确 metadata：' + name)
                continue
            c_patch.append(context_key(name) + ' ' + label)
            f_patch.append(name + ' 0 0 ' + mode)
        for suffix, kind, old, patch in (
            ('file_contexts', 'contexts', original_c, c_patch),
            ('fs_config', 'fsconfig', original_f, f_patch),
        ):
            target = build.rom.metadata(part, suffix)
            stage = build.session / (part + '-' + suffix)
            pm.write_lines(stage, pm.merge_metadata(patch, old, kind), kind)
            plans.append({'path': target.relative_to(build.rom.root).as_posix(),
                          'source': str(stage), 'mode': format(target.stat().st_mode & 0o7777, '04o'),
                          'uid': target.stat().st_uid, 'gid': target.stat().st_gid})
    return plans


def verify_contract(build):
    """Validate service declarations against real executables and VINTF."""
    from core import xml_parse
    rc = build.get('system/etc/init/00-dolby-native.rc').read_text()
    services = {}
    interfaces = {}
    current = None
    for line in rc.splitlines():
        fields = line.split('#', 1)[0].split()
        if not fields:
            continue
        if fields[0] == 'on':
            current = None
        elif fields[0] == 'service':
            if len(fields) < 3 or fields[1] in services:
                raise PatchError('init service 格式错误或重复：' + line)
            current = fields[1]
            executable = build.get(fields[2].lstrip('/'))
            if not executable.is_file():
                raise PatchError('init service 缺少实际可执行文件：' + line)
            data = executable.read_bytes()
            if data[:5] != b'\x7fELF\x02' or data[18:20] != b'\xb7\x00':
                raise PatchError('init service 不是 ARM64 ELF：' + line)
            services[current] = fields[2]
        elif fields[0] == 'interface':
            if current is None or len(fields) != 3:
                raise PatchError('init interface 不属于有效 service：' + line)
            interface = tuple(fields[1:])
            if interface in interfaces:
                raise PatchError('init interface 重复：' + line)
            interfaces[interface] = current
    if not services or not interfaces:
        raise PatchError('原生杜比 init 缺少服务或接口')
    for part, base in build.rom.parts.items():
        for path in (base / 'etc/init').rglob('*.rc'):
            if part == 'system' and path.name == '00-dolby-native.rc':
                continue
            text = path.read_text()
            duplicate = set(services) & set(re.findall(r'^\s*service\s+(\S+)', text, re.M))
            other_interfaces = {
                tuple(line.split('#', 1)[0].split()[1:])
                for line in text.splitlines()
                if line.split('#', 1)[0].split()[:1] == ['interface']
            }
            if duplicate or set(interfaces) & other_interfaces:
                raise PatchError('另一份 init 已声明相同杜比服务/接口：' + str(path))
    if '/metadata' in rc or 'setenforce' in rc:
        raise PatchError('原生 init 不得依赖 /metadata 或全局 permissive')
    manifest = xml_parse(build.get('vendor/etc/vintf/manifest/dolby-native.xml').read_bytes())
    if manifest.tag != 'manifest' or manifest.get('type') != 'device':
        raise PatchError('杜比 VINTF 必须是 device manifest')
    declarations = set()
    for hal in manifest.findall('hal'):
        name = hal.findtext('name', '').strip()
        kind = hal.get('format')
        if not name or kind not in ('aidl', 'hidl'):
            raise PatchError('杜比 VINTF HAL 格式不受支持')
        for node in hal.findall('fqname'):
            fqname = (node.text or '').strip()
            if kind == 'aidl' and '/' in fqname:
                declaration = ('aidl', name + '.' + fqname)
            elif kind == 'hidl' and '::' in fqname and '/' in fqname:
                interface, instance = fqname.split('/', 1)
                declaration = (name + interface, instance)
            else:
                raise PatchError('杜比 VINTF fqname 格式不受支持：' + fqname)
            if declaration in declarations:
                raise PatchError('杜比 VINTF 接口重复：' + fqname)
            declarations.add(declaration)
    if declarations != set(interfaces):
        raise PatchError('杜比 init/VINTF 接口不一致：' +
                         repr(sorted(declarations ^ set(interfaces))))
    permissions = xml_parse(build.get('system_ext/etc/permissions/privapp-permissions-dolby.xml').read_bytes())
    if permissions.find("privapp-permissions[@package='org.lunaris.dolby']") is None:
        raise PatchError('管理器与 privapp 权限包名不一致')
    if build.get(MANAGER).read_bytes() != build.payload_overrides[MANAGER].read_bytes():
        raise PatchError('管理器不是指定来源原文')


def commit(build, port, plans):
    manifest = build.session / 'install.tsv'
    _p = (lambda x: Path(x).as_posix()) if os.name == 'nt' else str
    manifest.write_text(''.join('\t'.join((_p(r['source']), r['path'], str(r['uid']), str(r['gid']), r['mode'])) + '\n' for r in plans))
    # Safe public copy helper; sources were preflighted before the first write.
    script = '''set -euo pipefail
source "$1/tools/tools.sh"
init_port_env "$2"
while IFS=$'\\t' read -r source_file relative uid gid mode; do
    chown "$uid:$gid" -- "$source_file"
    chmod "$mode" -- "$source_file"
    replace_file_if_different "$source_file" "$2/$relative"
done < "$3"
'''
    subprocess.run(['bash', '-c', script, 'dolby', _p(port), _p(build.rom.root), _p(manifest)], check=True)


def run(args):
    project = args.project.resolve(strict=True)
    port = args.port.resolve(strict=True)
    record = args.record.resolve()
    if record.is_relative_to(project):
        raise PatchError('记录目录不能位于 ROM 内')
    record.mkdir(parents=True, exist_ok=True)
    config = read_config(args.config.resolve(strict=True))
    paths = metadata_paths(port, project)
    with tempfile.TemporaryDirectory(prefix='dolby-patch-', dir=record) as temporary:
        build = Build(project, temporary, log=lambda s: print(s, flush=True), metadata_paths=paths)
        build.payload_path = Path(config['payload_zip'])
        build.payload_overrides = {MANAGER: Path(config['manager_apk'])}
        build.add_payload()
        build.merge_configs()
        ensure_contexts(build)
        verify_contract(build)
        from generate_policy import generate
        _, policy_report = generate(project)
        (record / 'policy-generation.json').write_text(json.dumps(policy_report, ensure_ascii=False, indent=2) + '\n')
        plans = prepare_metadata(build, port)
        for row in build.changes.values():
            plans.append({**row, 'source': str(build.tree / row['path'])})
        for row in plans:
            target = safe(project, row['path'])
            row['changed'] = not target.is_file() or target.read_bytes() != Path(row['source']).read_bytes()
        if args.apply:
            commit(build, port, plans)
        report = {'mode': 'applied' if args.apply else 'check-only', 'project': str(project),
                  'upstream_commit': config['commit'], 'sources': config,
                  'files': [{k: v for k, v in r.items() if k != 'source'} for r in plans],
                  'changed_count': sum(r['changed'] for r in plans), 'notes': build.notes,
                  'policy': 'Owned generate_policy.py + existing common/fix_vendor_avc bundle; final policy_merge.py compiles with Xiaomi secilc.',
                  'policy_compiled_by_this_module': False, 'automatic_backups_created': False,
                  'runtime_metadata_access': False, 'runtime_audio_verified': False}
        (record / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        for name in ('configuration-report.json', 'dependency-report.json'):
            shutil.copyfile(build.session / name, record / name)
        print(('已应用' if args.apply else '检查通过') + f'：{report["changed_count"]} 个文件变化；策略交由框架统一合并。')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project', required=True, type=Path)
    p.add_argument('--port', required=True, type=Path)
    p.add_argument('--config', required=True, type=Path)
    p.add_argument('--record', required=True, type=Path)
    p.add_argument('--apply', action='store_true', help='写入指定解包树；默认只检查')
    args = p.parse_args()
    try:
        run(args)
    except (PatchError, OSError, ValueError, subprocess.CalledProcessError) as e:
        print('杜比 patch 失败：' + str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
