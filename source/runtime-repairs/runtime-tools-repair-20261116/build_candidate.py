"""Complete the current LHDC command gate in the existing private root.

Read installed Ubuntu tools; add only missing commands and their ELF closure.
Build an independent SquashFS without refreshing sources or publishing runtime.
No global installation, ROM writes, active-disk access, digests, or image mounts.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
ROOT = Path('/root/op13-rust-runtime-build/root')
PORT = Path('/root/oneplus13-hyperos4-work/port')
RECORDS = TASK / 'validation/runtime-tools-repair-20261116'
CANDIDATE = TASK / 'runtime-candidate-tools'
GATE_FILE = PORT / 'features/fix_oplus_lhdc/build_native_apex.py'
GUEST_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
sys.dont_write_bytecode = True


def module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def save(name: str, value) -> None:
    (RECORDS / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def files_snapshot(root: Path) -> dict:
    values = {}
    for parent, dirs, files in os.walk(root):
        for name in files + [name for name in dirs if (Path(parent) / name).is_symlink()]:
            path = Path(parent) / name
            info = path.lstat()
            key = path.relative_to(root).as_posix()
            if path.is_symlink():
                values[key] = ('link', os.readlink(path), info.st_mtime_ns, info.st_ino,
                               info.st_mode, info.st_uid, info.st_gid)
            elif path.is_file():
                values[key] = ('file', info.st_size, info.st_mtime_ns, info.st_ino,
                               info.st_mode, info.st_uid, info.st_gid)
    return values


def probe(name: str, args: list[str], expected: int = 0) -> dict:
    command = ['chroot', str(ROOT), *args]
    environment = dict(os.environ, PATH=GUEST_PATH, PYTHONDONTWRITEBYTECODE='1')
    started = time.monotonic()
    result = subprocess.run(command, env=environment, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=25, check=False)
    (RECORDS / (name + '.stdout.log')).write_bytes(result.stdout)
    (RECORDS / (name + '.stderr.log')).write_bytes(result.stderr)
    record = {'name': name, 'command': command, 'exit_code': result.returncode,
              'expected_exit_code': expected, 'seconds': round(time.monotonic() - started, 4),
              'stdout': result.stdout.decode('utf-8', 'replace'),
              'stderr': result.stderr.decode('utf-8', 'replace'),
              'passed': result.returncode == expected}
    if not record['passed']:
        raise RuntimeError('Staged command failed: ' + json.dumps(record))
    return record


def main() -> None:
    if not ROOT.is_dir() or CANDIDATE.exists():
        raise RuntimeError('Requires existing private staging root and absent candidate output')
    RECORDS.mkdir(parents=True, exist_ok=True)
    build = module('build_root', TASK / 'runtime-build/build_root.py')
    source_module = module('source_manifest', TASK / 'runtime-build/source_manifest.py')
    gate_text = GATE_FILE.read_text(encoding='utf-8')
    required = []
    for node in ast.walk(ast.parse(gate_text)):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and node.target.id == 'command':
            if any(isinstance(item, ast.Constant) and isinstance(item.value, str)
                   and 'Missing current LHDC build tool:' in item.value for item in ast.walk(node)):
                required = list(ast.literal_eval(node.iter))
    if required != ['debugfs', 'e2fsck', 'resize2fs', 'truncate', 'patchelf', 'readelf']:
        raise RuntimeError('The current LHDC gate changed; review the new list before staging')
    required_with_python = ['python3', *required]
    (RECORDS / 'current-lhdc-required-tool-gate.txt').write_text(
        'Source: ' + str(GATE_FILE) + '\n' + '\n'.join(required_with_python) + '\n', encoding='utf-8')
    before = files_snapshot(ROOT)
    staged_port = ROOT / str(PORT).lstrip('/')
    before_port = files_snapshot(staged_port)
    guest_files = {'/opt/op13/guest.py': TASK / 'guest/guest.py',
                   '/opt/op13/pipeline_adapter.py': TASK / 'guest/pipeline_adapter.py',
                   '/sbin/op13-init': TASK / 'guest/appliance-init.sh'}
    before_guest = {name: (ROOT / name.lstrip('/')).read_bytes() for name in guest_files}
    original_manifest = (TASK / 'runtime/manifest.json').read_bytes()
    previous_candidate_bytes = (TASK / 'runtime-candidate-rg/rootfs.squashfs').stat().st_size
    command_sources = {name: shutil.which(name, path=GUEST_PATH) for name in required_with_python}
    if not all(command_sources.values()):
        raise RuntimeError('Installed development tool missing; no global installation attempted')
    missing = [name for name, source in command_sources.items()
               if not build.guest_resolve(source).is_file()]
    if missing != ['e2fsck', 'resize2fs']:
        raise RuntimeError('Unexpected missing LHDC commands: ' + repr(missing))
    if any(name not in build.COMMANDS for name in missing):
        raise RuntimeError('Explicit build command list does not retain the repair')
    copier = build.Copier()
    for name in missing:
        copier.copy(command_sources[name])
    copier.close()
    checks = [probe('complete-current-lhdc-gate', ['/usr/bin/python3', '-B', '-c',
        'import json,shutil; names=' + repr(required_with_python) + '; '
        'found={name:shutil.which(name) for name in names}; print(json.dumps(found)); '
        'assert all(found.values()), found'])]
    checks.append(probe('e2fsck-version', ['/usr/sbin/e2fsck', '-V']))
    # resize2fs has no version-only flag: no arguments prints its version and
    # usage, then returns 1 without opening or modifying a filesystem.
    checks.append(probe('resize2fs-version-usage', ['/usr/sbin/resize2fs'], expected=1))
    for name in missing:
        checks.append(probe(name + '-loader-closure', ['/lib64/ld-linux-x86-64.so.2', '--list', command_sources[name]]))
    after = files_snapshot(ROOT)
    added = sorted(set(after) - set(before))
    changed = sorted(name for name, value in before.items() if after.get(name) != value)
    if changed:
        raise RuntimeError('Existing staged files changed: ' + repr(changed))
    inventories = [source_module.sources(path) for path in (source_module.WINDOWS, PORT, staged_port)]
    source_paths = sorted(set.union(*inventories))
    source_missing = [str(name) for name in source_paths
                      if not all((path / name).is_file() for path in (source_module.WINDOWS, PORT, staged_port))]
    source_different = []
    for name in source_paths:
        if str(name) in source_missing:
            continue
        values = [source_module.text(path / name) for path in (source_module.WINDOWS, PORT, staged_port)]
        if not values[0] == values[1] == values[2]:
            source_different.append(str(name))
    source_preservation = {
        'all_existing_stage_files_links_inode_size_mtime_owner_mode_unchanged': not changed,
        'whole_staged_port_inode_size_mtime_unchanged': before_port == files_snapshot(staged_port),
        'guest_three_files_byte_unchanged': all((ROOT / name.lstrip('/')).read_bytes() == value
                                              for name, value in before_guest.items()),
        'guest_three_current_sources_equal': all(source_module.text(path) == before_guest[name].replace(b'\r\n', b'\n')
                                                 for name, path in guest_files.items()),
        'all_308_selected_sources_equal': len(source_paths) == 308 and not source_missing and not source_different,
        'canonical_runtime_manifest_unchanged': (TASK / 'runtime/manifest.json').read_bytes() == original_manifest,
        'current_lhdc_gate_source_unchanged': GATE_FILE.read_text(encoding='utf-8') == gate_text,
    }
    if not all(source_preservation.values()):
        raise RuntimeError('Source preservation failed: ' + repr(source_preservation))
    package = subprocess.check_output(['dpkg-query', '-W', '-f=${Package} ${Version}', 'e2fsprogs'], text=True)
    save('staging-addition.json', {
        'builder_distribution': 'Ubuntu-26.04', 'required_tool_gate_source': str(GATE_FILE),
        'required_tools': required_with_python, 'added_commands': missing,
        'installed_package': package, 'command_sources': command_sources,
        'added_paths': added, 'changed_existing_paths': changed,
        'existing_stage_files_links_compared': len(before), 'elf_closure': copier.dependencies,
        'checks': checks, 'source_preservation': source_preservation,
        'checked_source_files': len(source_paths), 'source_missing': source_missing,
        'source_different': source_different, 'digests_computed': False,
        'package_installation': False, 'image_mount_readback': False,
    })
    CANDIDATE.mkdir()
    notices = CANDIDATE / 'licenses'
    notices.mkdir()
    for name in ('ripgrep-copyright.txt', 'QEMU-UTF8-RESOURCE-NOTICE.txt'):
        shutil.copyfile(TASK / 'runtime-candidate-rg/licenses' / name, notices / name)
    license_sources = {'e2fsprogs-copyright.txt': Path('/usr/share/doc/e2fsprogs/copyright'),
                       'GPL-2.txt': Path('/usr/share/common-licenses/GPL-2'),
                       'LGPL-2.txt': Path('/usr/share/common-licenses/LGPL-2')}
    for name, source in license_sources.items():
        shutil.copyfile(source, notices / name)
    save('license-notices.json', {
        'installed_package': package,
        'files': [{'file': str(notices / name), 'source': str(source),
                   'bytes': (notices / name).stat().st_size,
                   'copied_bytes_equal': (notices / name).read_bytes() == source.read_bytes()}
                  for name, source in license_sources.items()],
        'retained_previous_notices': ['ripgrep-copyright.txt', 'QEMU-UTF8-RESOURCE-NOTICE.txt'],
        'base_runtime_component_license_delivery_still_required': True,
    })
    image = CANDIDATE / 'rootfs.squashfs'
    command = ['mksquashfs', str(ROOT), str(image), '-noappend', '-all-root', '-comp', 'zstd',
               '-b', '1048576', '-processors', '6', '-no-progress', '-no-exports',
               '-no-recovery', '-Xcompression-level', '9']
    save('build-command.json', command)
    print(json.dumps({'status': 'building', 'added_paths': added, 'output': str(image)}), flush=True)
    started = time.monotonic()
    with (RECORDS / 'mksquashfs.log').open('wb') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise RuntimeError('Candidate mksquashfs exit ' + str(result.returncode))
    if files_snapshot(ROOT) != after or (TASK / 'runtime/manifest.json').read_bytes() != original_manifest:
        raise RuntimeError('Existing stage or manifest changed during image construction')
    report = {
        'candidate_root': str(image), 'image_bytes': image.stat().st_size,
        'previous_rg_candidate_bytes': previous_candidate_bytes,
        'image_byte_growth_vs_rg_candidate': image.stat().st_size - previous_candidate_bytes,
        'canonical_root_bytes_at_start': json.loads(original_manifest)['squashfs_bytes'],
        'build_seconds': round(time.monotonic() - started, 4), 'exit_code': result.returncode,
        'added_commands': missing, 'staging_added_paths': added,
        'existing_staging_changed': changed, 'source_preservation': source_preservation,
        'complete_current_lhdc_gate_passed': True, 'new_command_execution_loader_passed': True,
        'parent_owns_manifest_qemu_resume_integration': True,
        'full_rom_completion': 'not claimed', 'digests_computed': False,
        'image_mount_readback': False, 'package_installation': False,
    }
    save('result.json', report)
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
