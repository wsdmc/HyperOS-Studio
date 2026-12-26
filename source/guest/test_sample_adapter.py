"""Development fixture: exercises guest orchestration with real EROFS packing.

It is deliberately separate from shipped pipeline_adapter.py. Its tiny phase
operations are sample tests and do not stand in for real ROM patch validation.
"""
from pathlib import Path
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action')
    parser.add_argument('--port', type=Path)
    parser.add_argument('--work', type=Path)
    parser.add_argument('--job', type=Path)
    parser.add_argument('--name')
    parser.add_argument('--attempt', type=int, default=1)
    args = parser.parse_args()
    work, port = args.work, args.port
    project = work / 'project'
    device = port / 'devices/oneplus13'
    sys.path.insert(0, str(device))
    pack = load('test_original_pack', device / 'pack_partitions.py')
    record = work / 'records/sample'
    record.mkdir(parents=True, exist_ok=True)
    if args.action == 'bootstrap':
        (record / 'bootstrap.json').write_text(json.dumps({'sample_only': True}))
        sp_tool = load('test_security_patch', device / 'security_patch.py')
        sp_report = work / 'records/entry/security-patch.json'
        sp_report.parent.mkdir(parents=True, exist_ok=True)
        sp_tool.run(project, sp_report, apply=True)
    elif args.action == 'phase':
        if args.name == 'display' and not (work / 'records/allow-display').exists():
            child = subprocess.Popen([sys.executable, '-c',
                'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(300)'])
            (record / 'silent-child.pid').write_text(str(child.pid))
            time.sleep(300)
            child.wait()
        value = project / 'system/system/sample-phase-order.txt'
        lines = value.read_text().splitlines() if value.exists() else []
        if args.name not in lines:
            value.write_text('\n'.join(lines + [args.name]) + '\n')
        # Metadata and a current-project carrier remain real overlay writes.
        fsconfig = project / 'config/system_fs_config'
        if 'system/system/sample-phase-order.txt ' not in fsconfig.read_text():
            with fsconfig.open('a') as output:
                output.write('system/system/sample-phase-order.txt 0 0 0644\n')
        (record / (args.name + '.json')).write_text(json.dumps({'phase': args.name, 'attempt': args.attempt}))
        if args.name == 'policy':
            runtime = Path('/root/oneplus13-hyperos4-work/port/devices/oneplus13/policy_tools/xiaomi-runtime')
            cil = record / 'test-policy.cil'
            cil.write_text('''(class file (read))
(classorder (file))
(sid kernel)
(sidorder (kernel))
(user system_u)
(role system_r)
(role object_r)
(type fixture_file)
(type fixture_domain)
(userrole system_u system_r)
(userrole system_u object_r)
(roletype system_r fixture_domain)
(roletype object_r fixture_file)
(sensitivity s0)
(sensitivityorder (s0))
(level l0 (s0))
(levelrange lr (l0 l0))
(userlevel system_u l0)
(userrange system_u lr)
(context kernel_context (system_u system_r fixture_domain lr))
(sidcontext kernel kernel_context)
(allow fixture_domain fixture_file (file (read)))
''')
            commands = []
            for variant in ('normal', 'debug'):
                output = record / ('policy-' + variant)
                fctx_out = record / ('fctx-' + variant)
                if os.name == 'nt':
                    secilc_bin = shutil.which('secilc')
                    if not secilc_bin and os.environ.get('OP13_RUNTIME_ROOT'):
                        cand = Path(os.environ['OP13_RUNTIME_ROOT']) / 'tools/bin/secilc.exe'
                        if cand.is_file():
                            secilc_bin = str(cand)
                    if not secilc_bin:
                        raise RuntimeError('Missing native secilc on Windows')
                    command = [secilc_bin, '-m', '-M', 'true',
                               '-c', '33', '-o', str(output), '-f', str(fctx_out), str(cil)]
                else:
                    command = ['qemu-aarch64', '-L', str(runtime), '-E',
                               'LD_LIBRARY_PATH=' + str(runtime / 'system/lib64/bootstrap'),
                               str(runtime / 'system/bin/secilc'), '-m', '-M', 'true',
                               '-c', '33', '-o', str(output), '-f', '/dev/null', str(cil)]
                result = subprocess.run(command, capture_output=True, text=True)
                commands.append({'command': command, 'exit_code': result.returncode,
                                 'stdout': result.stdout, 'stderr': result.stderr})
                if result.returncode:
                    (record / 'compiler-result.json').write_text(json.dumps(commands, indent=2))
                    raise RuntimeError('Sample current Xiaomi policy compilation failed: ' + result.stderr)
            (record / 'compiler-result.json').write_text(json.dumps(commands, indent=2))
            installed = work / 'records/entry/policy/policy-installed.json'
            installed.parent.mkdir(parents=True, exist_ok=True)
            installed.write_text(json.dumps({'compiled': True, 'project_written': True,
                'project': str(project), 'sample_only': True,
                'policy_identity_kind': 'local_stat_v1; freshness only, no digest',
                'policy_input_identity': pack.collect_policy_identity(project)}))
    elif args.action == 'pack':
        adapter = load('test_production_adapter', Path(__file__).with_name('pipeline_adapter.py'))
        adapter.Framework(port, work).rebind_policy_after_remount()
        command = [sys.executable, '-B', str(device / 'pack_partitions.py'),
                   '--project', str(project), '--out', str(work / 'out'),
                   '--policy-record', str(work / 'records/entry/policy/policy-installed.json'),
                   '--security-patch-record', str(work / 'records/entry/security-patch.json'),
                   '--record-dir', str(record / 'pack'), '--part', args.name]
        subprocess.run(command, check=True)
    else:
        raise ValueError('Unexpected sample adapter action')


if __name__ == '__main__':
    main()
