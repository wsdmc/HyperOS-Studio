"""Appliance lifecycle adapter for the current, unmodified OnePlus13 framework.

This file owns orchestration only. Patch modules, APK transactions, metadata
helpers, reference merges and the selected Xiaomi secilc remain authoritative.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

if os.name == 'nt':
    import win_native_compat
    win_native_compat.install()

GUEST_DIR = Path(__file__).resolve().parent

IMAGE_PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')
RECORD_SUFFIXES = {'.json', '.jsonl', '.log', '.txt', '.md', '.patch', '.diff',
                   '.tsv', '.csv', '.cil', '.rule', '.props', '.prop'}


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix='.guest-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError('Cannot load framework module: ' + str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Framework:
    def __init__(self, port: Path, work: Path):
        self.port = port.resolve(strict=True)
        self.work = work.resolve(strict=True)
        self.project = self.work / 'project'
        self.base = self.work / 'inputs/base'
        self.donor = self.work / 'inputs/donor'
        sources_manifest = self.project / '.port-sources.json'
        if not self.base.is_dir() and sources_manifest.is_file():
            saved_sources = json.loads(sources_manifest.read_text(encoding='utf-8'))
            if isinstance(saved_sources, dict) and saved_sources.get('schema') == 1:
                self.base = Path(saved_sources['base'])
                self.donor = Path(saved_sources['donor'])
        self.record = self.work / 'records/entry'
        self.config_path = self.record / 'guest-pipeline.json'
        self.device = self.port / 'devices/oneplus13'
        sys.path.insert(0, str(self.device))
        self.entry = load_module('op13_guest_current_entry', self.device / 'entry.py')
        self.sources = load_module('op13_guest_source_inputs', self.device / 'source_inputs.py')
        self.phases = tuple(self.entry.PHASE_ORDER)
        if (len(self.phases) != len(set(self.phases)) or 'tango' not in self.phases
                or 'usb' not in self.phases or self.phases[-1] != 'policy'):
            raise RuntimeError('Bundled framework phase order is incomplete')
        if self.phases.index('usb') < self.phases.index('log-repairs'):
            raise RuntimeError('USB must follow all carrier writers and log repairs')

    def run(self, arguments, env=None) -> None:
        subprocess.run(list(map(str, arguments)), check=True, env=env)

    def config(self) -> dict:
        value = json.loads(self.config_path.read_text(encoding='utf-8'))
        if (value.get('schema') != 1 or value.get('project') != str(self.project)
                or value.get('phases') != list(self.phases)):
            raise ValueError('Pipeline record does not match this framework/project')
        return value

    def environment(self, runtime=None) -> dict:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                   ACCOUNT_SOURCE_ROOT=str(self.device / 'sources/account'))
        existing_pp = env.get('PYTHONPATH', '')
        guest_pp = str(GUEST_DIR)
        if guest_pp not in existing_pp.split(os.pathsep):
            env['PYTHONPATH'] = guest_pp + (os.pathsep + existing_pp if existing_pp else '')
        self.sources.configure_environment(env, self.project, self.record,
                                           self.base, self.donor)
        for key in ('OP13_LOG_REPAIRS_RECORD_ROOT', 'OP13_NATIVE_RUNTIME_RECORD',
                    'DEVICE_DISPLAY_NAME',
                    'DEVICE_IDENTITY_PROP', 'APK_PATCHER_SESSION_DIR', 'SESSION_DIR'):
            env.pop(key, None)
        if self.config_path.is_file():
            config = self.config()
            env['OP13_LOG_REPAIRS_EXPERIMENTS'] = ','.join(config['log_experiments'])
        if runtime is not None:
            env['OP13_RUNTIME_RECORD_DIR'] = str(runtime)
        return env

    def rebind_after_remount(self) -> None:
        """Adjust only an ephemeral overlay device number, never changed inputs."""
        path = self.record / 'native-phase-records.json'
        if not path.is_file():
            return
        state = json.loads(path.read_text())
        old = state.get('binding')
        current = self.entry.project_binding(self.project)
        if old == current:
            return
        if not isinstance(old, dict) or {k: v for k, v in old.items() if k != 'device'} != {
                k: v for k, v in current.items() if k != 'device'}:
            raise ValueError('Native record belongs to a changed project or ROM inputs')
        state['binding'] = current
        state.setdefault('appliance_remounts', []).append({
            'time': time.time(), 'old_device': old['device'],
            'new_device': current['device'], 'inode_and_sources_unchanged': True})
        atomic_json(path, state)

    def bootstrap(self, job: dict) -> None:
        self.record.mkdir(parents=True, exist_ok=True)
        self.rebind_after_remount()
        security_patch_date = job.get('security_patch_date') if isinstance(job, dict) else None
        if security_patch_date is not None and not isinstance(security_patch_date, str):
            raise ValueError('Invalid job security_patch_date')
        config = {'schema': 1, 'project': str(self.project),
                  'phases': list(self.phases),
                  'log_experiments': self.entry.configured_log_experiments(),
                  'runtime_record': str(self.record / 'runtime'),
                  'references': True,
                  'security_patch_date': security_patch_date,
                  'framework_entry': str(self.device / 'entry.py')}
        atomic_json(self.config_path, config)
        env = self.environment()
        self.entry.selected_native_policies(self.record, self.project)
        self.entry.invalidate_policy_record(self.record / 'policy/policy-installed.json',
                                           self.project, 'Appliance ROM patch execution started')
        properties = ('system/system/build.prop', 'system_ext/etc/build.prop',
                      'product/etc/build.prop', 'vendor/build.prop',
                      'odm/etc/build.prop', 'odm/build.prop')
        command = [sys.executable, '-B', self.port / 'tools/normalize_props.py',
                   '--root', self.project]
        for relative in properties:
            command += ['--file', relative]
        self.run(command + ['--report', self.record / 'prop-normalization.json', '--apply'], env)
        sp_command = [sys.executable, '-B', self.device / 'security_patch.py',
                      '--project', self.project, '--record', self.record / 'security-patch.json',
                      '--apply']
        if security_patch_date is not None:
            sp_command += ['--target-date', security_patch_date]
        self.run(sp_command, env)
        # Preserve the real entry's scheduler reference bootstrap before writers.
        scheduler = load_module('op13_guest_scheduler_reference',
                                self.device / 'scheduler_native/policy/generate.py')
        missing, _ = scheduler.missing_original_types(self.project)
        if missing:
            policy = self.entry.combined_native_policy(
                self.record, self.entry.selected_native_policies(self.record, self.project))
            command = [sys.executable, '-B', self.device / 'policy_merge.py',
                       '--project', self.project, '--record', self.record / 'scheduler-reference-bootstrap',
                       '--runtime-record', config['runtime_record'], '--include-reference-sources']
            if policy:
                command += ['--native-policy', policy]
            self.run(command, env)
            missing, _ = scheduler.missing_original_types(self.project)
            if missing:
                raise RuntimeError('Original scheduler policy types missing after reference import: '
                                   + ', '.join(missing))
        config['bootstrapped'] = True
        atomic_json(self.config_path, config)

    def fresh_native_record(self, attempt: int) -> None:
        path = self.record / 'native'
        if not path.exists():
            return
        if path.is_symlink() or not path.resolve().is_relative_to(self.record.resolve()):
            raise ValueError('Unsafe failed native record')
        archive = self.record / 'failed-native-records' / ('before-attempt-' + str(attempt))
        # Move diagnostics/evidence, not a tree backup. Candidates reconstruct
        # from current project carriers through the original transaction helper.
        for directory, dirs, files in os.walk(path, followlinks=False):
            dirs[:] = [name for name in dirs if not (Path(directory) / name).is_symlink()
                       and name not in {'decoded', 'resources', 'res', 'smali', 'build', 'classes'}
                       and not name.startswith('smali_')]
            for name in files:
                source = Path(directory) / name
                if source.is_symlink() or source.suffix.lower() not in RECORD_SUFFIXES:
                    continue
                target = archive / source.relative_to(path)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, target)
        if os.name == 'nt':
            win_native_compat.fast_rmtree(path)
        else:
            shutil.rmtree(path)

    def phase(self, name: str, attempt: int) -> None:
        if name not in self.phases:
            raise ValueError('Unsupported current framework phase')
        config = self.config()
        if not config.get('bootstrapped'):
            raise RuntimeError('Missing successful pipeline bootstrap')
        self.rebind_after_remount()
        attempt_root = self.record / 'phases' / name / ('attempt-' + str(attempt))
        runtime = attempt_root / 'runtime'
        attempt_root.mkdir(parents=True, exist_ok=True)
        env = self.environment(runtime)
        # The original entry invalidates policy before an apply selection.
        self.entry.invalidate_policy_record(self.record / 'policy/policy-installed.json',
                                           self.project, 'Appliance phase: ' + name)
        if name == 'native':
            if attempt > 1:
                self.fresh_native_record(attempt)
            output = self.record / 'native'
            self.entry.record_native_phase(self.record, self.project, name, output, 'running')
            self.run([sys.executable, '-B', self.device / 'native_integration.py',
                      '--project', self.project, '--record', output], env)
            self.entry.record_native_phase(self.record, self.project, name, output, 'succeeded')
        elif name == 'policy':
            command = [sys.executable, '-B', self.device / 'policy_merge.py',
                       '--project', self.project, '--record', self.record / 'policy',
                       '--runtime-record', config['runtime_record']]
            policy = self.entry.combined_native_policy(
                self.record, self.entry.selected_native_policies(self.record, self.project))
            if policy:
                command += ['--native-policy', policy]
            command += ['--include-reference-sources']
            self.run(command, env)
        else:
            if name == 'native-runtime':
                output = attempt_root / 'native-runtime/output'
                env['OP13_NATIVE_RUNTIME_RECORD'] = str(output)
                self.entry.record_native_phase(self.record, self.project, name, output, 'running')
            if name == 'log-repairs':
                # Current log preflight requires a fresh record outside TMPDIR.
                env['OP13_LOG_REPAIRS_RECORD_ROOT'] = str(attempt_root / 'log-repairs')
            self.run([sys.executable, '-B', self.device / 'run_port_modules.py', name,
                      '--project', self.project, '--port', self.port, '--record-dir', runtime], env)
            if name == 'native-runtime':
                self.entry.record_native_phase(self.record, self.project, name, output, 'succeeded')
            if name == 'runtime':
                config['runtime_record'] = str(runtime)
                atomic_json(self.config_path, config)
        complete = self.record / 'guest-phase-completions.json'
        ledger = json.loads(complete.read_text()) if complete.is_file() else {}
        ledger[name] = {'status': 'succeeded', 'attempt': attempt, 'time': time.time()}
        atomic_json(complete, ledger)

    def rebind_policy_after_remount(self) -> None:
        pack = load_module('op13_guest_pack_freshness', self.device / 'pack_partitions.py')
        path = self.record / 'policy/policy-installed.json'
        record = json.loads(path.read_text())
        old = record.get('policy_input_identity')
        if not isinstance(old, dict):
            raise RuntimeError('Final policy has no local input identity')
        current = pack.collect_policy_identity(self.project)
        if current == old:
            return
        def persistent(value):
            return {name: {key: field for key, field in info.items() if key != 'st_dev'}
                    for name, info in value.items()}
        if persistent(old) != persistent(current):
            raise RuntimeError('Policy inputs changed; resume from policy before packaging')
        record['policy_input_identity'] = current
        record.setdefault('appliance_remounts', []).append({
            'time': time.time(), 'only_overlay_device_number_changed': True})
        atomic_json(path, record)

    def pack(self, part: str) -> None:
        if part not in IMAGE_PARTS:
            raise ValueError('Unsupported image partition')
        self.config()
        self.rebind_after_remount()
        self.rebind_policy_after_remount()
        # Use the original non-engineering pack command and its policy gate.
        self.run([sys.executable, '-B', self.device / 'pack_partitions.py',
                  '--project', self.project, '--out', self.work / 'out',
                  '--policy-record', self.record / 'policy/policy-installed.json',
                  '--record-dir', self.record / 'pack', '--part', part,
                  '--security-patch-record', self.record / 'security-patch.json'], self.environment())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('bootstrap', 'phase', 'pack', 'inventory'))
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--job', type=Path)
    parser.add_argument('--name')
    parser.add_argument('--attempt', type=int, default=1)
    args = parser.parse_args()
    framework = Framework(args.port, args.work)
    if args.action == 'inventory':
        print(json.dumps({'phases': framework.phases, 'groups': framework.entry.GROUPS,
                          'log_experiments': framework.entry.configured_log_experiments()},
                         ensure_ascii=False))
    elif args.action == 'bootstrap':
        if args.job is None:
            parser.error('bootstrap requires --job')
        framework.bootstrap(json.loads(args.job.read_text()))
    elif args.action == 'phase':
        framework.phase(args.name, args.attempt)
    else:
        framework.pack(args.name)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as error:
        print('Pipeline stage stopped: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
