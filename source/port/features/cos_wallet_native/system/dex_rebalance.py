"""Dynamic multidex spillover rebalancer for 65,536 method_ids / field_ids ceilings."""
from collections import Counter, defaultdict
import concurrent.futures
import json
import os
from pathlib import Path
import re
import struct
import sys
import zipfile

SAFE_CEILING = 65534
TARGET_HEADROOM = 65200

_DEX_ENTRY_RE = re.compile(r'^classes(?:[2-9]|[1-9][0-9]+)?\.dex$')
_CLASS_HEADER_RE = re.compile(r'^\.class\b([^\n]*) (L[^;\s]+;)\r?$', re.M)
_SUPER_RE = re.compile(r'^\.super\b[^\n]* (L[^;\s]+;)\r?$', re.M)
_METHOD_HEADER_RE = re.compile(r'^\.method\b([^\n]*) ([^\s(]+\([^)\s]*\)\S+)\r?$', re.M)
_FIELD_HEADER_RE = re.compile(r'^\.field\b([^\n]*) ([^\s:=]+:[^\s=]+)', re.M)
_STRING_COMMENT_RE = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*')
_METHOD_REF_RE = re.compile(
    r'((?:\[*L[^;\s"\'(),{}]+;|\[+[ZBSCIFJD])->[^\s("#:{}]+\([^)\s]*\)(?:V|\[*[ZBSCIFJD]|\[*L[^;\s"\'(),{}]+;))'
)
_FIELD_REF_RE = re.compile(
    r'((?:\[*L[^;\s"\'(),{}]+;)->[^\s:"#:{}]+:(?:\[*[ZBSCIFJD]|\[*L[^;\s"\'(),{}]+;))'
)
_CLASS_DESC_RE = re.compile(r'L[A-Za-z0-9_$]+(?:/[A-Za-z0-9_$]+)*;')
_CONST_STRING_RE = re.compile(r'(?m)^(    const-string)(?= )')

_PROTECTED_PREFIXES = (
    'Llocal/mio/wallet/',
    'Landroid/',
    'Ljava/',
    'Ljavax/',
    'Ldalvik/',
    'Lcom/android/internal/',
)


def _raw_open():
    compat = sys.modules.get('win_native_compat')
    orig = getattr(compat, '_ORIG_OPEN', None) if compat is not None else None
    return orig if callable(orig) else open


def _raw_scandir():
    compat = sys.modules.get('win_native_compat')
    orig = getattr(compat, '_ORIG_SCANDIR', None) if compat is not None else None
    return orig if callable(orig) else os.scandir


def _dex_order(entry_name):
    if entry_name == 'classes.dex':
        return 1
    return int(entry_name[7:-4])


def _folder_for_dex(entry_name):
    return 'smali' if entry_name == 'classes.dex' else 'smali_' + entry_name[:-4]


def _dex_for_folder(folder_name):
    if folder_name == 'smali':
        return 'classes.dex'
    m = re.fullmatch(r'smali_(classes(?:[2-9]|[1-9][0-9]+))', folder_name)
    return (m[1] + '.dex') if m else None


def _iter_smali_files(root):
    scandir = _raw_scandir()
    root_str = os.fspath(root)
    if not os.path.isdir(root_str):
        return []
    out = []
    stack = [root_str]
    while stack:
        cur = stack.pop()
        try:
            it = scandir(cur)
        except OSError:
            continue
        with it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif entry.name.endswith('.smali'):
                        out.append(Path(entry.path))
                except OSError:
                    continue
    out.sort()
    return out


def _read_archive_dex_headers(archive_path):
    headers = {}
    if not archive_path.is_file():
        return headers
    with zipfile.ZipFile(archive_path, 'r') as zf:
        for info in zf.infolist():
            if not _DEX_ENTRY_RE.fullmatch(info.filename):
                continue
            with zf.open(info) as fp:
                hdr = fp.read(0x60)
            if len(hdr) < 0x60 or hdr[:4] != b'dex\n':
                raise RuntimeError('Invalid DEX header in ' + info.filename)
            str_sz = struct.unpack_from('<I', hdr, 0x38)[0]
            typ_sz = struct.unpack_from('<I', hdr, 0x40)[0]
            fld_sz = struct.unpack_from('<I', hdr, 0x50)[0]
            mtd_sz = struct.unpack_from('<I', hdr, 0x58)[0]
            headers[info.filename] = (typ_sz, fld_sz, mtd_sz, str_sz)
    return headers


def _parse_smali_batch(args):
    root, paths = args
    raw_open = _raw_open()
    parsed = []
    for path in paths:
        with raw_open(path, 'r', encoding='utf-8') as fh:
            raw = fh.read()
        ch = _CLASS_HEADER_RE.search(raw)
        if ch is None:
            raise RuntimeError('Missing .class header in ' + str(path))
        flags = frozenset(ch[1].split())
        owner = ch[2]
        sup_m = _SUPER_RE.search(raw)
        sup = sup_m[1] if sup_m else ''
        clean = _STRING_COMMENT_RE.sub('', raw)
        mdefs = {owner + '->' + m[2]: frozenset(m[1].split()) for m in _METHOD_HEADER_RE.finditer(clean)}
        fdefs = {owner + '->' + f[2]: frozenset(f[1].split()) for f in _FIELD_HEADER_RE.finditer(clean)}
        mrefs = frozenset(mdefs.keys() | {m[1] for m in _METHOD_REF_RE.finditer(clean)})
        frefs = frozenset(fdefs.keys() | {f[1] for f in _FIELD_REF_RE.finditer(clean)})
        trefs = frozenset(_CLASS_DESC_RE.findall(clean))
        rel = path.relative_to(root).as_posix()
        inner = owner[1:-1]
        pkg = inner.rsplit('/', 1)[0] if '/' in inner else ''
        top = inner.split('$', 1)[0]
        parsed.append({
            'path': path,
            'rel': rel,
            'owner': owner,
            'flags': flags,
            'super': sup,
            'pkg': pkg,
            'top': top,
            'mdefs': mdefs,
            'fdefs': fdefs,
            'mrefs': mrefs,
            'frefs': frefs,
            'trefs': trefs,
        })
    return parsed


def _scan_dex_root(root):
    paths = _iter_smali_files(root)
    if not paths:
        return {}
    if len(paths) >= 256:
        workers = min(8, max(2, os.cpu_count() or 4))
        chunk = max(64, (len(paths) + workers * 2 - 1) // (workers * 2))
        batches = [(root, paths[i:i + chunk]) for i in range(0, len(paths), chunk)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            items = [info for batch in pool.map(_parse_smali_batch, batches) for info in batch]
    else:
        items = _parse_smali_batch((root, paths))
    by_owner = {}
    for info in items:
        owner = info['owner']
        if owner in by_owner:
            raise RuntimeError('Duplicate smali class in ' + str(root) + ': ' + owner)
        by_owner[owner] = info
    return by_owner


def _in_manifest(owner, manifest_bytes):
    if not manifest_bytes:
        return False
    top_dotted = owner[1:-1].split('$', 1)[0].replace('/', '.')
    simple = '.' + top_dotted.rsplit('.', 1)[-1]
    for token in (top_dotted, simple):
        if token.encode('utf-8') in manifest_bytes or token.encode('utf-16-le') in manifest_bytes:
            return True
    return False


def _dir_prefixes(rel_posix):
    parts = rel_posix.split('/')[:-1]
    out = []
    for i in range(1, len(parts) + 1):
        out.append('/'.join(parts[:i]))
    return out


def _build_case_index(rels):
    dir_cases = defaultdict(set)
    file_lowers = set()
    for rel in rels:
        file_lowers.add(rel.lower())
        for dp in _dir_prefixes(rel):
            dir_cases[dp.lower()].add(dp)
    return dir_cases, file_lowers


def _unit_case_safe(members, files_info, src_dir_cases, src_file_counts, dst_dir_cases, dst_file_lowers):
    for m in members:
        rel = files_info[m]['rel']
        if rel != m[1:-1] + '.smali':
            return False
        if src_file_counts[rel.lower()] > 1:
            return False
        if rel.lower() in dst_file_lowers:
            return False
        for dp in _dir_prefixes(rel):
            if len(src_dir_cases[dp.lower()]) > 1:
                return False
            existing = dst_dir_cases.get(dp.lower())
            if existing and existing != {dp}:
                return False
    return True


def _prune_empty_parents(file_path, stop_root):
    cur = file_path.parent
    while cur != stop_root and stop_root in cur.parents:
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def rebalance_dex(session, report, protected=(), *, safe_ceiling=SAFE_CEILING, target_headroom=TARGET_HEADROOM):
    """Spill self-contained packages/families out of any modified DEX exceeding safe_ceiling."""
    if target_headroom >= safe_ceiling or safe_ceiling > 65535:
        raise ValueError('Invalid DEX rebalance thresholds')
    session = Path(session)
    decoded = session / 'decoded'
    entries_path = session / 'changed.entries'
    if not entries_path.is_file() or not decoded.is_dir():
        return []
    changed_raw = [line.strip() for line in entries_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    changed_dex = sorted({e for e in changed_raw if _DEX_ENTRY_RE.fullmatch(e)}, key=_dex_order)
    if not changed_dex:
        return []

    archive_headers = _read_archive_dex_headers(session / 'original.archive')
    if archive_headers:
        all_dex_entries = sorted(archive_headers.keys(), key=_dex_order)
    else:
        all_dex_entries = sorted(
            {
                dex
                for d in decoded.iterdir()
                if d.is_dir()
                for dex in [_dex_for_folder(d.name)]
                if dex is not None
            },
            key=_dex_order,
        )
    if len(all_dex_entries) < 2:
        return []

    precheck_floor = max(0, safe_ceiling - 250)
    protected_set = set(protected)
    manifest_path = decoded / 'AndroidManifest.xml'
    manifest_bytes = manifest_path.read_bytes() if manifest_path.is_file() else b''
    raw_open = _raw_open()

    dst_cache = {}

    def get_dst_state(entry_name):
        if entry_name not in dst_cache:
            root = decoded / _folder_for_dex(entry_name)
            info_map = _scan_dex_root(root)
            mrefs = set()
            frefs = set()
            rels = []
            for inf in info_map.values():
                mrefs.update(inf['mrefs'])
                frefs.update(inf['frefs'])
                rels.append(inf['rel'])
            dir_cases, file_lowers = _build_case_index(rels)
            dst_cache[entry_name] = {
                'entry': entry_name,
                'root': root,
                'mrefs': mrefs,
                'frefs': frefs,
                'dir_cases': dir_cases,
                'file_lowers': file_lowers,
                'count': len(info_map),
            }
        return dst_cache[entry_name]

    actions = []
    updated_entries = set(changed_raw)

    for src_entry in changed_dex:
        if src_entry in archive_headers and src_entry not in dst_cache:
            orig_typ, orig_fld, orig_mtd, _ = archive_headers[src_entry]
            if max(orig_typ, orig_fld, orig_mtd) < precheck_floor:
                continue

        src_root = decoded / _folder_for_dex(src_entry)
        if not src_root.is_dir():
            continue
        files_info = _scan_dex_root(src_root)
        src_m_counts = Counter()
        src_f_counts = Counter()
        for inf in files_info.values():
            for mr in inf['mrefs']:
                src_m_counts[mr] += 1
            for fr in inf['frefs']:
                src_f_counts[fr] += 1

        before_m = len(src_m_counts)
        before_f = len(src_f_counts)
        if before_m <= safe_ceiling and before_f <= safe_ceiling:
            continue

        # Rank candidate destination DEXes from lowest estimated load to highest.
        other_entries = [e for e in all_dex_entries if e != src_entry]
        other_entries.sort(
            key=lambda e: (
                max(len(dst_cache[e]['mrefs']), len(dst_cache[e]['frefs']))
                if e in dst_cache
                else (max(archive_headers[e][:3]) if e in archive_headers else 0),
                _dex_order(e),
            )
        )

        src_rels = [inf['rel'] for inf in files_info.values()]
        src_dir_cases, _ = _build_case_index(src_rels)
        src_file_counts = Counter(r.lower() for r in src_rels)

        pkg_classes = defaultdict(list)
        families = defaultdict(list)
        type_users = defaultdict(set)
        inbound_mrefs = defaultdict(set)
        inbound_frefs = defaultdict(set)

        for owner, inf in sorted(files_info.items()):
            pkg_classes[inf['pkg']].append(owner)
            families[inf['top']].append(owner)
            for t in inf['trefs']:
                if t in files_info and t != owner:
                    type_users[t].add(owner)
            for mr in inf['mrefs']:
                mo = mr.split('->', 1)[0]
                if mo in files_info and mo != owner:
                    inbound_mrefs[mo].add((owner, mr))
            for fr in inf['frefs']:
                fo = fr.split('->', 1)[0]
                if fo in files_info and fo != owner:
                    inbound_frefs[fo].add((owner, fr))

        def is_disallowed_member(owner):
            if owner in protected_set:
                return True
            if owner.startswith(_PROTECTED_PREFIXES):
                return True
            if _in_manifest(owner, manifest_bytes):
                return True
            return False

        # Assemble candidate units across the 4 safety tiers (deduplicated as moved_owners grows).
        tier_candidates = [[], [], [], []]

        # Tier 0 (index 0): Whole packages with zero incoming refs from outside package.
        # Tier 3 (index 3): Whole packages with strictly-public incoming refs from outside package.
        for pkg, members in sorted(pkg_classes.items()):
            if not pkg:
                continue
            member_set = frozenset(members)
            if any(is_disallowed_member(m) for m in members):
                continue
            ext_in = set()
            for m in members:
                ext_in |= (type_users[m] - member_set)
            if not ext_in:
                tier_candidates[0].append(('pkg:' + pkg, tuple(sorted(members))))
            else:
                pub_ok = True
                for m in members:
                    if (type_users[m] - member_set) and 'public' not in files_info[m]['flags']:
                        pub_ok = False
                        break
                    for caller, mr in inbound_mrefs[m]:
                        if caller not in member_set:
                            mflags = files_info[m]['mdefs'].get(mr)
                            if mflags is None or 'public' not in mflags:
                                pub_ok = False
                                break
                    if not pub_ok:
                        break
                    for caller, fr in inbound_frefs[m]:
                        if caller not in member_set:
                            fflags = files_info[m]['fdefs'].get(fr)
                            if fflags is None or 'public' not in fflags:
                                pub_ok = False
                                break
                    if not pub_ok:
                        break
                if pub_ok:
                    tier_candidates[3].append(('pkg:' + pkg, tuple(sorted(members))))

        # Tier 1 & Tier 2: Top-level class families (Outer + Outer$*) with zero incoming refs.
        for top, members in sorted(families.items()):
            member_set = frozenset(members)
            if any(is_disallowed_member(m) for m in members):
                continue
            if any((type_users[m] - member_set) for m in members):
                continue
            pkg = files_info[members[0]]['pkg']
            same_pkg_outside = set(pkg_classes[pkg]) - member_set
            same_pkg_refs = set()
            for m in members:
                same_pkg_refs |= (files_info[m]['trefs'] & same_pkg_outside)
            if not same_pkg_refs:
                tier_candidates[1].append(('fam:' + top, tuple(sorted(members))))
            else:
                pub_ok = True
                for m in members:
                    inf = files_info[m]
                    if inf['super'] in same_pkg_outside:
                        pub_ok = False
                        break
                    for t in (inf['trefs'] & same_pkg_outside):
                        if 'public' not in files_info[t]['flags']:
                            pub_ok = False
                            break
                    if not pub_ok:
                        break
                    for mr in inf['mrefs']:
                        mo = mr.split('->', 1)[0]
                        if mo in same_pkg_outside:
                            mflags = files_info[mo]['mdefs'].get(mr)
                            if mflags is None or 'public' not in mflags:
                                pub_ok = False
                                break
                    if not pub_ok:
                        break
                    for fr in inf['frefs']:
                        fo = fr.split('->', 1)[0]
                        if fo in same_pkg_outside:
                            fflags = files_info[fo]['fdefs'].get(fr)
                            if fflags is None or 'public' not in fflags:
                                pub_ok = False
                                break
                    if not pub_ok:
                        break
                if pub_ok:
                    tier_candidates[2].append(('fam:' + top, tuple(sorted(members))))

        moved_owners = set()
        relocations = []  # (dst_entry, unit_label, members_tuple)

        def needs_more():
            return len(src_m_counts) > target_headroom or len(src_f_counts) > target_headroom

        for tier_idx, pool_units in enumerate(tier_candidates):
            if not needs_more():
                break
            remaining_units = list(pool_units)
            while needs_more() and remaining_units:
                over_m = max(0, len(src_m_counts) - target_headroom)
                over_f = max(0, len(src_f_counts) - target_headroom)
                best = None
                next_remaining = []

                for unit_label, members in remaining_units:
                    if any(m in moved_owners for m in members):
                        continue
                    unit_m = Counter()
                    unit_f = Counter()
                    for m in members:
                        for mr in files_info[m]['mrefs']:
                            unit_m[mr] += 1
                        for fr in files_info[m]['frefs']:
                            unit_f[fr] += 1
                    freed_m = sum(1 for mr, c in unit_m.items() if src_m_counts[mr] == c)
                    freed_f = sum(1 for fr, c in unit_f.items() if src_f_counts[fr] == c)
                    score = (freed_m if over_m > 0 else 0) + (freed_f if over_f > 0 else 0)
                    if score <= 0:
                        next_remaining.append((unit_label, members))
                        continue

                    chosen_dst = None
                    for cand_entry in other_entries:
                        dst_state = get_dst_state(cand_entry)
                        if not _unit_case_safe(
                            members,
                            files_info,
                            src_dir_cases,
                            src_file_counts,
                            dst_state['dir_cases'],
                            dst_state['file_lowers'],
                        ):
                            continue
                        new_dst_m = len(dst_state['mrefs'] | set(unit_m.keys()))
                        new_dst_f = len(dst_state['frefs'] | set(unit_f.keys()))
                        if new_dst_m <= target_headroom and new_dst_f <= target_headroom:
                            chosen_dst = dst_state
                            break
                    if chosen_dst is None:
                        continue
                    next_remaining.append((unit_label, members))
                    rank = (score, freed_m, freed_f, -len(members))
                    if best is None or rank > best[0] or (rank == best[0] and unit_label < best[1]):
                        best = (rank, unit_label, members, unit_m, unit_f, chosen_dst)

                if best is None:
                    break
                _, unit_label, members, unit_m, unit_f, dst_state = best
                moved_owners.update(members)
                for mr, c in unit_m.items():
                    rem = src_m_counts[mr] - c
                    if rem <= 0:
                        del src_m_counts[mr]
                    else:
                        src_m_counts[mr] = rem
                for fr, c in unit_f.items():
                    rem = src_f_counts[fr] - c
                    if rem <= 0:
                        del src_f_counts[fr]
                    else:
                        src_f_counts[fr] = rem
                dst_state['mrefs'].update(unit_m.keys())
                dst_state['frefs'].update(unit_f.keys())
                for m in members:
                    rel = files_info[m]['rel']
                    dst_state['file_lowers'].add(rel.lower())
                    for dp in _dir_prefixes(rel):
                        dst_state['dir_cases'][dp.lower()].add(dp)
                dst_state['count'] += len(members)
                relocations.append((dst_state['entry'], tier_idx + 1, unit_label, members))
                remaining_units = [u for u in next_remaining if u[0] != unit_label]

        if len(src_m_counts) > 65535 or len(src_f_counts) > 65535:
            raise RuntimeError(
                f'Unable to rebalance {src_entry} below 65536 limit '
                f'(methods={len(src_m_counts)}, fields={len(src_f_counts)})'
            )

        if not relocations:
            continue

        touched_dsts = set()
        relocated_summary = []
        for dst_entry, tier_num, unit_label, members in relocations:
            dst_root = decoded / _folder_for_dex(dst_entry)
            touched_dsts.add(dst_entry)
            for m in members:
                src_file = files_info[m]['path']
                rel = files_info[m]['rel']
                dst_file = dst_root / rel
                if dst_file.exists():
                    raise RuntimeError('Destination smali file already exists: ' + str(dst_file))
                with raw_open(src_file, 'r', encoding='utf-8') as fh:
                    content = fh.read()
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                with raw_open(dst_file, 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write(content)
                src_file.unlink()
                _prune_empty_parents(src_file, src_root)
            relocated_summary.append({
                'unit': unit_label,
                'tier': tier_num,
                'to_dex': dst_entry,
                'classes': list(members),
            })

        # Ensure const-string/jumbo safety if destination DEX grew large while original string_ids < 58000.
        for dst_entry in sorted(touched_dsts, key=_dex_order):
            dst_state = dst_cache[dst_entry]
            orig_str = archive_headers.get(dst_entry, (0, 0, 0, 0))[3]
            if orig_str < 58000 and max(len(dst_state['mrefs']), len(dst_state['frefs'])) >= 45000:
                for sf in _iter_smali_files(dst_state['root']):
                    with raw_open(sf, 'r', encoding='utf-8') as fh:
                        before_txt = fh.read()
                    after_txt, n_sub = _CONST_STRING_RE.subn(r'\1/jumbo', before_txt)
                    if n_sub:
                        with raw_open(sf, 'w', encoding='utf-8', newline='\n') as fh:
                            fh.write(after_txt)

        updated_entries.add(src_entry)
        updated_entries.update(touched_dsts)
        actions.append({
            'from_dex': src_entry,
            'before': {'methods': before_m, 'fields': before_f},
            'after': {'methods': len(src_m_counts), 'fields': len(src_f_counts)},
            'destinations': {
                d: {
                    'methods': len(dst_cache[d]['mrefs']),
                    'fields': len(dst_cache[d]['frefs']),
                }
                for d in sorted(touched_dsts, key=_dex_order)
            },
            'moved_classes_count': len(moved_owners),
            'units': relocated_summary,
        })

    if actions:
        entries_path.write_text('\n'.join(sorted(updated_entries)) + '\n', encoding='utf-8', newline='\n')
        report_dir = Path(report)
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / 'dex-rebalance.json').write_text(
            json.dumps(actions, indent=2) + '\n',
            encoding='utf-8',
            newline='\n',
        )
    return actions
