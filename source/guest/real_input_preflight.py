#!/usr/bin/env python3
"""Read-only input/layout preflight for the current appliance framework.

Development evidence only: no APK decode, patch, ROM copy, input metadata
mutation, image build, image readback, or content digests are performed.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import sys


HERE = Path(__file__).resolve().parent


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


def literals(path, names):
    values = {}
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in names:
                    values[target.id] = ast.literal_eval(node.value)
    return values


def link_target(path):
    """Recognize only native links or the exact marker restored by guest."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return {'kind': 'native-symlink', 'target': os.readlink(path)}
    if not stat.S_ISREG(info.st_mode) or not 10 <= info.st_size <= 65548:
        return None
    with path.open('rb') as source:
        if source.read(10) != b'!<symlink>':
            return None
        raw = source.read(65538)
    if len(raw) > 65536 or not raw.startswith(b'\xff\xfe'):
        raise ValueError('Unsupported Cygwin symlink marker: ' + str(path))
    target = raw[2:].decode('utf-16-le').rstrip('\0')
    if not target or '\0' in target:
        raise ValueError('Malformed Cygwin symlink marker: ' + str(path))
    return {'kind': 'cygwin-marker', 'target': target}


def evaluate_camera_selection(port: Path, base: Path, donor: Path) -> dict:
    """Evaluate camera material selection dynamically in read-only mode."""
    engine = port / 'devices/oneplus13/camera_c17/engine'
    inserted = str(engine) not in sys.path
    if inserted:
        sys.path.insert(0, str(engine))
    try:
        core = module('op13_preflight_camera_core', engine / 'core.py')
        original_rom = core.Rom
        original_native = core.NATIVE
        my_stock_reads: set[str] = set()

        class ObservedRom(original_rom):
            def find(self, rel):
                parts = core.safe_rel(rel).split('/')
                partition, rest = parts[0], '/'.join(parts[1:])
                candidates = [self.root / rel, self.root / partition / partition / rest]
                if partition != 'system':
                    candidates += [self.root / 'system' / rel,
                                   self.root / 'system/system' / rel]
                if self.root == base:
                    for candidate in candidates:
                        if (candidate.is_file() or candidate.is_symlink()) and (
                                candidate.relative_to(base).parts[0] == 'my_stock'):
                            my_stock_reads.add(candidate.relative_to(base).as_posix())
                result = super().find(rel)
                if result is not None and self.root == base and result.is_relative_to(base):
                    if result.relative_to(base).parts[0] == 'my_stock':
                        my_stock_reads.add(result.relative_to(base).as_posix())
                return result

        core.Rom = ObservedRom
        core.NATIVE = {}
        try:
            inputs = core.Inputs(
                os4=str(donor),
                donor=str(base),
                base=str(port / 'devices/oneplus13/camera_c17/sources/compat-materials.zip'),
            )
            plan = core.plan(inputs)
        finally:
            core.Rom = original_rom
            core.NATIVE = original_native
    finally:
        if inserted and sys.path and sys.path[0] == str(engine):
            sys.path.pop(0)
    camera_rows = plan['files']
    my_stock_rows = [row for row in camera_rows
                     if any(cand.startswith('my_stock/') for cand in row.get('source_candidates', []))]
    missing_native = [row['destination'] for row in camera_rows
                      if row.get('source_kind') == 'native-rebuild'
                      and not row.get('destination', '').endswith(('libsatbridge.so', 'libocg.so'))
                      and not row.get('source')]
    return {
        'camera_material_rows': camera_rows,
        'my_stock_actual_source_reads': sorted(my_stock_reads),
        'my_stock_candidate_rows': my_stock_rows,
        'missing_native_sources': missing_native,
    }


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n',
                    encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('port', 'base', 'donor', 'out', 'job-out'):
        parser.add_argument('--' + flag, required=True, type=Path)
    parser.add_argument('--kernel-release', required=True)
    parser.add_argument('--job-id', default='op13-real-20261115-01')
    parser.add_argument('--selection', type=Path,
                        default=HERE.parent / 'reports/guest-source-selection-current.json')
    args = parser.parse_args()
    args.port, args.base, args.donor = [path.resolve(strict=True)
                                      for path in (args.port, args.base, args.donor)]
    for output in (args.out.absolute(), args.job_out.absolute()):
        if any(output.is_relative_to(root) or root.is_relative_to(output)
               for root in (args.port, args.base, args.donor, HERE)):
            raise ValueError('Preflight output overlaps read-only input: ' + str(output))
        if (output.is_relative_to(HERE.parent)
                and not output.parent.resolve(strict=False).is_relative_to(HERE.parent / 'reports')):
            raise ValueError('Preflight output must remain in the isolated reports directory')
        if not output.name.startswith('guest-') or output.is_symlink():
            raise ValueError('Unsafe preflight report target: ' + str(output))
    guest = module('op13_readonly_guest_preflight', HERE / 'guest.py')
    if not guest.SAFE_ID.fullmatch(args.job_id):
        raise ValueError('job_id must satisfy the appliance ASCII identifier contract')
    device = args.port / 'devices/oneplus13'
    entry = literals(device / 'entry.py', {'PHASE_ORDER', 'GROUPS', 'LOG_EXPERIMENTS'})
    phases, groups = list(entry['PHASE_ORDER']), entry['GROUPS']
    errors, checks, notices = [], [], []

    def check(name, condition, **evidence):
        row = {'check': name, 'passed': bool(condition), **evidence}
        checks.append(row)
        if not condition:
            errors.append(row)
        return condition

    check('full-current-phase-order', len(phases) == 20 and len(set(phases)) == 20
          and phases[-1] == 'policy' and phases.index('usb') > phases.index('log-repairs'),
          phases=phases)
    for phase, modules in groups.items():
        missing = [name for name in modules if not (args.port / name / 'apply.sh').is_file()]
        check('module-entrypoints:' + phase, not missing, modules=modules, missing=missing)
    contract_path = device / 'native_runtime/config/abi_contract.json'
    contract = json.loads(contract_path.read_text(encoding='utf-8'))
    verified_release = contract.get('verified_release')
    if verified_release is None:
        millet_modinfo = contract.get('payloads', {}).get('millet', {}).get('modinfo', [])
        verified_release = next((item.partition('=')[2].split()[0]
                                 for item in millet_modinfo if item.startswith('vermagic=')), None)
    check('recorded-kernel-contract', args.kernel_release == verified_release,
          release=args.kernel_release, abi_contract=str(contract_path),
          evidence_kind='explicit_current_release; previously verified original kernel',
          runtime_retest_performed=False, stock_crc_reinspection_performed=False)
    profile_rows, metadata_rows = [], []
    all_source_roots = {'base': args.base, 'donor': args.donor}
    for label, required in guest.REQUIRED_INPUTS.items():
        root = all_source_roots[label]
        check('plain-input-root:' + label,
              not any(path.is_symlink() for path in (root, *root.parents)))
        profile, templates = guest.Worker.source_profile(None, root)
        profile_rows.append({'input': label, 'root': str(root), 'profile': profile.name,
                             'required': list(required),
                             'present_optional': [part for part in guest.OPTIONAL_INPUTS[label]
                                                  if (root / part).is_dir()]})
        for part in required:
            tree = root / part
            check('partition-root:' + label + '/' + part,
                  tree.is_dir() and not tree.is_symlink())
            paths = {kind: profile / template.format(part=part)
                     for kind, template in templates.items()}
            for kind in ('file_contexts', 'fs_config'):
                path = paths[kind]
                check('metadata:' + label + '/' + part + ':' + kind,
                      path.is_file() and not path.is_symlink(), path=str(path))
            if not paths['fs_config'].is_file():
                continue
            values, parents, malformed, other_prefixes, conflicts = {}, set(), [], [], []
            for number, line in enumerate(paths['fs_config'].read_text(encoding='utf-8').splitlines(), 1):
                fields = line.split()
                if not fields or fields[0].startswith('#'):
                    continue
                if len(fields) < 4:
                    malformed.append(number)
                    continue
                key = fields[0].rstrip('/')
                if key == '':
                    continue  # DNA global "/" entry; original packer also ignores it.
                if key == part:
                    relative = ''
                elif key.startswith(part + '/'):
                    relative = key[len(part) + 1:]
                else:
                    other_prefixes.append({'line': number, 'path': key})
                    continue
                rel = PurePosixPath(relative)
                if rel.is_absolute() or '..' in rel.parts:
                    malformed.append(number)
                    continue
                try:
                    caps = next((int(value.partition('=')[2], 0) for value in fields[4:]
                                 if value.startswith('capabilities=')), 0)
                    identity = (int(fields[1]), int(fields[2]), int(fields[3], 8), caps)
                except ValueError:
                    malformed.append(number)
                    continue
                if relative in values and values[relative] != identity:
                    conflicts.append(relative)
                values[relative] = identity
                parents.update(PurePosixPath(*rel.parts[:index]).as_posix()
                               for index in range(1, len(rel.parts)))
            traversals = []
            for relative in sorted(parents):
                marker = link_target(tree / relative)
                if marker is not None:
                    traversals.append({'path': relative, **marker})
            row = {'input': label, 'partition': part, 'profile': profile.name,
                   'fsconfig_entries': len(values), 'root_metadata_present': '' in values,
                   'distinct_metadata_parents_examined': len(parents),
                   'malformed_lines': malformed, 'unexpected_prefixes': other_prefixes,
                   'conflicting_entries': conflicts, 'metadata_symlink_traversals': traversals}
            metadata_rows.append(row)
            check('source-fsconfig:' + label + '/' + part,
                  '' in values and not malformed and not other_prefixes and not conflicts,
                  entries=len(values), malformed_lines=malformed,
                  unexpected_prefixes=other_prefixes, conflicting_entries=conflicts)
            # Only project-mapped trees receive pre-overlay chmod/chown.
            if (label, part) in guest.PROJECT_MAP.values():
                check('restored-link-parent-safety:' + label + '/' + part,
                      not traversals, traversals=traversals)
            if (label == 'base' and part in ('vendor', 'odm')) or (
                    label == 'donor' and part in ('system', 'system_ext', 'product')):
                options = paths['fs_options']
                contents = options.read_text(encoding='utf-8') if options.is_file() else ''
                uuids = re.findall(r'Filesystem UUID:\s*([0-9a-fA-F-]{36})', contents)
                valid = len(uuids) == 1 and bool(re.fullmatch(
                    r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', uuids[0]))
                check('original-final-uuid:' + label + '/' + part,
                      valid and not options.is_symlink(), path=str(options), uuids=uuids)
    identity = next((args.base / rel for rel in ('odm/build.prop', 'odm/etc/build.prop')
                     if (args.base / rel).is_file()), None)
    check('selected-base-identity', identity is not None and link_target(identity) is None,
          source=str(identity) if identity is not None else None)
    donor_properties = [args.donor / path for path in ('odm/etc/build.prop', 'odm/build.prop',
                         'product/etc/build.prop', 'product/build.prop', 'system/system/build.prop')]
    codes = []
    for path in donor_properties:
        if not path.is_file() or link_target(path) is not None:
            continue
        props = dict(line.split('=', 1) for line in path.read_text(encoding='utf-8').splitlines()
                     if '=' in line and not line.lstrip().startswith('#'))
        for key in ('ro.product.odm.device', 'ro.product.vendor.device',
                    'ro.product.product.device', 'ro.product.device', 'ro.build.product'):
            code = props.get(key, '').strip()
            if code:
                codes.append({'source': str(path), 'key': key, 'device': code})
                break
    feature = args.donor / 'product/etc/device_features' / (codes[0]['device'] + '.xml') if codes else None
    check('current-xiaomi-device-feature', feature is not None and feature.is_file()
          and link_target(feature) is None, candidates=codes,
          feature_file=str(feature) if feature else None)
    compiler_rows = []
    for relative in ('bin/secilc', 'bin/bootstrap/linker64', 'lib64/bootstrap/libc.so',
                     'lib64/bootstrap/libdl.so', 'lib64/bootstrap/libm.so'):
        path = args.donor / 'system/system' / relative
        header = b''
        if path.is_file() and link_target(path) is None:
            with path.open('rb') as source:
                header = source.read(20)
        valid = len(header) == 20 and header[:6] == b'\x7fELF\x02\x01' and struct.unpack_from('<H', header, 18)[0] == 183
        check('selected-xiaomi-policy-runtime:' + relative, valid, path=str(path))
        compiler_rows.append({'relative': relative, 'source': str(path), 'aarch64_elf': valid,
                              'bytes': path.stat().st_size if path.is_file() else None})
    experiments = json.loads((device / 'config/log_repairs.json').read_text(encoding='utf-8'))['enabled_experiments']
    check('current-log-experiments', isinstance(experiments, list)
          and len(experiments) == len(set(experiments))
          and not set(experiments) - set(entry['LOG_EXPERIMENTS']), experiments=experiments)
    assets = ['camera_c17/sources/compat-materials.zip', 'sources/rules/camera.rule',
              'sources/rules/companion-without-ksu.rule', 'sources/policy/c16-hyperos4',
              'sources/policy/dna-origin', 'sources/account', 'sources/display_fusion',
              'policy_tools', 'scheduler_native/sources/FrameworksUtilsSysService.apk']
    for relative in assets:
        path = device / relative
        check('embedded-required-source:' + relative, path.exists() and not path.is_symlink(),
              source=str(path))
    dolby = json.loads((device / 'config/dolby_native.json').read_text(encoding='utf-8'))
    for key in ('payload_zip', 'manager_apk'):
        path = (device / 'config' / dolby[key]).resolve()
        check('fixed-dolby:' + key, path.is_relative_to(args.port) and path.is_file(), source=str(path))
    wallet_root = args.port / 'features/cos_wallet_native'
    wallet = json.loads((wallet_root / 'config/wallet_native.json').read_text(encoding='utf-8'))
    wallet_sources = [wallet_root / wallet['reusable_wallet_apk'],
                      wallet_root / wallet['reusable_framework']['source']]
    wallet_sources += [wallet_root / wallet['prepared_root'] / item['source']
                       for item in wallet['prepared_apps']]
    check('fixed-wallet-sources', all(path.exists() and not path.is_symlink()
                                    for path in wallet_sources), sources=list(map(str, wallet_sources)))
    dlkm = args.base / 'vendor/lib/modules'
    notices.append({'kind': 'stock-modules-layout', 'path': str(dlkm),
                    'link': link_target(dlkm),
                    'vendor_dlkm_imported': (args.base / 'vendor_dlkm').is_dir(),
                    'selection': 'Use the already verified explicit kernel release in the job; no stock-KO inference needed.'})
    selection_path = args.selection.absolute()
    same_inputs = False
    if selection_path.is_file() and not selection_path.is_symlink():
        selection = json.loads(selection_path.read_text(encoding='utf-8'))
        same_inputs = all(
            Path(selection[key]).resolve(strict=False) == Path(str(value)).resolve(strict=False)
            for key, value in (('framework', args.port), ('base', args.base), ('donor', args.donor))
        )
    if same_inputs:
        evaluation_mode = 'reused'
        selection_evidence = str(selection_path)
        camera_rows = selection['camera_material_rows']
        my_stock_actual_reads = len(selection['my_stock']['actual_source_reads'])
        my_stock_candidate_rows = len(selection['my_stock']['candidate_rows'])
        missing_native = [row['destination'] for row in camera_rows
                          if row.get('source_kind') == 'native-rebuild'
                          and not row.get('destination', '').endswith(('libsatbridge.so', 'libocg.so'))
                          and row.get('state') == '缺少关键 OS4 原件']
    else:
        evaluated = evaluate_camera_selection(args.port, args.base, args.donor)
        evaluation_mode = 'dynamic'
        selection_evidence = (str(selection_path) if selection_path.is_file()
                              else str(args.port / 'devices/oneplus13/camera_c17/engine/core.py'))
        camera_rows = evaluated['camera_material_rows']
        my_stock_actual_reads = len(evaluated['my_stock_actual_source_reads'])
        my_stock_candidate_rows = len(evaluated['my_stock_candidate_rows'])
        missing_native = evaluated['missing_native_sources']
    camera_kinds = Counter(row['source_kind'] for row in camera_rows)
    source_selection = {'evidence': selection_evidence, 'evaluation_mode': evaluation_mode,
        'same_selected_inputs': same_inputs,
        'camera_material_rows': len(camera_rows),
        'camera_missing_rows': camera_kinds.get('missing', 0),
        'camera_missing_native_sources': missing_native,
        'my_stock_actual_source_reads': my_stock_actual_reads,
        'my_stock_fixed_candidate_rows': my_stock_candidate_rows,
        'startup_choice': 'Keep every current required partition complete; current my_stock may be omitted.',
        'static_exact_list_enabled_for_future_roms': False,
        'fallback': 'If dependency consumers or source selection are unknown, archive the complete affected source partitions before import.'}
    check('reused-camera-source-selection',
          not camera_kinds.get('missing', 0) and not missing_native,
          evidence=selection_evidence, evaluation_mode=evaluation_mode,
          same_selected_inputs=same_inputs, camera_rows=len(camera_rows),
          missing_rows=camera_kinds.get('missing', 0),
          missing_native_sources=missing_native)
    job = {'action': 'build', 'job_id': args.job_id, 'resume': False,
           'retain_work': False, 'kernel_release': args.kernel_release, 'transfers': {}}
    report = {'schema': 1, 'scope': 'read-only real input preflight; no real ROM patch or pack executed',
        'framework': str(args.port), 'base': str(args.base), 'donor': str(args.donor),
        'checks': checks, 'passed_checks': sum(row['passed'] for row in checks),
        'failed_checks': errors, 'ready_to_start_full_import': not errors,
        'profiles': profile_rows, 'source_metadata': metadata_rows,
        'selected_xiaomi_compiler': compiler_rows, 'notices': notices,
        'source_selection': source_selection, 'job': job,
        'job_template_path': str(args.job_out),
        'production_guest_files_changed': False, 'runtime_rebuilt': False,
        'sample_benchmark': {'evidence': str(HERE.parent / 'reports/guest-space-benchmark.json'),
            'scope': 'Synthetic phase bodies, real original assembly/EROFS pack on owned sample disks',
            'full_rom_patch_verified': False, 'real_rom_40gb_peak_verified': False},
        'no_input_copy_or_mutation': True, 'no_apk_decode_or_patch': True,
        'no_hash_or_img_readback': True, 'device_boot_verified': False,
        'limits': ['Current APK/native semantic patch support remains the responsibility of the real phase execution.',
                   'Parent traversal checks cover the fsconfig paths; this is not an audit of every file payload marker.',
                   'All twenty real phases, selected Xiaomi normal/debug policy compilation, and five real IMG outputs remain to be executed.']}
    write_json(args.out, report)
    write_json(args.job_out, job)
    print(json.dumps({'report': str(args.out), 'job_template': str(args.job_out),
        'ready_to_start_full_import': not errors, 'passed_checks': report['passed_checks'],
        'failed_checks': errors}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError) as error:
        print('Read-only guest preflight stopped: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
