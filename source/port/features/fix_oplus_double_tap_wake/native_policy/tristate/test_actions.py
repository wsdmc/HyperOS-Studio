"""Exercise action routing with fake Android commands; never touches a device."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

source = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(prefix='tristate-actions-test-') as directory:
    root = Path(directory)
    module = root / 'module'
    module.mkdir()
    for name in ('actions.sh', 't-stage.sh', 'cust.sh'):
        shutil.copyfile(source / 'test-module' / name, module / name)
    commands = root / 'bin'
    commands.mkdir()
    fake = commands / 'android-command'
    fake.write_text('''#!/bin/sh
printf '%s' "${0##*/}" >> "$ACTION_LOG"
for arg do printf ' <%s>' "$arg" >> "$ACTION_LOG"; done
printf '\\n' >> "$ACTION_LOG"
case "${0##*/}" in
 pm) case "$*" in *com.android.soundrecorder*|*com.miui.screenrecorder*) echo package:/fixture.apk;; esac;;
 am) [ "${AM_FAILURE:-0}" = 0 ] || echo 'Error: service unavailable';;
 service) echo 'Service color_screenshot: not found';;
 dumpsys) [ "$1" != media_projection ] || echo 'null';;
esac
''')
    fake.chmod(0o755)
    for name in ('pm', 'am', 'cmd', 'svc', 'service', 'input', 'dumpsys'):
        (commands / name).symlink_to(fake)
    log = root / 'commands.log'
    env = {**os.environ, 'PATH': str(commands) + os.pathsep + os.environ['PATH'], 'ACTION_LOG': log.as_posix()}
    def run(action, position='0', gesture='0', user='12', failure=False, overrides=None, runner=module):
        log.write_text('')
        result = subprocess.run(['sh', (runner / 'actions.sh').as_posix(), action, position, gesture, user], env={**env, **(overrides or {})}, capture_output=True, text=True)
        if (result.returncode != 0) != failure:
            raise AssertionError((action, result.returncode, result.stdout, result.stderr))
        return log.read_text()
    assert '<--user> <12>' in run('record_start')
    assert '<com.android.soundrecorder.RECORDING_REQUEST>' in run('record_start')
    assert '<com.android.soundrecorder.RECORDING_STOP>' in run('record_stop')
    assert '<stop_screenrecorder> <true>' in run('screen_record_stop')
    assert '<is_start_immediately> <true>' in run('screen_record_toggle')
    run('record_start', failure=True, overrides={'AM_FAILURE':'1'})
    assert 'call' not in run('coloros_screenshot', failure=True)
    assert run('custom_script','1') == 'cmd <audio> <set-ringer-mode> <SILENT>\n'
    assert run('custom_script','2') == 'cmd <audio> <set-ringer-mode> <VIBRATE>\n'
    assert run('custom_script','3') == 'cmd <audio> <set-ringer-mode> <NORMAL>\n'
    assert run('custom_script','0','10') == ''
    assert run('unknown_action', failure=True) == ''
    assert run('record_start', user='12;id', failure=True) == ''
    assert run('custom_script', gesture='999', failure=True) == ''
    assert run('video_stop', failure=True) == 'dumpsys <activity> <activities>\n'
    # Substitute only immutable filesystem roots to exercise native mode on the host.
    # Production has no environment-controlled path override.
    native=root/'native-system'
    user_templates=root/'native-data'
    native.mkdir()
    user_templates.mkdir()
    runner_text=(module/'actions.sh').read_text()
    assert runner_text.count('/system/etc/oplus-tristate')==1
    assert runner_text.count('/data/system/oplus-tristate')==1
    (native/'actions.sh').write_text(runner_text.replace('/system/etc/oplus-tristate',native.as_posix()).replace('/data/system/oplus-tristate',user_templates.as_posix()))
    for name in ('t-stage.sh','cust.sh'):
        (user_templates/name).write_text((module/name).read_text().replace('/system/etc/oplus-tristate',native.as_posix()).replace('/data/system/oplus-tristate',user_templates.as_posix()))
    assert run('custom_script','1',runner=native)=='cmd <audio> <set-ringer-mode> <SILENT>\n'
    assert run('custom_script','2',runner=native)=='cmd <audio> <set-ringer-mode> <VIBRATE>\n'
    assert run('custom_script','3',runner=native)=='cmd <audio> <set-ringer-mode> <NORMAL>\n'
    assert run('custom_script','0','10',runner=native)==''
    (user_templates/'t-stage.sh').write_text((user_templates/'t-stage.sh').read_text().replace('action silent','action record_start'))
    assert '<com.android.soundrecorder.RECORDING_REQUEST>' in run('custom_script','1',runner=native)
    assert '<--user> <12>' in run('custom_script','1',runner=native)
    assert not (user_templates/'actions.sh').exists()
    log.write_text('')
    subprocess.run(['sh',(user_templates/'t-stage.sh').as_posix(),'center'],env=env,check=True,capture_output=True)
    assert log.read_text()=='cmd <audio> <set-ringer-mode> <VIBRATE>\n'
print('Action routes, current user, command errors, module/native templates and fixed native runner passed')
