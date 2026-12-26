#!/usr/bin/env python3
"""Build current selected boot JARs, reopen, invalidate system caches and publish."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from boot_cache import create_plan, regular, safe_path, write_json

HERE = Path(__file__).resolve().parent
EXPERIMENTS = {
    'framework-ui-logs': ('/system/framework/framework.jar', 'ui-logs/systemui-wallpaper/module'),
}


def identity(info):
    return tuple(getattr(info, field) for field in ('st_dev', 'st_ino', 'st_nlink', 'st_mode',
                 'st_uid', 'st_gid', 'st_size', 'st_mtime_ns', 'st_ctime_ns'))


def current_target(project, jar):
    relative = jar.lstrip('/')
    if relative.startswith('system/'):
        relative = 'system/' + relative
    return safe_path(project / relative)


def preflight(port, project, record, experiments, *, bundle=None):
    port, project, record = map(safe_path, (port, project, record))
    bundle = safe_path(bundle or HERE / 'bundle')
    if not project.is_dir() or not port.is_dir():
        raise ValueError('Current project and port must exist')
    if record.exists() or not record.parent.is_dir():
        raise ValueError('Experiment record must be new with an existing parent')
    for protected in (project, port):
        if record.is_relative_to(protected) or protected.is_relative_to(record):
            raise ValueError('Record overlaps project/port')
    regular(port / 'tools/tools.sh')
    regular(port / 'tools/apk_patcher.sh')
    regular(HERE / 'boot_cache.sh')
    selected, skipped = [], []
    for experiment in dict.fromkeys(experiments):
        jar, module_rel = EXPERIMENTS[experiment]
        source = current_target(project, jar)
        if not source.exists():
            skipped.append({'experiment': experiment, 'state': 'missing_current_carrier_skipped', 'target': jar})
            continue
        regular(source)
        module = bundle / module_rel
        required = ('build_archive.sh',) if experiment == 'framework-ui-logs' else ('build_touch.sh', 'reopen_touch.sh')
        for name in required:
            regular(module / name)
        selected.append({'experiment': experiment, 'jar': jar, 'source': str(source), 'module': str(module)})
    plan = create_plan(project, port, [item['jar'] for item in selected]) if selected else None
    return {'port': str(port), 'project': str(project), 'record': str(record),
            'selected': selected, 'skipped': skipped, 'cache_preflight': plan}


def lock_descriptor():
    path = safe_path(os.environ.get('OP13_REPAIR_BUILD_LOCK', ''))
    regular(path)
    if os.name == 'nt':
        if os.environ.get('OP13_REPAIR_LOCK_HELD') == '1':
            return None
        fd = os.open(path, os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    info, opened = path.stat(), os.fstat(9)
    if (info.st_dev, info.st_ino) != (opened.st_dev, opened.st_ino):
        raise ValueError('Inherited FD9 is not OP13_REPAIR_BUILD_LOCK')
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return (9,)


def execute(prepared):
    port, project, record = map(Path, (prepared['port'], prepared['project'], prepared['record']))
    fds = lock_descriptor()
    record.mkdir(mode=0o700)
    report = {'state': 'running', 'selected': prepared['selected'], 'skipped': prepared['skipped'],
              'commands': [], 'published': [], 'device_tested': False,
              'cache_policy': prepared['cache_preflight']['config']['mode'] if prepared['cache_preflight'] else None}
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', UI_LOG_PROTECTED_PROJECT=str(project))
    for name in ('APK_PATCHER_SESSION_DIR', 'SESSION_DIR', 'ARCHIVE_PATH', 'ARCHIVE_KIND',
                 'DECODE_DIR', 'SNAPSHOT_DIR', 'SESSION_ARCHIVE_PATH', 'SESSION_ARCHIVE_KIND',
                 'SESSION_DECODE_DIR', 'SESSION_SNAPSHOT_DIR'):
        env.pop(name, None)

    def save():
        destination = record / 'result.json'
        descriptor, temporary = tempfile.mkstemp(prefix='.result.', dir=record)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                json.dump(report, stream, indent=2)
                stream.write('\n')
            os.replace(temporary, destination)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def invoke(label, argv):
        norm_argv = []
        for idx, val in enumerate(argv):
            if os.name == 'nt' and idx > 0 and isinstance(val, (Path, str)) and (isinstance(val, Path) or (len(str(val)) >= 3 and str(val)[1:3] == ':\\')):
                norm_argv.append(Path(val).as_posix())
            else:
                norm_argv.append(str(val))
        popen_extra = {'pass_fds': fds} if (os.name != 'nt' and isinstance(fds, tuple)) else {}
        with (record / (label + '.log')).open('x', encoding='utf-8') as log:
            process = subprocess.run(norm_argv, stdout=log, stderr=subprocess.STDOUT, env=env, **popen_extra)
        report['commands'].append({'label': label, 'argv': norm_argv, 'exit_code': process.returncode})
        save()
        if process.returncode:
            raise ValueError('Command failed: ' + label + '; see ' + str(record / (label + '.log')))

    try:
        if not prepared['selected']:
            report['state'] = 'missing_current_carriers_skipped'
            return report
        write_json(record / 'preflight.json', prepared['cache_preflight'])
        with tempfile.TemporaryDirectory(prefix='op13-boot-experiments.') as scratch_name:
            scratch = safe_path(scratch_name)
            for protected in (project, port, record):
                if scratch.is_relative_to(protected) or protected.is_relative_to(scratch):
                    raise ValueError('Temporary build directory overlaps protected project/record')
            original = {item['jar']: (Path(item['source']).read_bytes(), identity(regular(Path(item['source']))))
                        for item in prepared['selected']}
            changed = []
            for item in prepared['selected']:
                experiment, module = item['experiment'], Path(item['module'])
                source = Path(item['source'])
                work = scratch / experiment
                work.mkdir()
                candidate = work / source.name
                output_record = record / experiment
                output_record.mkdir(mode=0o700)
                if experiment == 'framework-ui-logs':
                    invoke(experiment + '-build', ['bash', str(module / 'build_archive.sh'), str(port),
                           'framework', str(source), str(candidate), str(work / 'session'),
                           str(output_record / 'build')])
                    entries = output_record / 'build/first/changed.entries'
                    regular(entries)
                    did_change = bool(entries.read_text().strip())
                else:
                    invoke(experiment + '-build', ['bash', str(module / 'build_touch.sh'), str(port),
                           str(source), 'jar', str(candidate), str(work / 'build')])
                    session_file = work / 'build/build-session.path'
                    regular(session_file)
                    session = safe_path(session_file.read_text().strip())
                    if not session.is_relative_to(work):
                        raise ValueError('TouchFeature session escapes current work')
                    first = session / 'record/touch-hidl.json'
                    regular(first)
                    first_value = json.loads(first.read_text())
                    shutil.copyfile(first, output_record / 'first.json')
                    patch = session / 'record/touch-hidl.patch'
                    regular(patch)
                    shutil.copyfile(patch, output_record / 'touch-hidl.patch')
                    invoke(experiment + '-reopen', ['bash', str(module / 'reopen_touch.sh'), str(port),
                           str(source), str(candidate), 'jar', str(work / 'reopen'),
                           str(output_record / 'verify.json'), str(first)])
                    did_change = bool(first_value['changed_dex'])
                regular(candidate)
                if did_change:
                    changed.append(dict(item, candidate=str(candidate)))
            # All fresh builds/reopens pass, and original carriers retain bytes/inodes/attributes.
            for item in prepared['selected']:
                source = Path(item['source'])
                data, before = original[item['jar']]
                if source.read_bytes() != data or identity(regular(source)) != before:
                    raise ValueError('Current source changed during isolated build: ' + item['jar'])
            publish_gate = os.environ.get('OP13_BOOT_EXPERIMENTS_PUBLISH_GATE')
            if publish_gate:
                gate_path = Path(publish_gate)
                while not gate_path.is_file():
                    time.sleep(0.05)
                decision = gate_path.read_text(encoding='utf-8').strip()
                if decision != 'ok':
                    report['state'] = 'aborted_before_publish'
                    return report
            if changed:
                # Regenerate and fully validate the cache family immediately before mutation.
                final_plan = create_plan(project, port, [item['jar'] for item in changed])
                write_json(record / 'publish-preflight.json', final_plan)
                publish_manifest = record / 'publish.tsv'
                with publish_manifest.open('x', encoding='utf-8') as stream:
                    for item in changed:
                        cand_p = Path(item['candidate']).as_posix() if os.name == 'nt' else item['candidate']
                        src_p = Path(item['source']).as_posix() if os.name == 'nt' else item['source']
                        stream.write(cand_p + '\t' + src_p + '\n')
                env['OP13_BOOT_CACHE_JARS'] = ':'.join(item['jar'] for item in changed)
                script = '''set -euo pipefail
source "$1/tools/tools.sh"
init_port_env "$2"
source "$3/boot_cache.sh"
ui_log_boot_artifact_cleanup cleanup "$2" "$4"
while IFS=$'\\t' read -r candidate target; do
    target="${target%$'\\r'}"
    replace_file_if_different "$candidate" "$target"
done < "$5"
'''
                invoke('publish', ['bash', '-c', script, 'boot-publish', str(port), str(project),
                                  str(HERE), str(record), str(publish_manifest)])
                report['published'] = [item['jar'] for item in changed]
            report['source_bytes_attributes_identities_unchanged_before_publish'] = True
            report['state'] = 'current_boot_experiments_applied' if changed else 'already_applied_or_target_method_missing'
            report['runtime_acceptance'] = 'requires fresh boot/zygote and actual ART regeneration; no data cache operations'
    except BaseException as error:
        report.update(state='failed', error=str(error))
        raise
    finally:
        if os.name == 'nt' and isinstance(fds, int):
            try:
                os.close(fds)
            except OSError:
                pass
        save()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    parser.add_argument('--experiment', action='append', choices=EXPERIMENTS, required=True)
    parser.add_argument('--preflight-only', action='store_true')
    args = parser.parse_args()
    try:
        prepared = preflight(args.port, args.project, args.record, args.experiment)
        if args.preflight_only:
            print(json.dumps({'state': 'boot_experiments_preflight_passed',
                              'selected': [item['experiment'] for item in prepared['selected']],
                              'skipped': prepared['skipped']}))
        else:
            preflight_signal = os.environ.get('OP13_BOOT_EXPERIMENTS_PREFLIGHT_DONE')
            if preflight_signal:
                sig = Path(preflight_signal)
                tmp_sig = sig.with_name(sig.name + '.tmp')
                tmp_sig.write_text('ok\n', encoding='utf-8')
                os.replace(tmp_sig, sig)
            result = execute(prepared)
            print(json.dumps({'state': result['state'], 'published': result['published'], 'record': str(args.record)}))
    except (OSError, ValueError, RuntimeError, UnicodeError, KeyError) as error:
        print('Boot experiments: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
