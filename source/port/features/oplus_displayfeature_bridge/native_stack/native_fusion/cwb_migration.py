"""Remove only the previous owned CWB backend before ColorOS native fusion.

Whole current-input seam validation precedes recovery. All addresses and gaps
are derived from the current ELF; expected original instructions belong to the
existing finite contract. Unsupported or partial old seams are rejected.
"""
from pathlib import Path
import importlib.util
import re
import struct


CWB_PREFIX = 'Lresearch/cwb/'
CWB_ATTACH = 'Lresearch/cwb/CwbSystemObserver;->attach(Landroid/content/Context;)Z'


def restore_sensor(raw, elf_module, tools, work):
    """Restore the entire validated old AIDL seam; do not erase other patches."""
    e = elf_module
    probe, observed = e.patch_sensor(raw, tools, work)
    image = e.ELF(raw)
    entry_data = observed['seam']
    start = int(entry_data['address'], 16)
    size = entry_data['size']
    rx, original_end, expected_start, limit = e.code_gap(e.Candidate(raw, 'sensor'), 16)
    e.require(start == expected_start, 'old CWB seam start disagrees with current code gap')
    sites_info = observed.get('sites') or {}
    e.require(len(sites_info) == 6, 'dynamic sensor seam sites missing from report')
    ordered_labels = ('init', 'poll', 'activate', 'batch', 'prepare', 'connect')
    states = []
    for label in ordered_labels:
        spec = sites_info[label]
        symbol = image.symbol(spec['symbol'])
        offset = image.offset(symbol['addr'] + spec['offset'], 4, True)
        original = bytes.fromhex(spec['original'])
        states.append(raw[offset:offset + 4] != original)
    e.require(not any(states) or all(states), 'partial previous CWB sites')
    report = {'backend': 'custom', 'next_backend': 'coloros-native', 'complete_old_seam_checked': True,
              'old_state': 'deployed' if all(states) else 'absent', 'windows': [], 'device_operations': False}
    if not any(states):
        e.require(raw != probe, 'unpatched sensor unexpectedly equal to generated old backend')
        report.update(status='already-restored', changed=False)
        return bytes(raw), report
    c = e.Candidate(raw, 'sensor')
    for label in ordered_labels:
        spec = sites_info[label]
        symbol = image.symbol(spec['symbol'])
        offset = image.offset(symbol['addr'] + spec['offset'], 4, True)
        original = bytes.fromhex(spec['original'])
        c.write(offset, raw[offset:offset + 4], original, 'Restore original ' + label + ' entry after complete owned seam validation', spec['symbol'])
    gap = rx['offset'] + start - rx['addr']
    c.write(gap, raw[gap:gap + size], bytes(size), 'Remove complete previous custom CWB executable seam')
    rx_sizes = image.phoff + rx['index'] * 56 + 32
    c.write(rx_sizes, raw[rx_sizes:rx_sizes + 16], struct.pack('<QQ', original_end - rx['addr'], original_end - rx['addr']),
            'Restore original RX filesz/memsz')
    bss = image.section('.bss')
    rw = [s for s in image.segments if s['type'] == 1 and s['flags'] == 6 and s['addr'] <= bss['addr']
          and s['addr'] + s['memsz'] >= bss['addr'] + bss['size']]
    e.require(len(rw) == 1, 'old CWB BSS segment is ambiguous')
    rw = rw[0]
    pos = image.phoff + rw['index'] * 56 + 40
    c.write(pos, raw[pos:pos + 8], struct.pack('<Q', bss['addr'] + bss['size'] - rw['addr']),
            'Restore original BSS memsz; no file-backed sensor state erased')
    restored, contract = c.finish()
    regenerated, _ = e.patch_sensor(restored, tools, work)
    # Legacy X8 dispatch is normalized by the owned backend checker.
    e.require(regenerated == probe, 'old CWB recovery does not round-trip to the fully validated seam')
    report.update(status='restored-original-sensor', changed=True, windows=contract['windows'],
                  unrelated_bytes_preserved=True, bti_pac_preserved=True,
                  legacy_dispatch_accepted=raw != probe, regeneration_matches_checked_backend=True)
    return restored, report


def transform_sensor_disabled(text, native):
    """Remove only the three exact instructions inserted at SensorService boot."""
    n = native
    def boot(body):
        rows = n.semantic_rows(body)
        calls = [row for row in rows if row[2].startswith('invoke-') and row[2].endswith(', ' + CWB_ATTACH)]
        if not calls:
            if CWB_PREFIX in body:
                raise RuntimeError('Unexpected old CWB reference in SensorService boot')
            return body
        attach = n.one(calls, 'previous CWB attach')
        normalized = re.sub(r'invoke-static/range \{([vp]\d+) \.\. \1\}', r'invoke-static {\1}', attach[2])
        if normalized != 'invoke-static {v0}, ' + CWB_ATTACH:
            raise RuntimeError('Unknown old CWB attach registers/opcode')
        anchor = n.one([row for row in rows if row[2] == 'invoke-virtual {v0}, Lcom/android/server/sensors/SensorServiceStub;->registerDeviceStateCallback()V'], 'sensor boot lifecycle')
        owned = [row for row in rows if anchor[1] <= row[0] <= attach[0]]
        wanted = ['invoke-virtual {p0}, Lcom/android/server/SystemService;->getContext()Landroid/content/Context;',
                  'move-result-object v0', normalized]
        actual = [re.sub(r'invoke-static/range \{([vp]\d+) \.\. \1\}', r'invoke-static {\1}', row[2]) for row in owned]
        if actual != wanted or any(row[2].startswith(':') for row in owned):
            raise RuntimeError('Changed/moved previous CWB lifecycle seam')
        # Delete only instruction spans; keep labels, debug records, comments and
        # all other original methods byte-for-byte.
        after = body
        for row in reversed(owned):
            after = after[:row[0]] + after[row[1]:]
        return after
    result = n.edit_method(text, 'onBootPhase(I)V', boot)
    if CWB_PREFIX in result:
        raise RuntimeError('Remaining CWB reference in SensorService class')
    return result


def plan_retire_helpers(session, effective_sensor, native):
    """Plan deletion of the exact owned research/cwb namespace after ref scan."""
    session = Path(session)
    root = session / 'decoded'
    sensor = native.class_file(root, 'com/android/server/sensors/SensorService.smali')
    removals, seen = [], set()
    for path in sorted(root.glob('smali*/**/*.smali')):
        if path.is_symlink():
            raise RuntimeError('Symlink in decoded helper retirement scan')
        text = effective_sensor if path == sensor else path.read_text(encoding='utf-8')
        descriptor = native.one(re.findall(r'(?m)^\.class[^\n]* (L[^;]+;)$', text), 'current class descriptor')
        if descriptor.startswith(CWB_PREFIX):
            rel = path.relative_to(root / path.relative_to(root).parts[0]).as_posix()
            if descriptor != 'L' + rel[:-6] + ';' or descriptor in seen:
                raise RuntimeError('Ambiguous previous owned CWB helper identity')
            seen.add(descriptor)
            removals.append((path, descriptor))
        elif CWB_PREFIX in text:
            raise RuntimeError('Remaining non-owned reference to retired CWB helper: ' + descriptor)
    return removals


def retire_helper_library(stage, elf_report, java_report):
    """Plan exact old self-owned SO removal only after both references are gone."""
    if elf_report.get('status') not in ('already-restored', 'restored-original-sensor'):
        raise ValueError('Old native CWB seam was not restored')
    if java_report.get('backend') != 'coloros-native' or not java_report.get('retired_helpers_checked'):
        raise ValueError('Old Java CWB helpers were not retired')
    relative = stage.system + '/lib64/libop13_cwb_runtime_v2.so'
    path = stage.target(relative)
    if relative in stage.files:
        raise ValueError('Previous CWB library is also staged for installation; two backend owners')
    if not path.exists():
        return {'target': relative, 'status': 'already-absent'}
    raw = path.read_bytes()
    spec = importlib.util.spec_from_file_location('display_cwb_retirement_elf',
        stage.port / 'features/oplus_displayfeature_bridge/native_stack/elf/patch.py')
    module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    image = module.ELF(raw)
    table = image.symbol_tables[image.section('.dynsym')['index']]
    exports = {'Java_research_cwb_CwbSystemObserver_nativeInit', 'op13_cwb_runtime_after_aidl_v3',
               'op13_cwb_runtime_control_aidl_v3'}
    if any(len([symbol for symbol in table if symbol['name'] == name and symbol['section']
                and symbol['info'] & 15 == 2]) != 1 for name in exports):
        raise ValueError('Previous self-owned CWB library identity changed; refusing removal')
    if relative not in stage.deletions:
        stage.deletions.append(relative)
        part = relative.split('/', 1)[0]
        for kind in ('contexts', 'fsconfig'):
            meta = stage.metadata_path(part, kind)
            lines = stage.metadata_pending.get(meta, stage.meta.read_lines(meta))
            stage.metadata_pending[meta] = stage.meta.remove_prefix(lines, kind, ('/' if kind == 'contexts' else '') + relative)
    return {'target': relative, 'status': 'staged-removal', 'device_operations': False}
