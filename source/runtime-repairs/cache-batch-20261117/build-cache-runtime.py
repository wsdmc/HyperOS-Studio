"""Build a cache-optimized Windows appliance from a temporary overlay view."""
from pathlib import Path
import ast
import datetime
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import time

HERE = Path(__file__).resolve().parent
UI = HERE.parent.parent
OPT = UI.parent/'rust-desktop-linux/optimizations/cache-batch-20261117'
ROOT = Path('/root/op13-rust-runtime-build/root')
PORT = ROOT/'root/oneplus13-hyperos4-work/port'
BASE = UI/'runtime-candidate-usb'
CANDIDATE = UI/'runtime-candidate-cache-final'
BUILD = 'op13-rust-runtime-20261117-zstd-guest-10'
PREVIOUS = 'op13-rust-runtime-20261116-zstd-guest-08'
SCRATCH = Path('/root/op13-windows-cache-build-20261117')

def save(name, value):
    (HERE/name).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n')

def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def measure(root):
    count = size = allocated = 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in files:
            info = (Path(folder)/name).lstat()
            if stat.S_ISREG(info.st_mode):
                count += 1
                size += info.st_size
                allocated += info.st_blocks*512
    return {'files':count, 'logical_bytes':size, 'allocated_bytes':allocated}

if os.getuid() != 0:
    raise SystemExit('Use root in a private mount namespace')
current_ns = os.readlink('/proc/self/ns/mnt')
host_ns = os.readlink('/proc/1/ns/mnt')
if current_ns == host_ns:
    raise SystemExit('Build requires unshare --mount --propagation private')
if ROOT.resolve() != ROOT or not ROOT.is_dir() or (ROOT/'opt/op13/runtime-build-id').read_text().strip() != PREVIOUS:
    raise SystemExit('Frozen Windows root identity differs')
if SCRATCH.exists() or CANDIDATE.exists():
    raise SystemExit('Candidate/scratch already exists; refuse to merge')
manifest = json.loads((BASE/'manifest.json').read_text())
if manifest['build_id'] != PREVIOUS:
    raise SystemExit('Previous packaged runtime differs')
generator = load(OPT/'make_patch.py', 'cache_patch_generator')
sources = generator.build_sources(PORT)
frozen = {relative:(PORT/relative).read_bytes() if old else None for relative, old, new in sources}
if any((PORT/relative).exists() or (PORT/relative).is_symlink() for relative, old in frozen.items() if old is None):
    raise SystemExit('New cache helper unexpectedly already exists in frozen source')
for relative, old, new in sources:
    if relative.endswith('.py'): ast.parse(new)
    else: subprocess.run(['bash', '-n'], input=new, text=True, check=True)
wrapper = HERE/'cache_batch_diagnose.py'
if not wrapper.is_file():
    raise SystemExit('Standalone cache diagnostic source required')
ast.parse(wrapper.read_text())
SCRATCH.mkdir(mode=0o700)
for name in ('upper', 'work', 'view'):
    (SCRATCH/name).mkdir(mode=0o700)
view = SCRATCH/'view'
mounted = False
try:
    subprocess.run(['mount', '-t', 'overlay', 'overlay', '-o',
        'lowerdir='+str(ROOT)+',upperdir='+str(SCRATCH/'upper')+',workdir='+str(SCRATCH/'work')+',index=off', str(view)], check=True)
    mounted = True
    changes = {}
    for relative, old, new in sources:
        changes['root/oneplus13-hyperos4-work/port/'+relative] = new.encode()
    guest = (ROOT/'opt/op13/guest.py').read_text()
    anchor = "        self.command(self.adapter_command('inventory'), 'diagnostic-framework-inventory')\n"
    if guest.count(anchor) != 1:
        raise SystemExit('Original diagnose hook differs')
    guest = guest.replace(anchor, anchor+"        self.command(['python3', '-B', '/opt/op13/cache_batch_diagnose.py', '--work', self.work], 'diagnostic-cache-batch')\n", 1)
    ast.parse(guest)
    changes['opt/op13/guest.py'] = guest.encode()
    changes['opt/op13/runtime-build-id'] = (BUILD+'\n').encode()
    dolby = (ROOT/'opt/op13/dolby_migration.py').read_text()
    old = "RUNTIME_BUILDS = (TO_BUILD, 'op13-rust-runtime-20261116-zstd-guest-08')"
    if dolby.count(old) != 1:
        raise SystemExit('Dolby execution identities differ')
    dolby = dolby.replace(old, old[:-1]+", '"+BUILD+"')", 1)
    ast.parse(dolby)
    changes['opt/op13/dolby_migration.py'] = dolby.encode()
    changes['opt/op13/cache_batch_diagnose.py'] = wrapper.read_bytes()
    for name in ('test_cache_batch.py', 'make_patch.py', 'smoke_integration.py', 'benchmark_cache_batch.py'):
        changes['opt/op13/cache-tests/'+name] = (OPT/name).read_bytes()
    changes['opt/op13/cache-tests/original_boot_cache.py'] = frozen['devices/oneplus13/log_repairs/boot_cache.py']
    for relative, content in changes.items():
        path = view/relative
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name+'.updating')
        temporary.write_bytes(content)
        temporary.chmod(0o755 if relative.endswith(('.py','.sh')) else 0o644)
        os.chown(temporary, 0, 0)
        temporary.replace(path)
        output_source = HERE/'changed-source'/relative
        output_source.parent.mkdir(parents=True, exist_ok=True)
        output_source.write_bytes(content)
    # Validate the actual newly staged scripts before compression. Each report
    # remains separate from prior Linux validation evidence.
    subprocess.run(['python3', '-I', '-B', str(OPT/'test_cache_batch.py'), '--metadata', str(view/'root/oneplus13-hyperos4-work/port/tools/partition_metadata.py'),
                    '--candidate', str(view/'root/oneplus13-hyperos4-work/port/devices/oneplus13/log_repairs/cache_batch_metadata.py'),
                    '--result', str(OPT/'windows-staged-tests-result.json')], check=True)
    subprocess.run(['python3', '-I', '-B', str(OPT/'smoke_integration.py'), '--port', str(PORT),
                    '--installed-port', str(view/'root/oneplus13-hyperos4-work/port'),
                    '--result', str(OPT/'windows-staged-smoke-result.json')], check=True)
    tests = json.loads((OPT/'windows-staged-tests-result.json').read_text())
    smoke = json.loads((OPT/'windows-staged-smoke-result.json').read_text())
    if tests.get('status') != 'passed' or tests.get('check_groups') != 15 or not tests.get('fixtures_cleaned'):
        raise SystemExit('Staged cache boundary tests incomplete')
    if smoke.get('status') != 'passed' or len(smoke.get('checks', [])) != 5 or not smoke.get('fixtures_cleaned'):
        raise SystemExit('Staged full cache integration incomplete')
    migration = load(view/'opt/op13/dolby_migration.py', 'cache_runtime_dolby')
    if migration.runtime_build_id() != BUILD or migration.FROM_BUILD != 'op13-rust-runtime-20261116-zstd-guest-06' or migration.TO_BUILD != 'op13-rust-runtime-20261116-zstd-guest-07':
        raise SystemExit('Dolby migration semantics changed')
    save('source-integration.json', {'runtime_build_id':BUILD, 'changed_files':list(changes),
        'source_root_written':False, 'private_mount_namespace':True,
        'cache_test_groups':15, 'full_synthetic_integration_checks':5, 'dolby_exact_new_identity_accepted':True})
    CANDIDATE.mkdir()
    command = ['mksquashfs', str(view), str(CANDIDATE/'rootfs.squashfs'), '-noappend', '-all-root',
               '-comp', 'zstd', '-b', '1048576', '-processors', '6', '-no-progress', '-no-exports', '-no-recovery', '-Xcompression-level', '9']
    save('build-command.json', command)
    started = time.monotonic()
    with (HERE/'mksquashfs.log').open('wb') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit('New runtime compression failed')
    for relative, old in frozen.items():
        path = PORT/relative
        if (path.read_bytes() if old is not None else None) != old or (old is None and (path.exists() or path.is_symlink())):
            raise SystemExit('Frozen Windows source changed')
    for source in BASE.rglob('*'):
        if source.name in ('manifest.json', 'rootfs.squashfs'): continue
        if source.is_symlink(): raise SystemExit('Unexpected resource symlink')
        destination = CANDIDATE/source.relative_to(BASE)
        if source.is_dir(): destination.mkdir(parents=True, exist_ok=True)
        elif source.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.link(source, destination)
    manifest.update(build_id=BUILD, built_at=datetime.datetime.now().astimezone().isoformat(),
        squashfs_bytes=(CANDIDATE/'rootfs.squashfs').stat().st_size, build_seconds=round(time.monotonic()-started, 3),
        root_measurement=measure(view), port_measurement=measure(view/'root/oneplus13-hyperos4-work/port'))
    manifest['patch_versions']['cache_cleanup'] = 'Literal-prefix indexed preflight and batch metadata; original per-path deletion API retained'
    manifest['root_measurement_basis'] = 'Fresh temporary overlay view after isolated cache-batch and exact guest10 diagnostic/provenance integration'
    manifest['validation']['formal_guest'] = 'Pending actual guest10 packed Windows default diagnostic with 15 cache groups and five integration checks; separate guest09 actual 1699 benchmark retained'
    manifest['validation']['full_selected_rom_pipeline'] = 'No full ROM build rerun for cache optimization; historical evidence retained separately'
    manifest['cache_batch_integration'] = {'test_groups':15, 'integration_checks':5, 'staged_tests_passed':True,
        'actual_windows_guest_test':'pending', 'source_root_unchanged':True, 'cache_only_optimization':True,
        'diagnose_has_synthetic_benchmark':False, 'benchmark_supported':True, 'benchmark_default':False,
        'benchmark_explicit_argument':'--benchmark', 'benchmark_count':1699, 'benchmark_retained_rows':3000,
        'actual_benchmark_evidence':'reports/windows-cache-optimization-20261117/guest09-benchmark/actual-windows-guest-cache-result.json',
        'report':'reports/windows-cache-optimization-20261117'}
    manifest['resume_compatible_builds'] = [PREVIOUS]
    manifest['resume_requires_unstarted_stages'] = ['patch:log-repairs']
    manifest['resume_compatibility_basis'] = 'guest08 upgrades only before log-repairs starts; completed old cache stages otherwise retain old semantics. Dolby execution supports exact guest10 identity with original guest06-to-guest07 migration unchanged.'
    manifest['validation']['reports'].append('reports/windows-cache-optimization-20261117/source-integration.json')
    resources = [p for p in CANDIDATE.rglob('*') if p.is_file()]
    manifest['distribution_measurement'].update(files_without_manifest=len(resources), logical_bytes_without_manifest=sum(p.stat().st_size for p in resources))
    (CANDIDATE/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
    save('build-result.json', {'exit_code':0, 'runtime_build_id':BUILD, 'runtime':str(CANDIDATE),
        'root_bytes':manifest['squashfs_bytes'], 'build_seconds':manifest['build_seconds'],
        'cache_tests_passed':True, 'frozen_source_changed':False, 'rom_img_read':False, 'external_G_accessed':False})
    print('Built Windows cache runtime:', BUILD, manifest['squashfs_bytes'], flush=True)
finally:
    if mounted:
        subprocess.run(['umount', str(view)], check=True)
    if SCRATCH.resolve() != SCRATCH or SCRATCH.parent != Path('/root'):
        raise SystemExit('Unexpected cleanup scratch path')
    shutil.rmtree(SCRATCH)
