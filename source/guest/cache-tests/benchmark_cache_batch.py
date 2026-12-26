#!/usr/bin/env python3
"""Benchmark 1699 generated records; no ROM/cache input tree is read or copied."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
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


def elapsed(call):
    started = time.perf_counter()
    result = call()
    return result, time.perf_counter() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--count', type=int, default=1699)
    parser.add_argument('--retained', type=int, default=3000)
    args = parser.parse_args()
    if not 1 <= args.count <= 5000 or not 0 <= args.retained <= 30000:
        raise ValueError('Benchmark must remain a small synthetic fixture')
    metadata = load(args.metadata, 'benchmark_original_metadata')
    batch = load(HERE / 'cache_batch_metadata.py', 'benchmark_batch_metadata')
    test = load(HERE / 'test_cache_batch.py', 'benchmark_fixture_helpers')
    base = tempfile.TemporaryDirectory(prefix='synthetic-benchmark-', dir=HERE)
    root = Path(base.name)
    try:
        project, port, paths, plan = test.fixtures(root / 'fixture', metadata, args.count)
        for kind, value in paths['system'].items():
            marker = '/' if kind == 'contexts' else ''
            suffix = ' u:object_r:system_file:s0' if kind == 'contexts' else ' 0 0 0644 capabilities=0x0'
            with Path(value).open('a', encoding='utf-8') as stream:
                for index in range(args.retained):
                    stream.write(marker + f'system/system/framework/preserved-{index:05d}.jar' + suffix + '\n')
        groups = batch.group_removals(plan['removals'], metadata)
        contexts = Path(paths['system']['contexts'])
        fsconfig = Path(paths['system']['fsconfig'])
        sizes = {kind: Path(value).stat().st_size for kind, value in paths['system'].items()}
        originals = {kind: metadata.read_lines(Path(value)) for kind, value in paths['system'].items()}
        prefixes = {kind: [('' if kind == 'fsconfig' else '/') + item['path'] for item in plan['removals']]
                    for kind in ('contexts', 'fsconfig')}

        def old_preflight():
            return {kind: metadata.normalize_lines_for_write(Path(paths['system'][kind]),
                        test.original_filter(originals[kind], kind, prefixes[kind], metadata), kind)
                    for kind in ('contexts', 'fsconfig')}

        print(json.dumps({'event': 'synthetic_preflight_started', 'count': args.count,
                          'retained_per_file': args.retained}), flush=True)
        old_result, old_seconds = elapsed(old_preflight)
        print(json.dumps({'event': 'original_in_memory_preflight_done', 'seconds': old_seconds}), flush=True)
        new_result, new_seconds = elapsed(lambda: {
            kind: metadata.normalize_lines_for_write(Path(paths['system'][kind]),
                batch.remove_prefixes(originals[kind], kind, prefixes[kind], metadata), kind)
            for kind in ('contexts', 'fsconfig')})
        assert new_result == old_result

        # Repeated original function calls intentionally exclude interpreter startup
        # and shell overhead, so the old timing is a favorable lower bound.
        old_project, _, old_paths, _ = test.fixtures(root / 'original-io', metadata, 1)
        new_project, new_port, new_paths, new_plan = test.fixtures(root / 'batch-io', metadata, 1)
        for mapping in (old_paths, new_paths):
            for kind, value in mapping['system'].items():
                Path(value).write_bytes(Path(paths['system'][kind]).read_bytes())
        new_plan['removals'], new_plan['cache_count'] = plan['removals'], args.count

        def original_io():
            for index, item in enumerate(plan['removals']):
                for kind in ('contexts', 'fsconfig'):
                    path = Path(old_paths['system'][kind])
                    prefix = ('' if kind == 'fsconfig' else '/') + item['path']
                    metadata.validate_prefix(kind, prefix)
                    filtered = metadata.remove_prefix(metadata.read_lines(path), kind, prefix)
                    metadata.write_lines(path, filtered, kind, preserve_from=path)
                if (index + 1) % 200 == 0:
                    print(json.dumps({'event': 'original_io_progress', 'rows': index + 1}), flush=True)

        print(json.dumps({'event': 'original_repeated_io_started'}), flush=True)
        _, old_io_seconds = elapsed(original_io)
        print(json.dumps({'event': 'original_repeated_io_done', 'seconds': old_io_seconds}), flush=True)
        _, new_io_seconds = elapsed(lambda: batch.apply_metadata_plan(new_plan, new_project, new_port, new_paths, metadata))
        print(json.dumps({'event': 'batch_metadata_io_done', 'seconds': new_io_seconds}), flush=True)
        for kind in ('contexts', 'fsconfig'):
            assert Path(old_paths['system'][kind]).read_bytes() == Path(new_paths['system'][kind]).read_bytes()

        # Actual unchanged shell deletion is covered by smoke_integration.py.
        # Keep this performance run focused on the selected metadata optimization.
        result = {
            'status': 'passed', 'metadata_reference': str(args.metadata),
            'platform': {'sys_platform': sys.platform, 'python': sys.version.split()[0],
                         'scratch_location': str(HERE), 'filesystem': 'Windows-mounted /mnt/e under WSL'},
            'synthetic': {'removals': args.count, 'retained_rows_per_file': args.retained,
                          'input_metadata_bytes': sizes, 'source_ROM_read': False},
            'preflight_filter': {'original_seconds': round(old_seconds, 6),
                                 'batch_seconds': round(new_seconds, 6),
                                 'speedup': round(old_seconds / new_seconds, 2)},
            'metadata_read_filter_write': {'original_repeated_seconds': round(old_io_seconds, 6),
                                          'batch_seconds': round(new_io_seconds, 6),
                                          'speedup': round(old_io_seconds / new_io_seconds, 2),
                                          'original_excludes_subprocess_startup': True,
                                          'batch_includes_plan_path_validation': True},
            'equivalent_final_metadata_bytes': True,
            'scope_limit': 'Synthetic single-partition metadata only; full ROM and Windows guest runtime not executed',
            'fixtures_cleaned': True,
        }
    finally:
        base.cleanup()
    (HERE / 'benchmark-result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result), flush=True)
    return 0


def refresh_batch():
    """Reuse the completed original timing only when synthetic bytes/count match."""
    baseline = json.loads((HERE / 'benchmark-result.json').read_text(encoding='utf-8'))
    metadata = load(Path(baseline['metadata_reference']), 'refresh_original_metadata')
    batch = load(HERE / 'cache_batch_metadata.py', 'refresh_batch_metadata')
    test = load(HERE / 'test_cache_batch.py', 'refresh_fixture_helpers')
    count = baseline['synthetic']['removals']
    retained = baseline['synthetic']['retained_rows_per_file']
    with tempfile.TemporaryDirectory(prefix='synthetic-refresh-', dir=HERE) as directory:
        project, port, paths, plan = test.fixtures(Path(directory) / 'fixture', metadata, count)
        for kind, value in paths['system'].items():
            marker = '/' if kind == 'contexts' else ''
            suffix = ' u:object_r:system_file:s0' if kind == 'contexts' else ' 0 0 0644 capabilities=0x0'
            with Path(value).open('a', encoding='utf-8') as stream:
                for index in range(retained):
                    stream.write(marker + f'system/system/framework/preserved-{index:05d}.jar' + suffix + '\n')
        assert {kind: Path(value).stat().st_size for kind, value in paths['system'].items()} == baseline['synthetic']['input_metadata_bytes']
        prefixes = {kind: [('' if kind == 'fsconfig' else '/') + item['path'] for item in plan['removals']]
                    for kind in ('contexts', 'fsconfig')}
        source = {kind: metadata.read_lines(Path(value)) for kind, value in paths['system'].items()}
        expected = {kind: metadata.normalize_lines_for_write(Path(paths['system'][kind]),
            test.original_filter(source[kind], kind, prefixes[kind], metadata), kind)
            for kind in ('contexts', 'fsconfig')}
        filtered, filtered_seconds = elapsed(lambda: {
            kind: metadata.normalize_lines_for_write(Path(paths['system'][kind]),
                batch.remove_prefixes(source[kind], kind, prefixes[kind], metadata), kind)
            for kind in ('contexts', 'fsconfig')})
        assert filtered == expected
        _, io_seconds = elapsed(lambda: batch.apply_metadata_plan(plan, project, port, paths, metadata))
        for kind, lines in expected.items():
            assert Path(paths['system'][kind]).read_bytes() == ('\n'.join(lines) + '\n').encode('utf-8')
    baseline.setdefault('initial_batch_metadata_seconds_before_parent_cache', baseline['metadata_read_filter_write']['batch_seconds'])
    baseline['preflight_filter']['batch_seconds'] = round(filtered_seconds, 6)
    baseline['preflight_filter']['speedup'] = round(baseline['preflight_filter']['original_seconds'] / filtered_seconds, 2)
    baseline['metadata_read_filter_write']['batch_seconds'] = round(io_seconds, 6)
    baseline['metadata_read_filter_write']['speedup'] = round(baseline['metadata_read_filter_write']['original_repeated_seconds'] / io_seconds, 2)
    baseline['original_baseline_reused_for_identical_fixture_bytes'] = True
    (HERE / 'benchmark-result.json').write_text(json.dumps(baseline, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(baseline), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(refresh_batch() if sys.argv[1:] == ['--refresh-batch'] else main())
