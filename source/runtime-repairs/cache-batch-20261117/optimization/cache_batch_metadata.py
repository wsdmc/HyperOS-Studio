#!/usr/bin/env python3
"""Filter boot-cache metadata once, after the existing validated path cleanup.

Install beside boot_cache.py. This module never deletes cache files and only
writes metadata paths resolved by that module's original preflight.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys


PARTS = ('system', 'system_ext', 'product')
TERMINAL = object()
SIDECARS = ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta')
CACHE_NAME = re.compile(r'[A-Za-z0-9_.@+-]+\.(?:art|odex|vdex|oat)(?:\.fsv_meta)?')
BOOT_NAME = re.compile(r'boot(?:-[A-Za-z0-9_.@+-]+)?\.(?:art|oat|vdex)(?:\.fsv_meta)?')
ISAS = {'arm', 'arm64', 'x86', 'x86_64', 'riscv64'}


class PrefixIndex:
    """The original literal prefix rule, indexed by characters rather than paths."""

    def __init__(self, prefixes, kind, metadata):
        self.root = {}
        self.boundaries = {'/', '(', '['} if kind == 'contexts' else {'/'}
        self.empty = True
        for prefix in prefixes:
            metadata.validate_prefix(kind, prefix)
            self.empty = False
            node = self.root
            for character in prefix:
                node = node.setdefault(character, {})
            node[TERMINAL] = True

    def matches(self, key):
        node = self.root
        for index, character in enumerate(key):
            if TERMINAL in node and character in self.boundaries:
                return True
            node = node.get(character)
            if node is None:
                return False
        return TERMINAL in node


def remove_prefixes(lines, kind, prefixes, metadata):
    """Equal to successive original remove_prefix calls, including first-key wins.

    An empty prefix list is a true no-op: the old caller never deduplicated or
    normalized a metadata file for an untouched partition.
    """
    index = PrefixIndex(prefixes, kind, metadata)
    if index.empty:
        return list(lines)
    emitted = set()
    result = []
    for line in lines:
        key = metadata.metadata_key(line, kind)
        if key is None:
            result.append(line)
        elif not index.matches(key) and key not in emitted:
            result.append(line)
            emitted.add(key)
    return result


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError('Unable to load local metadata module: ' + str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def safe_absolute(value, *, leaf_link=False):
    path = Path(value)
    if (not path.is_absolute() or '..' in path.parts or
            any(character in str(path) for character in '\r\n\t')):
        raise ValueError('Unsafe absolute path: ' + str(path))
    for component in reversed((path, *path.parents)):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) and not (leaf_link and component == path):
            raise ValueError('Symlink path component: ' + str(component))
        if component != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError('Non-directory ancestor: ' + str(component))
    return path


def regular(path):
    path = safe_absolute(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Expected independent regular file: ' + str(path))
    return info


def file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)


def group_removals(removals, metadata):
    groups = {}
    seen = set()
    for item in removals:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str):
            raise ValueError('Invalid cleanup removal row')
        relative = item['path']
        metadata.validate_relative_path(relative)
        part, separator, child = relative.partition('/')
        if part not in PARTS or not separator or not child:
            raise ValueError('Cleanup is outside selected system partitions: ' + relative)
        if relative in seen:
            raise ValueError('Duplicate cleanup path: ' + relative)
        seen.add(relative)
        groups.setdefault(part, []).append(relative)
    return groups


def validate_plan(plan, project, port, expected_metadata, metadata):
    if (not isinstance(plan, dict) or type(plan.get('schema')) is not int or
            plan['schema'] != 1 or plan.get('project') != str(project) or
            plan.get('port') != str(port) or
            plan.get('no_data_or_apex_payload_operations') is not True):
        raise ValueError('Cleanup plan identity or scope differs')
    if plan.get('metadata') != expected_metadata:
        raise ValueError('Plan metadata differs from current port metadata resolution')
    if not isinstance(plan.get('removals'), list):
        raise ValueError('Cleanup removals must be a list')
    targets = plan.get('targets')
    if not isinstance(targets, list) or not targets:
        raise ValueError('Cleanup target list is empty or invalid')
    sidecars = set()
    for target in targets:
        if (not isinstance(target, str) or not target.startswith('/') or
                not target.endswith('.jar') or '\\' in target or
                any(character.isspace() for character in target)):
            raise ValueError('Invalid cleanup carrier target')
        carrier = target[1:]
        if carrier.startswith('system/'):
            carrier = 'system/' + carrier
        metadata.validate_relative_path(carrier)
        carrier_part, _, carrier_child = carrier.partition('/')
        root = 'system/framework/' if carrier_part == 'system' else 'framework/'
        if carrier_part not in PARTS or not carrier_child.startswith(root):
            raise ValueError('Carrier is outside framework roots: ' + target)
        regular(project / carrier)
        sidecars.update(carrier + suffix for suffix in SIDECARS)
    groups = group_removals(plan['removals'], metadata)
    cache_count = 0
    for item in plan['removals']:
        relative, reason = item['path'], item.get('reason')
        part, _, child = relative.partition('/')
        root = 'system/framework/' if part == 'system' else 'framework/'
        if reason == 'changed_carrier_sidecar':
            if relative not in sidecars or item.get('symlink') is not False:
                raise ValueError('Sidecar differs from selected carrier whitelist: ' + relative)
        else:
            cache_count += 1
            suffix = child[len(root):] if child.startswith(root) else ''
            layout = PurePosixPath(suffix).parts
            shared_or_isa = (len(layout) == 1 or
                             (len(layout) == 2 and layout[0] in ISAS))
            server_layout = len(layout) == 3 and layout[0] == 'oat' and layout[1] in ISAS
            if (not isinstance(reason, str) or
                    not (reason in {'whole_boot_family', 'server_precompiled_partial_apex_config'} or
                         reason.startswith('server_depends_on_boot:')) or
                    not child.startswith(root) or not CACHE_NAME.fullmatch(PurePosixPath(child).name)):
                raise ValueError('Cache removal differs from framework whitelist: ' + relative)
            if reason == 'whole_boot_family':
                if not (shared_or_isa or server_layout) or not BOOT_NAME.fullmatch(layout[-1]):
                    raise ValueError('Boot cache layout differs from original whitelist: ' + relative)
            elif not server_layout:
                raise ValueError('Server cache is outside framework/oat/ISA: ' + relative)
    if type(plan.get('cache_count')) is not int or plan['cache_count'] != cache_count:
        raise ValueError('Cleanup cache count differs')
    return groups


def prepare_metadata(groups, paths, project, metadata):
    """Validate and render every selected file before any metadata is replaced."""
    prepared = []
    targets = set()
    for part, relatives in groups.items():
        if part not in paths or set(paths[part]) != {'contexts', 'fsconfig'}:
            raise ValueError('Incomplete current metadata mapping: ' + part)
        for kind in ('contexts', 'fsconfig'):
            path = safe_absolute(paths[part][kind])
            if not path.is_relative_to(project):
                raise ValueError('Metadata is outside project: ' + str(path))
            info = regular(path)
            identity = (info.st_dev, info.st_ino)
            if path in targets or identity in targets:
                raise ValueError('Metadata paths alias one another')
            targets.add(path)
            targets.add(identity)
            prefixes = [('' if kind == 'fsconfig' else '/') + relative for relative in relatives]
            lines = remove_prefixes(metadata.read_lines(path), kind, prefixes, metadata)
            rendered = metadata.normalize_lines_for_write(path, lines, kind)
            prepared.append((path, kind, rendered, file_identity(info)))
    return prepared


def commit_metadata(prepared, metadata):
    # The existing coordinator's shared lock remains held. Also reject external
    # metadata replacement/content changes observed between preparation and write.
    for path, _, _, expected in prepared:
        if file_identity(regular(path)) != expected:
            raise ValueError('Metadata changed after preparation: ' + str(path))
    for path, kind, lines, _ in prepared:
        metadata.write_lines(path, lines, kind, preserve_from=path)


def check_deleted_paths(plan, project):
    # The original shell has just validated/deleted every leaf. Under its held
    # lock, validate each distinct shared parent once instead of repeating the
    # same ancestor lstat chain thousands of times on Windows mounted volumes.
    parents = set()
    for item in plan['removals']:
        path = project / item['path']
        parent = path.parent
        if parent not in parents:
            safe_absolute(parent)
            if not parent.is_relative_to(project):
                raise ValueError('Cleanup parent is outside project: ' + str(parent))
            parents.add(parent)
        if os.path.lexists(path):
            raise ValueError('Cleanup path still exists; metadata commit refused: ' + str(path))


def apply_metadata_plan(plan, project, port, expected_metadata, metadata):
    project, port = safe_absolute(project), safe_absolute(port)
    groups = validate_plan(plan, project, port, expected_metadata, metadata)
    # The shell uses the original remove_path_if_exists for each validated row.
    # Reject an incomplete deletion pass; cache metadata must not be removed first.
    check_deleted_paths(plan, project)
    prepared = prepare_metadata(groups, expected_metadata, project, metadata)
    commit_metadata(prepared, metadata)
    return {'status': 'cache-metadata-batch-completed', 'removals': len(plan['removals']),
            'metadata_files': len(prepared), 'device_tested': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    args = parser.parse_args()
    try:
        project, port = safe_absolute(args.project), safe_absolute(args.port)
        plan_path = safe_absolute(args.plan)
        regular(plan_path)
        if plan_path.is_relative_to(project) or plan_path.is_relative_to(port):
            raise ValueError('Cleanup plan must be outside project/port')
        boot = load_module(safe_absolute(Path(__file__).parent / 'boot_cache.py'), 'batch_boot_cache')
        metadata = boot.load_metadata(port)
        plan = json.loads(plan_path.read_text(encoding='utf-8'))
        result = apply_metadata_plan(plan, project, port, boot.metadata_paths(port, project), metadata)
        print(json.dumps(result))
        return 0
    except (OSError, ValueError, RuntimeError, UnicodeError, KeyError, TypeError) as error:
        print('Boot cache batch metadata: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
