"""Run actual native daemon lifecycle with independent UAH/process fixtures."""
from pathlib import Path
import argparse
import subprocess
import time
import os
import json

P=Path(__file__).resolve().parents[2]
ap=argparse.ArgumentParser();ap.add_argument('--cxx',default='clang++');args=ap.parse_args()
T=P/'tests/runtime/build/mode-lifecycle';T.mkdir(parents=True,exist_ok=True)
fixture=T/'libuah-fixture.so';observer=T/'observer'
subprocess.run([args.cxx,'-std=c++17','-shared','-fPIC',P/'tests/runtime/mode_backend_fixture.cpp','-o',fixture],check=True)
observer.write_text('''#!/usr/bin/python3
import os,time,signal
from pathlib import Path
signal.signal(signal.SIGTERM,signal.SIG_IGN)
while True:
 print(Path(os.environ['MODE_INPUT']).read_text().strip(),flush=True)
 time.sleep(.1)
''');observer.chmod(0o755)
source=(P/'src/moded.cpp').read_text().replace('"/system/bin/app_process"','"'+str(observer)+'"').replace('"/system_ext/lib64/liboplus-uah-client.so"','"'+str(fixture)+'"')
(T/'moded.cpp').write_text(source)
subprocess.run([args.cxx,'-std=c++17','-Wall','-Wextra','-Werror','-O1','-I'+str(P/'src'),T/'moded.cpp','-ldl','-o',T/'moded'],check=True)

def await_state(d,wanted):
 end=time.monotonic()+4;s='missing state'
 while time.monotonic()<end:
  f=d/'state/mode-state.txt'
  if f.exists():
   s=f.read_text()
   if all(x in s for x in wanted):return s
  time.sleep(.03)
 raise AssertionError((wanted,s))

results=[]
for fail in (False,True):
 d=T/('failure' if fail else 'success');(d/'state').mkdir(parents=True,exist_ok=True)
 state=d/'input';state.write_text('state 0 0 performance\n')
 for f in (d/'state').glob('*'):f.unlink()
 env=os.environ.copy();env['MODE_INPUT']=str(state)
 if fail:env['MODE_FAIL']='1'
 command=[T/'moded','--state-dir',d/'state','--observer-jar',d/'observer.jar']
 p=subprocess.Popen(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 try:
  await_state(d,['desired_mode=2','actual_mode='+('0' if fail else '2'),'apply_result='+('-8' if fail else '0')])
  assert (d/'state/requested-mode').read_text().strip()=='2'
  assert (d/'state/effective-mode').read_text().strip()==('0' if fail else '2')
  if not fail:
   state.write_text('state 0 1 performance\n');await_state(d,['desired_mode=1','actual_mode=1'])
   state.write_text('state 0 0 performance\n');await_state(d,['desired_mode=2','actual_mode=2'])
  # Exclusive lock prevents a second writer, without changing the running mode.
  duplicate=subprocess.run(command,env=env,capture_output=True,timeout=2)
  assert duplicate.returncode==3
  start=time.monotonic();p.terminate();p.wait(3)
  assert time.monotonic()-start<2.5
  await_state(d,['input=stopped','actual_mode=0'])
  results.append({'failed_apply':fail,'state_restore':True,'shutdown_bounded':True,'duplicate_writer_rejected':True})
 finally:
  if p.poll() is None:p.kill();p.wait()
 print('PASS native mode lifecycle',fail,flush=True)
bad=subprocess.run([T/'moded','--state-dir'],capture_output=True,timeout=2)
assert bad.returncode==2
(T/'results.json').write_text(json.dumps(results,indent=2))
