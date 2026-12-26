"""Verify assembled current-input APKs and all unrelated methods, without hashes."""
import argparse
import concurrent.futures
import copy
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from patch_profiles import (
    CLASS_RE, METHOD_RE, SUPER_RE, Method, Tree, require,
    _walk_smali, _parse_smali_text,
)
from fresh_evidence import OWNER, canonical, read_from_tree, replay_from_tree

_JVM_OPTS = (
    '-Dfile.encoding=UTF-8',
    '-Xms256m',
    '-Xmx1536m',
    '-XX:+UseParallelGC',
    '-XX:TieredStopAtLevel=1',
)
_SAFE_SMALI_REL = re.compile(r'smali(?:_classes\d+)?/(?:[^./][^/]*/)*[^/]+\.smali')


def change_identities(change):
    if 'identity' in change:
        return {change['identity']}
    if 'methods' in change:
        require(isinstance(change['methods'], list) and
                all(isinstance(value, str) and '->' in value for value in change['methods']),
                'Invalid grouped method record')
        return set(change['methods'])
    return {change['class'] + '->' + change['signature']}


def dex_declarations(text):
    def default_value(match):
        head, descriptor, value = match.groups()
        if 'static' not in head.split():
            return match[0]
        same = ((descriptor == 'Z' and value == 'false')
                or (descriptor in ('B', 'S', 'I') and value == '0x0')
                or (descriptor == 'J' and value == '0x0L')
                or (descriptor == 'F' and value == '0.0f')
                or (descriptor.startswith(('L', '[')) and value == 'null'))
        return head + ':' + descriptor if same else match[0]
    text = re.sub(r'(?m)^(\.field [^\n:]+):([^\s]+) = ([^\n]+)$', default_value, text)
    # Field order can change in DEX assembly; annotation ownership cannot.
    from fresh_evidence import _code_lines
    from patch_profiles import METHOD_RE
    lines = _code_lines(METHOD_RE.sub('', text))
    others, fields, identities = [], [], set()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.startswith('.field '):
            require(line != '.end field', 'Unattached field annotation block')
            others.append(line)
            index += 1
            continue
        identity = line.split(' = ')[0].split()[-1]
        require(identity not in identities, 'Duplicate assembled field declaration')
        identities.add(identity)
        block = [line]
        index += 1
        if index < len(lines) and lines[index].startswith('.annotation '):
            depth = 0
            while index < len(lines):
                current = lines[index]
                require(not current.startswith('.field '), 'Unterminated field annotation block')
                block.append(current)
                index += 1
                if current.startswith('.annotation '):
                    depth += 1
                elif current == '.end annotation':
                    depth -= 1
                    require(depth >= 0, 'Unbalanced field annotation block')
                elif current == '.end field':
                    require(depth == 0, 'Unbalanced field annotation ownership')
                    break
            require(block[-1] == '.end field', 'Unterminated field annotation ownership')
        fields.append(tuple(block))
    return others, sorted(fields)


def exception_coverage(text):
    # Preserve ordered handlers over each executable position, allowing only
    # Apktool's merge/split of adjacent ranges with identical handlers.
    parsed = []
    for line in text.splitlines():
        if not line.strip().startswith(('.catch ', '.catchall ')):
            continue
        match = re.fullmatch(r'\s*\.catch(?: (L[^;]+;)|all) \{(:[\w$]+) \.\. (:[\w$]+)\} (:[\w$]+)\s*', line)
        require(match is not None, 'Unknown catch declaration')
        parsed.append(match.groups())
    stripped = re.sub(r'(?m)^\s*\.catch(?:all| [^\n]+)[^\n]*$', '', text)
    labels, position = {}, 0
    for raw in stripped.splitlines():
        line = raw.strip()
        if re.fullmatch(r':[\w$]+', line):
            labels[line] = position
        elif line and not line.startswith(('.', '#')):
            position += 1
    coverage = [[] for _ in range(position)]
    for typ, start, end, handler in parsed:
        require(start in labels and end in labels and handler in labels,
                'Unresolved exception boundary')
        require(labels[start] < labels[end], 'Empty or reversed exception range')
        for index in range(labels[start], labels[end]):
            coverage[index].append((typ, labels[handler]))
    return canonical(stripped), coverage


def same_body(left, right):
    return (left == right or canonical(left) == canonical(right)
            or exception_coverage(left) == exception_coverage(right))


def compare_trees(original, expected, actual, selected):
    require(original.classes.keys() <= actual.classes.keys(), 'Original class removed')
    require(expected.classes.keys() == actual.classes.keys(), 'Assembled class set differs')
    require(expected.by_id.keys() == actual.by_id.keys(), 'Assembled method set differs')
    actual_declarations = {}
    for owner, (path, _) in expected.classes.items():
        actual_path = actual.classes[owner][0]
        require(path.relative_to(expected.root).parts[0] == actual_path.relative_to(actual.root).parts[0],
                'Assembled class changed DEX: ' + owner)
        exp_text = expected.files[path]
        act_text = actual.files[actual_path]
        if exp_text == act_text:
            continue
        expected_declarations = dex_declarations(exp_text)
        declarations = dex_declarations(act_text)
        actual_declarations[owner] = declarations
        require(expected_declarations == declarations,
                'Assembled declarations differ: ' + owner)
    for identity, method in expected.by_id.items():
        require(same_body(method.text, actual.by_id[identity].text),
                'Assembled method differs: ' + identity)
    for owner, (path, _) in original.classes.items():
        require(path.relative_to(original.root).parts[0] == actual.classes[owner][0].relative_to(actual.root).parts[0],
                'Original class changed DEX: ' + owner)
        if owner != OWNER:
            expected_path = expected.classes[owner][0]
            # An exact original/expected match reuses the successful assembled
            # declaration comparison. Otherwise compare against the same
            # actual declaration value, normalized lazily just once per owner.
            if original.files[path] == expected.files[expected_path]:
                continue
            act_decl = actual_declarations.get(owner)
            if act_decl is None:
                act_decl = dex_declarations(actual.files[actual.classes[owner][0]])
                actual_declarations[owner] = act_decl
            require(dex_declarations(original.files[path]) == act_decl,
                    'Original declarations changed: ' + owner)
    preserved = 0
    for identity, method in original.by_id.items():
        require(identity in actual.by_id, 'Original method removed: ' + identity)
        if identity not in selected:
            # Every expected method was already checked against actual. Only
            # exact original/expected text equality permits skipping the
            # repeated original/actual canonicalization; changes still get
            # the original full body/exception-coverage comparison.
            require(method.text == expected.by_id[identity].text
                    or same_body(method.text, actual.by_id[identity].text),
                    'Unselected method changed: ' + identity)
            preserved += 1
    require(actual.by_id.keys() - original.by_id.keys() <= selected,
            'Unrecorded new method')
    added = actual.classes.keys() - original.classes.keys()
    require(added <= {identity.split('->')[0] for identity in selected} | {OWNER},
            'Unrecorded new class')
    return {'original_classes': len(original.classes), 'assembled_classes': len(actual.classes),
            'assembled_methods': len(actual.by_id), 'unselected_methods_preserved': preserved,
            'selected_methods': len(selected), 'added_classes': len(added)}


def _smalidir(dex_name):
    return 'smali' if dex_name == 'classes.dex' else 'smali_' + dex_name[:-4]


def _win_physical_ram_mib():
    try:
        import win_native_compat
        return win_native_compat.total_physical_memory_mib()
    except Exception:
        return 16384


def _link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError as exc:
        if exc.errno in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.EACCES, errno.EINVAL):
            shutil.copy2(src, dst)
        else:
            raise


def _fast_rmtree(path: Path):
    try:
        import win_native_compat
        fn = getattr(win_native_compat, 'fast_rmtree', None)
        if fn is not None:
            fn(path)
            return
    except Exception:
        pass
    if os.name == 'nt' and path.is_dir():
        subprocess.run(['cmd', '/c', 'rd', '/s', '/q', str(path)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if not path.exists():
            return
    shutil.rmtree(path)


def _dex_from_sdir(sdir):
    return 'classes.dex' if sdir == 'smali' else sdir[6:] + '.dex'


def _load_prepatch(expected, original, orig_dexes, orig_dex_crcs, dex_changed=None):
    prepatch_dir = expected.parent / 'prepatch-smali'
    if not prepatch_dir.is_dir() or prepatch_dir.is_symlink():
        return None
    manifest_path = prepatch_dir / 'manifest.json'
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if (not isinstance(manifest, dict) or manifest.get('schema') != 1
            or manifest.get('original_size') != original.stat().st_size
            or manifest.get('original_dex_crcs') != orig_dex_crcs):
        return None
    modified = manifest.get('modified')
    added = manifest.get('added')
    removed = manifest.get('removed')
    if not all(isinstance(v, list) and all(isinstance(s, str) and _SAFE_SMALI_REL.fullmatch(s) for s in v)
               for v in (modified, added, removed)):
        return None
    allowed_dexes = set(orig_dexes) if dex_changed is None else set(dex_changed)
    files_dir = prepatch_dir / 'files'
    for rel in modified + removed:
        if _dex_from_sdir(rel.split('/', 1)[0]) not in allowed_dexes:
            return None
        backup = files_dir / rel
        if not backup.is_file() or backup.is_symlink():
            return None
        probe = backup.parent
        while probe != prepatch_dir and probe != probe.parent:
            if probe.is_symlink():
                return None
            probe = probe.parent
    for rel in added:
        if _dex_from_sdir(rel.split('/', 1)[0]) not in allowed_dexes:
            return None
        if not (expected / rel).is_file():
            return None
    return prepatch_dir, manifest


def _parse_smali_folder(base_root, folder_name):
    raw_open = open
    try:
        import win_native_compat
        raw_open = getattr(win_native_compat, '_ORIG_OPEN', open)
    except Exception:
        pass
    folder = base_root / folder_name
    files = {}
    methods = []
    classes = {}
    for path in _walk_smali(folder):
        rel = path.relative_to(base_root)
        with raw_open(str(path), 'r', encoding='utf-8') as stream:
            text = stream.read()
        owner, super_owner, file_methods = _parse_smali_text(path, text)
        require(owner not in classes, f'Duplicate class: {owner}')
        classes[owner] = (rel, super_owner)
        files[rel] = text
        for method in file_methods:
            methods.append((rel, method))
    return files, classes, methods


def _reconstruct_folder_from_prepatch(exp_folder, expected, sdir, prepatch_dir, manifest):
    added_rels = {Path(rel) for rel in manifest['added'] if rel.split('/', 1)[0] == sdir}
    modified_rels = {Path(rel): rel for rel in manifest['modified'] if rel.split('/', 1)[0] == sdir}
    removed_rels = {Path(rel): rel for rel in manifest['removed'] if rel.split('/', 1)[0] == sdir}
    if not added_rels and not modified_rels and not removed_rels:
        return exp_folder
    exp_files, exp_classes, exp_methods = exp_folder
    touched = added_rels | modified_rels.keys()
    src_files = {rel: text for rel, text in exp_files.items() if rel not in touched}
    src_classes = {owner: val for owner, val in exp_classes.items() if val[0] not in touched}
    src_methods = [(rel, m) for rel, m in exp_methods if rel not in touched]
    files_dir = prepatch_dir / 'files'
    restored_entries = sorted(list(modified_rels.items()) + list(removed_rels.items()), key=lambda item: item[0])
    for rel, rel_posix in restored_entries:
        with open(files_dir / rel_posix, 'r', encoding='utf-8') as stream:
            orig_text = stream.read()
        owner, super_owner, file_methods = _parse_smali_text(expected / rel, orig_text)
        require(owner not in src_classes, f'Duplicate class: {owner}')
        src_files[rel] = orig_text
        src_classes[owner] = (rel, super_owner)
        for m in file_methods:
            src_methods.append((rel, m))
    return src_files, src_classes, src_methods


def _compose_tree(root, folder_names, parsed_by_folder, build_indexes=True):
    tree = Tree.__new__(Tree)
    tree.root = root
    tree.files = {}
    tree.methods = []
    tree.by_id = {}
    tree.classes = {}
    tree.by_owner = {}
    tree.callers_of = {}
    files_dst = tree.files
    classes_dst = tree.classes
    methods_dst = tree.methods
    by_id_dst = tree.by_id
    by_owner_dst = tree.by_owner
    callers_dst = tree.callers_of
    for folder_name in folder_names:
        files, classes, methods = parsed_by_folder[folder_name]
        for rel, text in files.items():
            files_dst[root / rel] = text
        for owner, (rel, super_owner) in classes.items():
            require(owner not in classes_dst, f'Duplicate class: {owner}')
            classes_dst[owner] = (root / rel, super_owner)
            if build_indexes:
                by_owner_dst[owner] = []
        for rel, proto in methods:
            m = copy.copy(proto)
            m.path = root / rel
            ident = m.identity
            require(ident not in by_id_dst, f'Duplicate method: {ident}')
            methods_dst.append(m)
            by_id_dst[ident] = m
            if build_indexes:
                by_owner_dst[m.owner].append(m)
                for call in m.calls:
                    lst = callers_dst.get(call)
                    if lst is None:
                        callers_dst[call] = [m]
                    else:
                        lst.append(m)
    return tree


def _try_dex_worker_decode(archive_path: Path, dest_root: Path, apktool: Path, dex_changed=None) -> bool:
    try:
        worker_jar = apktool.parent / 'dex_worker.jar'
        if not worker_jar.is_file():
            worker_jar = Path(__file__).resolve().parents[2] / 'host_tools/dex_worker.jar'
        if not worker_jar.is_file() or not apktool.is_file():
            return False
        tools_dir = Path(__file__).resolve().parents[2] / 'tools'
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import apk_patcher_fastzip
        args = [str(archive_path), str(dest_root), '--jobs', '8']
        if dex_changed:
            args.extend(['--dex', ','.join(sorted(dex_changed))])
        apk_patcher_fastzip.dex_worker_call(
            'decode', args, apktool_jar=apktool, dex_worker_jar=worker_jar)
        return True
    except Exception:
        return False


def _disassemble_side(side_name, archive_path, dex_changed, apktool, work):
    dest_root = work / side_name
    if not dex_changed:
        dest_root.mkdir(parents=True, exist_ok=True)
        return
    if _try_dex_worker_decode(archive_path, dest_root, apktool, dex_changed):
        for dex_name in dex_changed:
            require((dest_root / _smalidir(dex_name)).is_dir(), f'Failed to disassemble {dex_name}')
        return
    if len(dex_changed) == 1:
        dest_root.mkdir(parents=True, exist_ok=True)
        dex_name = next(iter(dex_changed))
        sdir = _smalidir(dex_name)
        with tempfile.TemporaryDirectory(prefix=f'dis-{side_name}-{dex_name}-', dir=work) as td:
            td_path = Path(td)
            with zipfile.ZipFile(archive_path) as zf:
                raw = zf.read(dex_name)
            part_jar = td_path / 'part.jar'
            with zipfile.ZipFile(part_jar, 'x', compression=zipfile.ZIP_STORED) as out_zf:
                out_zf.writestr('classes.dex', raw)
            cmd = ['java', *_JVM_OPTS, '-jar', str(apktool),
                   'd', '-j', '6', '-r', '-o', str(td_path / 'out'), str(part_jar)]
            with (work / f'{side_name}-{dex_name}.log').open('w') as log:
                subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True)
            require((td_path / 'out/smali').is_dir(), f'Failed to disassemble {dex_name}')
            (td_path / 'out/smali').rename(dest_root / sdir)
    else:
        cmd = ['java', *_JVM_OPTS, '-jar', str(apktool),
               'd', '-j', '8', '-f', '-r', '-o', str(dest_root), str(archive_path)]
        with (work / f'{side_name}.log').open('w') as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True)
        for dex_name in dex_changed:
            require((dest_root / _smalidir(dex_name)).is_dir(), f'Failed to disassemble {dex_name}')


def _prepare_selective_trees(original, candidate, expected, record, apktool, work):
    if record.get('profile') == 'installer':
        return None
    entries = record.get('changed_entries', [])
    if not all(e == 'AndroidManifest.xml' or re.fullmatch(r'classes(?:[2-9]|[1-9][0-9]+)?\.dex', e) for e in entries):
        return None
    dex_changed = {e for e in entries if e != 'AndroidManifest.xml'}
    with zipfile.ZipFile(original) as orig_zf, zipfile.ZipFile(candidate) as cand_zf:
        orig_dexes = sorted(n for n in orig_zf.namelist() if re.fullmatch(r'classes\d*\.dex', n))
        cand_dexes = sorted(n for n in cand_zf.namelist() if re.fullmatch(r'classes\d*\.dex', n))
        if not orig_dexes or orig_dexes != cand_dexes or not dex_changed.issubset(orig_dexes):
            return None
        unchanged_dexes = [d for d in orig_dexes if d not in dex_changed]
        for d in unchanged_dexes:
            if not (expected / _smalidir(d)).is_dir() or orig_zf.read(d) != cand_zf.read(d):
                return None
        orig_dex_crcs = {d: [orig_zf.getinfo(d).CRC, orig_zf.getinfo(d).file_size] for d in orig_dexes}
        cand_manifest = cand_zf.read('AndroidManifest.xml')
    prepatch = _load_prepatch(expected, original, orig_dexes, orig_dex_crcs, dex_changed)
    src_root, act_root = work / 'source', work / 'actual'
    src_root.mkdir(parents=True, exist_ok=True)

    sides = [('actual', candidate)]
    if prepatch is None:
        sides.insert(0, ('source', original))
    if len(sides) == 2 and dex_changed:
        workers = 2
        if os.name == 'nt' and _win_physical_ram_mib() <= 10240:
            workers = 1
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(lambda item: _disassemble_side(item[0], item[1], dex_changed, apktool, work), sides))
    else:
        for side_name, arch in sides:
            _disassemble_side(side_name, arch, dex_changed, apktool, work)

    act_root.mkdir(parents=True, exist_ok=True)
    if not (act_root / 'AndroidManifest.xml').is_file():
        (act_root / 'AndroidManifest.xml').write_bytes(cand_manifest)

    folder_names = sorted((_smalidir(d) for d in orig_dexes))
    parse_tasks = [(expected, _smalidir(d)) for d in unchanged_dexes]
    for d in sorted(dex_changed):
        sdir = _smalidir(d)
        parse_tasks.append((expected, sdir))
        parse_tasks.append((act_root, sdir))
        if prepatch is None:
            parse_tasks.append((src_root, sdir))
    parsed_lookup = {}
    if len(parse_tasks) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(parse_tasks))) as pool:
            for (root_arg, sdir_arg), res in zip(
                parse_tasks,
                pool.map(lambda item: _parse_smali_folder(item[0], item[1]), parse_tasks),
            ):
                parsed_lookup[(root_arg, sdir_arg)] = res
    elif parse_tasks:
        r0, s0 = parse_tasks[0]
        parsed_lookup[(r0, s0)] = _parse_smali_folder(r0, s0)

    shared_unchanged = {_smalidir(d): parsed_lookup[(expected, _smalidir(d))] for d in unchanged_dexes}
    src_parsed = dict(shared_unchanged)
    exp_parsed = dict(shared_unchanged)
    act_parsed = dict(shared_unchanged)
    for d in sorted(dex_changed):
        sdir = _smalidir(d)
        exp_folder = parsed_lookup[(expected, sdir)]
        exp_parsed[sdir] = exp_folder
        act_parsed[sdir] = parsed_lookup[(act_root, sdir)]
        if prepatch is not None:
            src_parsed[sdir] = _reconstruct_folder_from_prepatch(
                exp_folder, expected, sdir, prepatch[0], prepatch[1])
        else:
            src_parsed[sdir] = parsed_lookup[(src_root, sdir)]
    return (
        _compose_tree(src_root, folder_names, src_parsed, build_indexes=False),
        _compose_tree(expected, folder_names, exp_parsed, build_indexes=False),
        _compose_tree(act_root, folder_names, act_parsed, build_indexes=True),
    )


def verify(original, candidate, expected, record, apktool, output):
    original = Path(original).resolve()
    candidate = Path(candidate).resolve()
    expected = Path(expected).resolve()
    record = json.loads(Path(record).read_text(encoding='utf-8'))
    selected = {identity for result in record['results'] for change in result['changes']
                for identity in change_identities(change)}
    work = Path(tempfile.mkdtemp(prefix='class-audit-', dir=output.parent)).resolve()
    require(work.parent == output.parent.resolve(), 'Invalid audit work directory')
    try:
        selective = _prepare_selective_trees(original, candidate, expected, record, apktool, work)
        if selective is not None:
            original_tree, expected_tree, actual_tree = selective
        else:
            with zipfile.ZipFile(original) as orig_zf:
                orig_dexes = sorted(n for n in orig_zf.namelist() if re.fullmatch(r'classes\d*\.dex', n))
                orig_dex_crcs = {d: [orig_zf.getinfo(d).CRC, orig_zf.getinfo(d).file_size] for d in orig_dexes}
            prepatch = _load_prepatch(expected, original, orig_dexes, orig_dex_crcs, None)

            def _decode_full(pair):
                name, source = pair
                if record.get('profile') != 'installer' and _try_dex_worker_decode(
                        Path(source), work / name, apktool, None):
                    return
                command = ['java', *_JVM_OPTS, '-jar', str(apktool),
                           'd', '-j', '8', '-f', '-r', '-o', str(work / name), str(source)]
                with (work / (name + '.log')).open('w') as log:
                    subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)

            if prepatch is not None:
                _decode_full(('actual', candidate))
                folder_names = sorted((_smalidir(d) for d in orig_dexes))
                exp_parsed = {sdir: _parse_smali_folder(expected, sdir) for sdir in folder_names}
                src_parsed = {
                    sdir: _reconstruct_folder_from_prepatch(
                        exp_parsed[sdir], expected, sdir, prepatch[0], prepatch[1])
                    for sdir in folder_names
                }
                original_tree = _compose_tree(work / 'source', folder_names, src_parsed, build_indexes=False)
                expected_tree = _compose_tree(expected, folder_names, exp_parsed, build_indexes=False)
                actual_tree = Tree(work / 'actual')
            else:
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    list(pool.map(_decode_full, (('source', original), ('actual', candidate))))
                original_tree, expected_tree, actual_tree = Tree(work / 'source'), Tree(expected), Tree(work / 'actual')
        require(actual_tree.root == work/'actual' and actual_tree.root.parent == work,
                'Evidence Tree is not this fresh candidate audit decode')
        counts = compare_trees(original_tree, expected_tree, actual_tree, selected)
        # Only this fresh actual Tree survives into evidence read/replay.
        del original_tree, expected_tree
        if record['profile'] == 'installer':
            # Binary resources are audited against the archive freshly decoded above.
            shutil.copyfile(candidate, work/'original.archive')
        evidence = read_from_tree(actual_tree, record['profile'], record['original']['package'])
        if record.get('method_evidence', {}).get('source') == 'withdraw-only-no-owned-evidence':
            from selective_withdrawal import WITHDRAW_ONLY, POLICY
            require(record['profile'] in WITHDRAW_ONLY and record.get('scope_policy') == POLICY
                    and not selected and not record['changed_entries'] and evidence is None,
                    'Withdraw-only no-op contract differs')
            from build_project import same_bytes
            require(same_bytes(original, candidate), 'Withdraw-only unowned input was modified')
        else:
            require(evidence is not None, 'Assembled evidence missing')
            results = replay_from_tree(actual_tree, evidence, record['profile'], record['original']['package'])
            require({identity for r in results for c in r['changes'] for identity in change_identities(c)} == selected,
                    'Assembled semantic target set differs')
        report = {'status': 'all-classes-and-current-evidence-passed', **counts,
                  'runtime_verified': False, 'digest_performed': False}
        output.write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(report))
    finally:
        # Only this invocation's freshly allocated audit scratch is removed.
        _fast_rmtree(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('original', 'candidate', 'expected', 'record', 'apktool', 'output'):
        parser.add_argument('--'+name, required=True, type=Path)
    args = parser.parse_args()
    try:
        verify(**vars(args))
    except (ValueError, RuntimeError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(2, 'CLASS VERIFICATION STOPPED: '+str(exc)+'\n')


if __name__ == '__main__':
    main()
