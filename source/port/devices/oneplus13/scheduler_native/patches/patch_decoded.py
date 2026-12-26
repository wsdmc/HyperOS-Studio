#!/usr/bin/env python3
"""Patch current Apktool input; leave building and signature handling upstream."""
from __future__ import annotations
import argparse
import difflib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
import brightness_caps
import gamebooster_brightness_semantic
import provider_semantic
import refresh_semantic


def dex_entry(path, decoded):
    top = path.relative_to(decoded).parts[0]
    if top == 'smali':
        return 'classes.dex'
    match = re.fullmatch(r'smali_(classes[2-9][0-9]*|classes1[0-9]+)', top)
    if not match:
        raise ValueError('Unrecognized current DEX directory: '+top)
    return match[1]+'.dex'


def max_version(decoded, manifest):
    yaml_path = decoded/'apktool.yml'
    before = yaml_path.read_bytes().decode('utf-8')
    pattern = r'(?m)^([ \t]+versionCode:[ \t]*)([^\r\n]+)(?=\r?$)'
    values = list(re.finditer(pattern, before))
    if len(values) != 1:
        raise ValueError('Expected one apktool versionInfo.versionCode')
    yaml_is_max = values[0][2].strip().strip('\"\'') == '2147483647'
    after = before if yaml_is_max else re.sub(pattern, lambda m:m[1]+'2147483647', before)
    tag = re.search(r'<manifest\b[^>]*>', manifest)
    if not tag:
        raise ValueError('Missing manifest root')
    old = tag[0]
    if len(re.findall(r'\bandroid:versionCode\s*=', old)) > 1:
        raise ValueError('Duplicate versionCode')
    if re.search(r'\bandroid:versionCode\s*=', old):
        new = re.sub(r'android:versionCode\s*=\s*(?:"[^"]*"|\x27[^\x27]*\x27)',
                     'android:versionCode="2147483647"', old)
    elif not yaml_is_max:
        new = old.replace('<manifest', '<manifest android:versionCode="2147483647"', 1)
    else:
        # Apktool extracts versionCode to apktool.yml when decoding. Its
        # absence here is already correct if the current versionInfo is max.
        new = old
    manifest = manifest[:tag.start()]+new+manifest[tag.end():]
    ET.fromstring(manifest)
    return manifest, yaml_path, after


def patch(kind, decoded, session, record, *, require_gamebooster_brightness=False):
    decoded, session, record = Path(decoded), Path(session), Path(record)
    edits, details, required = {}, {}, set()
    if kind == 'securitycenter':
        path, text, info = refresh_semantic.analyze(decoded)
        edits[path] = path.read_bytes() if info['status'] == 'already-patched' else text.encode('utf-8')
        details['refresh'] = info
        required.add(dex_entry(path, decoded))
        if require_gamebooster_brightness or gamebooster_brightness_semantic.present(decoded):
            override = {p: raw.decode('utf-8') for p, raw in edits.items()}
            gb_path, gb_text, gb_info = gamebooster_brightness_semantic.analyze(decoded, override=override)
            if gb_info['status'] != 'already-patched':
                edits[gb_path] = gb_text.encode('utf-8')
            else:
                edits.setdefault(gb_path, gb_path.read_bytes())
            details['gamebooster_brightness'] = gb_info
            required.add(dex_entry(gb_path, decoded))
        xml, info = provider_semantic.analyze(decoded)
        details['provider'] = {k:v for k,v in info.items() if k != 'diff'}
        xml, yaml, yaml_text = max_version(decoded, xml.decode('utf-8'))
        edits[decoded/'AndroidManifest.xml'] = xml.encode('utf-8')
        edits[yaml] = yaml_text.encode('utf-8')
        required.add('AndroidManifest.xml')
        details['versionCode'] = 2147483647
    elif kind == 'miui-services':
        path, text, info = brightness_caps.analyze(decoded)
        edits[path] = path.read_bytes() if info['status'] == 'already-patched' else text.encode('utf-8')
        details['brightness'] = info
        required.add(dex_entry(path, decoded))
    else:
        raise ValueError('Unsupported archive kind')
    # All semantic analysis is complete before the first decoded-file write.
    changed = []
    diffs = []
    for path, after in edits.items():
        before = path.read_bytes()
        if before != after:
            relative = path.relative_to(decoded).as_posix()
            changed.append(relative)
            diffs.append(''.join(difflib.unified_diff(before.decode('utf-8').splitlines(True),
                        after.decode('utf-8').splitlines(True), fromfile='a/'+relative, tofile='b/'+relative)))
    entry_file = session/'changed.entries'
    selected = set(entry_file.read_text(encoding='utf-8').splitlines()) if entry_file.exists() else set()
    selected |= required
    report = {'kind':kind, 'status':'patched' if changed else 'already-patched',
              'changed_files':changed, 'required_entries':sorted(required),
              'changed_entries':sorted(selected), 'details':details,
              'input_policy':'current decoded input; no old DEX replacement',
              'build_and_signing':'unchanged upstream finalizer; no signing done by this patcher'}
    for path, after in edits.items():
        if path.relative_to(decoded).as_posix() in changed:
            path.write_bytes(after)
    session.mkdir(parents=True, exist_ok=True)
    entry_file.write_text('\n'.join(sorted(selected))+'\n', encoding='utf-8', newline='\n')
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(report, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    record.with_suffix('.patch').write_text(''.join(diffs), encoding='utf-8', newline='\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind', choices=['securitycenter','miui-services'], required=True)
    parser.add_argument('--decoded', type=Path, required=True)
    parser.add_argument('--session', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    parser.add_argument('--require-gamebooster-brightness', action='store_true')
    args = parser.parse_args()
    try:
        result = patch(args.kind, args.decoded, args.session, args.record,
                       require_gamebooster_brightness=args.require_gamebooster_brightness)
    except (OSError, ValueError, ET.ParseError) as error:
        parser.exit(2, f'Scheduler archive patch failed: {error}\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
