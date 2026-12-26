"""Sync selected guest08 source and accepted small evidence to this delivery.

No runtime, ROM input, work disk, executable or IMG is read or modified.
Every source and destination is checked before the first copy.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime
import json
import os
from pathlib import Path
from pathlib import PurePosixPath
import shutil
import stat

TASK = Path(os.path.abspath(Path(__file__).parent.parent))
DELIVERY = Path(os.path.abspath('E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop'))
SHARED = TASK.parent.parent / 'automation/OnePlus13-Port-Script'
BUILD = 'op13-rust-runtime-20261116-zstd-guest-08'
PREVIOUS_BUILD = 'op13-rust-runtime-20261116-zstd-guest-07'
LIMIT = 32 * 1024 * 1024
REPORT = TASK / 'reports/delivery-guest08-source-sync.json'
DELIVERED_REPORT = DELIVERY / 'evidence/reports/delivery-guest08-source-sync.json'
USB_REPAIR = TASK / 'validation/usb-configfs-repair-20261116'
RUNTIME_REPORTS = TASK / 'validation/runtime-usb-repair-20261116'
ALLOWED_TEXT = {'.py', '.ps1', '.rs', '.json', '.log', '.txt', '.md', '.diff', '.rc'}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def checked(path, boundary, *, existing=False):
    path, boundary = Path(os.path.abspath(path)), Path(os.path.abspath(boundary))
    require(path.is_relative_to(boundary), 'Path escaped selected boundary: ' + str(path))
    require(':' not in str(path)[len(path.drive):] and '\x00' not in str(path),
            'Not a regular filesystem path: ' + str(path))
    for parent in (path, *path.parents):
        if os.path.lexists(parent):
            info = parent.lstat()
            require(not stat.S_ISLNK(info.st_mode) and not (getattr(info, 'st_file_attributes', 0) & 0x400),
                    'Refusing a link or reparse path: ' + str(parent))
            if parent != path:
                require(stat.S_ISDIR(info.st_mode), 'A parent is not a directory: ' + str(parent))
    if existing:
        require(path.is_file(), 'Required selected source is missing: ' + str(path))
    return path


def source(path, boundary=TASK, *, image=False):
    path = checked(path, boundary, existing=True)
    require(path.suffix.lower() in ({'.png'} if image else ALLOWED_TEXT) or path.name == 'runtime-build-id',
            'Refusing a payload or unselected source type: ' + str(path))
    require(path.stat().st_size <= LIMIT, 'Selected evidence exceeds its size bound: ' + str(path))
    return path


def output(path, boundary):
    path = checked(path, boundary)
    require(path.suffix.lower() in ALLOWED_TEXT | {'.png'} or path.name == 'runtime-build-id',
            'Output is not a selected source/evidence type: ' + str(path))
    if os.path.lexists(path):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                'Destination is not a singly owned regular file: ' + str(path))
    return path


def identity(path):
    info = path.stat()
    return {name: getattr(info, name) for name in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns')}


def document(path):
    return json.loads(source(path).read_text(encoding='utf-8-sig'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    require(DELIVERY.is_dir(), 'Existing task delivery is required')
    package = document(TASK / 'reports/package-guest08-final05-result.json')
    allocation = document(TASK / 'reports/guest08-final05-package-cache-allocation.json')
    portable_path = source(allocation['portable_result'])
    portable = document(portable_path)
    require(package['runtime_build_id'] == portable['runtime_build_id'] == allocation['runtime_build_id'] == BUILD and
            type(package.get('exit_code')) is int and package['exit_code'] == 0 and
            package['host_bytes'] == 23395328 and package['package_bytes'] == portable['package_bytes'] ==
            allocation['package']['logical_bytes'] == 2528301751 and portable.get('success') is True and
            portable.get('empty_path') is True and portable.get('external_runtime_env') is False and
            portable.get('cache_reused_without_resource_rewrites') is True,
            'Guest08 package, portable and allocation evidence differ or did not pass')
    for name in ('whpx', 'tcg'):
        require(portable[name]['status'] == 'completed' and portable[name]['runtime_build_id'] == BUILD and
                portable[name]['cleanup']['status'] == 'removed', 'Actual guest diagnostic is incomplete: ' + name)
    require(all(row.get('passed') is True for row in portable['commands']), 'Portable command checks did not pass')
    runtime = document(RUNTIME_REPORTS / 'result.json')
    freeze = document(RUNTIME_REPORTS / 'source-freeze.json')
    final_source = document(RUNTIME_REPORTS / 'final-source-confirmation.json')
    require(runtime.get('exit_code') == 0 and runtime['runtime_build_id'] == BUILD and
            {row['name'] for row in runtime['fixtures']} == {'usb', 'dolby'} and
            all(row['exit_code'] == 0 for row in runtime['fixtures']) and
            freeze['guest_runtime_build_id'] == BUILD and freeze['selected_sources'] == 315 and
            freeze['shared_source_matches'] == 313 and
            set(freeze['private_source_differences']) == {'common/privacy_cloud_patch/verify_classes.py',
                                                        'common/fix_mtp/patch_usb_configfs.py'} and
            final_source.get('final_parser_equal') is True and final_source.get('final_destructive_writer_guard') is True and
            final_source['source_normalized_bytes'] == final_source['staged_bytes'] == 28215,
            'Guest08 runtime fixture or final source freeze did not pass')
    requirements = document(TASK / 'reports/final-rom-requirements.json')
    require(requirements['runtime_build_id'] == BUILD and requirements['host']['bytes'] == 23395328 and
            requirements['dolby']['runtime_build_id'] == PREVIOUS_BUILD and requirements['dolby']['code_version'] == '1.0.7',
            'Delivery target or actual Dolby provenance differs')
    preserved = []
    for relative in ('app/src/engine.rs', 'guest/guest.py', 'guest/pipeline_adapter.py', 'runtime-build/source_manifest.py'):
        origin, delivered = source(TASK / relative), source(DELIVERY / 'source' / relative, DELIVERY)
        require(origin.read_bytes().replace(b'\r\n', b'\n') == delivered.read_bytes().replace(b'\r\n', b'\n'),
                'Previously frozen source changed outside this sync: ' + relative)
        preserved.append({'path': 'source/' + relative, 'normalized_source_equal': True})
    verifier = source(DELIVERY / 'source/port/common/privacy_cloud_patch/verify_classes.py', DELIVERY)
    require(b"or (descriptor == 'F' and value == '0.0f')" in verifier.read_bytes(),
            'Delivered privacy positive-zero source difference was lost')
    preserved.append({'path': verifier.relative_to(DELIVERY).as_posix(), 'authorized_positive_zero_difference_retained': True})

    plan = []

    def add(origin, relative, boundary=TASK, *, image=False):
        parsed = PurePosixPath(relative)
        require(not parsed.is_absolute() and parsed.as_posix() == relative and '..' not in parsed.parts and
                '\\' not in relative and ':' not in relative and relative != '.', 'Unsafe delivery-relative path')
        require(relative in {'README.md', 'source/REBUILD.md'} or parsed.parts[0] in {'source', 'evidence', 'screenshots'},
                'This sync cannot modify delivery state or a payload')
        origin = source(origin, boundary, image=image)
        destination = output(DELIVERY / relative, DELIVERY)
        if origin.suffix == '.py':
            ast.parse(origin.read_text(encoding='utf-8-sig'), filename=str(origin))
        elif origin.suffix == '.json':
            json.loads(origin.read_text(encoding='utf-8-sig'))
        plan.append({'origin': origin, 'destination': destination, 'relative': relative, 'identity': identity(origin)})

    for name in ('dolby_migration.py', 'test_dolby_migration.py', 'runtime-build-id'):
        add(TASK / 'guest' / name, 'source/guest/' + name)
    require(source(TASK / 'guest/runtime-build-id').read_bytes() == (BUILD + '\n').encode('ascii'),
            'Guest08 immutable runtime marker differs')
    add(TASK / 'runtime-build/build_root.py', 'source/runtime-build/build_root.py')
    for name, size in (('patch_usb_configfs.py', 28215), ('test_patch_usb_configfs.py', 34818)):
        origin = source(USB_REPAIR / 'source/common/fix_mtp' / name)
        require(origin.stat().st_size == size, 'Isolated USB source size differs: ' + name)
        add(origin, 'source/port/common/fix_mtp/' + name)
    baseline = source(SHARED / 'common/fix_mtp/patch_usb_configfs.py', SHARED)
    require(baseline.stat().st_size == 24908, 'Historical USB fixture baseline drifted')
    add(baseline, 'source/runtime-repairs/usb-configfs-guest08/baseline_patch_usb_configfs.py', SHARED)
    for name in ('current-system.rc', 'current-vendor.rc', 'current-base.rc', 'current-root-rc.rc', 'current-importer.rc'):
        add(USB_REPAIR / 'fixtures' / name, 'source/runtime-repairs/usb-configfs-guest08/fixtures/' + name)
    add(USB_REPAIR / 'RESULTS.md', 'source/runtime-repairs/usb-configfs-guest08/RESULTS.md')
    for name in ('build-guest08-runtime.py', 'assemble-guest08-runtime.py', 'run-finalizer-final05.ps1',
                 'schedule-completed-shutdown.ps1', 'save-final-handoff.py',
                 'finalize-delivery.py', 'final-allocation.py', 'rom-progress.py',
                 'portable-cli-tests.ps1', 'seal-final-candidate.ps1', 'packed-gui-final.ps1', 'verify-final-runtime.py',
                 'start-real-rom-background.ps1', 'run-real-rom.ps1', 'refresh-delivery-guest08.py'):
        add(TASK / 'reports' / name, 'source/validation-tools/' + name)
    add(TASK / 'reports/final-rom-requirements.json', 'source/validation-tools/final-rom-requirements.json')
    for name in ('result.json', 'source-freeze.json', 'assembly.json', 'build-command.json', 'fixture-commands.json',
                 'usb-fixture-result.json', 'usb-fixture.log', 'dolby-fixture-result.json', 'dolby-fixture.log',
                 'mksquashfs.log', 'final-source-confirmation.json'):
        add(RUNTIME_REPORTS / name, 'evidence/validation/runtime-usb-repair-20261116/' + name)
    for name in ('RESULTS.md', 'changed-files.json', 'changes.diff', 'usb-fixture-local.json'):
        add(USB_REPAIR / name, 'evidence/validation/usb-configfs-repair-20261116/' + name)
    for name in ('cargo-tests-final05.log', 'cargo-tests-final05-exit.txt', 'cargo-build-final05.log',
                 'cargo-build-final05-exit.txt', 'package-guest08-final05-result.json',
                 'package-guest08-final05-result-stdout.log', 'package-guest08-final05-result-stderr.log',
                 'guest08-final05-package-cache-allocation.json', 'guest08-dolby-provenance-tests-windows.json',
                 'guest08-usb-resume-audit.md', 'final-rom-requirements.json', 'delivery-closeout-review.md',
                 'final-closeout-audit-20261116.md', 'guest07-historical-payload-relocation-20261116.json',
                 'delivery-guest08-preparation-review.md'):
        add(TASK / 'reports' / name, 'evidence/reports/' + name)
    for name in ('result.json', 'commands.json', 'inventory-stdout.log', 'cache-metadata.json'):
        add(portable_path.parent / name, 'evidence/portable/' + name)
    gui_path = TASK / 'validation/packed-gui-final-20261116-151019/result.json'
    gui = document(gui_path)
    require(gui.get('success') is True and type(gui.get('exit_code')) is int and gui['exit_code'] == 0 and
            gui.get('empty_path') is True and gui.get('external_runtime') is False and
            Path(os.path.abspath(gui['executable'])) == Path(os.path.abspath(package['output'])) and gui.get('frames'),
            'Actual guest08 packed GUI result differs or did not pass')
    add(gui_path, 'evidence/packed-gui/result.json')
    for index, frame in enumerate(gui['frames'], 1):
        png = source(frame['png'], gui_path.parent, image=True)
        metadata = source(frame['metadata'], gui_path.parent)
        values = document(metadata)
        require(png.stat().st_size > 0 and metadata == png.with_suffix('.json') and
                frame.get('glass') is True and values.get('glass') is True and values.get('state') == 'idle' and
                values.get('log_rows_received') == 0 and frame.get('size') == values.get('framebuffer_size') and
                frame.get('renderer') == values.get('renderer') and str(frame['renderer']).startswith('WGPU'),
                'Packed GUI framebuffer metadata differs')
        add(png, 'screenshots/final05-packed-' + str(index) + '.png', gui_path.parent, image=True)
        add(metadata, 'evidence/packed-gui/frame-' + str(index) + '.json', gui_path.parent)
    add(TASK / 'reports/delivery-README-template.md', 'README.md')
    add(TASK / 'reports/delivery-REBUILD.md', 'source/REBUILD.md')
    add(TASK / 'reports/delivery-usb-guest08-README.md', 'source/port/common/fix_mtp/README.md')

    generated = [output(REPORT, TASK / 'reports'), output(DELIVERED_REPORT, DELIVERY)]
    destinations = [row['destination'] for row in plan] + generated
    require(len(set(destinations)) == len(destinations), 'Selected destinations would overwrite each other')
    require(not set(destinations).intersection(row['origin'] for row in plan), 'Output would overwrite a selected input')
    require(all(not path.is_relative_to(other) for path in destinations for other in destinations if path != other),
            'A selected file would become another output parent')
    if args.check_only:
        print(json.dumps({'copy_plan_passed': True, 'files': len(plan), 'source_version': 'final05+guest08',
                          'logical_bytes': sum(row['identity']['st_size'] for row in plan), 'writes_performed': False}))
        return
    copied = []
    for row in plan:
        origin, destination = row['origin'], row['destination']
        require(identity(origin) == row['identity'], 'Selected source changed after preflight: ' + str(origin))
        output(destination, DELIVERY)
        destination.parent.mkdir(parents=True, exist_ok=True)
        same = destination.is_file() and origin.read_bytes() == destination.read_bytes()
        if not same:
            shutil.copy2(origin, destination)
            require(origin.read_bytes() == destination.read_bytes(), 'Small selected copy was incomplete: ' + str(destination))
        copied.append({'source': str(origin), 'destination': row['relative'], 'bytes': row['identity']['st_size'],
                       'action': 'already-equal' if same else 'copied', 'direct_content_equal': True})
    report = {'schema': 1, 'owner': 'op13-rust-desktop', 'recorded_at': datetime.now().astimezone().isoformat(),
              'source_version': 'final05+guest08', 'runtime_build_id': BUILD, 'host_bytes': package['host_bytes'],
              'dolby_execution_runtime_build_id': PREVIOUS_BUILD, 'dolby_actual_attempt_retained': 2,
              'package_report': 'reports/package-guest08-final05-result.json', 'portable_result': str(portable_path),
              'packed_gui_result': str(gui_path), 'file_count': len(copied),
              'logical_bytes': sum(row['bytes'] for row in copied), 'files': copied, 'preserved_sources': preserved,
              'all_outputs_preflighted': True, 'small_selected_contents_compared_directly': True,
              'executable_or_image_modified': False, 'runtime_or_rom_written': False, 'work_disk_touched': False,
              'img_contents_read': False, 'digests_computed': False, 'whole_rom_tree_copied': False,
              'finalizer_executed': False, 'shutdown_executed': False,
              'full_rom_completion': 'Root finalizer must verify actual twenty-stage/policy/five IMG/ACK/cleanup completion.'}
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    for path in generated:
        output(path, TASK / 'reports' if path == REPORT else DELIVERY)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(encoded, encoding='utf-8')
    print(json.dumps({'synced_files': len(copied), 'logical_bytes': report['logical_bytes'], 'runtime_build_id': BUILD,
                      'payloads_modified': False, 'report': str(REPORT)}))


if __name__ == '__main__':
    main()
