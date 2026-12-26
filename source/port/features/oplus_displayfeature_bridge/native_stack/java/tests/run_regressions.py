"""Source/runtime regressions without a device or source-ROM write."""
from pathlib import Path
import argparse
import importlib.util
import json
import subprocess
import sys

HERE=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    rows=[]
    def run(label,command):
        result=subprocess.run(list(map(str,command)),capture_output=True,text=True)
        rows.append(dict(label=label,command=list(map(str,command)),exit_code=result.returncode,stdout=result.stdout,stderr=result.stderr))
        (args.output/'regressions.json').write_text(json.dumps(rows,indent=2)+'\n')
        if result.returncode:raise RuntimeError(label+': '+result.stdout+result.stderr)
        print(result.stdout.strip())
    def compile_group(name,sources):
        out=args.output/name;out.mkdir(exist_ok=True)
        run('compile-'+name,['javac','--release','11','-encoding','UTF-8','-Xlint:all','-Werror','-d',out,*sources])
        return out
    color=compile_group('color',sorted((HERE/'src/research/color').glob('*.java'))+
                       sorted((HERE/'test-src/research/color').glob('*.java'))+
                       sorted((HERE/'tests/socket').rglob('*.java')))
    for name in ['UnifiedColorEngineTest','UnifiedColorAndroidHostTest','ColorHostReconnectTest','ColorPolicyStateTest','ColorPolicyRuntimeTest',
                 'UnifiedNativeRegression','ToolboxStateTest','ExpertSocketLifecycleTest']:
        run(name,['java','-ea','-cp',color,'research.color.'+name])
    # The pre-connect failure is a real negative control on the same transport.
    source=(HERE/'src/research/color/ColorWireTransport.java').read_text()
    connect='            socketClass.getMethod("connect",address).invoke(socket,target);'
    timeout='            socketClass.getMethod("setSoTimeout",int.class).invoke(socket,500);'
    if source.count(connect)!=1 or source.count(timeout)!=1:raise RuntimeError('Socket lifecycle source changed')
    old=args.output/'old-socket-src/research/color/ColorWireTransport.java';old.parent.mkdir(parents=True,exist_ok=True)
    old.write_text(source.replace(connect,'').replace(timeout,timeout+'\n'+connect))
    old_classes=compile_group('old-socket',[old,*[p for p in (HERE/'src/research/color').glob('*.java') if p.name!='ColorWireTransport.java'],
                                             *sorted((HERE/'tests/socket').rglob('*.java'))])
    run('old-socket-negative',['java','-ea','-cp',old_classes,'research.color.ExpertSocketLifecycleTest','old'])
    cwb=compile_group('cwb',[HERE/'src/research/cwb/CwbDisplayIdentity.java',HERE/'src/research/cwb/CwbTorchState.java',
                             *sorted((HERE/'test-src/research/cwb').glob('*.java'))])
    run('cwb-observation',['java','-ea','-cp',cwb,'research.cwb.CwbObservationTest'])
    pulse=compile_group('pulse',[*sorted((HERE/'src/research/flicker/v3').glob('*.java')),
                                *sorted((HERE/'tests/pulse').rglob('*.java')),
                                *[HERE/'tests/pulse-stubs'/p for p in ['database/ContentObserver.java','net/Uri.java','os/Handler.java']]])
    run('pulse-android-host',['java','-ea','-cp',pulse,'research.flicker.v3.PulseAndroidHostTest'])
    settings=compile_group('settings',[HERE/'src/research/flicker/settings/FlickerSettingsPage.java',
                                      *sorted((HERE/'tests/settings').rglob('*.java'))])
    run('settings-page',['java','-ea','-cp',settings,'research.flicker.settings.FlickerSettingsPageTest'])
    spec=importlib.util.spec_from_file_location('patches',HERE/'patch_sessions.py');patches=importlib.util.module_from_spec(spec);spec.loader.exec_module(patches)
    patches.load_native(args.port)
    invalid='''.method private handleScreenSchemeChange(Z)V
    .locals 4
    invoke-static {}, Lresearch/color/UnifiedColorAndroidHost;->ownsSchemeChange()Z
    move-result v0
    if-nez v0, :wrong
    return-void
    :wrong
    return-void
.end method'''
    try:patches.gate(invalid,patches.H+'->ownsSchemeChange()Z','test');raise AssertionError('Conflicting gate accepted')
    except RuntimeError:pass
    report=patches.patch_sessions({}, {}, args.output/'missing',args.port)
    if report['complete'] or set(report['groups'].values())!={'skipped_missing_dependency'}:raise RuntimeError('Missing group reported complete')
    rows.append(dict(label='negative-guards',exit_code=0,checks=['changed gate rejects','missing group remains incomplete']))
    (args.output/'regressions.json').write_text(json.dumps(rows,indent=2)+'\n')
    print('Source regressions passed; no ART or panel execution claimed.')


if __name__=='__main__':main()
