#!/usr/bin/env python3
"""Build the probe-only app_process JAR with the port's existing Java/D8 helper."""
from pathlib import Path
import argparse
import importlib.util
import json
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def build(port, output):
    port, output = Path(port).resolve(strict=True), Path(output).resolve()
    spec = importlib.util.spec_from_file_location('tristate_probe_native_smali', port / 'tools/native_smali.py')
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='tristate-probe-build-') as temporary:
        work = Path(temporary)
        helper.build_helpers(port, [HERE / 'probes/TristateProbe.java'], work)
        shutil.copyfile(work / 'helper.jar', output)
        report = json.loads((work / 'build.json').read_text())
        report.update({'status': 'built', 'toolchain': 'tools/native_smali.py:build_helpers',
                       'main': 'com.android.internal.tristate.probe.TristateProbe',
                       'request': '_probe 0 0 0\n', 'phone_operations': False})
        output.with_suffix('.build.json').write_text(json.dumps(report, indent=2) + '\n')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        print(build(args.port, args.output))
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit('Probe build failed: ' + str(error))
