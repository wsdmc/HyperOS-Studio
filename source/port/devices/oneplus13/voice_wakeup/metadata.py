#!/usr/bin/env python3
"""Prepare inode/SELinux path metadata using the port framework implementation."""
from __future__ import annotations
import argparse
import importlib.util
import json
from pathlib import Path
import os
import re
import stat
import sys

sys.dont_write_bytecode = True
from prepare import PAYLOAD_TARGETS, validate_stale_cleanup, require, safe_path, write_json


def plan(port, project, staging, profiles):
    require(staging.is_relative_to(project) and staging != project, 'Metadata staging outside project')
    safe_path(project, staging.relative_to(project).as_posix(), directory=True)
    safe_path(staging, 'manifest.json')
    destinations = [path for pair in profiles.values() for path in pair]
    require(len(destinations) == len(set(destinations)), 'Metadata destinations overlap')
    tool = safe_path(port, 'tools/partition_metadata.py')
    spec = importlib.util.spec_from_file_location('voice_wakeup_partition_metadata', tool)
    meta = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = meta
    spec.loader.exec_module(meta)
    report = json.loads((staging/'manifest.json').read_text(encoding='utf8'))
    require(report.get('project') == str(project), 'Metadata plan belongs to another project')
    files = report['files']
    targets = {f['target'] for f in files}
    require(len(targets) == len(files) and targets <= PAYLOAD_TARGETS, 'Unexpected or duplicate metadata payload target')
    require(set(profiles) == {relative.split('/')[0] for relative in targets}, 'Metadata profiles differ from active partitions')
    stale = validate_stale_cleanup(report)
    for relative in stale:
        safe_path(project, relative, missing=True)
    installs, summaries = [], []
    for part, (contexts, fsconfig) in profiles.items():
        for path in (contexts, fsconfig):
            require(path.resolve().is_relative_to(project), 'Metadata path outside project')
            safe_path(project, path.relative_to(project).as_posix())
        existing = {'contexts': meta.read_lines(contexts), 'fsconfig': meta.read_lines(fsconfig)}
        indexed = {kind: {} for kind in existing}
        for kind, lines in existing.items():
            for line in lines:
                key = meta.metadata_key(line, kind)
                if key is not None:
                    fields = line.split()
                    require(len(fields) >= (2 if kind == 'contexts' else 4), 'Malformed current ' + kind + ': ' + line)
                    if kind == 'fsconfig':
                        require(fields[1].isdecimal() and fields[2].isdecimal() and
                                re.fullmatch(r'[0-7]{3,4}', fields[3]), 'Invalid fsconfig inode fields: '+line)
                    if key in indexed[kind] and key.lstrip('/') in targets:
                        require(indexed[kind][key][1:] == fields[1:], 'Conflicting target metadata: '+key)
                    indexed[kind].setdefault(key, fields)
        patches = {'contexts': [], 'fsconfig': []}
        for relative in sorted(targets):
            if not relative.startswith(part + '/'):
                continue
            is_model = relative.endswith(('/XiaoAiTongXueMi.udm', '/UserDefinedMi.udm'))
            ckey = '/' + relative
            if is_model:
                # Fixed model paths are new module-owned data. Root ownership and
                # readable mode match the existing vendor model loader contract.
                patches['contexts'].append('/' + re.escape(relative) + ' u:object_r:vendor_configs_file:s0')
                patches['fsconfig'].append(relative + ' 0 0 0644')
            else:
                require(relative in indexed['fsconfig'] and ckey in indexed['contexts'],
                        'Existing replacement lacks exact metadata: ' + relative)
                # Emit a literal path for the exact target, even if its original
                # spelling left regex metacharacters unescaped.
                patches['contexts'].append('/'+re.escape(relative)+' '+' '.join(indexed['contexts'][ckey][1:]))
                patches['fsconfig'].append(' '.join(indexed['fsconfig'][relative]))
            parent = Path(relative).parent
            while parent.as_posix() != part:
                key = parent.as_posix()
                safe_path(project, key, directory=True)
                require(key in indexed['fsconfig'], 'Existing parent directory lacks fsconfig: '+key)
                # Parents already exist; do not invent exact labels that might
                # override valid ROM-owned directory regex rules.
                parent = parent.parent
        for kind, target in (('contexts', contexts), ('fsconfig', fsconfig)):
            rows = meta.merge_metadata(patches[kind], existing[kind], kind, None)
            for relative in stale:
                if relative.startswith(part + '/'):
                    rows = meta.remove_prefix(rows, kind, '/' + relative if kind == 'contexts' else relative)
            prepared = staging / f'{part}-{kind}.prepared'
            meta.write_lines(prepared, rows, kind)
            current = target.stat()
            cur_mode = '0644' if os.name == 'nt' else f'{stat.S_IMODE(current.st_mode):04o}'
            installs.append((prepared, target, current.st_uid, current.st_gid, cur_mode))
            summaries.append({'partition': part, 'kind': kind, 'target': str(target),
                              'patched_entries': len(patches[kind]), 'public_merge_api': True,
                              'stale_prefix_removal_public_api': True})
    (staging/'metadata.tsv').write_text(''.join('\t'.join(map(str, row))+'\n' for row in installs), encoding='utf8')
    report['metadata'] = summaries
    report['metadata_scope'] = {'profiles_from_framework': True, 'existing_targets_require_exact_contexts': True,
                                'existing_parent_labels_preserved': True, 'model_labels_owned_by_module': True,
                                'destinations_disjoint': True, 'plan_bound_to_current_project': True}
    write_json(staging/'manifest.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--staging', type=Path, required=True)
    parser.add_argument('--profile', nargs=3, action='append', metavar=('PART','CONTEXTS','FSCONFIG'), required=True)
    args = parser.parse_args()
    profiles = {part: (Path(cp), Path(fp)) for part, cp, fp in args.profile}
    require(len(profiles) == len(args.profile), 'Duplicate metadata profile')
    plan(args.port.resolve(strict=True), args.project.resolve(strict=True), args.staging.resolve(strict=True), profiles)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, ImportError, RuntimeError) as error:
        print('! 语音唤醒 metadata 准备失败：' + str(error), file=sys.stderr)
        raise SystemExit(1)
