"""Validate current output paths and existing metadata removal before APK writes."""
import importlib.util
from pathlib import Path
import sys


def check(project, port, contexts, fsconfig, paths):
    project = project.absolute()
    for ancestor in [project, *project.parents]:
        if ancestor.is_symlink():
            raise ValueError('Symlink project path: ' + str(ancestor))
    project = project.resolve(strict=True)
    normalized = []
    for path in [contexts, fsconfig, *paths]:
        path = path.absolute()
        if not path.is_relative_to(project):
            raise ValueError('Path outside project: ' + str(path))
        # Resolve scope before opening metadata. Lexical ancestry alone accepts
        # project/../outside; retaining the lexical walk also rejects parent links.
        resolved = path.resolve(strict=False)
        if not resolved.is_relative_to(project):
            raise ValueError('Resolved path outside project: ' + str(path))
        if '..' in path.relative_to(project).parts:
            raise ValueError('Parent traversal is not supported: ' + str(path))
        for ancestor in [path, *list(path.parents)[:len(path.relative_to(project).parts) - 1]]:
            if ancestor.is_symlink():
                raise ValueError('Symlink path: ' + str(ancestor))
        normalized.append(resolved)
        if path.is_dir():
            for child in path.rglob('*'):
                if child.is_symlink() or not (child.is_dir() or child.is_file()):
                    raise ValueError('Unsupported cache member: ' + str(child))
    contexts, fsconfig, *paths = normalized
    spec = importlib.util.spec_from_file_location('sidebar_metadata', port / 'tools/partition_metadata.py')
    metadata = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(metadata)
    for source, kind in [(contexts, 'contexts'), (fsconfig, 'fsconfig')]:
        lines = metadata.read_lines(source)
        for path in paths:
            prefix = ('/' if kind == 'contexts' else '') + path.relative_to(project).as_posix()
            metadata.validate_prefix(kind, prefix)
            lines = metadata.remove_prefix(lines, kind, prefix)
            metadata.normalize_lines_for_write(source, lines, kind)


if __name__ == '__main__':
    try:
        check(*map(Path, sys.argv[1:5]), list(map(Path, sys.argv[5:])))
    except (OSError, ValueError) as error:
        print('Sidebar preflight: ' + str(error), file=sys.stderr)
        sys.exit(1)
