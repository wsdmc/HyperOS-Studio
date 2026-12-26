"""Use the existing apk_patcher transaction on a current input; never old DEX."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

from patch import patch
from framework_api import registry_api

REL = Path('product/priv-app/MIUISecurityCenter/MIUISecurityCenter.apk')


def framework_preflight(project):
    framework = project / 'system/system/framework/framework.jar'
    return {'framework': str(framework), 'definition': registry_api(framework),
            'runtime_hidden_api_access': 'requires device validation'}


def build(args):
    project = args.project.absolute()
    source = project / REL
    for path in [source, *source.parents]:
        if path.is_symlink():
            raise ValueError('Source path must not contain symlinks: ' + str(path))
    project = project.resolve(strict=True)
    if args.record.resolve(strict=False).is_relative_to(project):
        raise ValueError('Record directory must be outside the input project')
    if source.is_symlink() or (source.exists() and not source.is_file()):
        raise ValueError('Input must be a regular APK')
    if not source.exists():
        print('WARN: SecurityCenter target absent; skipped')
        return
    for path in [args.record, *args.record.parents]:
        if path.is_symlink():
            raise ValueError('Record path must not contain symlinks: ' + str(path))
    args.record.mkdir(parents=True, exist_ok=True)
    if any(args.record.iterdir()):
        raise ValueError('Use an empty record directory; existing outputs are never overwritten')
    preflight = framework_preflight(args.project)
    candidate = args.record / 'MIUISecurityCenter.apk'
    # Exclusive creation refuses every existing candidate, including hardlinks.
    # Do not reopen an existing output through copy2 before the archive checks.
    with source.open('rb') as current, candidate.open('xb') as output:
        shutil.copyfileobj(current, output)
    shutil.copystat(source, candidate)
    source_stat = source.stat()
    os.chown(candidate, source_stat.st_uid, source_stat.st_gid)
    commands = []
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')

    def run(label, script, *parameters):
        command = ['bash', '-c', script, 'sidebar', str(args.port), *map(str, parameters)]
        start = time.monotonic()
        with (args.record / (label + '.log')).open('w') as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env)
        commands.append({'label': label, 'command': command, 'exit_code': result.returncode,
                         'seconds': round(time.monotonic() - start, 2)})
        (args.record / 'commands.json').write_text(json.dumps(commands, indent=2))
        if result.returncode:
            raise ValueError(label + ' failed: ' + str(args.record / (label + '.log')))

    session = args.record / 'session'
    session.mkdir()
    opening = 'set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" apk\n'
    run('open-current', opening, session, candidate)
    result = patch(session, args.record / 'patch')
    if result['state'] == 'already_patched':
        report = {'input': str(source), 'candidate': str(candidate), 'target': str(REL),
                  'patch': result, 'reopen': None, 'framework': preflight,
                  'publish_required': False, 'device_tested': False,
                  'original_toolchain_and_signing_materials': True}
        (args.record / 'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
        return
    if result['state'] != 'patched':
        raise ValueError('Unknown patch result; refusing publication')
    in_session_again = patch(session, args.record / 'in-session-repeat')
    if in_session_again['state'] != 'already_patched':
        raise ValueError('In-session repeat patch is not idempotent')
    run('finalize', opening + 'apk_patcher_finalize\n', session, candidate)
    spec = importlib.util.spec_from_file_location('sidebar_signing_tool', args.port / 'tools/apk_signing_block.py')
    signing = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(signing)
    if signing.read_signing_block((session / 'original.archive').read_bytes()) != signing.read_signing_block(candidate.read_bytes()):
        raise ValueError('Original Signing Block changed')
    if os.environ.get('OP13_VERIFY_REOPEN') == '1':
        reopened = args.record / 'reopened'
        reopened.mkdir()
        run('reopen-built', opening, reopened, candidate)
        again = patch(reopened, args.record / 'reopen-patch')
        if again['state'] != 'already_patched' or (reopened / 'changed.entries').exists():
            raise ValueError('Reopened APK is not idempotent')
    else:
        again = dict(in_session_again, verify_reopen='skipped_default')
    report = {'input': str(source), 'candidate': str(candidate), 'target': str(REL),
              'patch': result, 'reopen': again, 'framework': preflight,
              'publish_required': True,
              'device_tested': False, 'original_toolchain_and_signing_materials': True}
    (args.record / 'result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for option in ('project', 'port', 'record'):
        parser.add_argument('--' + option, required=True, type=Path)
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        print('Sidebar build: ' + str(error), file=sys.stderr)
        sys.exit(1)
