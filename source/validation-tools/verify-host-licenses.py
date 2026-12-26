"""Verify saved Windows license delivery and one offline collector rerun.

Uses Windows Python and saved Cargo metadata. No Cargo invocation, private
library collection, network request, or file digest is performed.
"""
from __future__ import annotations

from collections import Counter
import argparse
import json
from pathlib import Path
import re
import subprocess

TASK = Path(__file__).resolve().parent.parent
LICENSES = TASK / 'licenses'
REPORTS = TASK / 'reports'


def read_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def full_text_has(term: str, content: str) -> bool:
    text = re.sub(r'\s+', ' ', content).casefold()
    fragments = {
        'MIT': ['permission is hereby granted', 'the above copyright notice',
                'the software is provided', 'in no event'],
        'Apache-2.0': ['apache license', 'version 2.0', 'terms and conditions',
                       'end of terms and conditions'],
        'BSL-1.0': ['boost software license', 'version 1.0', 'permission is hereby granted',
                    'the software is provided'],
        'ISC': ['permission to use, copy, modify, and/or distribute', 'with or without fee',
                'in all copies', 'the author disclaims all warranties'],
        'Zlib': ['origin of this software', 'altered source versions',
                 'may not be removed', 'as-is'],
        'OFL-1.1': ['sil open font license', 'version 1.1', 'conditions', 'disclaimer'],
        'Ubuntu-font-1.0': ['ubuntu font licence', 'version 1.0', 'conditions', 'disclaimer'],
        'Unicode-3.0': ['unicode license v3', 'copyright and permission notice',
                        'permission is hereby granted', 'the data files and software are provided'],
    }
    if term not in fragments:
        raise RuntimeError('Review new actual license term before verification: ' + term)
    return all(fragment in text for fragment in fragments[term])


def in_delivery(relative: str) -> Path:
    path = (LICENSES / relative).resolve()
    if not path.is_relative_to(LICENSES.resolve()):
        raise RuntimeError('License inventory escapes delivery')
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata', type=Path, default=REPORTS / 'cargo-windows-metadata.json')
    args = parser.parse_args()
    metadata_path = args.metadata.resolve()
    metadata_bytes = metadata_path.read_bytes()
    metadata = read_json(metadata_path)
    resolved = {node['id'] for node in metadata['resolve']['nodes']}
    packages = {(package['name'], package['version']): package for package in metadata['packages']
                if package['id'] in resolved and package['name'] != 'op13-desktop'}
    index = read_json(LICENSES / 'cargo-index.json')
    identities = {(row['name'], row['version']) for row in index}
    assert len(index) == len(identities) == len(packages)
    assert identities == set(packages), 'Windows dependency identity coverage differs'
    local_equal = 0
    upstream_count = 0
    all_texts = set()
    terms_count = Counter()
    routes = Counter()
    verified_rows = []
    for row in index:
        package = packages[(row['name'], row['version'])]
        assert row['license'] == package['license']
        assert row['windows_graph_required'] and row['required_texts_complete']
        assert not row['missing_required_texts']
        groups = [set(re.split(r'\s+OR\s+|/', part.replace('(', '').replace(')', '').strip()))
                  for part in re.split(r'\s+AND\s+', package['license'])]
        chosen = row['selected_terms']
        assert all(any(term in group for term in chosen) for group in groups)
        assert all(any(term in group for group in groups) for term in chosen)
        texts = {relative: in_delivery(relative).read_text(encoding='utf-8-sig')
                 for relative in row['license_files']}
        assert texts and all(text.strip() for text in texts.values())
        all_texts.update(texts)
        for term in chosen:
            assert any(full_text_has(term, content) for content in texts.values()), (row['name'], term)
            terms_count[term] += 1
        assert set(row['license_files']) == {source['file'] for source in row['file_sources']}
        root = Path(package['manifest_path']).parent
        vcs = read_json(root / '.cargo_vcs_info.json') if (root / '.cargo_vcs_info.json').is_file() else None
        declared_revision = vcs['git']['sha1'] if vcs else None
        assert (row['declared_vcs_revision'] or None) == declared_revision
        for source in row['file_sources']:
            destination = in_delivery(source['file'])
            if source['origin'] == 'Published crate text copied verbatim':
                assert destination.read_bytes() == (root / source['package_file']).read_bytes()
                local_equal += 1
            elif source['origin'] == 'Public upstream license text copied verbatim':
                provenance = read_json(in_delivery(source['provenance_file']))
                assert source['url'] == provenance['url']
                assert source['fetched_revision'] == provenance['revision']
                assert (provenance['declared_revision'] or None) == declared_revision
                assert re.fullmatch(r'https://raw\.githubusercontent\.com/[^/]+/[^/]+/[0-9a-f]{40}/[^/]+', source['url'])
                assert provenance['revision'] in source['url']
                assert provenance['filename'] == destination.name
                route = provenance['download_route']
                assert route in (provenance['url'], 'https://ghproxy.net/' + provenance['url'])
                routes['canonical' if route == provenance['url'] else 'public_mirror'] += 1
                upstream_count += 1
            else:
                assert row['name'] == 'egui_glass'
                assert source['origin'] == 'Full MIT notice retained from modified shader header'
                shader = (root / 'src/mipgen.wgsl').read_text(encoding='utf-8')
                match = re.search(r'^// The MIT License.*?^// SOFTWARE\.$', shader, re.M | re.S)
                assert match, 'Full shader MIT header missing'
                notice = re.sub(r'^// ?', '', match.group(), flags=re.M).rstrip() + '\n'
                assert destination.read_text(encoding='utf-8') == notice
                assert full_text_has('MIT', notice) and 'Jam3' in notice
        verified_rows.append({'name': row['name'], 'version': row['version'],
                              'selected_terms': chosen, 'text_files': len(texts)})
    font_row = next(row for row in index if row['name'] == 'epaint_default_fonts')
    font_root = in_delivery(font_row['license_files'][0]).parent
    font_notices = ['font-emoji-icon-font-mit-license.txt', 'font-Hack-Regular.txt',
                    'font-egui-icons.txt', 'font-OFL.txt', 'font-UFL.txt', 'LICENSE-MIT']
    assert all((font_root / name).is_file() for name in font_notices)
    hack = (font_root / 'font-Hack-Regular.txt').read_text(encoding='utf-8')
    assert 'Source Foundry' in hack and 'Bitstream' in hack and 'Vera' in hack
    assert full_text_has('MIT', (font_root / 'LICENSE-MIT').read_text(encoding='utf-8'))
    assert 'John Slegers' in (font_root / 'font-emoji-icon-font-mit-license.txt').read_text(encoding='utf-8')
    assert (font_root / 'LICENSE-MIT').read_bytes() == (LICENSES / 'cargo/eframe-0.37.0/LICENSE-MIT').read_bytes()
    winapi_provenance = read_json(LICENSES / 'cargo/winapi-x86_64-pc-windows-gnu-0.4.0/upstream-license-provenance.json')
    assert winapi_provenance['declared_revision'] == ''
    assert not winapi_provenance['public_manifest_equal_except_comments']
    assert winapi_provenance['reviewed_packaging_difference']['all_other_manifest_fields_equal']
    assert winapi_provenance['reviewed_packaging_difference']['field'] == 'package.include'
    artifact_paths = {in_delivery(relative) for relative in all_texts}
    artifact_paths.update(LICENSES / name for name in ('cargo-index.json', 'cargo-coverage.json',
                                                     'cargo-other-platform-index.json', 'RUST-DEPENDENCIES.md'))
    artifact_paths.update(in_delivery(source['provenance_file']) for row in index for source in row['file_sources']
                          if source['origin'] == 'Public upstream license text copied verbatim')
    before = {path: path.read_bytes() for path in artifact_paths}
    command = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
               str(REPORTS / 'collect-host-licenses.ps1'), '-Metadata', str(metadata_path), '-Offline']
    result = subprocess.run(command, cwd=TASK, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    (REPORTS / 'host-licenses-offline.stdout.log').write_bytes(result.stdout)
    (REPORTS / 'host-licenses-offline.stderr.log').write_bytes(result.stderr)
    assert result.returncode == 0, result.stderr.decode('utf-8', 'replace')
    changed = [str(path.relative_to(TASK)) for path, data in before.items() if path.read_bytes() != data]
    assert not changed, changed
    assert metadata_path.read_bytes() == metadata_bytes
    coverage = read_json(LICENSES / 'cargo-coverage.json')
    assert coverage['all_windows_required_texts_present'] and not coverage['missing_required_texts']
    assert coverage['metadata'] == 'reports/' + metadata_path.name
    assert len(packages) == coverage['windows_dependencies']
    assert len(all_texts) == coverage['copied_license_files']
    assert upstream_count == coverage['upstream_packages']
    assert not coverage['cargo_executed'] and not coverage['digests_computed'] and not coverage['private_libraries_included']
    report = {
        'metadata': 'reports/' + metadata_path.name, 'windows_dependencies': len(packages),
        'exact_identity_coverage': True, 'full_selected_terms_covered': True,
        'license_notice_files': len(all_texts), 'local_verbatim_copies_equal': local_equal,
        'upstream_assisted_packages': upstream_count, 'download_routes': dict(routes),
        'selected_term_counts': dict(terms_count), 'font_code_mit_separate': True,
        'font_five_notices_present': True, 'hack_bitstream_vera_notice_present': True,
        'jam3_shader_full_mit_preserved': True, 'winapi_include_only_difference_recorded': True,
        'offline_collector_exit_code': result.returncode,
        'offline_direct_byte_unchanged_files': len(before), 'offline_changed_paths': changed,
        'missing_required_texts': [], 'cargo_executed': False, 'digests_computed': False,
        'private_libraries_included': False, 'packages': verified_rows,
    }
    (REPORTS / 'host-license-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'packages'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
