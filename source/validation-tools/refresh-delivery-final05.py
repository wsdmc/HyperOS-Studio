"""Copy only final host/guest/port source deltas and selected small evidence."""
from __future__ import annotations
import difflib
import json
from pathlib import Path
import shutil
import stat

TASK = Path(__file__).resolve().parent.parent
DELIVERY = Path('E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop')
RECORDS = TASK / 'validation/runtime-dolby107-20261116'
COPIED = []


def copy(source, relative):
    source = Path(source)
    destination = DELIVERY / relative
    if (not source.is_file() or source.is_symlink()
            or source.suffix.lower() in {'.img', '.exe', '.dll', '.squashfs', '.qcow2'}
            or source.stat().st_size > 32 * 1024 * 1024):
        raise RuntimeError('Unexpected source/evidence: ' + str(source))
    if not destination.is_relative_to(DELIVERY):
        raise RuntimeError('Destination escaped delivery')
    for parent in [destination, *destination.parents]:
        if parent.exists() and (parent.is_symlink() or getattr(parent.lstat(), 'st_file_attributes', 0) & 0x400):
            raise RuntimeError('Refusing reparse destination: ' + str(parent))
        if parent == DELIVERY:
            break
    if destination.exists() and (not stat.S_ISREG(destination.stat().st_mode) or destination.stat().st_nlink != 1):
        raise RuntimeError('Destination is not singly owned: ' + str(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    COPIED.append({'source': str(source), 'destination': relative,
                   'bytes': destination.stat().st_size})


def main():
    result = json.loads((RECORDS / 'result.json').read_text(encoding='utf-8'))
    if result['exit_code'] != 0 or result['code_version'] != '1.0.7':
        raise RuntimeError('Guest07 source freeze has not passed')
    current = TASK / 'app/src/engine.rs'
    delivered = DELIVERY / 'source/app/src/engine.rs'
    diff = ''.join(difflib.unified_diff(delivered.read_text(encoding='utf-8').splitlines(True),
        current.read_text(encoding='utf-8').splitlines(True), fromfile='delivered-final03', tofile='final05'))
    (TASK / 'reports/delivery-host-final05.diff').write_text(diff, encoding='utf-8')
    copy(current, 'source/app/src/engine.rs')
    for name in ('guest.py', 'dolby_migration.py', 'test_dolby_migration.py'):
        copy(TASK / 'guest' / name, 'source/guest/' + name)
    copy(TASK / 'runtime-build/build_root.py', 'source/runtime-build/build_root.py')
    for relative in ('devices/oneplus13/config/dolby_native.json', 'features/dolby_native/README.md',
                     'features/dolby_native/upstream/core.py', 'features/dolby_native/upstream/discovery.py'):
        copy(TASK.parent.parent / 'automation/OnePlus13-Port-Script' / relative, 'source/port/' + relative)
    tools = ('rom-progress.py', 'run-real-rom.ps1', 'start-real-rom-background.ps1',
             'portable-cli-tests.ps1', 'seal-final-candidate.ps1', 'packed-gui-final.ps1',
             'final-allocation.py', 'finalize-delivery.py', 'refresh-delivery-final05.py',
             'verify-comma-path.py', 'verify-final-runtime.py', 'assemble-guest07-runtime.py')
    for name in tools:
        copy(TASK / 'reports' / name, 'source/validation-tools/' + name)
    copy(RECORDS / 'build_candidate.py', 'source/runtime-repairs/dolby107/build_candidate.py')
    copy(RECORDS / 'refine_cleanup_resume.py', 'source/runtime-repairs/dolby107/refine_cleanup_resume.py')
    for name in ('result.json', 'source-freeze.json', 'assembly.json', 'build-command.json',
                 'migration-fixture-result.json', 'migration-fixture.log', 'mksquashfs.log',
                 'cleanup-resume-refinement.json', 'mksquashfs-refined.log'):
        copy(RECORDS / name, 'evidence/validation/runtime-dolby107-20261116/' + name)
    for name in ('result.json', 'arguments.json'):
        copy(TASK / 'validation/cli-comma-after-20261116' / name,
             'evidence/validation/cli-comma-after-20261116/' + name)
        copy(TASK / 'validation/cli-guest07-final05-refined-20261116-1404' / name,
             'evidence/validation/cli-guest07-final05-refined-20261116-1404/' + name)
    for name in ('cargo-tests-final05.log', 'cargo-tests-final05-exit.txt',
                 'cargo-build-final05.log', 'cargo-build-final05-exit.txt',
                 'host-state-audit-final04.md', 'delivery-host-final05.diff',
                 'dolby-runtime-migration-review.md', 'delivery-closeout-review.md',
                 'guest07-build-scripts-audit-final05.md', 'final-rom-requirements.json',
                 'host-stdio-RESULTS.md'):
        copy(TASK / 'reports' / name, 'evidence/reports/' + name)
    copy(TASK / 'reports/delivery-README-template.md', 'README.md')
    copy(TASK / 'reports/delivery-REBUILD.md', 'source/REBUILD.md')
    report = {'copied': COPIED, 'file_count': len(COPIED),
              'executable_or_image_modified': False, 'source_version': 'final05+guest07'}
    (TASK / 'reports/delivery-source-final05.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'copied_files': len(COPIED), 'payloads_modified': False}))


if __name__ == '__main__':
    main()
