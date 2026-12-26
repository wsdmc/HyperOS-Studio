#!/usr/bin/env python3
"""Real equivalence and safety tests using generated cache/metadata fixtures."""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import random
import shutil
import stat
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


batch = load(HERE / 'cache_batch_metadata.py', 'candidate_cache_batch')


def original_filter(lines, kind, prefixes, metadata):
    result = list(lines)
    for prefix in prefixes:
        metadata.validate_prefix(kind, prefix)
        result = metadata.remove_prefix(result, kind, prefix)
    return result


def expect_rejected(call):
    try:
        call()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('Unsafe input was accepted')


def fixtures(root, metadata, count=8, create_caches=False):
    project, port = root / 'project', root / 'port'
    project.mkdir(parents=True)
    port.mkdir()
    carrier = project / 'system/system/framework/framework.jar'
    carrier.parent.mkdir(parents=True)
    carrier.write_bytes(b'generated carrier, not an APK or ROM input\n')
    paths = {'system': {'contexts': str(project / 'config/system_file_contexts'),
                        'fsconfig': str(project / 'config/system_fs_config')}}
    config = project / 'config'
    config.mkdir()
    removals = []
    contexts = ['  # generated cache metadata', '', '/system/system/framework/framework.jar u:object_r:system_file:s0']
    fsconfig = ['# generated cache metadata', '', 'system/system/framework/framework.jar 0 0 0644 capabilities=0x0']
    for index in range(count):
        relative = f'system/system/framework/oat/arm64/generated-{index:04d}.odex'
        removals.append({'path': relative, 'reason': 'server_precompiled_partial_apex_config', 'symlink': False})
        contexts.append('/' + relative.replace('.', r'\.') + '   u:object_r:system_file:s0')
        fsconfig.append(relative + ' 0 0 0644 capabilities=0x0')
        if create_caches:
            cache = project / relative
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(b'generated cache\n')
    contexts += ['/system/system/framework/keep\\.jar   u:object_r:system_file:s0',
                 '/system/system/framework/keep.jar u:object_r:second_duplicate:s0', '# retained comment']
    fsconfig += ['system/system/framework/keep.jar  1000 1000 0640 capabilities=0x0',
                 'system/system/framework/keep.jar 0 0 0600', '# retained comment']
    for kind, lines in (('contexts', contexts), ('fsconfig', fsconfig)):
        path = Path(paths['system'][kind])
        path.write_bytes(('\r\n'.join(lines) + '\r\n').encode('utf-8'))
        os.chmod(path, 0o640 if kind == 'contexts' else 0o600)
    plan = {'schema': 1, 'project': str(project), 'port': str(port), 'metadata': paths,
            'targets': ['/system/framework/framework.jar'], 'removals': removals,
            'cache_count': count, 'no_data_or_apex_payload_operations': True}
    return project, port, paths, plan


def run_tests(metadata, scratch):
    checks = []
    prefixes = ['system/framework/file.odex', 'system/framework/dir', 'system/framework/dir/child']
    raw_keys = [
        'system/framework/file.odex', 'system/framework/file.odex/child',
        'system/framework/file.odex-extra', 'system/framework/file.odex[0-9]',
        'system/framework/file.odex(/.*)?', 'system/framework/dir/child',
        'system/framework/directory', 'system/framework/dir[0-9]',
        'system/framework/unchanged',
    ]
    for kind in ('contexts', 'fsconfig'):
        marker = '/' if kind == 'contexts' else ''
        fields = ' u:object_r:system_file:s0' if kind == 'contexts' else ' 0 0 0644 capabilities=0x0'
        lines = ['# preserve comment', '', '  # indented comment']
        lines += [marker + key.replace('.', r'\.') + fields if kind == 'contexts' else marker + key + fields
                  for key in raw_keys]
        lines += [marker + 'system/framework/unchanged' + fields, '# preserve comment']
        selected = [marker + value for value in prefixes]
        for ordered in (selected, selected[::-1], selected + selected):
            assert batch.remove_prefixes(lines, kind, ordered, metadata) == original_filter(lines, kind, ordered, metadata)
        assert batch.remove_prefixes(lines, kind, [], metadata) == lines
        checks.append(kind + '_literal_regex_boundaries_backslashes_duplicates_empty')

    randomizer = random.Random(1794895912)
    for case in range(80):
        values = [f'system/framework/{randomizer.randrange(25)}/file{randomizer.randrange(10)}.odex'
                  for _ in range(60)]
        selected = randomizer.sample(values, randomizer.randrange(1, 18))
        for kind in ('contexts', 'fsconfig'):
            start = '/' if kind == 'contexts' else ''
            lines = ['# generated randomized case', '']
            for value in values:
                tail = randomizer.choice(['', '/descendant', '-adjacent', '(/.*)?', '[0-9]'])
                lines.append(start + value + tail + ' value')
            assert batch.remove_prefixes(lines, kind, [start + item for item in selected], metadata) == original_filter(
                lines, kind, [start + item for item in selected], metadata)
    checks.append('160_randomized_original_filter_equivalence_cases')

    project, port, paths, plan = fixtures(scratch / 'successful', metadata, 14)
    before = {}
    expected = {}
    for kind, value in paths['system'].items():
        path = Path(value)
        before[kind] = path.stat()
        prefixes = [('' if kind == 'fsconfig' else '/') + item['path'] for item in plan['removals']]
        filtered = original_filter(metadata.read_lines(path), kind, prefixes, metadata)
        normalized = metadata.normalize_lines_for_write(path, filtered, kind)
        expected[kind] = ('\n'.join(normalized) + '\n').encode('utf-8')
    result = batch.apply_metadata_plan(plan, project, port, paths, metadata)
    assert result['metadata_files'] == 2
    for kind, value in paths['system'].items():
        path = Path(value)
        info = path.stat()
        assert path.read_bytes() == expected[kind]
        assert stat.S_IMODE(info.st_mode) == stat.S_IMODE(before[kind].st_mode)
        assert (info.st_uid, info.st_gid) == (before[kind].st_uid, before[kind].st_gid)
    identity = {kind: Path(value).stat().st_ino for kind, value in paths['system'].items()}
    batch.apply_metadata_plan(plan, project, port, paths, metadata)
    assert identity == {kind: Path(value).stat().st_ino for kind, value in paths['system'].items()}
    checks.append('exact_written_bytes_CRLF_comments_duplicates_mode_owner_and_idempotence')

    empty = copy.deepcopy(plan)
    empty['removals'], empty['cache_count'] = [], 0
    snapshot = {kind: Path(value).read_bytes() for kind, value in paths['system'].items()}
    batch.apply_metadata_plan(empty, project, port, paths, metadata)
    assert snapshot == {kind: Path(value).read_bytes() for kind, value in paths['system'].items()}
    checks.append('empty_plan_metadata_untouched')

    invalid_relatives = ('../escape', 'system/../escape', '/system/framework/x.odex',
                         'system//framework/x.odex', 'system/framework/./x.odex',
                         'system/framework/x.odex\nextra', 'system\\framework\\x.odex',
                         'vendor/framework/x.odex', 'system/system/build.prop',
                         'system/system/framework/unknown/nested/x.odex')
    for relative in invalid_relatives:
        bad = copy.deepcopy(plan)
        bad['removals'][0]['path'] = relative
        expect_rejected(lambda bad=bad: batch.apply_metadata_plan(bad, project, port, paths, metadata))
    checks.append('10_path_traversal_partition_filename_and_unknown_layout_rejections')

    for mutation in ('duplicate', 'metadata', 'scope', 'count', 'carrier'):
        bad = copy.deepcopy(plan)
        if mutation == 'duplicate':
            bad['removals'].append(bad['removals'][0])
        elif mutation == 'metadata':
            bad['metadata']['system']['contexts'] = str(scratch / 'outside')
        elif mutation == 'scope':
            bad['no_data_or_apex_payload_operations'] = False
        elif mutation == 'count':
            bad['cache_count'] += 1
        else:
            bad['targets'] = ['/vendor/framework/unrelated.jar']
        expect_rejected(lambda bad=bad: batch.apply_metadata_plan(bad, project, port, paths, metadata))
    checks.append('plan_identity_duplicate_scope_count_and_carrier_rejections')

    cache = project / plan['removals'][0]['path']
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b'cache still present')
    expect_rejected(lambda: batch.apply_metadata_plan(plan, project, port, paths, metadata))
    cache.unlink()
    cache.symlink_to(scratch / 'absent-outside-referent')
    expect_rejected(lambda: batch.apply_metadata_plan(plan, project, port, paths, metadata))
    cache.unlink()
    checks.append('present_and_dangling_cache_leaf_blocks_metadata_commit')

    # Metadata commit also rejects a changed symlink parent even when all planned
    # leaves are absent, so caching shared parent validation does not widen scope.
    cache.parent.rmdir()
    outside_parent = scratch / 'outside-cache-parent'
    outside_parent.mkdir()
    cache.parent.symlink_to(outside_parent, target_is_directory=True)
    expect_rejected(lambda: batch.apply_metadata_plan(plan, project, port, paths, metadata))
    cache.parent.unlink()
    checks.append('symlink_cache_parent_rejected_after_deletions')

    removed_boot = copy.deepcopy(plan)
    removed_boot['removals'] = [{'path': 'system/system/framework/arm64/boot.vdex',
                                 'reason': 'whole_boot_family', 'symlink': True}]
    removed_boot['cache_count'] = 1
    batch.apply_metadata_plan(removed_boot, project, port, paths, metadata)
    checks.append('already_deleted_known_boot_link_row_commits_without_following')

    for kind in ('contexts', 'fsconfig'):
        path = Path(paths['system'][kind])
        link = path.with_name(path.name + '.hardlink')
        os.link(path, link)
        expect_rejected(lambda: batch.apply_metadata_plan(plan, project, port, paths, metadata))
        link.unlink()
    checks.append('hardlinked_metadata_rejected')

    path = Path(paths['system']['contexts'])
    original_data = path.read_bytes()
    path.unlink()
    outside = scratch / 'outside-contexts'
    outside.write_bytes(original_data)
    path.symlink_to(outside)
    expect_rejected(lambda: batch.apply_metadata_plan(plan, project, port, paths, metadata))
    path.unlink()
    path.write_bytes(original_data)
    checks.append('symlink_metadata_outside_project_rejected')

    groups = batch.group_removals(plan['removals'], metadata)
    prepared = batch.prepare_metadata(groups, paths, project, metadata)
    path.write_bytes(path.read_bytes() + b'# concurrent write\n')
    fsconfig_before = Path(paths['system']['fsconfig']).read_bytes()
    expect_rejected(lambda: batch.commit_metadata(prepared, metadata))
    assert Path(paths['system']['fsconfig']).read_bytes() == fsconfig_before
    checks.append('concurrent_metadata_change_rejected_before_any_write')

    project2, port2, paths2, plan2 = fixtures(scratch / 'invalid-contexts', metadata, 2)
    contexts = Path(paths2['system']['contexts'])
    contexts.write_bytes(contexts.read_bytes() + b'/system/system/framework/unselected-broken\n')
    fsconfig_original = Path(paths2['system']['fsconfig']).read_bytes()
    expect_rejected(lambda: batch.apply_metadata_plan(plan2, project2, port2, paths2, metadata))
    assert Path(paths2['system']['fsconfig']).read_bytes() == fsconfig_original
    checks.append('retained_malformed_contexts_rejected_before_any_write')

    # A malformed contexts row removed by a later prefix is equivalent at final
    # preflight: the original check_metadata normalizes only after all prefixes.
    later = '/system/framework/later.odex'
    assert batch.remove_prefixes([later, '/system/framework/keep.jar value'], 'contexts',
                                 ['/system/framework/earlier.odex', later], metadata) == original_filter(
        [later, '/system/framework/keep.jar value'], 'contexts', ['/system/framework/earlier.odex', later], metadata)
    checks.append('removed_malformed_contexts_matches_original_full_preflight')
    return checks


def main():
    global batch
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, default=HERE / 'cache_batch_metadata.py')
    parser.add_argument('--result', type=Path, default=HERE / 'tests-result.json')
    args = parser.parse_args()
    if args.result.resolve().parent != HERE:
        raise ValueError('Test result must remain in the independent optimization directory')
    batch = load(args.candidate, 'tested_cache_batch_candidate')
    metadata = load(args.metadata, 'original_partition_metadata')
    started = time.perf_counter()
    scratch_parent = Path(os.environ['OP13_TEST_SCRATCH']) if os.environ.get('OP13_TEST_SCRATCH') else HERE
    with tempfile.TemporaryDirectory(prefix='synthetic-tests-', dir=scratch_parent) as directory:
        checks = run_tests(metadata, Path(directory))
    report = {'status': 'passed', 'checks': checks, 'check_groups': len(checks),
              'elapsed_seconds': round(time.perf_counter() - started, 6),
              'metadata_reference': str(args.metadata), 'candidate_source': str(args.candidate),
              'fixtures_cleaned': True,
              'ROM_IMG_or_APK_read': False, 'product_modified': False}
    args.result.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
