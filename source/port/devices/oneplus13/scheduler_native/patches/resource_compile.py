#!/usr/bin/env python3
"""Qualify a decoded private framework reference for Apktool's aapt2 build.

These are compiler inputs only: resources.arsc is intentionally excluded from
the upstream selected-entry finalizer, which retains the original resources.
"""
import argparse
import json
from pathlib import Path


def prepare(decoded):
    decoded = Path(decoded)
    before = b'@android:dimen/message_progress_dialog_top_padding'
    after = b'@*android:dimen/message_progress_dialog_top_padding'
    changed = []
    for path in sorted((decoded / 'res').rglob('*.xml')):
        data = path.read_bytes()
        count = data.count(before)
        if count:
            path.write_bytes(data.replace(before, after))
            changed.append({'file': path.relative_to(decoded).as_posix(), 'references': count})
    return {'compiler_input_changes': changed, 'archive_resource_entries_selected': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--decoded', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    args = parser.parse_args()
    result = prepare(args.decoded)
    args.record.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
