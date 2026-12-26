"""Record actual host, worker, policy and five-image completion without IMG readback."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
import stat

PHASES = ('base', 'display', 'services', 'runtime', 'tango', 'native', 'voice',
          'display-stack', 'scheduler', 'camera', 'xiaomi-camera', 'dolby', 'wallet',
          'privacy', 'native-runtime', 'health', 'log-repairs', 'usb', 'upstream-policy', 'policy')
PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--build-id', required=True)
    parser.add_argument('--exit-code', type=int, required=True)
    parser.add_argument('--process-record', type=Path,
                        help='Exact native or Windows supervisor record for the successful final completion command')
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    require(args.exit_code == 0, 'Actual successful host process exit is required')
    root = args.out.resolve(strict=True)
    process = read(args.process_record) if args.process_record else None
    if process is not None:
        require(process.get('exit_code') == 0 and process.get('status') == 'completed', 'Completion process record must be successful')
        command = process.get('command', [])
        require('--out' in command and Path(command[command.index('--out') + 1]).resolve() == root,
                'Completion process output does not match the accepted job')
    job = read(root / 'job.json')
    require(job.get('action') == 'build', 'A real ROM build is required')
    require(job.get('status') == job.get('guest_finished') == 'completed', 'Host and worker must be completed')
    require(job.get('runtime_build_id') == args.build_id, 'Completed runtime identity differs')
    require(not job.get('pending_runtime_build_id'), 'Uncommitted runtime identity remains')
    require(job.get('cleanup', {}).get('status') == 'removed', 'Normal successful host cleanup is required')
    exports = {}
    for line in (root / 'export-paths.jsonl').read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        require(row.get('status') == 'completed', 'Incomplete exported record')
        relative = PurePosixPath(row['stored_path'])
        require(not relative.is_absolute() and '..' not in relative.parts and '\\' not in row['stored_path'],
                'Unsafe stored record path')
        exports[row['original_path']] = row

    def evidence(relative):
        require(relative in exports, 'Missing actual exported evidence: ' + relative)
        row = exports[relative]
        path = root.joinpath(*PurePosixPath(row['stored_path']).parts)
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_size == row['bytes'], 'Exported evidence length/type mismatch')
        return read(path)

    guest = evidence('records/guest-state.json')
    require(guest.get('job_id') == job['job_id'] and guest.get('status') == 'completed', 'Final worker checkpoint differs')
    require(guest.get('phase_order') == list(PHASES), 'Complete current phase order required')
    require(guest.get('temporary_data_released') is True, 'Worker temporary data was not released')
    stages = guest.get('stages', {})
    for name in ('import-inputs', 'assemble', 'bootstrap'):
        require(stages.get(name, {}).get('status') == 'succeeded', 'Unfinished input or bootstrap stage: ' + name)
    phase_rows = []
    for name in PHASES:
        row = stages.get('patch:' + name, {})
        require(row.get('status') == 'succeeded' and row.get('attempt', 0) > 0, 'Unfinished actual patch: ' + name)
        phase_rows.append({'phase': name, 'attempt': row['attempt'], 'seconds': round(row['finished_at'] - row['started_at'], 3)})
    require(stages.get('cleanup', {}).get('status') == 'succeeded', 'Worker cleanup stage did not finish')
    build = evidence('records/guest-build-result.json')
    require(build.get('status') == 'all_current_phases_and_five_images_completed', 'Worker build result is incomplete')
    partition = evidence('out/partition_build.json')
    require(partition.get('status') == 'partition_images_built', 'Policy-gated five-partition pack is incomplete')
    policy = evidence('records/entry/policy/policy-installed.json')
    require(policy.get('compiled') is True and policy.get('project_written') is True and policy.get('metadata_synchronized') is True,
            'Actual final policy was not compiled and written back with metadata')
    variants = policy.get('final', [])
    require(len(variants) == 2 and {row.get('variant') for row in variants} == {'normal', 'debug'}
            and all(row.get('exit') == 0 for row in variants), 'Both final normal and debug policy compilations must succeed')
    require(policy.get('stages') and all(row.get('exit') == 0 for row in policy['stages']), 'Reference policy merge failure')
    images = []
    for name in PARTS:
        relative = 'out/images/' + name + '.img'
        packed = partition.get('partitions', {}).get(name, {})
        stage = stages.get('pack:' + name, {})
        transfer = guest.get('transfers', {}).get(relative, {})
        acknowledged = job.get('transfers', {}).get(relative)
        info = (root / relative).lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_size > 0, 'Final IMG is absent or not ordinary: ' + name)
        require(stage.get('status') == 'succeeded' and packed.get('status') == 'built' and packed.get('exit_code') == 0,
                'Actual pack failed: ' + name)
        require(type(acknowledged) is int and acknowledged == transfer.get('bytes') == packed.get('bytes') == info.st_size,
                'IMG length differs from actual worker and host acknowledgements: ' + name)
        require(transfer.get('host_status') == 200 and transfer.get('guest_released') is True, 'Unacknowledged IMG: ' + name)
        images.append({'partition': name, 'path': str(root / relative), 'bytes': info.st_size,
                       'exit_code': 0, 'host_status': 200, 'pack_seconds': packed['build_seconds'],
                       'command': packed['command'], 'pack_attempt': stage['attempt']})
    report = {
        'schema': 1, 'status': 'completed', 'runtime_build_id': args.build_id,
        'job_id': job['job_id'], 'output': str(root), 'exit_code': args.exit_code,
        'successful_completion_process': process,
        'recorded_at': datetime.now(timezone.utc).isoformat(), 'baseline': partition.get('baseline'),
        'phases': phase_rows, 'images': images, 'policy_compiler': policy.get('compiler'),
        'policy_merge': policy.get('merge'), 'policy_variants': variants,
        'vendor_dontaudit_removed': len(policy.get('vendor_dontaudit_removed', [])),
        'host_attempts': job.get('attempts'), 'host_cleanup': job['cleanup'],
        'peak_host_allocated_bytes': job.get('peak_host_allocated_bytes'),
        'peak_guest_work_bytes': job.get('peak_guest_work_bytes'),
        'records_retained': True, 'hashes_calculated': False, 'img_readback_performed': False,
        'physical_phone_tested': False,
        'evidence': {name: exports[name]['stored_path'] for name in (
            'records/guest-state.json', 'records/guest-build-result.json', 'out/partition_build.json',
            'records/entry/policy/policy-installed.json')},
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.report.with_name(args.report.name + '.writing')
    require(not temporary.exists(), 'Review unfinished acceptance report first')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(args.report)
    print(json.dumps({'status': 'completed', 'job_id': job['job_id'], 'runtime_build_id': args.build_id,
                      'phases': len(phase_rows), 'images': len(images), 'output': str(root)}))


if __name__ == '__main__':
    main()
