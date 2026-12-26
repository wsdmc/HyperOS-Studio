"""Supply the exact logging property grant without an active scheduler owner."""
from pathlib import Path
import argparse
import json
import os
import sys

GRANT = '(allow logd bluetooth_prop (file (getattr map open read)))'


def generate(project: Path) -> tuple[str, dict]:
    port = Path(__file__).resolve().parents[4]
    scheduler = port / 'devices/oneplus13/scheduler_native'
    manifest = scheduler / 'config/selinux_bundle.tsv'
    required = []
    if manifest.is_file() and not manifest.is_symlink():
        for line in manifest.read_text().splitlines():
            fields = line.split('\t')
            if fields[:2] == ['require', 'project'] and len(fields) == 3:
                required.append(fields[2])
    present = []
    for relative in required:
        path = project / relative
        if Path(relative).is_absolute() or '..' in Path(relative).parts:
            raise ValueError('scheduler manifest has unsafe requirement')
        if path.exists() or path.is_symlink():
            if not path.is_file() or any(x.is_symlink() for x in (path, *path.parents)):
                raise ValueError('scheduler requirement is not safe: ' + relative)
            present.append(relative)
    if present and len(present) != len(required):
        raise ValueError('scheduler bundle is partially installed; refusing duplicate fallback')
    fragment = scheduler / 'policy/postboot-audit.cil'
    active = bool(required and len(present) == len(required))
    owned = active and fragment.is_file() and GRANT in fragment.read_text()
    state = {'scheduler_active': active, 'scheduler_owns_grant': owned,
             'fallback': not owned, 'direct_policy_apply': False}
    return ('; exact logd grant supplied by active scheduler bundle\n' if owned else GRANT + '\n'), state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        text, state = generate(args.project.resolve(strict=True))
        args.output.write_text(text)
        record = os.environ.get('OP13_LOG_REPAIRS_RECORD_ROOT')
        if record and Path(record).is_dir():
            (Path(record) / 'policy-provider.json').write_text(json.dumps(state, indent=2) + '\n')
        return 0
    except (OSError, ValueError) as error:
        print('日志补丁策略来源检查失败: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
