"""Original-framework bootstrap and strict remount-freshness sample tests.

No real ROM patches, source writes, IMG reads, or hashes. The production
adapter executes the actual normalize/selection/kernel gate and pack guards.
"""
from __future__ import annotations

import ast
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


test = load('adapter_test_helpers', HERE / 'test_guest_integration.py')
adapter = load('adapter_under_test', HERE / 'pipeline_adapter.py')
guest = test.guest


def prepare_dna(fixture):
    for label in ('base', 'donor'):
        normal = fixture / label / 'config'
        dna = fixture / label / 'DNA_config'
        dna.mkdir()
        for path in normal.iterdir():
            name = path.name.replace('_fs_config', '_fsconfig.txt').replace('_file_contexts', '_contexts.txt')
            shutil.copyfile(path, dna / name)
        # Deliberately conflicting secondary profile proves DNA priority.
        (normal / 'system_fs_config').write_text('secondary-profile-must-not-be-selected 0 0 0600\n')
        (normal / 'system_file_contexts').write_text('secondary-profile-must-not-be-selected\n')
    return fixture


def run(report_root):
    root = Path(tempfile.mkdtemp(prefix='adapter-', dir=test.TEST_ROOT))
    fixture = prepare_dna(test.create_fixture(root / 'synthetic-source', payload_megabytes=1))
    required = load('test_scheduler_provider', test.FRAMEWORK / 'devices/oneplus13/scheduler_native/policy/generate.py')
    _, scheduler_types = required.missing_original_types(fixture / 'donor')
    cil = fixture / 'donor/system/system/etc/selinux/fixture.cil'
    with cil.open('a') as output:
        output.write(''.join('(type ' + name + ')\n' for name in scheduler_types))
    report = {'sample_only': True, 'full_rom_patch_verified': False, 'checks': [],
              'hashes_calculated': False, 'generated_img_readback_performed': False, 'root': str(root)}
    def check(label, condition, **extra):
        assert condition, label
        report['checks'].append(dict(name=label, passed=True, **extra))
    with test.dedicated_test_mount(root) as work:
        with test.host_server(root / 'host', {'action': 'build', 'job_id': 'adapter-bootstrap',
                'retain_work': True},
                test.archive_tree(fixture)) as host:
            transport = guest.Transport('http://127.0.0.1:' + str(host.server_port), 'abcd')
            worker = guest.Worker(transport, work, test.FRAMEWORK)
            worker.initialize(host.job)
            try:
                worker.receive_inputs()
                worker.assemble()
                framework = adapter.Framework(test.FRAMEWORK, work)
                primary = (work / 'project/config/system_fs_config').read_text()
                check('dna-profile-priority-over-conflicting-config', 'system/system/target ' in primary
                      and 'secondary-profile-must-not-be-selected' not in primary)
                framework.bootstrap(host.job)
                config = framework.config()
                check('production-bootstrap-completes-current-normalize-and-source-binding',
                      config.get('bootstrapped') is True and config['phases'] == list(worker.phase_order))
                environment = framework.environment(work / 'records/target-runtime')
                expected_base = str((work / 'inputs/base').resolve())
                expected_donor = str((work / 'inputs/donor').resolve())
                check('environment-binds-selected-inputs-and-private-records',
                      environment['OP13_COLOROS_ROOT'] == expected_base
                      and environment['OP13_XIAOMI_ROOT'] == expected_donor
                      and environment['OP13_RUNTIME_RECORD_DIR'] == str(work / 'records/target-runtime')
                      and environment['PORT_BASE_IDENTITY_FILE'] == str(work / 'records/entry/selected-base-identity.prop'))
                check('bootstrap-preserves-inputs',
                      (work / 'inputs/base/odm/etc/build.prop').read_text()
                      == (fixture / 'base/odm/etc/build.prop').read_text())
                # Real native entry binding with empty phases: remount mutates
                # only overlay st_dev and cannot silently accept new sources.
                old_binding = framework.entry.project_binding(work / 'project')
                native_record = work / 'records/entry/native-phase-records.json'
                adapter.atomic_json(native_record, {'schema': 1, 'binding': old_binding, 'phases': {}})
                pack = load('adapter_test_original_pack', test.FRAMEWORK / 'devices/oneplus13/pack_partitions.py')
                policy_record = work / 'records/entry/policy/policy-installed.json'
                old_policy_identity = pack.collect_policy_identity(work / 'project')
                adapter.atomic_json(policy_record, {'compiled': True, 'project_written': True,
                    'project': str(work / 'project'), 'sample_only': True,
                    'policy_identity_kind': 'local_stat_v1; freshness only, no digest',
                    'policy_input_identity': old_policy_identity})
                worker.unmount_all()
                worker.mount_project()
                framework.rebind_after_remount()
                framework.rebind_policy_after_remount()
                new_binding = json.loads(native_record.read_text())['binding']
                new_policy_identity = json.loads(policy_record.read_text())['policy_input_identity']
                check('native-binding-remount-keeps-inode-and-source-selection',
                      {key: value for key, value in old_binding.items() if key != 'device'}
                      == {key: value for key, value in new_binding.items() if key != 'device'},
                      old_device=old_binding['device'], new_device=new_binding['device'])
                check('policy-remount-keeps-inode-size-mtime',
                      {name: {key: value for key, value in row.items() if key != 'st_dev'}
                       for name, row in old_policy_identity.items()}
                      == {name: {key: value for key, value in row.items() if key != 'st_dev'}
                          for name, row in new_policy_identity.items()})
                accepted = pack.validate_policy_record((work / 'project').resolve(), policy_record)
                check('original-nonengineering-policy-gate-accepts-remount', accepted['compiled'] is True)
                bad_binding = dict(new_binding, sources=dict(new_binding['sources'], donor=str(work / 'other')))
                state = json.loads(native_record.read_text())
                state['binding'] = bad_binding
                adapter.atomic_json(native_record, state)
                try:
                    framework.rebind_after_remount()
                    rejected = False
                except ValueError:
                    rejected = True
                check('remount-never-rebinds-changed-source-selection', rejected)
                state['binding'] = new_binding
                adapter.atomic_json(native_record, state)
                changed = work / 'project/system/system/etc/selinux/fixture.cil'
                with changed.open('a') as output:
                    output.write('(type later_change)\n')
                try:
                    framework.rebind_policy_after_remount()
                    rejected = False
                except RuntimeError:
                    rejected = True
                check('remount-never-rebinds-changed-policy', rejected)
                try:
                    pack.validate_policy_record((work / 'project').resolve(), policy_record)
                    rejected = False
                except RuntimeError:
                    rejected = True
                check('original-pack-policy-gate-rejects-drift', rejected)
                report['bootstrap'] = config
            finally:
                worker.unmount_all()
            shutil.copytree(work / 'records', root / 'records', symlinks=True)
    (root / 'work.ext4').unlink(missing_ok=True)
    shutil.rmtree(fixture)
    report['status'] = 'passed'
    report_root.mkdir(parents=True, exist_ok=True)
    target = report_root / 'guest-adapter-sample.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': 'passed', 'checks': len(report['checks']), 'report': str(target)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report-root', type=Path, default=HERE.parent / 'reports')
    args = parser.parse_args()
    test.TEST_ROOT.mkdir(parents=True, exist_ok=True)
    for path in HERE.glob('*.py'):
        ast.parse(path.read_text(encoding='utf-8'))
    run(args.report_root)


if __name__ == '__main__':
    main()
