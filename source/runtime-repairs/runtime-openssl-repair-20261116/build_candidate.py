"""Add the confirmed missing OpenSSL CLI with the actual installed closure.

Read the current native AVB caller and existing config/provider paths. Probe
public-key reading and non-mutating subcommands; never create replacement keys
or signatures, run ROM phases, refresh sources, or publish a runtime manifest.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

TASK = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
ROOT = Path('/root/op13-rust-runtime-build/root')
PORT = Path('/root/oneplus13-hyperos4-work/port')
RECORDS = TASK / 'validation/runtime-openssl-repair-20261116'
CANDIDATE = TASK / 'runtime-candidate-openssl'
BASE_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
GUEST_PATH = str(PORT / 'devices/oneplus13/camera_c17/tools') + ':' + BASE_PATH
sys.dont_write_bytecode = True


def module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


helpers = module('tools_candidate_helpers', TASK / 'validation/runtime-tools-repair-20261116/build_candidate.py')
build = module('build_root', TASK / 'runtime-build/build_root.py')
source_module = module('source_manifest', TASK / 'runtime-build/source_manifest.py')


def save(name: str, value) -> None:
    (RECORDS / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def probe(name: str, args: list[str], expected=0, input_bytes: bytes | None = None,
          environment: dict | None = None, redact_stdout=False) -> dict:
    command = ['chroot', str(ROOT), *args]
    env = dict(os.environ, PATH=GUEST_PATH, PYTHONDONTWRITEBYTECODE='1')
    for var in ('OPENSSL_CONF', 'OPENSSL_CONF_INCLUDE', 'OPENSSL_MODULES', 'OPENSSL_ENGINES'):
        env.pop(var, None)
    if environment:
        env.update(environment)
    started = time.monotonic()
    result = subprocess.run(command, env=env, input=input_bytes, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=30, check=False)
    stdout = '<public key output omitted>\n' if redact_stdout else result.stdout.decode('utf-8', 'replace')
    (RECORDS / (name + '.stdout.log')).write_text(stdout, encoding='utf-8')
    (RECORDS / (name + '.stderr.log')).write_bytes(result.stderr)
    record = {'name': name, 'command': command, 'exit_code': result.returncode,
              'expected_exit_code': expected, 'seconds': round(time.monotonic() - started, 4),
              'stdout': stdout, 'stderr': result.stderr.decode('utf-8', 'replace'),
              'stdout_bytes': len(result.stdout), 'passed': result.returncode == expected,
              'generated_signature': False}
    if not record['passed']:
        raise RuntimeError('Staged command failed: ' + json.dumps(record))
    if name == 'openssl-rsa-current-project-public-read':
        if not result.stdout.startswith(b'Modulus=') or len(result.stdout) < 128:
            raise RuntimeError('Public RSA modulus parse does not match the avbtool caller')
    return record


def main() -> None:
    if not ROOT.is_dir() or CANDIDATE.exists():
        raise RuntimeError('Requires existing private staging root and absent candidate output')
    RECORDS.mkdir(parents=True, exist_ok=True)
    caller = PORT / 'features/fix_oplus_lhdc/tools/avbtool'
    lifecycle = PORT / 'features/fix_oplus_lhdc/build_native_apex.py'
    storage = PORT / 'features/fix_oplus_lhdc/repack_bt_apex.py'
    source_evidence = {path: path.read_bytes() for path in (caller, lifecycle, storage)}
    if "['openssl', 'rsa', '-in', key_path, '-modulus', '-noout']" not in caller.read_text():
        raise RuntimeError('Original AVB public-key caller changed')
    if "['openssl', 'rsautl', '-sign', '-inkey', self.key_path, '-raw']" not in caller.read_text():
        raise RuntimeError('Original AVB signing caller changed')
    if '"--do_not_generate_fec"' not in storage.read_text():
        raise RuntimeError('Review the current FEC tool dependency before staging')
    before = helpers.files_snapshot(ROOT)
    staged_port = ROOT / str(PORT).lstrip('/')
    before_port = helpers.files_snapshot(staged_port)
    guest_files = {'/opt/op13/guest.py': TASK / 'guest/guest.py',
                   '/opt/op13/pipeline_adapter.py': TASK / 'guest/pipeline_adapter.py',
                   '/sbin/op13-init': TASK / 'guest/appliance-init.sh'}
    before_guest = {name: (ROOT / name.lstrip('/')).read_bytes() for name in guest_files}
    original_manifest = (TASK / 'runtime/manifest.json').read_bytes()
    prior = json.loads((TASK / 'validation/runtime-tools-repair-20261116/result.json').read_text())
    if not prior['complete_current_lhdc_gate_passed'] or prior['existing_staging_changed']:
        raise RuntimeError('Prior LHDC filesystem-tool evidence is not valid')
    source = shutil.which('openssl', path=BASE_PATH)
    if not source or build.guest_resolve(source).is_file():
        raise RuntimeError('Expected installed OpenSSL CLI and absent staged command')
    if 'openssl' not in build.COMMANDS:
        raise RuntimeError('The explicit reproducible command list must retain OpenSSL')
    config_paths = ('/usr/lib/ssl/openssl.cnf', '/etc/ssl/openssl.cnf',
                    '/usr/lib/x86_64-linux-gnu/ossl-modules/legacy.so')
    config_evidence = []
    for name in config_paths:
        staged = build.guest_resolve(name)
        host = Path(name)
        if not staged.is_file() or staged.read_bytes() != host.read_bytes():
            raise RuntimeError('Installed OpenSSL config/provider differs from staging: ' + name)
        config_evidence.append({'guest_path': name, 'staged_resolved_path': str(staged),
                                'installed_source_bytes_equal': True, 'bytes': staged.stat().st_size})
    active_config = build.guest_resolve('/usr/lib/ssl/openssl.cnf').read_text()
    active_lines = '\n'.join(line for line in active_config.splitlines() if not line.lstrip().startswith('#'))
    optional_includes = re.findall(r'(?m)^\s*\.include\s+(\S+)\s*$', active_lines)
    if optional_includes != ['/var/lib/crypto-config/profiles/current/openssl.conf.d', '/etc/ssl/openssl.conf.d']:
        raise RuntimeError('Review new OpenSSL config include paths')
    for name in optional_includes:
        if Path(name).exists() or build.guest_resolve(name).exists():
            raise RuntimeError('Review populated OpenSSL config include directory: ' + name)
        config_evidence.append({'guest_path': name, 'installed_and_staged_optional_include_absent': True})
    if 'fips = ' in active_lines or 'legacy = ' in active_lines:
        raise RuntimeError('Review new active OpenSSL config/provider dependencies')
    copier = build.Copier()
    copier.copy(source)
    # The existing module is loaded via dlopen, so follow its closure explicitly.
    copier.enqueue(build.guest_resolve('/usr/lib/x86_64-linux-gnu/ossl-modules/legacy.so'))
    copier.close()
    checks = [
        probe('openssl-version', ['/usr/bin/openssl', 'version', '-a']),
        probe('openssl-cli-loader', ['/lib64/ld-linux-x86-64.so.2', '--list', '/usr/bin/openssl']),
        probe('openssl-default-provider-config', ['/usr/bin/openssl', 'list', '-providers'],
              environment={'OPENSSL_CONF': '/usr/lib/ssl/openssl.cnf'}),
        probe('openssl-default-legacy-provider-load', ['/usr/bin/openssl', 'list', '-providers',
                                                     '-provider', 'default', '-provider', 'legacy']),
        probe('openssl-rsa-command', ['/usr/bin/openssl', 'rsa', '-help']),
        probe('openssl-rsautl-command', ['/usr/bin/openssl', 'rsautl', '-help']),
        probe('openssl-asn1parse-command', ['/usr/bin/openssl', 'asn1parse', '-help']),
        probe('openssl-rsa-current-project-public-read', ['/usr/bin/openssl', 'rsa', '-in',
              str(PORT / 'features/fix_oplus_lhdc/keys/com.android.bt.avb.pem'), '-modulus', '-noout'], redact_stdout=True),
        # The actual avbtool extraction method writes to an in-memory stream.
        # It reads the existing key and computes its public encoding; no new
        # signature, key, ROM/APEX image or digest is created by this probe.
        probe('avbtool-current-extract-public-key', ['/usr/bin/python3', '-B', '-c',
              "import io,runpy; ns=runpy.run_path(" + repr(str(caller)) + ",run_name='op13_dependency_probe'); "
              "out=io.BytesIO(); ns['Avb']().extract_public_key(" +
              repr(str(PORT / 'features/fix_oplus_lhdc/keys/com.android.bt.avb.pem')) +
              ",out); count=len(out.getvalue()); print('public_encoding_bytes='+str(count)); assert count>256" ]),
    ]
    command_names = ['bash', 'python3', 'openssl', 'java', 'javac', 'jar', 'zip', 'unzip',
                     'debugfs', 'e2fsck', 'resize2fs', 'truncate', 'patchelf', 'readelf',
                     'cp', 'rm', 'mkdir', 'realpath', 'dirname', 'basename', 'cmp', 'sed',
                     'grep', 'awk', 'find', 'aapt2']
    checks.append(probe('direct-native-following-command-resolution', ['/usr/bin/python3', '-B', '-c',
        'import json,shutil; names=' + repr(command_names) + '; '
        'found={n:shutil.which(n) for n in names}; print(json.dumps(found)); assert all(found.values()),found']))
    zipalign = str(PORT / 'host_tools/sdk-build-tools/zipalign')
    checks.append(probe('lifecycle-zipalign-loader', ['/lib64/ld-linux-x86-64.so.2', '--list', zipalign]))
    checks.append(probe('later-camera-aapt2-version', [str(PORT / 'devices/oneplus13/camera_c17/tools/aapt2'), 'version']))
    command_review = {
        'immediate_lifecycle': {'openssl_rsa_current_key_read': 'passed',
                               'openssl_rsautl_raw_sign_subcommand': 'present; help passed; no signature generated',
                               'avbtool': 'extract_public_key passed using original source and existing key',
                               'zipalign': 'current source path and loader closure passed',
                               'ext_tools': 'reuse previously passed guest03 evidence'},
        'later_literal_inventory': 'validation/runtime-openssl-repair-20261116/active-command-inventory.json',
        'inventory_missing_review': {
            'aapt2': 'Guest prepends existing camera_c17/tools to PATH; actual aapt2 version passed',
            'adb': 'camera_capture is optional read-only ADB export; offline build consumes saved text and never calls ADB',
            'fec': 'Current sign_payload already passes --do_not_generate_fec; that existing source behavior was not changed',
            'taskkill': 'Windows-only cancellation branch; guest is POSIX and uses process-group signals',
            'openssl': 'Confirmed active missing command repaired here',
        },
        'runtime_source_or_stage_reduction': False,
        'unnecessary_engine_files_added': False,
        'dynamic_engine_reason': 'Current config and AVB RSA path use no ENGINE; default provider is compiled into libcrypto and legacy module already staged',
        'limit': 'Focused literal calls and explicit paths only; does not claim future phases or all ROM work succeeded',
    }
    after = helpers.files_snapshot(ROOT)
    added = sorted(set(after) - set(before))
    changed = sorted(name for name, value in before.items() if after.get(name) != value)
    if changed or added != ['usr/bin/openssl']:
        raise RuntimeError('Unexpected staging changes: ' + repr({'added': added, 'changed': changed}))
    inventories = [source_module.sources(path) for path in (source_module.WINDOWS, PORT, staged_port)]
    source_paths = sorted(set.union(*inventories))
    different = []
    for name in source_paths:
        values = [source_module.text(path / name) for path in (source_module.WINDOWS, PORT, staged_port)]
        if not values[0] == values[1] == values[2]:
            different.append(name.as_posix())
    preservation = {
        'all_existing_stage_files_links_inode_size_mtime_owner_mode_unchanged': not changed,
        'whole_staged_port_unchanged': before_port == helpers.files_snapshot(staged_port),
        'guest_three_files_byte_unchanged': all((ROOT / name.lstrip('/')).read_bytes() == data
                                              for name, data in before_guest.items()),
        'guest_three_current_sources_equal': all(source_module.text(path) == before_guest[name].replace(b'\r\n', b'\n')
                                                 for name, path in guest_files.items()),
        'all_308_selected_sources_equal': len(source_paths) == 308 and not different,
        'native_avb_source_files_unchanged': all(path.read_bytes() == data for path, data in source_evidence.items()),
        'canonical_runtime_manifest_unchanged': (TASK / 'runtime/manifest.json').read_bytes() == original_manifest,
    }
    if not all(preservation.values()):
        raise RuntimeError('Source preservation failed: ' + repr(preservation))
    package = subprocess.check_output(['dpkg-query', '-W', '-f=${Package} ${Version}', 'openssl'], text=True)
    save('staging-addition.json', {'builder_distribution': 'Ubuntu-26.04', 'installed_package': package,
        'source_openssl': source, 'source_bytes': Path(source).stat().st_size,
        'added_paths': added, 'changed_existing_paths': changed,
        'existing_stage_files_links_compared': len(before), 'elf_closure': copier.dependencies,
        'config_provider_evidence': config_evidence, 'checks': checks,
        'checked_source_files': len(source_paths), 'source_different': different,
        'source_preservation': preservation, 'command_review': command_review,
        'digests_computed': False, 'package_installation': False, 'generated_signature': False})
    CANDIDATE.mkdir()
    shutil.copytree(TASK / 'runtime-candidate-tools/licenses', CANDIDATE / 'licenses')
    notices = CANDIDATE / 'licenses'
    license_sources = {'openssl-copyright.txt': Path('/usr/share/doc/openssl/copyright'),
                       'Apache-2.0.txt': Path('/usr/share/common-licenses/Apache-2.0')}
    for name, path in license_sources.items():
        shutil.copyfile(path, notices / name)
    save('license-notices.json', {'installed_package': package,
        'files': [{'file': str(notices / name), 'source': str(path), 'bytes': (notices / name).stat().st_size,
                   'copied_bytes_equal': (notices / name).read_bytes() == path.read_bytes()}
                  for name, path in license_sources.items()],
        'previous_candidate_notices_retained': True, 'base_runtime_component_delivery_still_required': True})
    image = CANDIDATE / 'rootfs.squashfs'
    previous_bytes = (TASK / 'runtime-candidate-tools/rootfs.squashfs').stat().st_size
    command = ['mksquashfs', str(ROOT), str(image), '-noappend', '-all-root', '-comp', 'zstd',
               '-b', '1048576', '-processors', '6', '-no-progress', '-no-exports',
               '-no-recovery', '-Xcompression-level', '9']
    save('build-command.json', command)
    print(json.dumps({'status': 'building', 'output': str(image), 'added_paths': added}), flush=True)
    started = time.monotonic()
    with (RECORDS / 'mksquashfs.log').open('wb') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise RuntimeError('Candidate image build exit ' + str(result.returncode))
    if helpers.files_snapshot(ROOT) != after or (TASK / 'runtime/manifest.json').read_bytes() != original_manifest:
        raise RuntimeError('Stage or manifest changed during build')
    report = {'candidate_root': str(image), 'image_bytes': image.stat().st_size,
              'previous_guest03_candidate_bytes': previous_bytes,
              'image_byte_growth_vs_guest03': image.stat().st_size - previous_bytes,
              'build_seconds': round(time.monotonic() - started, 4), 'exit_code': result.returncode,
              'staging_added_paths': added, 'existing_staging_changed': changed,
              'source_preservation': preservation, 'openssl_original_public_key_call_passed': True,
              'config_default_legacy_provider_passed': True, 'native_following_paths_passed': True,
              'generated_signature': False, 'signing_substitute_created': False,
              'digests_computed': False, 'image_mount_readback': False, 'package_installation': False,
              'parent_owns_guest04_manifest_compatibility_resume': True,
              'full_rom_completion': 'not claimed'}
    save('result.json', report)
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
