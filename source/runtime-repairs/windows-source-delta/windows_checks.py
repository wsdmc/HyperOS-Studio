#!/usr/bin/env python3
"""Final Windows-only checks for current software. No Android ROM input."""
import argparse,json,subprocess,sys,os
from pathlib import Path
import security_release as r
def main():
    p=argparse.ArgumentParser();p.add_argument('--packed',required=True,type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--cache',required=True,type=Path);p.add_argument('--record',required=True,type=Path);a=p.parse_args()
    a.exe=a.packed;a.build=r.NEW;r.w.diagnose(a)
    source=json.loads((a.out/'job.json').read_bytes())
    scratch=a.out.parent/'rejected-predecessor-resume';scratch.mkdir()
    source.update(status='failed',runtime_build_id=r.OLD,guest_finished=None,guest_ready=False,pending_runtime_build_id=None,resume_constraints=None,transfers={},input_requests=0,imported_bytes=0)
    source['config'].update(out=str(scratch),cache=str(a.cache),base='',donor='')
    (scratch/'job.json').write_bytes(r.jb(source))
    run=subprocess.run([str(a.packed),'resume','--out',str(scratch),'--cache',str(a.cache)],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
    msg=(run.stdout+run.stderr).decode('utf8','replace')
    r.req(run.returncode!=0 and '运行环境版本变化，请使用原 EXE 完成已有作业' in msg,'release did not reject a guest20 job with expected error: '+msg[-500:])
    r.fresh(a.record.with_name('cross-version-resume.json'),r.jb(dict(schema=1,status='passed',runtime_build_id=r.NEW,previous_job_id=r.OLD,exit_code=run.returncode,reason='running EXE rejected previous job before starting a guest',real_rom=False)))
if __name__=='__main__':main()

