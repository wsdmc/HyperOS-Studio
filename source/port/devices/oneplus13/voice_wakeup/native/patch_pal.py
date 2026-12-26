#!/usr/bin/env python3
"""Apply the portable PAL VOICE_UI start-error guard to this ROM's library.

Python API: analyse_and_patch(data: bytes) -> tuple[bytes, dict].
Complete recognized patches are byte-identical no-ops. Unsupported, ambiguous,
partially modified or unsafe ELF inputs raise ValueError without an output.

Requires Python >=3.10, capstone >=5 and pyelftools. No research files, prior ROM
binary, emulator, Android device, root manager or mount helper is required.
"""
from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path
import struct
import sys

# Permit both direct CLI use and importlib loading by a ROM module entry point.
MODULE_DIRECTORY = Path(__file__).resolve().parent
if str(MODULE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(MODULE_DIRECTORY))

from pal_elf import Image, require
from pal_emit import branch, check_tail_space, guard, tail_layout
from pal_semantic import START, derive

REVISION = 'pal-semantic-empty-restart-v1'


def normalize_recognized_input(image):
    """Tentative normalization is always followed by full semantic rederivation.

    A guard marker cannot make input trusted. The mapped RX tail, unique branch
    from immediately after the real mixer call, displaced instruction and
    complete regenerated result must all match the input exactly.
    """
    code = image.function(START)
    layout = tail_layout(image, code[0].address)
    extra = layout['mapped_extra']
    if extra == 0:
        return image.data, layout, None
    require(extra in (52, 56), 'RX tail is not a complete supported guard mapping')
    check_tail_space(image, layout, extra)
    caves = image.disasm(layout['va'], extra)
    final_branch = caves[-1]
    require(final_branch.mnemonic == 'b', 'mapped guard has no original continuation branch')
    resume = int(final_branch.operands[0].imm)
    hook = resume - 4
    require(any(i.address == hook for i in code), 'guard continuation is outside start')
    require(image.read(hook, 4) == branch(hook, layout['va']), 'guard has no complete hook')
    incoming = [i for i in code if i.mnemonic == 'b'
                and int(i.operands[0].imm) == layout['va']]
    require(len(incoming) == 1 and incoming[0].address == hook, 'guard has ambiguous hook branches')
    normalized = bytearray(image.data)
    hook_offset = image.offset(hook, 4)
    normalized[hook_offset:hook_offset + 4] = bytes(caves[-2].bytes)
    normalized[layout['offset']:layout['offset'] + extra] = bytes(extra)
    ph = layout['ph_sizes_offset']
    normalized[ph:ph + 16] = struct.pack('<QQ', layout['original_size'], layout['original_size'])
    return bytes(normalized), layout, {'hook': hook, 'guard_size': extra}


def source_evidence(image, evidence, changes):
    """Evidence is generated from the new input; it is never an acceptance gate."""
    ranges = {}

    def include(purpose, va, size):
        offset = image.offset(va, size)
        key = offset, size
        row = ranges.setdefault(key, {'purpose': [], 'offset': offset, 'va': va,
                                      'size': size, 'expected_hex': image.data[offset:offset + size].hex()})
        if purpose not in row['purpose']:
            row['purpose'].append(purpose)

    for name, function in image.used_functions.items():
        include(name, function['body_va'], function['size'])
        for va, size in function['thunks']:
            include(name + ' exported thunk', va, size)
    for helper in evidence['error_tail']['atomic_helpers']:
        include(helper['kind'], helper['va'], helper['size'])
    for helper in (evidence['mixer_helper']['manager_cleanup']['atomic_helpers']
                   + evidence['mixer_helper']['format_helpers']):
        include(helper['kind'], helper['va'], helper['size'])
    for table in evidence['cache_producer']['relative_switch_tables']:
        include('bounded relative switch table', table['table_va'], table['entries'] * table['entry_bytes'])
    for target, call in image.call_cache.items():
        if call['kind'] == 'plt':
            include('actual PLT: ' + call['name'], target, call['stub_size'])
            include('actual GOT: ' + call['name'], call['got'], 8)
    for change in changes:
        key = change['offset'], len(change['before'])
        ranges.setdefault(key, {'purpose': [change['purpose']], 'offset': change['offset'],
                                'size': len(change['before']), 'expected_hex': change['before'].hex()})
    return {'schema': 1, 'comparison': 'direct original-input bytes; generated evidence, no digest or old-ROM gate',
            'file_bytes': len(image.data), 'ranges': sorted(ranges.values(), key=lambda row: row['offset'])}


def _analyse(data):
    image = Image(data)
    original, initial_layout, recognized = normalize_recognized_input(image)
    source = Image(original) if recognized else image
    evidence = derive(source)
    layout = tail_layout(source, source.symbol(START)['st_value'])
    require(layout['mapped_extra'] == 0, 'unexpected preexisting RX extension')
    stub = guard(evidence, layout['va'])
    check_tail_space(source, layout, len(stub))
    cave_offset = layout['offset']
    require(original[cave_offset:cave_offset + len(stub)] == bytes(len(stub)),
            'RX guard space is nonzero or partially patched')
    hook, resume = evidence['submit']['hook'], evidence['submit']['resume']
    hook_offset = source.offset(hook, 4)
    replacement = branch(hook, layout['va'])
    ph = layout['ph_sizes_offset']
    changes = [
        {'purpose': 'VOICE_UI post-call error guard', 'offset': hook_offset, 'va': hook,
         'before': original[hook_offset:hook_offset + 4], 'after': replacement},
        {'purpose': 'empty-cache EINVAL exception and exact error propagation',
         'offset': cave_offset, 'va': layout['va'], 'before': bytes(len(stub)), 'after': stub},
        {'purpose': 'file-backed read/execute-only guard mapping', 'offset': ph,
         'before': struct.pack('<QQ', layout['original_size'], layout['original_size']),
         'after': struct.pack('<QQ', layout['original_size'] + len(stub), layout['original_size'] + len(stub))},
    ]
    result = bytearray(original)
    for change in changes:
        offset = change['offset']
        require(original[offset:offset + len(change['before'])] == change['before'],
                'source changed during patch planning')
        result[offset:offset + len(change['after'])] = change['after']
    result = bytes(result)
    require(len(result) == len(data), 'guard changed the ELF file length')
    if recognized:
        require(recognized['hook'] == hook and recognized['guard_size'] == len(stub),
                'existing guard no longer matches inferred semantics')
        require(result == data, 'partial, foreign or tampered guard fails full regeneration comparison')
    manifest = {
        'schema': 1, 'revision': REVISION,
        'state': 'already_patched' if recognized else 'applied',
        'file_bytes': len(data), 'guard_bytes': len(stub),
        'changed_bytes_from_input': sum(a != b for a, b in zip(data, result)),
        'changed_bytes_from_original': sum(a != b for a, b in zip(original, result)),
        'error_policy': 'Preserve success/other streams. VOICE_UI: exact -22 with null cached payload and full uint64 size zero resumes; every other nonzero result returns unchanged, unvotes sleep, retains payload and PCM/mmap ownership.',
        'location_evidence': evidence, 'rx_tail': layout,
        'functions': list(source.used_functions.values()),
        'call_resolution': [source.used_calls[k] for k in sorted(source.used_calls)],
        'changes': [{key: value.hex() if isinstance(value, bytes) else value
                     for key, value in row.items()} for row in changes],
        'runtime_source_contract': source_evidence(source, evidence, changes),
        'dependencies': ['patch_pal.py', 'pal_elf.py', 'pal_flow.py', 'pal_semantic.py', 'pal_emit.py',
                         'Python >=3.10', 'capstone >=5', 'pyelftools'],
        'limitations': [
            'Recompiled libraries are accepted only when all supported semantic and ownership proofs resolve uniquely.',
            'Public PAL VOICE_UI=17 and AAPCS64/libc++ ABI are semantic contracts; unknown ABI changes are not auto-guessed.',
            'Unsupported control flow, indirect cleanup, prologues, displacement or missing safe RX space raises ValueError.',
            'A complete generated guard is rederived and compared byte-for-byte for idempotence; no marker-only acceptance.',
            'Empty cache is not proof that the DSP has a model. No state-based model assumption is added.',
            'This module performs static analysis and construction only; it does not execute voice or regression tests.',
        ],
    }
    return result, manifest


def analyse_and_patch(data: bytes) -> tuple[bytes, dict]:
    if not isinstance(data, bytes):
        raise ValueError('PAL input must be bytes')
    try:
        return _analyse(data)
    except ValueError:
        raise
    except Exception as exc:
        # Malformed ELF/Capstone/pyelftools decoding failures have the API's
        # documented refusal type. No write has occurred in this bytes API.
        raise ValueError(f'PAL semantic analysis refused: {type(exc).__name__}: {exc}') from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--manifest', type=Path)
    args = parser.parse_args()
    source, target = args.input.resolve(), args.output.resolve()
    require(source != target, 'CLI input must not be overwritten; use the bytes API for a staged ROM mutation')
    manifest_path = (args.manifest or target.with_name(target.name + '.patch.json')).resolve()
    require(manifest_path not in (source, target), 'CLI manifest must differ from input and output')
    require(not target.exists() and not manifest_path.exists(), 'CLI output already exists')
    candidate, manifest = analyse_and_patch(source.read_bytes())
    manifest.update(input=str(source), output=str(target),
                    created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False) + '\n'
    created = []
    try:
        with target.open('xb') as stream:
            created.append(target)
            stream.write(candidate)
        with manifest_path.open('x', encoding='utf-8') as stream:
            created.append(manifest_path)
            stream.write(manifest_text)
    except OSError:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    print(json.dumps({key: manifest[key] for key in
                      ('state', 'file_bytes', 'guard_bytes', 'changed_bytes_from_original', 'output')}, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        print('REFUSED: ' + str(exc), file=sys.stderr)
        raise SystemExit(2)
