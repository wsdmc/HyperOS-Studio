#!/usr/bin/env python3
"""Compare original/patched full cache preflight and retained shell deletion API."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--installed-port', type=Path)
    parser.add_argument('--result', type=Path, default=HERE / 'integration-result.json')
    args = parser.parse_args()
    if args.result.resolve().parent != HERE:
        raise ValueError('Integration result must remain in the independent optimization directory')
    effective_port = args.installed_port or args.port
    metadata = load(effective_port / 'tools/partition_metadata.py', 'smoke_original_metadata')
    original = load(args.port / 'devices/oneplus13/log_repairs/boot_cache.py', 'smoke_original_boot_cache')
    generator = load(HERE / 'make_patch.py', 'smoke_patch_generator')
    fixtures = load(HERE / 'test_cache_batch.py', 'smoke_fixture_helpers')
    batch_path = (effective_port / 'devices/oneplus13/log_repairs/cache_batch_metadata.py'
                  if args.installed_port else HERE / 'cache_batch_metadata.py')
    batch = load(batch_path, 'smoke_batch_metadata')
    if args.installed_port:
        sys.modules['cache_batch_metadata'] = batch
        patched = load(effective_port / 'devices/oneplus13/log_repairs/boot_cache.py', 'smoke_installed_boot_cache')
    else:
        patched = types.ModuleType('smoke_patched_boot_cache')
        patched.__file__ = str(HERE / 'boot_cache.py')
        patched_source = generator.build_sources(args.port)[0][2]
        exec(compile(patched_source, patched.__file__, 'exec'), patched.__dict__)
    with tempfile.TemporaryDirectory(prefix='synthetic-integration-', dir=HERE) as directory:
        root = Path(directory)
        project, _, paths, _ = fixtures.fixtures(root / 'normal', metadata, 20, create_caches=True)
        # Use literal init exports so no APK, protobuf source or real ROM is needed.
        (project / 'system/init.environ.rc').write_text(
            'on early-init\n'
            '    export BOOTCLASSPATH /system/framework/framework.jar\n'
            '    export DEX2OATBOOTCLASSPATH /system/framework/framework.jar\n'
            '    export SYSTEMSERVERCLASSPATH /system/framework/generated-0000.jar\n'
            '    export STANDALONE_SYSTEMSERVER_JARS /system/framework/generated-0001.jar\n', encoding='utf-8')
        rows = dict(paths)
        for part in ('system_ext', 'product'):
            rows[part] = {'contexts': str(project / ('config/' + part + '_file_contexts')),
                          'fsconfig': str(project / ('config/' + part + '_fs_config'))}
            for path in rows[part].values():
                Path(path).write_text('# generated untouched partition\n', encoding='utf-8')
        selected_cache = project / 'system/system/framework/oat/arm64/generated-0000.odex'
        neighbor_cache = project / 'system/system/framework/oat/arm64/generated-0009.odex'
        boot_shared = project / 'system/system/framework/boot.vdex'
        boot_shared.write_bytes(b'generated shared vdex')
        boot_link = project / 'system/system/framework/arm64/boot.vdex'
        boot_link.parent.mkdir()
        boot_link.symlink_to('../boot.vdex')
        metadata_lines = {
            'contexts': ['/system/system/framework/boot\\.vdex u:object_r:system_file:s0',
                         '/system/system/framework/arm64/boot\\.vdex u:object_r:system_file:s0'],
            'fsconfig': ['system/system/framework/boot.vdex 0 0 0644',
                         'system/system/framework/arm64/boot.vdex 0 0 0777'],
        }
        for kind, lines in metadata_lines.items():
            with Path(rows['system'][kind]).open('a', encoding='utf-8') as stream:
                stream.write('\n'.join(lines) + '\n')
        old_plan = original.create_plan(project, effective_port, ['/system/framework/framework.jar'], metadata=rows)
        new_plan = patched.create_plan(project, effective_port, ['/system/framework/framework.jar'], metadata=rows)
        assert old_plan == new_plan
        assert any(item['path'] == boot_link.relative_to(project).as_posix() and item['symlink'] for item in new_plan['removals'])
        assert any(item['path'] == selected_cache.relative_to(project).as_posix() for item in new_plan['removals'])
        assert not any(item['path'] == neighbor_cache.relative_to(project).as_posix() for item in new_plan['removals'])
        assert batch.validate_plan(new_plan, project, effective_port, rows, metadata)
        expected = {}
        for part, relatives in batch.group_removals(new_plan['removals'], metadata).items():
            for kind in ('contexts', 'fsconfig'):
                path = Path(rows[part][kind])
                prefixes = [('/' if kind == 'contexts' else '') + value for value in relatives]
                lines = metadata.normalize_lines_for_write(path,
                    fixtures.original_filter(metadata.read_lines(path), kind, prefixes, metadata), kind)
                expected[path] = ('\n'.join(lines) + ('\n' if lines else '')).encode('utf-8')
        untouched = {Path(rows[part][kind]): Path(rows[part][kind]).read_bytes()
                     for part in ('system_ext', 'product') for kind in ('contexts', 'fsconfig')}
        # Extract the original public function verbatim rather than replacing its
        # path safety logic in the fixture. Source/tool files are never modified.
        tools_source = (effective_port / 'tools/tools.sh').read_text(encoding='utf-8')
        begin = tools_source.index('remove_path_if_exists() {\n')
        end = tools_source.index('\n}', begin) + 2
        remove_api = tools_source[begin:end]
        shell = ('set -euo pipefail\n'
                 'std_print() { printf "%s\\n" "$*"; }\n'
                 'skip_print() { printf "%s\\n" "$*"; }\n'
                 'err_print() { printf "%s\\n" "$*" >&2; }\n'
                 + remove_api + '\nproject_dir="$1"\nshift\n'
                 'for relative in "$@"; do remove_path_if_exists "$project_dir/$relative"; done\n')
        project_shell = project.as_posix() if os.name == 'nt' else str(project)
        process = subprocess.run(['bash', '-c', shell, 'synthetic-cache-delete', project_shell,
                                  *[item['path'] for item in new_plan['removals']]],
                                 text=True, capture_output=True)
        if process.returncode:
            raise ValueError('Original shell API failed: ' + process.stderr)
        result = batch.apply_metadata_plan(new_plan, project, effective_port, rows, metadata)
        assert result['status'] == 'cache-metadata-batch-completed'
        for path, data in expected.items():
            assert path.read_bytes() == data
        for path, data in untouched.items():
            assert path.read_bytes() == data
        assert neighbor_cache.read_bytes() == b'generated cache\n'
        assert (project / 'system/system/framework/framework.jar').read_bytes().startswith(b'generated carrier')

        # Original full preflight still rejects unknown ISA layouts and links.
        unknown = project / 'system/system/framework/oat/unknown'
        unknown.mkdir()
        fixtures.expect_rejected(lambda: patched.create_plan(project, effective_port,
            ['/system/framework/framework.jar'], metadata=rows))
        unknown.rmdir()
        selected_cache.symlink_to(root / 'outside')
        fixtures.expect_rejected(lambda: patched.create_plan(project, effective_port,
            ['/system/framework/framework.jar'], metadata=rows))
        selected_cache.unlink()
        checks = ['original_vs_patched_create_plan_exact_equality',
                  'known_boot_vdex_leaf_link_selected_without_following',
                  'original_shell_remove_API_then_batch_exact_metadata',
                  'unselected_cache_carrier_and_other_partition_metadata_preserved',
                  'full_preflight_unknown_ISA_and_outside_cache_symlink_rejected']
    report = {'status': 'passed', 'checks': checks, 'fixtures_cleaned': True,
              'source_port_read_only': str(args.port), 'installed_port_tested': str(args.installed_port) if args.installed_port else None,
              'candidate_source': str(batch_path), 'real_ROM_or_IMG_read': False,
              'product_modified': False}
    args.result.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
