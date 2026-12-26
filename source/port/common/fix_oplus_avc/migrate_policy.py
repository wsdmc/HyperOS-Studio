"""Migrate only this provider's complete managed ABI rule shapes."""
from __future__ import annotations
import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    'oplus_avc_existing_merger', HERE.parents[1] / 'tools/selinux_merge/selinux_merge.py')
MERGER = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = MERGER
spec.loader.exec_module(MERGER)


def migrate(policy: str, template: str, api_version: str, symbols: str):
    MERGER.extract_managed_blocks(policy)
    MERGER.expand_fragment_template(template, api_version)
    sentinel = '99887766'
    patterns = []; required = set()
    for statement in MERGER.split_cil_statements(MERGER.expand_fragment_template(template, sentinel)):
        tokens = MERGER.tokenize_cil(statement.raw)
        variables = {i: token[:-len(sentinel)] for i, token in enumerate(tokens)
                     if token.endswith('_'+sentinel)}
        if not variables:
            continue
        if tokens[1] not in ('allow', 'allowx'):
            raise ValueError('Only complete provider allow shapes can migrate')
        required.update(prefix+api_version for prefix in variables.values())
        patterns.append((tokens, variables))
    if not patterns:
        raise ValueError('Provider template has no ABI-owned rule shapes')
    declared = set()
    for statement in MERGER.split_cil_statements(symbols):
        tokens = MERGER.tokenize_cil(statement.raw)
        if len(tokens) == 4 and tokens[1] in ('type', 'typeattribute', 'typealias'):
            declared.add(tokens[2])
    missing = required-declared
    if missing:
        raise ValueError('Current public ABI symbols missing: '+', '.join(sorted(missing)))
    # Only this integration's current unified managed block is migrated.
    starts = []; ends = []; offset = 0
    for line in policy.splitlines(keepends=True):
        if line.rstrip('\r\n') == MERGER.POLICY_BEGIN_MARKER:
            starts.append(offset+len(line))
        if line.rstrip('\r\n') == MERGER.POLICY_END_MARKER:
            ends.append(offset)
        offset += len(line)
    if len(starts) != len(ends) or len(starts) > 1:
        raise ValueError('Ambiguous current managed block')
    bounds = (starts[0], ends[0]) if starts else None
    replacements = []; changes = []
    for statement in MERGER.split_cil_statements(policy):
        head_probe = statement.raw[:12]
        if not (head_probe.startswith('(allow') and len(head_probe) > 6 and (head_probe[6].isspace() or head_probe[6] in 'x(')):
            continue
        tokens = MERGER.tokenize_cil(statement.raw)
        matches = []
        for expected, variables in patterns:
            if len(tokens) != len(expected):
                continue
            versions = []
            for i, (actual, wanted) in enumerate(zip(tokens, expected)):
                if i in variables:
                    match = re.fullmatch(re.escape(variables[i])+r'([0-9]+)', actual)
                    if not match:
                        break
                    versions.append(match.group(1))
                elif actual != wanted:
                    break
            else:
                if len(set(versions)) != 1:
                    raise ValueError('Mixed ABI versions in one owned rule')
                matches.append((variables, versions[0]))
        if len(matches) > 1:
            raise ValueError('Ambiguous provider rule shape')
        if not matches or matches[0][1] == api_version:
            continue
        variables, old_version = matches[0]
        if not bounds or not (bounds[0] <= statement.start < statement.end <= bounds[1]):
            raise ValueError('Old provider-shaped rule outside current managed block')
        before = statement.raw
        mapping = {tokens[i]: prefix+api_version for i, prefix in variables.items()}
        after = re.sub(r'[^\s()]+', lambda m: mapping.get(m.group(), m.group()), before)
        replacements.append((statement.start, statement.end, after))
        changes.append({'before': before, 'after': after, 'from_api': old_version,
                        'to_api': api_version})
    result = policy
    for start, end, replacement in reversed(replacements):
        result = result[:start]+replacement+result[end:]
    return result, changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', required=True, type=Path)
    parser.add_argument('--versioned-policy', required=True, type=Path)
    parser.add_argument('--template', type=Path, default=HERE/'config/selinux_policy.cil.in')
    parser.add_argument('--api-version', required=True)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    try:
        for path in (args.policy, args.versioned_policy, args.template):
            MERGER.ensure_regular_file(path, 'Oplus AVC migration input')
        result, changes = migrate(args.policy.read_text(encoding='utf-8'), args.template.read_text(encoding='utf-8'),
                                  args.api_version, args.versioned_policy.read_text(encoding='utf-8'))
        for path in (args.output, args.report):
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError('Unsafe migration output: '+str(path))
        args.output.write_text(result, encoding='utf-8', newline='\n')
        args.report.write_text(json.dumps({'provider': 'common/fix_oplus_avc',
            'policy': str(args.policy), 'api_version': args.api_version,
            'changes': changes, 'permissions_preserved': True,
            'scope': 'complete provider shapes in current unified managed block'},
            ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    except (OSError, ValueError) as error:
        print('Oplus AVC ABI migration: '+str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
