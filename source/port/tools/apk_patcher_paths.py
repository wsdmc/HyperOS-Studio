#!/usr/bin/env python3
"""Reject archive/session path aliases before the shell patcher reads or writes."""
from pathlib import Path
import argparse
import os
import re
import stat
import sys


class PathError(ValueError):
    pass


FILES = ('archive.path', 'archive.kind', 'ready', 'finalized', 'changed.entries',
         'original.archive', 'rebuilt.archive', 'patched.archive', 'aligned.archive',
         'signing.before', 'snapshot.changed.entries')
DIRECTORIES = ('decoded', 'snapshot')


def checked(raw, kind, required=False):
    if not raw or '\n' in str(raw) or '\r' in str(raw):
        raise PathError('Empty or multiline path')
    # Check each spelling component before eliminating "..": a symlink/../x
    # must not evade the parent checks through os.path.abspath normalization.
    path = Path(raw)
    if not path.is_absolute():
        path = Path.cwd() / path
    cursor = Path(path.anchor)
    parts = path.parts[1:]
    for index, part in enumerate(parts):
        if part == '..':
            cursor = cursor.parent
            continue
        cursor /= part
        try:
            info = cursor.lstat()
        except FileNotFoundError:
            if index != len(parts) - 1:
                raise PathError('Missing parent component: ' + str(cursor))
            continue
        if stat.S_ISLNK(info.st_mode):
            raise PathError('Symlink path rejected: ' + str(cursor))
        if index != len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise PathError('Non-directory parent rejected: ' + str(cursor))
    try:
        info = cursor.lstat()
    except FileNotFoundError:
        if required:
            raise PathError('Required path missing: ' + str(cursor))
        if not cursor.parent.is_dir():
            raise PathError('Output parent missing: ' + str(cursor.parent))
        return cursor
    expected = stat.S_ISDIR if kind == 'dir' else stat.S_ISREG
    if not expected(info.st_mode):
        raise PathError('Unexpected path type: ' + str(cursor))
    if kind == 'file' and info.st_nlink != 1:
        raise PathError('Hard-linked file rejected: ' + str(cursor))
    return cursor


def tree(directory):
    if not directory.exists():
        return
    pending = [directory]
    while pending:
        for item in os.scandir(pending.pop()):
            info = os.lstat(item.path)
            if stat.S_ISLNK(info.st_mode):
                raise PathError('Symlink in session tree: ' + item.path)
            if stat.S_ISDIR(info.st_mode):
                pending.append(Path(item.path))
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise PathError('Special or hard-linked session file: ' + item.path)


def session_paths(raw):
    session = checked(raw, 'dir', True)
    for name in FILES:
        checked(session / name, 'file')
    for name in DIRECTORIES:
        checked(session / name, 'dir')
    return session


def entry_path(session, entry):
    # All current callers replace root ZIP entries. Reject path traversal,
    # option/glob syntax and names colliding with session state/output files.
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+-]*', entry) or entry in FILES + DIRECTORIES:
        raise PathError('Invalid or reserved archive entry: ' + repr(entry))
    return checked(session / entry, 'file')


def finalize(session_raw, archive_raw, kind, decoded_raw):
    session = session_paths(session_raw)
    archive = checked(archive_raw, 'file', True)
    decoded = checked(decoded_raw, 'dir')
    if decoded != session / 'decoded':
        raise PathError('Decoded path differs from prepared session')
    if archive in {session / name for name in FILES} or decoded in archive.parents:
        raise PathError('Output archive overlaps session intermediate state')
    if kind not in ('apk', 'jar'):
        raise PathError('Unknown archive kind: ' + kind)
    checked(session / 'ready', 'file', True)
    # Some existing Python callers supply the variables directly. Do not add
    # metadata requirements beyond their pre-existing finalize contract.
    if (session / 'archive.path').exists():
        recorded_archive = (session / 'archive.path').read_text(encoding='utf-8').rstrip('\n')
        if checked(recorded_archive, 'file', True) != archive:
            raise PathError('Archive path differs from prepared session')
    if (session / 'archive.kind').exists():
        if (session / 'archive.kind').read_text(encoding='utf-8').strip() != kind:
            raise PathError('Archive kind differs from prepared session')
    tree(decoded)
    entries = session / 'changed.entries'
    if entries.exists():
        for entry in entries.read_text(encoding='utf-8').splitlines():
            if entry:
                entry_path(session, entry)
    if (session / 'finalized').exists() or not entries.exists() or not entries.stat().st_size:
        return
    checked(session / 'original.archive', 'file', True)
    checked(decoded, 'dir', True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('session', 'open', 'finalize', 'entry', 'snapshot', 'files'))
    parser.add_argument('paths', nargs='+')
    args = parser.parse_args()
    try:
        if args.action == 'files':
            for path in args.paths:
                checked(path, 'file')
            return
        session = session_paths(args.paths[0])
        if args.action == 'session':
            return
        if args.action == 'open':
            archive = checked(args.paths[1], 'file', True)
            if session == archive or session in archive.parents:
                raise PathError('Archive input must be outside its disposable session')
            tree(session)
        elif args.action == 'finalize':
            finalize(*args.paths)
        elif args.action == 'entry':
            entry_path(session, args.paths[1])
        elif args.action == 'snapshot':
            decoded = checked(args.paths[1], 'dir', True)
            snapshot = checked(args.paths[2], 'dir')
            if decoded != session / 'decoded' or snapshot != session / 'snapshot':
                raise PathError('Snapshot paths differ from prepared session')
            tree(decoded)
            tree(snapshot)
    except (OSError, UnicodeError, ValueError, IndexError) as error:
        print('APK/JAR path guard: ' + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
