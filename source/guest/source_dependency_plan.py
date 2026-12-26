#!/usr/bin/env python3
"""Read-only current-framework source inventory; development report, not runtime.

This invokes only camera material selection and stock KO evidence lookup. It
does not build, patch, copy ROM trees, decode APKs, or inspect IMG outputs.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import sys


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


class Inventory:
    def __init__(self, base, donor):
        self.roots = {'base': base.resolve(), 'donor': donor.resolve()}
        self.entries = {}
        self.active = []
        self.source_lookups = []

    def capture(self, path, reason, role='source'):
        path = Path(os.path.abspath(path))
        label = next((name for name, root in self.roots.items()
                      if path.is_relative_to(root)), None)
        if label is None:
            return
        root = self.roots[label]
        for parent in reversed(path.parents):
            if parent == root or not parent.is_relative_to(root):
                continue
            if parent.is_symlink():
                self.capture_one(label, parent, reason, 'link-parent')
        if path.is_symlink() or path.is_file():
            self.capture_one(label, path, reason, role)

    def capture_one(self, label, path, reason, role):
        key = label + '/' + path.relative_to(self.roots[label]).as_posix()
        entry = self.entries.setdefault(key, {'input': label,
            'relative': path.relative_to(self.roots[label]).as_posix(),
            'kind': 'symlink' if path.is_symlink() else 'regular',
            'bytes': path.lstat().st_size, 'reasons': [], 'roles': []})
        if path.is_symlink():
            entry['target'] = os.readlink(path)
        if reason not in entry['reasons']:
            entry['reasons'].append(reason)
        if role not in entry['roles']:
            entry['roles'].append(role)

    @contextmanager
    def observed_opens(self):
        # Original Rom.resolve_link opens each resolved native/Cygwin link
        # member. Capturing those opens preserves its exact decision logic.
        original = Path.open
        def observed(path, *args, **kwargs):
            mode = args[0] if args else kwargs.get('mode', 'r')
            if self.active and mode in ('r', 'rb'):
                self.capture(path, self.active[-1], 'resolved-source-or-marker')
            return original(path, *args, **kwargs)
        Path.open = observed
        try:
            yield
        finally:
            Path.open = original


def omission(row, target, native_destinations, device_path):
    """Mirror only Builder.materials' selection gates; never build payloads."""
    rel = row['destination']
    if rel in native_destinations:
        return 'generated earlier from current native sources'
    if not rel.startswith('system/'):
        return 'installer handles scripts, props, policy'
    if rel.startswith(('system/vendor/', 'system/odm/')):
        return 'hardware adapters source selected stock explicitly'
    if 'dolby_vision.cfg' in rel:
        return 'current profile/include generator'
    if rel == 'system/system_ext/lib64/liboplushwui_jni.so':
        return 'no supported C17 UniRender ABI/consumer'
    if rel == 'system/lib64/libocg.so':
        return 'retired'
    if rel.startswith(('system/lib/', 'system/system_ext/lib/')):
        return 'ARM64 camera payload'
    if rel == 'system/framework/oplus-fwk.jar':
        return 'independent system_ext JAR'
    if rel.endswith('.xml'):
        return 'bounded XML rebuilt from compatible input'
    if row['source_kind'] in ('donor', 'fallback') and target.find(device_path(rel)):
        return 'existing target generic library preserved'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('port', 'base', 'donor', 'out'):
        parser.add_argument('--' + flag, required=True, type=Path)
    args = parser.parse_args()
    args.port, args.base, args.donor = [p.resolve(strict=True)
                                      for p in (args.port, args.base, args.donor)]
    args.out = args.out.absolute()
    if any(args.out.is_relative_to(source) for source in
           (args.port, args.base, args.donor)):
        raise ValueError('Report must remain outside ROM and framework inputs')
    engine = args.port / 'devices/oneplus13/camera_c17/engine'
    sys.path.insert(0, str(engine))
    core = module('core', engine / 'core.py')
    inventory = Inventory(args.base, args.donor)
    original_rom = core.Rom

    class ObservedRom(original_rom):
        def find(self, rel):
            reason = 'camera Rom.find: ' + rel
            parts = core.safe_rel(rel).split('/')
            partition, rest = parts[0], '/'.join(parts[1:])
            candidates = [self.root / rel, self.root / partition / partition / rest]
            if partition != 'system':
                candidates += [self.root / 'system' / rel,
                               self.root / 'system/system' / rel]
            # Preserve every existing location considered by the original
            # duplicate-original check, not just its returned resolved member.
            present = []
            for candidate in candidates:
                if candidate.is_file():
                    inventory.capture(candidate, reason, 'lookup-candidate')
                    present.append(str(candidate))
            inventory.active.append(reason)
            try:
                result = super().find(rel)
                inventory.source_lookups.append({'root': str(self.root),
                    'requested': rel, 'present_candidates': present,
                    'selected': str(result) if result else None})
                return result
            finally:
                inventory.active.pop()

    core.Rom = ObservedRom
    # Material resolution retains TARGET_NATIVE branches, but the separate
    # patch-site audit loop is unrelated to the source-import question.
    native_audits_skipped = list(core.NATIVE)
    core.NATIVE = {}
    inputs = core.Inputs(os4=str(args.donor), donor=str(args.base),
        base=str(args.port / 'devices/oneplus13/camera_c17/sources/compat-materials.zip'))
    with inventory.observed_opens():
        plan = core.plan(inputs)
        target = ObservedRom(args.donor)
        generated_native = {'system/bin/cameraserver', 'system/lib64/libcamera_hyp.so',
            'system/lib64/libsatbridge.so', 'system/lib64/libop13tag.so',
            'system/lib64/libandroid.so', 'system/lib64/libnativewindow.so',
            'system/lib64/libstagefright_bufferqueue_helper.so'}
        camera_rows = []
        for row in plan['files']:
            camera_rows.append(dict(row,
                builder_omission=omission(row, target, generated_native, core.device_path)))

    for rel in ('system/system/etc/init/hw/init.usb.configfs.rc',):
        inventory.capture(args.base / rel, 'USB original independent action recovery')
    inventory.capture(args.base /
        'my_product/etc/fusionlight_profile/fusionlight_Main_1_3.json',
        'display runtime current factory Fusion profile')
    for rel in ('my_product/etc/dolby_vision.cfg',):
        stock = ObservedRom(args.base)
        with inventory.observed_opens():
            stock.find(rel)
    # All original property locations are retained, including optional absent
    # ones. Tango reads base vendor/odm only; those are complete final targets.
    static_sources = []
    for part in ('system', 'system_ext', 'product', 'vendor', 'odm',
                 'my_product', 'my_manifest'):
        for name in ('build.prop', 'etc/build.prop'):
            static_sources.append(part + '/' + name)

    native_runtime = args.port / 'devices/oneplus13/native_runtime'
    sys.path.insert(0, str(native_runtime))
    preflight = module('guest_source_ko_preflight', native_runtime / 'preflight.py')
    contract = json.loads((native_runtime / 'config/abi_contract.json').read_text())
    try:
        kernel = preflight.kernel_evidence(args.base, contract, '')
        if kernel:
            for row in kernel.get('stock', []):
                inventory.capture(args.base / row['path'],
                    'original kernel_evidence selected stock KO')
    except (OSError, ValueError) as exc:
        kernel = {'error': str(exc), 'verified': False}

    my_stock_rows = [r for r in camera_rows
        if any(p.startswith('my_stock/') for p in r.get('source_candidates', []))]
    my_stock_reads = [entry for entry in inventory.entries.values()
        if entry['input'] == 'base' and entry['relative'].startswith('my_stock/')]
    # Inventory all entries that influence the unmodified material planner,
    # even where Builder later omits a row. This preserves planner diagnostics.
    complete_base = ('vendor', 'odm')
    recursive_extra = ('my_product/vendor/etc', 'my_product/etc/camera')
    recursive_stats = []
    for rel in recursive_extra:
        path = args.base / rel
        members = []
        if path.is_dir():
            for directory, dirs, files in os.walk(path, followlinks=False):
                dirs[:] = [name for name in dirs
                    if not (Path(directory) / name).is_symlink()]
                for name in files:
                    item = Path(directory) / name
                    if item.is_file() or item.is_symlink():
                        members.append(item)
        recursive_stats.append({'relative': rel, 'present': path.is_dir(),
            'file_entries': len(members),
            'logical_bytes': sum(item.lstat().st_size for item in members),
            'symlink_entries': sum(item.is_symlink() for item in members)})
    profile = next((args.base / name for name in ('DNA_config', 'config')
                    if (args.base / name).is_dir()), None)
    metadata_stats = {'profile': profile.name if profile else None,
                      'file_entries': 0, 'logical_bytes': 0}
    if profile:
        for directory, _, files in os.walk(profile, followlinks=False):
            for name in files:
                path = Path(directory) / name
                metadata_stats['file_entries'] += 1
                metadata_stats['logical_bytes'] += path.lstat().st_size
    exact_base = [entry for entry in inventory.entries.values()
        if entry['input'] == 'base'
        and entry['relative'].split('/')[0] not in complete_base
        and not any(entry['relative'] == prefix
            or entry['relative'].startswith(prefix + '/') for prefix in recursive_extra)]
    exact_base.sort(key=lambda e: e['relative'])
    totals = Counter()
    for entry in exact_base:
        totals[entry['relative'].split('/')[0]] += entry['bytes']
    result = {'schema': 1, 'scope': 'read-only current source selection',
        'framework': str(args.port), 'base': str(args.base), 'donor': str(args.donor),
        'no_apk_decode': True, 'no_patch_or_build': True,
        'no_input_copy_or_mutation': True, 'no_hash_or_img_readback': True,
        'native_patch_site_audits_skipped': native_audits_skipped,
        'camera_material_rows': camera_rows,
        'camera_source_kind_counts': dict(Counter(r['source_kind'] for r in camera_rows)),
        'my_stock': {'candidate_rows': my_stock_rows, 'actual_source_reads': my_stock_reads,
            'all_candidate_rows_fixed_nonhardware': all(r['policy'] == 'fixed'
                and not r['destination'].startswith(('system/vendor/', 'system/odm/'))
                for r in my_stock_rows),
            'selection_precedes_rom_fallback': True},
        'kernel_evidence': kernel,
        'base_extra_selection': {'complete_targets': list(complete_base),
            'recursive_source_subtrees': list(recursive_extra),
            'recursive_source_stats': recursive_stats,
            'exact_entries': exact_base, 'exact_entry_bytes_by_partition': dict(totals),
            'exact_entry_bytes': sum(e['bytes'] for e in exact_base),
            'properties_requested_by_original_plan': static_sources,
            'required_partition_root_directories': ['system', 'system_ext', 'product',
                                                   'vendor', 'odm', 'my_product'],
            'metadata': 'retain selected DNA_config/config complete and unedited',
            'metadata_stats': metadata_stats,
            'donor_selection': 'keep original full partition inputs in this audit'},
        'source_entries': sorted(inventory.entries.values(),
                                  key=lambda e: (e['input'], e['relative'])),
        'source_lookups': inventory.source_lookups,
        'donor_camera_files': plan['donor_camera_files'],
        'limitations': ['No complete real-ROM build was performed.',
            'Future framework/rule changes require recomputing the import inventory.',
            'The current runtime importer still validates partition roots and metadata.',
            'Existing candidate locations and link targets must remain in the archive.',
            'Camera material planner diagnostics are preserved conservatively, including omitted rows.']}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'report': str(args.out), 'camera_rows': len(camera_rows),
        'my_stock_candidate_rows': len(my_stock_rows),
        'my_stock_actual_reads': len(my_stock_reads),
        'base_exact_entries': len(exact_base),
        'base_exact_bytes': result['base_extra_selection']['exact_entry_bytes'],
        'base_bytes_by_partition': dict(totals), 'kernel_evidence': kernel},
        ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
