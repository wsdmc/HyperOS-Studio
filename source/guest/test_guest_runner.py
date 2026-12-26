"""Subprocess-only development entry for the independent guest sample tests."""
from pathlib import Path
import argparse
import importlib.util
import sys

root = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('op13_test_worker', root / 'guest.py')
guest = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = guest
spec.loader.exec_module(guest)


class SampleWorker(guest.Worker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.adapter = root / 'test_sample_adapter.py'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backend', choices=('appliance', 'linux-native', 'windows-native'))
    parser.add_argument('--server')
    parser.add_argument('--token')
    parser.add_argument('--work', type=Path)
    parser.add_argument('--port', type=Path)
    parser.add_argument('--host-out', type=Path)
    parser.add_argument('--base', type=Path)
    parser.add_argument('--donor', type=Path)
    args = parser.parse_args()
    transport = guest.Transport(args.server, args.token)
    worker = SampleWorker(transport, args.work, args.port, backend=args.backend,
                          base=args.base, donor=args.donor, host_out=args.host_out)
    return worker.run_job(transport.job())


if __name__ == '__main__':
    raise SystemExit(main())
