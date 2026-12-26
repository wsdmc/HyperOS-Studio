"""One exact guest06 -> guest07 Dolby replay; no general stage migration."""
from __future__ import annotations

import ast
import copy
import json
from pathlib import Path, PurePosixPath
import time

FROM_BUILD = 'op13-rust-runtime-20261116-zstd-guest-06'
TO_BUILD = 'op13-rust-runtime-20261116-zstd-guest-07'
CODE_VERSION = '1.0.7'
CODE_COMMIT = 'd571f82b175c98646b55e2eee347dc6f919f6932'
PAYLOAD_COMMIT = '92ac0f96c01cd5775631124b4fe11bed1df22616'
MIGRATION_ID = 'dolby-1.0.7-guest06-to-guest07'
STAGE = 'patch:dolby'
STATE_KEY = 'dolby_migration'
RUNTIME_BUILDS = ('op13-rust-runtime-20261116-zstd-guest-07', 'op13-rust-runtime-20261116-zstd-guest-08', 'op13-rust-runtime-20261117-zstd-guest-10', 'op13-rust-runtime-20261119-zstd-guest-12', 'op13-rust-runtime-20261119-zstd-guest-13', 'op13-rust-runtime-20261119-zstd-guest-14', 'op13-rust-runtime-20261119-zstd-guest-15', 'op13-rust-runtime-20261119-zstd-guest-16', 'op13-rust-runtime-20261123-zstd-guest-17', 'op13-rust-runtime-20261128-zstd-guest-19', 'op13-rust-runtime-20261130-zstd-guest-20', 'op13-rust-runtime-20261202-zstd-guest-21', 'op13-rust-runtime-20261202-zstd-guest-22', 'op13-rust-runtime-20261203-zstd-guest-23', 'op13-rust-runtime-20261203-zstd-guest-24', 'op13-rust-runtime-20261208-zstd-guest-25', 'op13-rust-runtime-20261211-zstd-guest-26', 'op13-rust-runtime-20261219-win-native-01', 'op13-rust-runtime-20261220-win-native-02')
RUNTIME_BUILD_ID_PATH = Path(__file__).with_name('runtime-build-id')


def validate_runtime_build_id(value):
    if type(value) is not str or value not in RUNTIME_BUILDS:
        raise RuntimeError('Unsupported Dolby execution runtime build identity')
    return value


def runtime_build_id():
    try:
        value = RUNTIME_BUILD_ID_PATH.read_text(encoding='utf-8')
    except FileNotFoundError:
        # The original guest07 root and older standalone fixtures have no file.
        return TO_BUILD
    return validate_runtime_build_id(value.removesuffix('\n'))


def for_worker(worker):
    # Development SampleWorker deliberately uses another adapter. A synthetic
    # bootstrap port without this exact production revision also stays separate.
    if worker.job.get('action') != 'build' or worker.adapter.name != 'pipeline_adapter.py':
        return None
    config_path = worker.port / 'devices/oneplus13/config/dolby_native.json'
    if not config_path.is_file():
        return None
    config = json.loads(config_path.read_text(encoding='utf-8'))
    if config.get('commit') != CODE_COMMIT:
        return None
    if config.get('schema') != 1 or config.get('payload_commit') != PAYLOAD_COMMIT:
        raise RuntimeError('Bundled Dolby migration has an unsupported source/payload configuration')
    core = worker.port / 'features/dolby_native/upstream/core.py'
    versions = []
    for node in ast.parse(core.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                                               and target.id == 'VERSION' for target in node.targets):
            versions.append(ast.literal_eval(node.value))
    if versions != [CODE_VERSION]:
        raise RuntimeError('Dolby configuration metadata does not match bundled 1.0.7 code')
    return DolbyMigration(worker, config, config_path.parent)


class DolbyMigration:
    def __init__(self, worker, config, config_directory):
        self.worker = worker
        self.config = config
        self.config_directory = config_directory
        self.runtime_build_id = runtime_build_id()

    def descriptor(self):
        return {'schema': 1, 'id': MIGRATION_ID, 'from': FROM_BUILD, 'to': TO_BUILD,
                'revision': CODE_COMMIT, 'code_version': CODE_VERSION,
                'payload_commit': PAYLOAD_COMMIT}

    def require_unpacked(self):
        state, job = self.worker.state, self.worker.job
        stages = state['stages']
        if any(name in stages for name in ('patch:upstream-policy', 'patch:policy')):
            raise RuntimeError('Dolby guest06 migration requires upstream-policy and policy never started')
        if any(name.startswith('pack:') for name in stages) or state.get('packed'):
            raise RuntimeError('Dolby guest06 migration cannot resume a started pack stage')
        for ledger in (state.get('transfers', {}), job.get('transfers', {})):
            if any(name.startswith('out/images/') for name in ledger):
                raise RuntimeError('Dolby guest06 migration cannot reuse or replace an exported IMG')
        if state.get('temporary_data_released'):
            raise RuntimeError('Dolby guest06 migration requires the preserved project and single input import')
        images = self.worker.owned(self.worker.work / 'out/images')
        if images.exists() and (not images.is_dir() or any(images.iterdir())):
            raise RuntimeError('Dolby guest06 migration found an existing or partial IMG')

    def prepare(self):
        state = self.worker.state
        row = state['stages'].get(STAGE, {})
        marker = state.get(STATE_KEY)
        if marker is not None:
            if not isinstance(marker, dict) or any(marker.get(key) != value
                                                   for key, value in self.descriptor().items()):
                raise RuntimeError('Preserved Dolby migration descriptor does not match guest07')
            validate_runtime_build_id(marker.get('runtime_build_id'))
            if marker.get('status') not in ('pending', 'completed'):
                raise RuntimeError('Unsupported preserved Dolby migration status')
            if marker['status'] == 'completed' and row.get('status') == 'succeeded':
                self.validate_completion(row, marker)
                return
            self.require_unpacked()
            # A command may have completed before an event/bridge failure made
            # its stage failed. Retrying creates a fresh, numbered report.
            marker['status'] = 'pending'
            return
        revision = row.get('revision')
        if revision not in (None, CODE_COMMIT):
            raise RuntimeError('No Dolby migration is defined for this preserved stage revision')
        if revision == CODE_COMMIT and row.get('status') == 'succeeded':
            values = self.validate_report(row.get('attempt'), row.get('runtime_build_id'))
            self.validate_stage_values(row, values)
            state[STATE_KEY] = dict(self.descriptor(), status='completed', origin='validated-current-stage',
                                   attempt=row['attempt'], completed_at=row.get('finished_at'), **values)
            return
        self.require_unpacked()
        legacy = row.get('status') == 'succeeded'
        if legacy and not self.worker.job.get('resume'):
            raise RuntimeError('Replaying a completed old Dolby stage requires resume=true')
        state[STATE_KEY] = dict(self.descriptor(), status='pending',
                               runtime_build_id=self.runtime_build_id,
                               origin='legacy-succeeded' if legacy else 'normal-build',
                               created_at=time.time(), previous_stage=copy.deepcopy(row) if legacy else None)

    def report_path(self, attempt):
        if type(attempt) is not int or attempt < 1:
            raise RuntimeError('Dolby completion requires a positive numbered command attempt')
        return 'records/entry/phases/dolby/attempt-' + str(attempt) + '/runtime/dolby-native/result.json'

    def validate_report(self, attempt, execution_build):
        execution_build = validate_runtime_build_id(execution_build)
        relative = self.report_path(attempt)
        path = self.worker.owned(self.worker.work / relative)
        if not path.is_file() or not 0 < path.stat().st_size <= 16 * 1024 * 1024:
            raise RuntimeError('Current Dolby attempt has no complete applied report')
        report = json.loads(path.read_text(encoding='utf-8'))
        # A completed job may have released project before the host's final
        # acknowledgement failed. Its retained applied report still binds to
        # this original path; pending/finish reject released inputs separately.
        project = self.worker.owned(self.worker.work / 'project').resolve(
            strict=not self.worker.state.get('temporary_data_released', False))
        if (not isinstance(report, dict) or report.get('mode') != 'applied'
                or report.get('project') != str(project)
                or report.get('upstream_commit') != CODE_COMMIT):
            raise RuntimeError('Dolby report is not a new 1.0.7 application to the current project')
        sources = report.get('sources')
        if (not isinstance(sources, dict) or sources.get('schema') != 1
                or sources.get('commit') != CODE_COMMIT
                or sources.get('payload_commit') != PAYLOAD_COMMIT):
            raise RuntimeError('Dolby applied report has another code or payload revision')
        for name in ('manager_apk', 'payload_zip'):
            expected = Path(self.config[name])
            if not expected.is_absolute():
                expected = self.config_directory / expected
            if sources.get(name) != str(expected.resolve(strict=True)):
                raise RuntimeError('Dolby applied report does not use the bundled fixed ' + name)
        files, count = report.get('files'), report.get('changed_count')
        if not isinstance(files, list) or not files or type(count) is not int or count < 0:
            raise RuntimeError('Dolby applied report lacks a valid output change list')
        seen, actual = set(), 0
        for item in files:
            if not isinstance(item, dict) or type(item.get('changed')) is not bool:
                raise RuntimeError('Dolby output change flag must be a boolean')
            name = item.get('path')
            if not isinstance(name, str) or not name or '\\' in name:
                raise RuntimeError('Invalid Dolby output path')
            parsed = PurePosixPath(name)
            if (parsed.is_absolute() or '..' in parsed.parts or parsed.as_posix() != name
                    or name == '.' or name in seen):
                raise RuntimeError('Unsafe or duplicate Dolby output path')
            self.worker.owned(project / name)
            seen.add(name)
            actual += item['changed']
        if actual != count:
            raise RuntimeError('Dolby changed_count does not match its per-file output report')
        return {'revision': CODE_COMMIT, 'code_version': CODE_VERSION, 'payload_commit': PAYLOAD_COMMIT,
                'runtime_build_id': execution_build, 'report': relative, 'changed_count': count}

    @staticmethod
    def validate_stage_values(row, values):
        if any(row.get(key) != value or type(row.get(key)) is not type(value)
               for key, value in values.items()):
            raise RuntimeError('Dolby stage revision metadata has no matching actual applied report')

    def validate_completion(self, row, marker):
        # The migration stays guest06 -> guest07; completed execution provenance
        # belongs to its original attempt even when a later runtime resumes it.
        values = self.validate_report(row.get('attempt'), row.get('runtime_build_id'))
        self.validate_stage_values(row, values)
        self.validate_stage_values(marker, values)
        if type(marker.get('attempt')) is not int or marker['attempt'] != row['attempt']:
            raise RuntimeError('Dolby migration completion refers to another command attempt')

    def completed(self):
        marker = self.worker.state[STATE_KEY]
        if marker['status'] != 'completed':
            self.require_unpacked()
            return False
        row = self.worker.state['stages'].get(STAGE, {})
        if row.get('status') != 'succeeded':
            raise RuntimeError('Completed Dolby migration has no successful current stage')
        self.validate_completion(row, marker)
        return True

    def finish(self, attempt):
        self.require_unpacked()
        row = self.worker.state['stages'].get(STAGE, {})
        marker = self.worker.state[STATE_KEY]
        if row.get('status') != 'running' or row.get('attempt') != attempt or marker['status'] != 'pending':
            raise RuntimeError('Dolby completion has no running migration command attempt')
        values = self.validate_report(attempt, self.runtime_build_id)
        marker.update(values, status='completed', attempt=attempt, completed_at=time.time())
        # Worker.end_stage persists this marker and the succeeded row together.
        return values
