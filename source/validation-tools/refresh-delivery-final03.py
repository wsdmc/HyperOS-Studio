"""Synchronize this task's final host source, accepted evidence and local links.

Only small source, logs, JSON and GUI PNG files are copied. ROM input trees,
IMG content, the private design checkout and research APKs are never opened.
The delivery EXE is replaced separately after the actual full ROM succeeds.
"""
from __future__ import annotations

import difflib
import json
from pathlib import Path
import re
import shutil

TASK = Path(__file__).resolve().parent.parent
DELIVERY = Path('E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop').resolve()
COPIED: list[dict] = []


def copy_owned(origin: Path, destination: Path) -> None:
    destination = destination.resolve()
    if not destination.is_relative_to(DELIVERY) or destination.is_symlink():
        raise RuntimeError('Destination escapes the task delivery')
    if not origin.is_file() or origin.is_symlink() or origin.suffix.lower() == '.img':
        raise RuntimeError('Expected a regular source/evidence file: ' + str(origin))
    if origin.stat().st_size > 32 * 1024 * 1024:
        raise RuntimeError('Evidence copy exceeds its small-file scope')
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origin, destination)
    COPIED.append({'path': destination.relative_to(DELIVERY).as_posix(),
                   'bytes': destination.stat().st_size})


def main() -> None:
    host_source = TASK / 'app/src/engine.rs'
    delivered_source = DELIVERY / 'source/app/src/engine.rs'
    old = delivered_source.read_text(encoding='utf-8')
    current = host_source.read_text(encoding='utf-8')
    old_lines, current_lines = old.splitlines(True), current.splitlines(True)
    delta = ''.join(difflib.unified_diff(old_lines, current_lines,
                                       fromfile='delivered-final02', tofile='final03'))
    if old != current:
        if old.count('let mut command = hidden_command(qemu); command.args(&args).stdout(') != 1:
            raise RuntimeError('Unexpected delivered host state')
        expected = old.replace(
            '        let mut command = hidden_command(qemu); command.args(&args).stdout(',
            '        // Windows QEMU\'s stdio reader spins on an inherited NUL/EOF handle.\n'
            '        // Keep a private pipe writer open in Child for the whole run instead.\n'
            '        let mut command = hidden_command(qemu); command.args(&args).stdin(Stdio::piped()).stdout(')
        if expected != current:
            raise RuntimeError('Host source delta exceeds the tested stdio fix')
        copy_owned(host_source, delivered_source)
    (TASK / 'reports/delivery-host-final03.diff').write_text(delta, encoding='utf-8')

    tools = ('portable-cli-tests.ps1', 'seal-final-candidate.ps1', 'final-allocation.py',
             'start-real-rom-background.ps1', 'run-real-rom.ps1', 'verify-stdio-final03.ps1',
             'packed-gui-final.ps1', 'refresh-delivery-final03.py')
    for name in tools:
        copy_owned(TASK / 'reports' / name, DELIVERY / 'source/validation-tools' / name)
    copy_owned(TASK / 'reports/portable-cli-tests.ps1',
               DELIVERY / 'source/validation-tools/portable-cli-tests-final.ps1')

    reports = ('cargo-tests-final03.log', 'cargo-tests-final03-exit.txt',
               'cargo-build-final03.log', 'cargo-build-final03-exit.txt',
               'package-guest06-final03-result.json', 'delivery-host-final03.diff',
               'glass-gaussian-gpu-validation.log', 'glass-gaussian-upstream-gpu.log',
               'guest-real-preflight.json', 'guest-real-job.json', 'guest-sample-integration.json',
               'guest-adapter-sample.json', 'runtime-guest-boot-validation.json',
               'guest-source-selection-current.json', 'cargo-tests-final-media.log',
               'cargo-tests-recipe11-stage-gate.log', 'glass-video-update-gpu.log',
               'cargo-tests-media-example.log', 'media-review-observations.json',
               'media-review-observe.py', 'runtime-privacy-attempt2-observability-RESULTS.md')
    for name in reports:
        copy_owned(TASK / 'reports' / name, DELIVERY / 'evidence/reports' / name)

    portable = next((TASK / 'validation').glob('portable-final03-*-20261116-105122'))
    result = json.loads((portable / 'result.json').read_text(encoding='utf-8-sig'))
    if not result['success'] or result['package_bytes'] != 2528299224:
        raise RuntimeError('Final03 actual portable package test did not pass')
    for name in ('result.json', 'commands.json', 'inventory-stdout.log', 'cache-metadata.json'):
        copy_owned(portable / name, DELIVERY / 'evidence/portable' / name)
    copy_owned(TASK / 'validation/cli-stdio-final03-verified-20261116-104912/result.json',
               DELIVERY / 'evidence/validation/cli-stdio-final03/result.json')
    for name in ('result.json', 'recover-stdio-result.json', 'vcpu-corrected-result.json'):
        copy_owned(TASK / 'validation/qemu-stall-observation-20261116' / name,
                   DELIVERY / 'evidence/validation/qemu-stall-observation-20261116' / name)

    # Source report links point to the already delivered implementation.
    replacements = {
        '../guest/': '../../source/guest/',
        '../licenses/': '../../licenses/',
        '../references/unmpkg/LICENSE': 'research-license-unmpkg.txt',
        '../references/unmpkg/official-mpkg-sample-observations.json': 'official-mpkg-sample-observations.json',
    }
    copy_owned(TASK / 'references/unmpkg/LICENSE',
               DELIVERY / 'evidence/reports/research-license-unmpkg.txt')
    copy_owned(TASK / 'references/unmpkg/official-mpkg-sample-observations.json',
               DELIVERY / 'evidence/reports/official-mpkg-sample-observations.json')

    reports_root = DELIVERY / 'evidence/reports'
    for document in reports_root.glob('*.md'):
        content = document.read_text(encoding='utf-8-sig')
        for before, after in replacements.items():
            content = content.replace('](' + before, '](' + after)
        document.write_text(content, encoding='utf-8')
    guest_readme = DELIVERY / 'source/guest/README.md'
    text = guest_readme.read_text(encoding='utf-8').replace('](../reports/', '](../../evidence/reports/')
    guest_readme.write_text(text, encoding='utf-8')

    # Keep linked historic GUI evidence small and explicit; never copy a whole run.
    missing = []
    for document in reports_root.glob('*.md'):
        content = document.read_text(encoding='utf-8-sig')
        for match in re.finditer(r'(?<!!)\[[^\]]*\]\(([^)]+)\)', content):
            link = match.group(1).strip().strip('<>')
            if '://' in link or link.startswith('#'):
                continue
            target = (document.parent / link.split('#')[0]).resolve()
            if target.exists():
                continue
            if target.is_relative_to(DELIVERY / 'evidence/validation'):
                source = TASK / 'validation' / target.relative_to(DELIVERY / 'evidence/validation')
                if source.is_file():
                    copy_owned(source, target)
                elif source.is_dir():
                    for entry in source.iterdir():
                        if entry.is_file() and entry.suffix.lower() in {'.json', '.png', '.log'}:
                            copy_owned(entry, target / entry.name)
                else:
                    missing.append({'file': document.name, 'link': link})
            else:
                missing.append({'file': document.name, 'link': link})

    copy_owned(TASK / 'reports/delivery-README-template.md', DELIVERY / 'README.md')
    copy_owned(TASK / 'reports/delivery-REBUILD.md', DELIVERY / 'source/REBUILD.md')
    copy_owned(TASK / 'reports/delivery-THIRD_PARTY.md', DELIVERY / 'THIRD_PARTY.md')
    summary = {'host': 'final03', 'runtime_build_id': result['runtime_build_id'],
               'portable_success': result['success'], 'copied_files': len(COPIED),
               'copied_logical_bytes': sum(row['bytes'] for row in COPIED),
               'exe_replaced': False, 'full_rom_pending': True,
               'private_checkout_copied': False, 'image_content_read': False,
               'digests_computed': False, 'missing_links': missing, 'files': COPIED}
    (TASK / 'reports/delivery-final03-refresh.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k != 'files'}, ensure_ascii=True))
    if missing:
        raise RuntimeError('Review the explicit missing evidence links before final delivery')


if __name__ == '__main__':
    main()
