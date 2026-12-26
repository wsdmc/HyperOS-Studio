#!/usr/bin/env python3
"""Generate only Dolby CIL deltas from the current split-policy symbols/contexts."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'upstream'))
from core import PatchError, Rom
from policy import inputs
from policy_rules import catalog, select, symbols
from policy_sources import adapt, context_evidence, upstream_delta


def generate(project):
    rom = Rom(project, require_metadata=False)
    build = SimpleNamespace(rom=rom)
    branches = {('debug' if debug else 'normal'): symbols('\n'.join(
        rom.path(name).read_text() for name in inputs(build, debug))) for debug in (False, True)}
    # Emit declarations even when already present. The framework deduplicates
    # them against its unmanaged base and earlier managed provider fragments.
    # Omitting a declaration from a previously managed block would lose it on rerun.
    upstream = ''.join('(typeattribute ' + n + ')\n' for n in ('hal_dms', 'hal_dms_client', 'hal_dms_server'))
    upstream += (HERE / 'upstream/assets/upstream-lunaris/expanded.cil').read_text()
    required = (HERE / 'upstream/assets/dolby.cil').read_text() + '\n' + upstream
    adapted, remapped = adapt(catalog(), branches, context_evidence(build))
    rows, skipped = select(adapted, branches)
    # Do not silently discard source rules for a changed baseline.
    if skipped:
        raise PatchError('目标策略缺少杜比扩展所需类型/权限：' + json.dumps(skipped[:3], ensure_ascii=False))
    delta = required + '\n; Target-context-adapted DolbyBuiltinPatcher catalog\n'
    delta += '\n'.join(r['cil'] for r in rows) + '\n'
    report = {'generator': 'DolbyBuiltinPatcher policy_sources.adapt + policy_rules.select',
              'accepted': len(rows), 'skipped': skipped, 'context_remapped': remapped,
              'compiler': 'deferred to existing framework final policy_merge.py',
              'stock_policy_copied': False, 'permissive_added': False}
    return delta, report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    p.add_argument('--report', type=Path)
    args = p.parse_args()
    try:
        delta, report = generate(args.project.resolve(strict=True))
        args.output.write_text(delta)
        if args.report:
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print('杜比策略片段：' + str(report['accepted']) + ' 条目标适配扩展，交由统一合并器去重。')
    except (OSError, ValueError, PatchError) as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
