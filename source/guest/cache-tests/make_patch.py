#!/usr/bin/env python3
"""Emit an exact-context unified candidate patch; never install it."""
from __future__ import annotations

import argparse
import ast
import difflib
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
RELATIVE = 'devices/oneplus13/log_repairs'


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Expected source block is missing or ambiguous')
    return text.replace(old, new, 1)


def build_sources(port):
    python_path = port / RELATIVE / 'boot_cache.py'
    shell_path = port / RELATIVE / 'boot_cache.sh'
    old_python, old_shell = python_path.read_text(encoding='utf-8'), shell_path.read_text(encoding='utf-8')
    new_python = replace_once(old_python,
                             'def check_metadata(project, port, rows, paths):\n    metadata = load_metadata(port)\n',
                             'def check_metadata(project, port, rows, paths):\n    from cache_batch_metadata import remove_prefixes\n    metadata = load_metadata(port)\n')
    new_python = replace_once(new_python,
                             "            for rel in relatives:\n                prefix = ('/' if kind == 'contexts' else '') + rel\n                metadata.validate_prefix(kind, prefix)\n                lines = metadata.remove_prefix(lines, kind, prefix)\n",
                             "            prefixes = [('/' if kind == 'contexts' else '') + rel for rel in relatives]\n            lines = remove_prefixes(lines, kind, prefixes, metadata)\n")
    new_shell = replace_once(old_shell,
                            '                remove_part_metadata_prefix "$boot_part" "$boot_relative"\n', '')
    new_shell = replace_once(new_shell,
                            '            done < "$boot_paths"\n',
                            '            done < "$boot_paths"\n'
                            '            # Every original path deletion succeeded; now filter each metadata file once.\n'
                            '            python3 -B "$boot_helper/cache_batch_metadata.py" --port "$_port_root_dir" \\\n'
                            '                --project "$boot_project" --plan "$boot_plan"\n')
    return [(f'{RELATIVE}/boot_cache.py', old_python, new_python),
            (f'{RELATIVE}/boot_cache.sh', old_shell, new_shell),
            (f'{RELATIVE}/cache_batch_metadata.py', '', (HERE / 'cache_batch_metadata.py').read_text(encoding='utf-8'))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--compare-port', type=Path)
    args = parser.parse_args()
    sources = build_sources(args.port)
    if args.compare_port:
        for relative, original, _ in sources[:2]:
            if (args.compare_port / relative).read_text(encoding='utf-8') != original:
                raise ValueError('Compared Windows/Linux source differs: ' + relative)
    patch = []
    for relative, old, new in sources:
        if relative.endswith('.py'):
            ast.parse(new)
        else:
            process = subprocess.run(['bash', '-n'], input=new, text=True, capture_output=True)
            if process.returncode:
                raise ValueError('Candidate shell syntax failed: ' + process.stderr)
        patch.extend(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        fromfile=('a/' + relative if old else '/dev/null'),
                                        tofile='b/' + relative))
    destination = HERE / 'cache-batch-candidate.patch'
    destination.write_text(''.join(patch), encoding='utf-8')
    result = {'status': 'candidate_patch_generated', 'source_port': str(args.port),
              'compare_port': str(args.compare_port) if args.compare_port else None,
              'shared_source_modified': False, 'files': [item[0] for item in sources],
              'Python_AST': 'passed', 'bash_syntax': 'passed', 'patch': str(destination)}
    (HERE / 'patch-source-result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
