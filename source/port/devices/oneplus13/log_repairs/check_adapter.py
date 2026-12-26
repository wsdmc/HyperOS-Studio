"""Exercise the public adapter against disposable trees, never a ROM project."""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture(root, profile):
    project = root / 'project'
    config = project / profile
    config.mkdir(parents=True)
    for part in ('system', 'system_ext', 'product', 'vendor', 'odm', 'mi_ext', 'mi_product'):
        (project / part).mkdir()
        names = (f'{part}_contexts.txt', f'{part}_fsconfig.txt') if profile == 'DNA_config' else (f'{part}_file_contexts', f'{part}_fs_config')
        (config / names[0]).write_text(f'/{part} u:object_r:system_file:s0\n/{part}/bin/qseelogd u:object_r:system_file:s0\n')
        (config / names[1]).write_text(f'{part} 0 0 0755\n{part}/bin/qseelogd 0 0 0755\n')
    (project / 'system/system').mkdir()
    binary = project / 'system_ext/bin/qseelogd'
    binary.parent.mkdir()
    binary.write_bytes(b'collector')
    rc = project / 'system_ext/etc/init/init.qseelogd.rc'
    rc.parent.mkdir(parents=True)
    rc.write_text('service qseelogd /system_ext/bin/qseelogd\n    class late_start\n    disabled\n')
    return project


def run(port, project, record, lock, extra=None):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
               OP13_LOG_REPAIRS_RECORD_ROOT=str(record), OP13_REPAIR_BUILD_LOCK=str(lock))
    env.pop('TMPDIR', None)
    env.pop('OP13_LOG_REPAIRS_EXPERIMENTS', None)
    env.pop('DEFAULTS_AAPT2', None)
    if extra:env.update(extra)
    return subprocess.run(['bash', str(port / 'port_main.sh'), '--project-dir', str(project),
                           'devices/oneplus13/log_repairs'], env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--hal-input', type=Path, help='Optional current HAL bytes for unchanged-carrier withdrawal regression')
    args = parser.parse_args()
    port = args.port.resolve()
    results = []
    with tempfile.TemporaryDirectory(prefix='op13-adapter-check-', dir='/tmp') as name:
        temporary = Path(name)
        # Persistent module records must also stay outside TMPDIR for UI contracts.
        with tempfile.TemporaryDirectory(prefix='op13-adapter-record-', dir='/root') as record_name:
            records = Path(record_name)
            for profile in ('DNA_config', 'config'):
                root = temporary / profile
                project = fixture(root, profile)
                first = run(port, project, records / (profile + '-first'), temporary / 'build.lock')
                assert first.returncode == 0, first.stdout
                record = records / (profile + '-first')
                events = (record / 'events.tsv').read_text().splitlines()
                ended = [line.split('\t')[1:] for line in events if line.startswith('end\t')]
                assert len(ended) == 8 and all(row[1] == '0' for row in ended), ended
                assert ended[0][0] == 'defaults'
                assert not {'audio-hal','audio-apex','charger-max-w-power','touchfeature-powerkeeper'} & {row[0] for row in ended}
                installed_rc = project / 'system/system/etc/init/bt_trash_log_disable.rc'
                assert installed_rc.is_file()
                assert 'on property:sys.boot_completed=1' in installed_rc.read_text()
                assert 'setprop log.tag.bluetooth S' in installed_rc.read_text()
                assert not (project / 'system_ext/bin/qseelogd').exists()
                assert not (project / 'system_ext/etc/init/init.qseelogd.rc').exists()
                before = {p.relative_to(project).as_posix():p.read_bytes() for p in project.rglob('*') if p.is_file()}
                second = run(port, project, records / (profile + '-second'), temporary / 'build.lock')
                assert second.returncode == 0, second.stdout
                after = {p.relative_to(project).as_posix():p.read_bytes() for p in project.rglob('*') if p.is_file()}
                assert before == after, 'second application changed project bytes'
                results.append({'check':profile + ': public 8-item missing targets + defaults/RC + idempotence','passed':True})
            project = fixture(temporary / 'defaults-fail', 'config')
            invalid = project / 'product/app/Broken/Broken.apk'
            invalid.parent.mkdir(parents=True)
            invalid.write_bytes(b'unknown-apk')
            failure = run(port, project, records / 'defaults-fail', temporary / 'build.lock')
            assert failure.returncode != 0
            events = (records / 'defaults-fail/events.tsv').read_text()
            assert 'begin\taudio-hal\t' not in events
            assert (project / 'system_ext/bin/qseelogd').exists()
            results.append({'check':'defaults rejects unknown APK before mutation and blocks later modules','passed':True})
            project = fixture(temporary / 'withdrawn-targets', 'config')
            withdrawn = (
                'vendor/lib64/libbluetooth_audio_session_aidl_qti.so',
                'system/system/apex/com.android.bt.apex',
                'odm/bin/hw/vendor.oplus.hardware.charger-V12-service',
            )
            for relative in withdrawn:
                target = project / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'unsupported-current-carrier:' + relative.encode())
                target.chmod(0o640)
            before = {relative: ((project / relative).read_bytes(),
                      (project / relative).stat()) for relative in withdrawn}
            execution = run(port, project, records / 'withdrawn-targets', temporary / 'build.lock')
            assert execution.returncode == 0, execution.stdout
            for relative, (data, original) in before.items():
                target = project / relative
                actual = target.stat()
                assert target.read_bytes() == data
                assert (actual.st_ino, actual.st_mode, actual.st_uid, actual.st_gid) == (
                    original.st_ino, original.st_mode, original.st_uid, original.st_gid)
            events = (records / 'withdrawn-targets/events.tsv').read_text()
            assert 'begin\taudio-hal\t' not in events
            assert 'begin\taudio-apex\t' not in events
            assert 'begin\tcharger-max-w-power\t' not in events
            results.append({'check':'withdrawn HAL/APEX/charger inputs remain untouched including inode/mode/owner','passed':True})
            bundle_runner = load(port / 'devices/oneplus13/log_repairs/bundle/run_repairs.py', 'bundle_runner')
            registered = bundle_runner.load_modules()
            assert len(bundle_runner.select_modules(registered, ['all-ready'])) == 8
            for ident in ('audio-hal', 'audio-apex', 'charger-max-w-power', 'touchfeature-powerkeeper'):
                try:
                    bundle_runner.select_modules(registered, [ident])
                except ValueError:
                    pass
                else:
                    raise AssertionError('withdrawn module still selectable: ' + ident)
            results.append({'check':'research runner all-ready retains eight and rejects explicit withdrawn modules','passed':True})
            project = fixture(temporary / 'unsafe', 'config')
            bad_record = project / 'nested-record'
            failure = run(port, project, bad_record, temporary / 'build.lock')
            assert failure.returncode != 0 and (project / 'system_ext/bin/qseelogd').exists()
            results.append({'check':'output overlap rejected before defaults','passed':True})
            provider = load(port / 'devices/oneplus13/log_repairs/policy/generate.py', 'adapter_policy')
            project = fixture(temporary / 'policy', 'config')
            text, state = provider.generate(project)
            assert state['fallback'] and provider.GRANT in text
            manifest = port / 'devices/oneplus13/scheduler_native/config/selinux_bundle.tsv'
            for line in manifest.read_text().splitlines():
                fields = line.split('\t')
                if fields[:2] == ['require','project']:
                    path = project / fields[2]
                    path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_bytes(b'fixture-scheduler')
            text, state = provider.generate(project)
            assert not state['fallback'] and provider.GRANT not in text
            results.append({'check':'exact policy fallback only without active scheduler owner','passed':True})
            heavy = port / 'devices/oneplus13/log_repairs/bundle/coordinator/run_heavy.sh'
            lock_env = dict(os.environ, OP13_REPAIR_BUILD_LOCK=str(temporary / 'nested.lock'))
            nested = subprocess.run(['bash',str(heavy),'bash',str(heavy),'bash','-c','exit 23'],
                                    env=lock_env,capture_output=True,text=True,timeout=5)
            assert nested.returncode == 23, nested.stdout + nested.stderr
            results.append({'check':'real FD9 nested flock reuse and child error propagation','passed':True})
            order = temporary / 'lock-order.txt'
            writer = 'import sys,time; p=sys.argv[1]; label=sys.argv[2]; f=open(p,"a"); f.write(label+"-enter\\n"); f.flush(); time.sleep(.1); f.write(label+"-exit\\n"); f.close()'
            processes = [subprocess.Popen(['bash',str(heavy),'python3','-c',writer,str(order),str(n)],
                         env=lock_env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) for n in range(2)]
            for process in processes:
                output,_ = process.communicate(timeout=5)
                assert process.returncode == 0, output
            lines = order.read_text().splitlines()
            assert lines[0].split('-')[0] == lines[1].split('-')[0]
            assert lines[2].split('-')[0] == lines[3].split('-')[0]
            results.append({'check':'independent public heavy runners serialize using stable lock inode','passed':True})
            project = fixture(temporary / 'experiments-missing', 'config')
            experiments = {'OP13_LOG_REPAIRS_EXPERIMENTS':'framework-ui-logs'}
            execution = run(port,project,records / 'experiments-missing',temporary / 'build.lock',experiments)
            assert execution.returncode == 0, execution.stdout
            summary = json.loads((records / 'experiments-missing/experiments/result.json').read_text())
            assert summary['state'] == 'missing_current_carriers_skipped'
            results.append({'check':'retained framework UI experiment reaches public driver and locally skips absent JAR','passed':True})
            project = fixture(temporary / 'withdrawn-experiment', 'config')
            execution = run(port, project, records / 'withdrawn-experiment', temporary / 'build.lock',
                            {'OP13_LOG_REPAIRS_EXPERIMENTS':'touchfeature-framework'})
            assert execution.returncode != 0
            assert (project / 'system_ext/bin/qseelogd').exists()
            assert not (records / 'withdrawn-experiment/events.tsv').exists()
            direct = subprocess.run(['python3', '-B', str(port / 'devices/oneplus13/log_repairs/boot_experiments.py'),
                                     '--port', str(port), '--project', str(project),
                                     '--record', str(records / 'withdrawn-direct'), '--experiment', 'touchfeature-framework'],
                                    text=True, capture_output=True)
            assert direct.returncode != 0
            assert not (records / 'withdrawn-direct').exists()
            results.append({'check':'withdrawn TouchFeature experiment rejected by adapter and direct driver before mutation','passed':True})
            project = fixture(temporary / 'experiments-unknown', 'config')
            target = project / 'system/system/framework/framework.jar'
            target.parent.mkdir(parents=True)
            target.write_bytes(b'current-unsupported-framework')
            execution = run(port,project,records / 'experiments-unknown',temporary / 'build.lock',experiments)
            assert execution.returncode != 0
            assert (project / 'system_ext/bin/qseelogd').exists()
            assert not (records / 'experiments-unknown/events.tsv').exists()
            results.append({'check':'unknown current boot configuration rejected at umbrella preflight before defaults','passed':True})
            if args.hal_input:
                project = fixture(temporary / 'current-hal', 'DNA_config')
                target = project / 'vendor/lib64/libbluetooth_audio_session_aidl_qti.so'
                target.parent.mkdir(parents=True)
                target.write_bytes(args.hal_input.read_bytes())
                target.chmod(0o640)
                before = target.stat()
                first = run(port, project, records / 'hal-first', temporary / 'build.lock')
                assert first.returncode == 0, first.stdout
                assert target.read_bytes() == args.hal_input.read_bytes()
                unchanged = target.read_bytes()
                info = target.stat()
                assert (info.st_mode,info.st_uid,info.st_gid)==(before.st_mode,before.st_uid,before.st_gid)
                second = run(port, project, records / 'hal-second', temporary / 'build.lock')
                assert second.returncode == 0, second.stdout
                assert target.read_bytes() == unchanged and target.stat().st_ino == info.st_ino
                results.append({'check':'current HAL retained byte-for-byte with mode/owner and repeat inode preserved','passed':True})
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps({'state':'PASS_OFFLINE','checks':results,
                                     'production_tree_executed':False,'adb_used':False}, indent=2) + '\n')
    print(json.dumps(results, ensure_ascii=False))


if __name__ == '__main__':
    main()
