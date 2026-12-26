"""Validate only current miui-services JAR sidecars and precompiled members."""
from pathlib import Path
import argparse
import importlib.util
import json
import re
import sys

ISAS = {'arm', 'arm64', 'x86', 'x86_64', 'riscv64'}
CACHE = re.compile(r'miui-services(?:\.[A-Za-z0-9_@+-]+)*\.(?:art|odex|vdex|oat)(?:\.fsv_meta)?')
SIDECARS = tuple('framework/miui-services.jar' + suffix for suffix in
                 ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta'))


def regular(path, *, directory=False):
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError('Unsafe cache/metadata link: ' + str(item))
    if path.exists():
        if directory:
            if not path.is_dir():
                raise ValueError('Cache directory is not a directory: ' + str(path))
        elif not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError('Cache/metadata must be an independent file: ' + str(path))


def plan(project, port, contexts, fsconfig):
    project, port, contexts, fsconfig = map(lambda p: Path(p).absolute(),
                                           (project, port, contexts, fsconfig))
    for path in (project, port):
        regular(path, directory=True)
        if not path.is_dir():
            raise ValueError('Current project/port missing')
    spec = importlib.util.spec_from_file_location('miui_cache_metadata', port / 'tools/partition_metadata.py')
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    for kind, path in (('contexts', contexts), ('fsconfig', fsconfig)):
        if not path.is_relative_to(project) or not path.is_file():
            raise ValueError('Current metadata absent or outside project: ' + str(path))
        regular(path)
        tool.normalize_lines_for_write(path, tool.read_lines(path), kind)
    root = project / 'system_ext'
    regular(root, directory=True)
    paths = set(SIDECARS)
    for relative in SIDECARS:
        regular(root / relative)
    oat = root / 'framework/oat'
    regular(oat, directory=True)
    if oat.exists():
        for isa in sorted(oat.iterdir()):
            regular(isa, directory=True)
            for member in sorted(isa.iterdir()):
                if not member.name.startswith('miui-services.'):
                    continue
                if isa.name not in ISAS or not CACHE.fullmatch(member.name):
                    raise ValueError('Unknown miui-services cache layout: ' + str(member))
                regular(member)
                paths.add(member.relative_to(root).as_posix())
    # Stale external rows can outlive their files. Remove only this JAR family.
    for kind, path in (('contexts', contexts), ('fsconfig', fsconfig)):
        for line in tool.read_lines(path):
            key = tool.metadata_key(line, kind)
            if not key:
                continue
            key = key.replace('\\', '').lstrip('/')
            match = re.fullmatch(r'system_ext/framework/oat/([^/]+)/([^/]+)', key)
            if match and match[2].startswith('miui-services.'):
                if match[1] not in ISAS or not CACHE.fullmatch(match[2]):
                    raise ValueError('Unknown miui-services cache metadata: ' + key)
                paths.add(key.removeprefix('system_ext/'))
    # Include absent known sidecars so their stale external metadata is removed.
    for kind, path in (('contexts', contexts), ('fsconfig', fsconfig)):
        rows = tool.read_lines(path)
        for relative in sorted(paths):
            prefix = ('/' if kind == 'contexts' else '') + 'system_ext/' + relative
            rows = tool.remove_prefix(rows, kind, prefix)
        tool.normalize_lines_for_write(path, rows, kind)
    return {'state': 'current_miui_services_cache_validated', 'paths': sorted(paths),
            'project': str(project), 'contexts': str(contexts), 'fsconfig': str(fsconfig),
            'device_tested': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('port', type=Path)
    parser.add_argument('contexts', type=Path)
    parser.add_argument('fsconfig', type=Path)
    parser.add_argument('--record', type=Path)
    args = parser.parse_args()
    try:
        report = plan(args.project, args.port, args.contexts, args.fsconfig)
        if args.record:
            with args.record.open('x', encoding='utf-8') as stream:
                stream.write(json.dumps(report, indent=2) + '\n')
        for path in report['paths']:
            print(path)
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print('miui-services cache: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
