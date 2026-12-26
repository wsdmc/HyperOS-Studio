"""Compare shipped patch sources directly; never digest or read ROM binaries."""
from __future__ import annotations

import ast
import json
from pathlib import Path

TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
WINDOWS = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/automation/OnePlus13-Port-Script')
UBUNTU = Path('/root/oneplus13-hyperos4-work/port')
STAGED = Path('/root/op13-rust-runtime-build/root') / str(UBUNTU).lstrip('/')
ROOTS = ('devices/oneplus13/entry.py', 'devices/oneplus13/source_inputs.py',
         'devices/oneplus13/policy_merge.py', 'run_port_modules.py',
         'common/privacy_cloud_patch', 'features/oplus_displayfeature_bridge',
         'common/coloros_display', 'features/fix_oplus_ltpo',
         'features/oplus_tango_bridge', 'common/fix_mtp', 'common/fix_mi_mtp_kill_self')
EXTENSIONS = {'.py', '.sh', '.json', '.md', '.cpp', '.c', '.h', '.hpp', '.java', '.xml', '.txt'}
EXCLUDE = {'.git', '__pycache__', 'evidence', 'verification', 'tests', 'out', 'build', 'target'}


def text(path):
    return path.read_bytes().replace(b'\r\n', b'\n')


def sources(root):
    result = set()
    for relative in ROOTS:
        start = root / relative
        nodes = [start] if start.is_file() else start.rglob('*')
        for node in nodes:
            path = node.relative_to(root)
            if (node.is_file() and not node.is_symlink() and node.suffix in EXTENSIONS
                    and not EXCLUDE.intersection(path.parts) and not node.name.startswith('test_')):
                result.add(path)
    return result


def main():
    inventories = {name: sources(root) for name, root in (('windows', WINDOWS), ('ubuntu', UBUNTU), ('staged', STAGED))}
    paths = sorted(set.union(*inventories.values()))
    missing, different = [], []
    checked_bytes = 0
    for path in paths:
        roots = {'windows': WINDOWS / path, 'ubuntu': UBUNTU / path, 'staged': STAGED / path}
        absent = [name for name, node in roots.items() if not node.is_file()]
        if absent:
            missing.append({'path': path.as_posix(), 'absent': absent})
            continue
        data = {name: text(node) for name, node in roots.items()}
        checked_bytes += len(data['staged'])
        if not data['windows'] == data['ubuntu'] == data['staged']:
            different.append({'path': path.as_posix(), 'windows_ubuntu_equal': data['windows'] == data['ubuntu'],
                              'ubuntu_staged_equal': data['ubuntu'] == data['staged']})
    source = (STAGED / 'devices/oneplus13/entry.py').read_text()
    assignments = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ('PHASE_ORDER', 'GROUPS'):
                    assignments[target.id] = ast.literal_eval(node.value)
    privacy = (STAGED / 'common/privacy_cloud_patch/build_project.py').read_text()
    privacy_readme = (STAGED / 'common/privacy_cloud_patch/README.md').read_text()
    display_review = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/automatic-brightness-1.1.5-20261113/main-review-20261114/RESULTS.md')
    display_review_text = display_review.read_text()
    display_entry = (STAGED / 'features/oplus_displayfeature_bridge/native_stack/patch.py').read_text()
    display_linear = (STAGED / 'features/oplus_displayfeature_bridge/native_stack/java/linear_patch.py').read_text()
    guest_sync = {name: text(TASK / 'guest' / name) == text(Path('/root/op13-rust-runtime-build/root/opt/op13') / name)
                  for name in ('guest.py', 'pipeline_adapter.py')}
    guest_sync['appliance-init.sh'] = text(TASK / 'guest/appliance-init.sh') == text(Path('/root/op13-rust-runtime-build/root/sbin/op13-init'))
    markers = {'privacy_release_0_5_1': '0.5.1' in privacy_readme, 'privacy_recipe_11': 'RECIPE = 11' in privacy,
               'display_review_0_8': 'v0.8' in display_review_text,
               'display_fusion_hardware_cwb_sources': 'native_fusion/build.py' in display_entry and 'hardware-cwb' in display_entry,
               'display_linear_sources': 'GAMMA_SPACE_MAX' in display_linear and "'Settings'" in display_linear and "'SystemUI'" in display_linear,
               'tango_phase': 'tango' in assignments['PHASE_ORDER'],
               'usb_phase_after_log_repairs': assignments['PHASE_ORDER'].index('usb') > assignments['PHASE_ORDER'].index('log-repairs')}
    report = {'schema': 1, 'comparison': 'direct source bytes with CRLF normalized; no digests',
              'roots': {'windows': str(WINDOWS), 'ubuntu': str(UBUNTU), 'staged': str(STAGED)},
              'scope': list(ROOTS), 'checked_files': len(paths), 'checked_source_bytes': checked_bytes,
              'missing': missing, 'different': different, 'markers': markers,
              'display_revision_evidence': str(display_review),
              'display_revision_note': 'Feature configuration retains historical v0.6-native; current source set is reviewed v0.8 Fusion/hardware-CWB and four linear methods.',
              'guest_sources_current': guest_sync,
              'phases': assignments['PHASE_ORDER'], 'groups': assignments['GROUPS'],
              'all_equal': not missing and not different and all(markers.values()) and all(guest_sync.values()),
              'hashes_calculated': False, 'rom_binaries_read': False}
    (TASK / 'reports/runtime-source-sync.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report['all_equal'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
