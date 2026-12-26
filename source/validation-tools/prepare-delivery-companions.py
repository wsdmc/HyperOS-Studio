"""Stage dependency notices and selected native application evidence."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

TASK = Path(__file__).resolve().parent.parent
DELIVERY = Path('E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop')
EVIDENCE = DELIVERY / 'evidence'


def copy_new(origin: Path, destination: Path):
    if destination.exists():
        if origin.stat().st_size == destination.stat().st_size and origin.read_bytes() == destination.read_bytes():
            return
        raise RuntimeError('Companion differs; refusing overwrite: ' + str(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origin, destination)


def main():
    if not (DELIVERY / 'source').is_dir():
        raise RuntimeError('Requires staged source')
    copy_new(TASK / 'app/LICENSE', DELIVERY / 'source/app/LICENSE')
    copy_new(TASK / 'reports/portable-cli-tests.ps1', DELIVERY / 'source/validation-tools/portable-cli-tests-final.ps1')
    copy_new(TASK / 'reports/seal-final-candidate.ps1', DELIVERY / 'source/validation-tools/seal-final-candidate.ps1')
    notices = DELIVERY / 'licenses'
    notices.mkdir(exist_ok=True)
    for origin in (TASK / 'licenses').iterdir():
        if origin.name == 'corresponding-sources':
            continue  # Agent completes this exact source set before its one copy.
        if origin.is_dir():
            for item in origin.rglob('*'):
                if item.is_file():
                    copy_new(item, notices / item.relative_to(TASK / 'licenses'))
        else:
            copy_new(origin, notices / origin.name)
    for origin in (TASK / 'runtime-candidate-verifier/licenses').rglob('*'):
        if origin.is_file():
            copy_new(origin, notices / 'runtime-external-notices' / origin.relative_to(TASK / 'runtime-candidate-verifier/licenses'))
    reports = ['gui-implementation.md', 'ui-design-review.md', 'nyako-vivo-reference.md',
               'aster-panorama-reference.md', 'glass-gaussian-IMPLEMENTATION.md',
               'wallpaper-package-RESULTS.md', 'media-review-RESULTS.md',
               'host-licenses-RESULTS.md', 'host-license-verification.json',
               'cargo-tests-final02.log', 'cargo-tests-final02-exit.txt',
               'cargo-build-final02.log', 'cargo-build-final02-exit.txt',
               'runtime-privacy-failure-RESULTS.md', 'runtime-verifier-integration.json',
               'runtime-recipe11-RESULTS.md', 'runtime-rg-repair-RESULTS.md',
               'runtime-tools-repair-RESULTS.md', 'runtime-openssl-repair-RESULTS.md',
               'qemu-unicode-path-RESULTS.md', 'runtime-RESULTS.md',
               'guest-RESULTS.md', 'guest-real-preflight-RESULTS.md',
               'guest-source-selection-RESULTS.md', 'guest-space-benchmark.json',
               'delivery-source-inventory.json', 'package-guest06-result.json']
    for name in reports:
        copy_new(TASK / 'reports' / name, EVIDENCE / 'reports' / name)
    validations = ['gui-framebuffer-20261116-093817/results.json',
                   'gui-appearance-20261116-090114/results.json',
                   'gui-appearance-20261116-090306/media-results.json',
                   'gui-appearance-20261116-090439/scale-results.json',
                   'gui-appearance-20261116-090541/system-theme-results.json',
                   'gui-appearance-20261116-090633/motion-results.json',
                   'gui-appearance-20261116-090633/pixel-results.json',
                   'gui-appearance-20261116-091157/error-results.json',
                   'gui-appearance-20261116-091410/minimize-results.json',
                   'gui-appearance-20261116-093647/compact-preview-result.json',
                   'gui-diagnose-cancel-resume-20261116-092552-194-results.json',
                   'media-decoder-aperture/result.json',
                   'runtime-verifier-repair-20261116/result.json',
                   'runtime-verifier-repair-20261116/float-default-fixture-result.json',
                   'runtime-privacy-failure-20261116/guard-exact-declaration-diff.json',
                   'runtime-privacy-failure-20261116/guard-full-verification-result.json']
    for relative in validations:
        copy_new(TASK / 'validation' / relative, EVIDENCE / 'validation' / relative)
    screenshots = []
    smoke = json.loads((TASK / 'validation/gui-framebuffer-20261116-093817/results.json').read_text(encoding='utf-8-sig'))
    for row in smoke['cases']:
        frame = row['frames'][0]
        name = row['case'] + '.png'
        copy_new(Path(frame['png']), DELIVERY / 'screenshots' / name)
        copy_new(Path(frame['metadata']), DELIVERY / 'screenshots' / (row['case'] + '.json'))
        screenshots.append({'file': 'screenshots/' + name, 'source': frame['png'], 'actual_native_framebuffer': True})
    compact = TASK / 'validation/gui-appearance-20261116-093647/final02-compact/gui-002-idle-820x650-z100.png'
    copy_new(compact, DELIVERY / 'screenshots/appearance-compact.png')
    # Select already captured concrete interaction frames via the stage metadata.
    for relative, stages in [('gui-appearance-20261116-090114/results.json', {'crop-preview', 'dark-independent'}),
                             ('gui-appearance-20261116-090633/motion-results.json', {'hover-centre', 'motion-off'})]:
        document = json.loads((TASK / 'validation' / relative).read_text(encoding='utf-8-sig'))
        rows = document if isinstance(document, list) else document.get('stages', [])
        for row in rows:
            if row.get('stage') in stages and row.get('file'):
                source = Path(row['file'])
                target = DELIVERY / 'screenshots' / (row['stage'] + '.png')
                if not target.exists():
                    copy_new(source, target)
                    screenshots.append({'file': target.relative_to(DELIVERY).as_posix(), 'source': str(source), 'actual_native_framebuffer': True})
    copy_new(TASK / 'runtime-candidate-verifier/manifest.json', EVIDENCE / 'runtime-manifest-guest06.json')
    result = {'source_reports': len(reports), 'validation_results': len(validations),
              'screenshots': screenshots, 'rom_images_read': False,
              'private_checkout_copied': False, 'corresponding_qemu_sources': 'Copied separately after the existing agent closes its ledger'}
    (TASK / 'reports/delivery-companions-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'source_reports': len(reports), 'validation_results': len(validations), 'screenshots': len(screenshots)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
