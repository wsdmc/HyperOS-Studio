"""Actual final05 diagnostic with commas in both runtime and output paths."""
import json
import os
from pathlib import Path
import subprocess
import time
import zipfile

TASK = Path(__file__).resolve().parent.parent
RUN = TASK / 'validation/cli-comma-after-20261116'
EXE = TASK / 'validation/host-release-final-05/op13-desktop.exe'
SOURCE = TASK / 'runtime-candidate-verifier'


def main():
    RUN.mkdir(exist_ok=False)
    runtime = RUN / 'runtime, folder'
    for source in SOURCE.rglob('*'):
        target = runtime / source.relative_to(SOURCE)
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.link(source, target)
    command = [str(EXE), 'diagnose', '--runtime', str(runtime), '--out',
               str(RUN / 'comma, output'), '--accelerator', 'whpx',
               '--memory-mb', '2048', '--cpus', '2']
    (RUN / 'arguments.json').write_text(json.dumps(command, indent=2) + '\n')
    started = time.monotonic()
    with (RUN / 'stdout.log').open('wb') as stdout, (RUN / 'stderr.log').open('wb') as stderr:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=stdout,
                                stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW,
                                timeout=300, check=False)
    job = json.loads((RUN / 'comma, output/job.json').read_text(encoding='utf-8-sig'))
    success = (result.returncode == 0 and job['status'] == 'completed'
               and job['guest_finished'] == 'completed'
               and job['cleanup']['status'] == 'removed')
    report = {'success': success, 'exit_code': result.returncode,
              'seconds': round(time.monotonic() - started, 3), 'executable': str(EXE),
              'host_bytes': EXE.stat().st_size, 'runtime': job['runtime_build_id'],
              'runtime_and_output_contain_commas': True, 'runtime_files_hardlinked': True,
              'status': job['status'], 'guest_finished': job['guest_finished'],
              'cleanup': job['cleanup'], 'work_disk_retained':
              (RUN / 'comma, output/runtime/work.qcow2').exists()}
    archive = TASK / 'licenses/corresponding-sources/qemu/qemu-ar7-e470268ff446ec56728215a987ed166d5ed8fb64-tracked-source.zip'
    with zipfile.ZipFile(archive) as z:
        name = next(name for name in z.namelist() if name.endswith('/util/qemu-option.c'))
        lines = z.read(name).decode().splitlines()
        location = next(i for i, line in enumerate(lines) if 'double each comma' in line)
        report['source_basis'] = {'archive': str(archive), 'entry': name,
                                  'line': location + 1,
                                  'parser_rule': lines[location].strip(' *')}
    (RUN / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report))
    if not success:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
