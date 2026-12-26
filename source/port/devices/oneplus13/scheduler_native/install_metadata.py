"""Use existing profile, metadata and SELinux utilities; retain current inode metadata."""
from pathlib import Path
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from policy_contexts import atomic_text, service_plan, seapp_plan


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--port', type=Path, required=True)
    p.add_argument('--record', type=Path, required=True)
    p.add_argument('--check-only', action='store_true', help='Validate the full metadata plan without writing the project')
    a = p.parse_args()
    here = Path(__file__).resolve().parent
    meta = a.port / 'tools/partition_metadata.py'
    spec = importlib.util.spec_from_file_location('partition_metadata', meta)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    port_arg = a.port.as_posix() if os.name == 'nt' else str(a.port)
    proj_arg = a.project.as_posix() if os.name == 'nt' else str(a.project)
    r = subprocess.run(['bash', '-c', 'source "$1/tools/tools.sh"\nproject_dir="$2"\n_load_config_profile "$project_dir"\nfor p in vendor system_ext product; do get_part_contexts_path "$p"; get_part_fsconfig_path "$p"; done',
                        'metadata', port_arg, proj_arg], capture_output=True, text=True, encoding='utf-8', errors='replace', check=True)
    paths = list(map(Path, r.stdout.splitlines()))
    profiles = {part: paths[i*2:i*2+2] for i, part in enumerate(('vendor', 'system_ext', 'product'))}
    files = {part: [] for part in profiles}
    fs = {part: [] for part in profiles}
    current = {part: {'contexts': m.read_lines(paths[0]), 'fsconfig': m.read_lines(paths[1])}
               for part, paths in profiles.items()}
    keys = {part: {kind: {m.metadata_key(line, kind) for line in lines if m.metadata_key(line, kind)}
                   for kind, lines in kinds.items()} for part, kinds in current.items()}
    runtime = {'vendor': [], 'system_ext': []}
    preserved_files, new_dirs = [], []
    directory_record = a.record / 'new-directories.txt'
    created_dirs = set(directory_record.read_text(encoding='utf-8').splitlines()) if directory_record.is_file() else set()
    for line in (a.record / 'payload.tsv').read_text(encoding='utf-8').splitlines():
        source, rel, mode, context = line.split('\t')
        part = rel.split('/')[0]
        if '/' + rel not in keys[part]['contexts']:
            files[part].append('/' + re.escape(rel) + ' u:object_r:' + context + ':s0')
        if rel not in keys[part]['fsconfig']:
            fs[part].append(rel + ' 0 0 ' + mode)
        else:
            preserved_files.append(rel)
        parent = Path(rel).parent
        while parent.as_posix() != part:
            relative = parent.as_posix()
            if relative not in keys[part]['fsconfig']:
                inode = a.project / relative
                if relative in created_dirs or os.name == 'nt':
                    fs[part].append(relative + ' 0 0 0755')
                elif inode.is_dir():
                    st = inode.stat()
                    fs[part].append(f'{relative} {st.st_uid} {st.st_gid} {st.st_mode & 0o7777:04o}')
                else:
                    fs[part].append(relative + ' 0 0 0755')
                keys[part]['fsconfig'].add(relative)
                if '/' + relative not in keys[part]['contexts']:
                    label = 'vendor_file' if part == 'vendor' else 'system_file'
                    row = '/' + re.escape(relative) + ' u:object_r:' + label + ':s0'
                    files[part].append(row)
                    keys[part]['contexts'].add('/' + relative)
                    if part in runtime:
                        runtime[part].append(row)
                new_dirs.append(relative)
            parent = parent.parent
    # Own executable/data labels are intentional overrides; ordinary patched
    # APK/JAR/resources keep their existing path metadata and labels.
    for line in (here / 'policy/file_contexts').read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key = line.split()[0]
        part = 'vendor' if key.startswith(('/vendor/', '/data/vendor/')) else 'system_ext'
        runtime[part].append(line)
        if key.startswith('/' + part + '/'):
            files[part].append(line)
    # Resolve cross-partition service conflicts before writing any metadata.
    service_target, service_text, services = service_plan(a.port, a.project, here / 'policy/service_contexts')
    seapp_target, seapp_text, seapp = seapp_plan(a.port, a.project, here / 'policy/seapp_contexts')
    planned = []
    for part, (cp, fp) in profiles.items():
        planned.append((cp, m.merge_metadata(files[part], current[part]['contexts'], 'contexts', None), 'contexts'))
        planned.append((fp, m.merge_metadata(fs[part], current[part]['fsconfig'], 'fsconfig', None), 'fsconfig'))
    for part, rows in runtime.items():
        target = a.project / part / 'etc/selinux' / f'{part}_file_contexts'
        existing = m.read_lines(target) if target.is_file() else []
        # If owned labels already agree and no key is duplicated, preserve
        # the final merger's spelling/spacing of unrelated runtime entries.
        indexed = {}
        duplicate = False
        for line in existing:
            key = m.metadata_key(line, 'contexts')
            if key is None:continue
            if key in indexed:duplicate = True
            indexed[key] = line.split()[1:]
        identical = not duplicate and all(
            indexed.get(m.metadata_key(line, 'contexts')) == line.split()[1:]
            for line in rows if m.metadata_key(line, 'contexts') is not None)
        if not identical:
            planned.append((target, m.merge_metadata(rows, existing, 'contexts', None), 'contexts'))
    if a.check_only:
        print('Scheduler metadata and service/seapp preflight passed')
        return
    for target, rows, kind in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        m.write_lines(target, rows, kind, preserve_from=target if target.is_file() else None)
    atomic_text(service_target, service_text)
    atomic_text(seapp_target, seapp_text)
    (a.record / 'metadata.json').write_text(json.dumps({
        'framework_tool': str(meta), 'profiles': {k: list(map(str, v)) for k, v in profiles.items()},
        'runtime_contexts': runtime, 'preserved_existing_file_fsconfig': preserved_files,
        'new_directory_metadata': new_dirs, 'service_contexts': services, 'seapp_contexts': seapp,
        'policy_merge': 'deferred to registered bundle and original Maga pipeline'}, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
