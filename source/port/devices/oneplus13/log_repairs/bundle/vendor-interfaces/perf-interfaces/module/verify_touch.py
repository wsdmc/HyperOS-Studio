#!/usr/bin/env python3
"""Check current ZIP isolation/contract and re-opened TouchFeature semantics."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import zipfile

spec = importlib.util.spec_from_file_location('touch_hidl', Path(__file__).with_name('touch_hidl.py'))
patcher = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = patcher
spec.loader.exec_module(patcher)


def verify(original, output, decoded, first_record=None, reopened_carrier=None):
    for item in (original, output, *([reopened_carrier] if reopened_carrier else [])):
        item = Path(item)
        if not item.is_file() or item.stat().st_nlink != 1 or any(p.is_symlink() for p in (item, *item.parents)):
            raise ValueError('verification requires independent regular files')
    if os.path.samefile(original, output):
        raise ValueError('source and output aliases')
    if reopened_carrier and any(os.path.samefile(reopened_carrier, item) for item in (original, output)):
        raise ValueError('reopen carrier aliases source/output')
    first = json.loads(Path(first_record).read_text()) if first_record else None
    expected = first['changed_dex'] if first else ['classes.dex']
    import re
    if len(expected) != len(set(expected)) or any(not re.fullmatch(r'classes(?:[2-9]|[1-9][0-9]+)?\.dex', name) for name in expected):
        raise ValueError('invalid expected DEX entries')
    if first and first.get('previous_entries'):
        raise ValueError('independent build unexpectedly has prior session entries')
    with zipfile.ZipFile(original) as left, zipfile.ZipFile(output) as right:
        if len(left.namelist()) != len(set(left.namelist())) or len(right.namelist()) != len(set(right.namelist())):
            raise ValueError('duplicate ZIP members')
        if left.namelist() != right.namelist():
            raise ValueError('ZIP member names/order changed')
        changed = [name for name in left.namelist() if left.read(name) != right.read(name)]
        if set(changed) != set(expected):
            raise ValueError('unexpected ZIP changes: ' + repr(changed))
    if not expected:
        with open(original, 'rb') as left, open(output, 'rb') as right:
            while True:
                a, b = left.read(1024 * 1024), right.read(1024 * 1024)
                if a != b:
                    raise ValueError('unchanged transform altered archive bytes')
                if not a:
                    break
    records = []
    for owner in patcher.TARGETS:
        matches = list(Path(decoded).glob('smali*/' + owner[1:-1] + '.smali'))
        if len(matches) > 1:
            raise ValueError('multiple reopened class candidates')
        for target in matches:
            source = target.read_text()
            out, state = patcher.transform(source, owner)
            if state != 'already_applied' or out != source:
                raise ValueError('re-opened candidate is not idempotent')
            records.append({'target': str(target.relative_to(decoded)), 'state': state})
    if first:
        if len(records) > 1:
            raise ValueError('expected at most one TouchFeature target per carrier')
        expected_paths = set(first['states'])
        if expected_paths != {item['target'] for item in records}:
            raise ValueError('reopened target set differs from first decode')
        derived = []
        for path, state in first['states'].items():
            folder = Path(path).parts[0]
            if not re.fullmatch(r'smali(?:_classes(?:[2-9]|[1-9][0-9]+))?', folder):
                raise ValueError('unknown recorded DEX folder')
            if state not in ('applied', 'already_applied'):
                raise ValueError('unknown first decode state')
            if state == 'applied':
                derived.append('classes.dex' if folder == 'smali' else folder[6:] + '.dex')
        if set(derived) != set(expected) or first['cumulative_entries'] != expected:
            raise ValueError('recorded changes do not match target DEX positions')
        if not records and first['state'] != 'missing_target_skipped':
            raise ValueError('missing target was not explicitly skipped')
    elif len(records) != 1:
        raise ValueError('expected one TouchFeature target')
    return {'zip_changed': changed, 'source_output_distinct_inode': True,
            'reopened_carrier_distinct_inode': bool(reopened_carrier), 'reopened': records,
            'state': 'missing_target_skipped' if not records else ('changed_verified' if changed else 'already_applied_verified')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('original')
    parser.add_argument('output')
    parser.add_argument('decoded')
    parser.add_argument('record', type=Path)
    parser.add_argument('--first-record', type=Path)
    parser.add_argument('--reopened-carrier', type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.original, args.output, args.decoded, args.first_record, args.reopened_carrier)
        args.record.parent.mkdir(parents=True, exist_ok=True)
        for item in result['reopened']:
            relative = Path(item['target'])
            evidence = args.record.parent / 'reopened/smali' / relative
            evidence.parent.mkdir(parents=True, exist_ok=True)
            evidence.write_text((Path(args.decoded) / relative).read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
        args.record.write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result))
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        print('Touch verification: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
