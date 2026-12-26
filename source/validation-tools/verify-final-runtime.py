"""Run a real diagnostic for the exact final host and guest runtime."""
import argparse
import json
from pathlib import Path
import subprocess
import time

TASK = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--run', type=Path, required=True)
    args = parser.parse_args()
    run = args.run.resolve()
    if not run.is_relative_to(TASK / 'validation'):
        raise RuntimeError('Diagnostic must stay in isolated validation')
    run.mkdir(exist_ok=False)
    expected = json.loads((args.runtime / 'manifest.json').read_text(encoding='utf-8'))
    command = [str(args.host.resolve()), 'diagnose', '--runtime', str(args.runtime.resolve()),
               '--out', str(run / 'output'), '--accelerator', 'whpx',
               '--memory-mb', '2048', '--cpus', '2']
    (run / 'arguments.json').write_text(json.dumps(command, indent=2) + '\n', encoding='utf-8')
    started = time.monotonic()
    with (run / 'stdout.log').open('wb') as output, (run / 'stderr.log').open('wb') as error:
        process = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output, stderr=error,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
    job = json.loads((run / 'output/job.json').read_text(encoding='utf-8-sig'))
    success = (process.returncode == 0 and job['status'] == 'completed'
               and job['guest_finished'] == 'completed'
               and job['cleanup']['status'] == 'removed'
               and job['runtime_build_id'] == expected['build_id'])
    result = {'success': success, 'exit_code': process.returncode,
              'seconds': round(time.monotonic() - started, 3), 'host': str(args.host.resolve()),
              'runtime': str(args.runtime.resolve()), 'runtime_build_id': job['runtime_build_id'],
              'status': job['status'], 'guest_finished': job['guest_finished'],
              'cleanup': job['cleanup'], 'peak_guest_work_bytes': job['peak_guest_work_bytes'],
              'peak_host_allocated_bytes': job['peak_host_allocated_bytes'],
              'full_rom_completed': False}
    (run / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result))
    if not success:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
