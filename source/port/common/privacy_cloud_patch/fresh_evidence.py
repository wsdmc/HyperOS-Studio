"""APK-owned method evidence for fresh decoding and explicit selective reversal.

The inert DEX class carries compressed, split JSON constants. Every current
target is verified before original methods are exposed to the semantic builders
in memory. Method identity is scoped to this APK evidence, not a new-version
locator. New, unpatched APKs still use the complete original semantic locators.
"""
from __future__ import annotations

import base64
import copy
import importlib
import json
import re
import zlib
from pathlib import Path

from patch_profiles import Tree, METHOD_RE, CLASS_RE, SUPER_RE, require, _result

OWNER = 'Lorg/oneplus13/port/privacy/VerifiedMethodEvidenceV1;'
SCHEMA = 1
CHUNK = 24000
MAX_JSON = 16 * 1024 * 1024
STAGES = {
    'trust': [('patch_trust_environment', '.privacy-trust-environment-state.json', 'build'),
              ('patch_trust_reporting', '.privacy-trust-reporting-state.json', 'build')],
    'misight': [('patch_misight_privacy', '.privacy-misight-state.json', 'build'),
                ('patch_selected_onetrack', '.privacy-selected-onetrack-state.json', 'build')],
    'market': [('patch_market_privacy', '.privacy-market-state.json', 'build'),
               ('patch_selected_onetrack', '.privacy-selected-onetrack-state.json', 'build')],
    'aicr': [('patch_selected_onetrack', '.privacy-selected-onetrack-state.json', 'build')],
    'wmsvc': [('patch_wmsvc_telemetry', '.privacy-wmsvc-telemetry-state.json', 'build'),
              ('patch_selected_onetrack', '.privacy-selected-onetrack-state.json', 'build')],
    'hypercomm': [('patch_hypercomm_telemetry', '.privacy-hypercomm-telemetry-state.json', 'build')],
    'registration': [('patch_registration_network', '.privacy-registration-network-state.json', 'build')],
    'guard': [('patch_guard', '.guard-cloud-patch-state.json', 'guard'),
              ('patch_telemetry', '.privacy-onetrack-state.json', 'make_plan'),
              ('patch_scanning', '.privacy-guard-scanning-state.json', 'build'),
              ('patch_guard_cache', '.privacy-guard-cache-state.json', 'build')],
    'security': [('patch_profiles', '.privacy-security-state.json', 'security'),
                 ('patch_telemetry', '.privacy-onetrack-state.json', 'make_plan'),
                 ('patch_xsof', '.privacy-xsof-state.json', 'make_plan'),
                 ('patch_scan_scheduling', '.privacy-security-scan-scheduling-state.json', 'build'),
                 ('patch_app_category', '.privacy-security-app-category-state.json', 'make_plan'),
                 ('patch_security_risk', '.privacy-security-risk-app-state.json', 'build'),
                 ('patch_security_engine', '.privacy-security-risky-engine-state.json', 'build'),
                 ('patch_security_sign', '.privacy-security-payment-sign-state.json', 'build'),
                 ('patch_security_completion', '.privacy-security-local-completion-state.json', 'build'),
                 ('patch_security_battery_ui', '.privacy-security-battery-ui-state.json', 'build'),
                 ('patch_security_video', '.security-video-features-state.json', 'build'),
                 ('patch_security_game_features', '.security-game-features-state.json', 'build')],
    'analytics': [('patch_profiles', '.privacy-analytics-state.json', 'analytics'),
                  ('patch_analytics_queue', '.privacy-analytics-direct-queue-state.json', 'build'),
                  ('patch_analytics_ingress', '.privacy-analytics-source-ingress-state.json', 'build')],
    'systemhelper': [('patch_profiles', '.privacy-systemhelper-state.json', 'systemhelper')],
    'msa': [('patch_telemetry', '.privacy-onetrack-state.json', 'make_plan'),
            ('patch_msa_privacy', '.privacy-msa-state.json', 'make_plan'),
            ('patch_msa_splash', '.privacy-msa-splash-state.json', 'build')],
    'installer': [('patch_installer_privacy', '.privacy-installer-state.json', 'make_plan'),
                  ('patch_selected_onetrack', '.privacy-selected-onetrack-state.json', 'build')],
}

# Old exact builders stay available for evidence authentication only. Explicit
# selection of a withdrawn profile cannot enable its old forward patches.
EXPANDED_STAGES = {profile: list(entries) for profile, entries in STAGES.items()}
from selective_withdrawal import WITHDRAW_ONLY, PARTIAL
for _profile in WITHDRAW_ONLY:
    STAGES[_profile] = []
for _profile, _modules in PARTIAL.items():
    STAGES[_profile] = [entry for entry in STAGES[_profile] if entry[0] not in _modules]


def _code_lines(text):
    """Retain annotations, payloads and control flow; discard only debug data."""
    output, annotation = [], 0
    raw_lines = text.replace('\r\n', '\n').splitlines()
    annotated_params = set()
    for index, raw in enumerate(raw_lines):
        if raw.strip().startswith('.param '):
            end = next((j for j in range(index+1, len(raw_lines))
                        if raw_lines[j].strip().startswith(('.end param', '.param '))), index+1)
            if any(candidate.strip().startswith('.annotation ') for candidate in raw_lines[index+1:end]):
                annotated_params.update((index, end))
    for index, raw in enumerate(raw_lines):
        line = raw.strip()
        if line.startswith('.annotation '):
            annotation += 1
        if annotation:
            output.append(line)
            if line == '.end annotation':
                annotation -= 1
            continue
        if not line or line.startswith('#'):
            continue
        if index in annotated_params:
            if line.startswith('.param '):
                match = re.match(r'\.param ([pv]\d+)', line)
                require(match is not None, 'Invalid annotated parameter declaration')
                output.append('.param ' + match[1])
            else:
                output.append('.end param')
            continue
        if line.startswith(('.line ', '.local ', '.end local ', '.restart local ',
                            '.param ', '.end param', '.prologue', '.epilogue')):
            continue
        # Comments are accepted only outside quoted operands.
        quoted, escaped, end = False, False, len(line)
        for index, char in enumerate(line):
            if char == '"' and not escaped:
                quoted = not quoted
            if char == '#' and not quoted:
                end = index
                break
            escaped = char == '\\' and not escaped
        line = line[:end].rstrip()
        if line:
            output.append(line)
    require(annotation == 0, 'Unterminated evidence annotation')
    return output


def canonical(text):
    """Normalize label names and .locals/.registers aliases without hiding code.

    Labels map by their definition position. Thus an altered branch destination,
    catch range, switch payload, call, constant or instruction still differs.
    """
    lines = _code_lines(text)
    require(lines and lines[0].startswith('.method '), 'Evidence is not a method')
    head = lines[0][8:]
    sig = re.fullmatch(r'[^()]+\((.*?)\)(\S+)', head.split()[-1])
    require(sig is not None, 'Invalid evidence prototype')
    parameters = re.findall(r'\[*L[^;]+;|\[*[ZBCSIFJD]', sig[1])
    require(''.join(parameters) == sig[1], 'Invalid evidence parameter types')
    slots = sum(2 if p in ('J', 'D') else 1 for p in parameters) + ('static' not in head.split())
    allocation = [(i, re.fullmatch(r'\.(locals|registers) (\d+)', s))
                  for i, s in enumerate(lines) if s.startswith(('.locals ', '.registers '))]
    require(len(allocation) <= 1, 'Multiple evidence register allocations')
    local_count = None
    if allocation:
        index, match = allocation[0]
        require(match is not None, 'Invalid register allocation')
        local_count = int(match[2]) - (slots if match[1] == 'registers' else 0)
        require(local_count >= 0, 'Invalid local register count')
        lines[index] = '.locals ' + str(local_count)
    labels, position, payload = {}, 0, False
    for line in lines:
        if line.startswith(('.packed-switch ', '.sparse-switch')):
            payload = True
        if re.fullmatch(r':[\w$]+', line) and not payload:
            require(line not in labels, 'Duplicate evidence label')
            # Apktool can split one source label into adjacent catch/branch
            # aliases at the same instruction boundary. Their destinations are
            # identical, so canonicalize the boundary instead of label count.
            labels[line] = ':label_' + str(position)
        else:
            position += 1
        if line in ('.end packed-switch', '.end sparse-switch'):
            payload = False
    annotation = 0
    for index, line in enumerate(lines):
        if line.startswith('.annotation '):
            annotation += 1
        if annotation:
            if line == '.end annotation':
                annotation -= 1
            continue
        if line.startswith('.method '):
            continue
        # Quoted strings contain arbitrary text, so leave them untouched.
        pieces = re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', line)
        for part in range(1, len(pieces), 2):
            if pieces[part].startswith('"'):
                try:
                    # Smali permits escaped apostrophes although JSON does not.
                    literal = re.sub(r'(?<!\\)\\\x27', "'", pieces[part])
                    pieces[part] = json.dumps(json.loads(literal), ensure_ascii=False)
                except ValueError as exc:
                    raise RuntimeError('Unsupported evidence string escape') from exc
        for part in range(0, len(pieces), 2):
            code = pieces[part]
            code = re.sub(r'(?<![\w;]):[\w$]+',
                          lambda m: labels.get(m[0], m[0]), code)
            if local_count is not None:
                code = re.sub(r'(?<!\S)v(\d+)(?=[\s,}]|$)|(?<=[{,])v(\d+)(?=[\s,}]|$)', lambda m: 'p' + str(int(m[1] or m[2])-local_count)
                              if int(m[1] or m[2]) >= local_count else m[0], code)
            if part == 0:
                code = re.sub(r'^const-string/jumbo(?=\s)', 'const-string', code)
            pieces[part] = code
        lines[index] = ''.join(pieces)
    references, payload, declarations = set(), False, set()
    for index, line in enumerate(lines):
        if line.startswith(('.packed-switch ', '.sparse-switch')):
            payload = True
        if line.startswith(':') and not payload:
            declarations.add(index)
        else:
            references.update(re.findall(r':[\w$]+', line))
        if line in ('.end packed-switch', '.end sparse-switch'):
            payload = False
    return [line for index, line in enumerate(lines)
            if not (index in declarations and (line not in references or (index and line == lines[index-1])))]


def same_method(actual, expected, label):
    require(isinstance(expected, str) and canonical(actual) == canonical(expected),
            'Current patched method differs: ' + label)


def declarations(text):
    """DEX field order is sorted during assembly; declarations remain exact."""
    lines = _code_lines(METHOD_RE.sub('', text))
    fields = sorted(line for line in lines if line.startswith('.field '))
    others = [line for line in lines if not line.startswith('.field ')]
    require(len(fields) == len(set(fields)), 'Duplicate generated field declaration')
    return others, fields


def _state_items(state):
    if 'records' in state:
        return [(r['class'] + '->' + r['signature'], r) for r in state['records']]
    return [(r['identity'], r) for r in state.get('changes', [])]


def _stage_version(module):
    return getattr(module, 'VERSION', 1)


def collect(profile, decoded, package):
    """Collect current session method records, dropping full original classes."""
    decoded = Path(decoded)
    stages = []
    for module_name, state_name, builder in STAGES[profile]:
        path = decoded / state_name
        require(path.is_file() and not path.is_symlink(), 'Missing migration method evidence: ' + state_name)
        state = json.loads(path.read_text(encoding='utf-8'))
        module = importlib.import_module(module_name)
        require(state.get('version') == _stage_version(module), 'Evidence state version differs: ' + state_name)
        require(state.get('package', package) == package, 'Evidence state package differs: ' + state_name)
        if module_name == 'patch_security_completion' and 'original_files' in state:
            originals, outputs = state.pop('original_files'), state.pop('output_files')
            # Only newly generated helper classes need class-level evidence.
            state['generated_files'] = {rel: text for rel, text in outputs.items() if rel not in originals}
        stages.append({'module': module_name, 'state': state})
    return {'schema': SCHEMA, 'profile': profile, 'package': package, 'stages': stages,
            'contract': 'verify current methods; original semantic locator replay only in memory'}


def _validate_envelope(evidence, profile, package, allow_upgrade=False):
    import selective_withdrawal
    if isinstance(evidence, dict) and 'withdrawal' in evidence:
        selective_withdrawal.validate_current(evidence, profile, package)
        return
    if allow_upgrade and selective_withdrawal.is_legacy(evidence, profile):
        selective_withdrawal.validate_legacy(evidence, profile, package)
        return
    if allow_upgrade:
        import privacy_recipe_upgrade
        if privacy_recipe_upgrade.needs_upgrade(evidence, profile, package):
            privacy_recipe_upgrade.validate_supported(evidence, profile, package)
            return
    require(isinstance(evidence, dict) and evidence.get('schema') == SCHEMA
            and evidence.get('profile') == profile and evidence.get('package') == package,
            'APK evidence schema/profile/package mismatch')
    require(profile not in WITHDRAW_ONLY, 'Withdrawn profile requires explicit authenticated withdrawal proof')
    stages = evidence.get('stages')
    require(isinstance(stages, list) and [s.get('module') for s in stages]
            == [s[0] for s in STAGES[profile]], 'APK evidence missing/extra/ordered stages')
    for stage in stages:
        module = importlib.import_module(stage['module'])
        state = stage.get('state')
        require(isinstance(state, dict) and state.get('version') == _stage_version(module)
                and state.get('package', package) == package, 'APK evidence state identity differs')
        if getattr(module, 'PROFILE', None) is not None:
            require(state.get('profile') == module.PROFILE, 'APK evidence subprofile differs')
        elif stage['module'] == 'patch_profiles':
            require(state.get('profile') == profile, 'APK evidence profile differs')
        elif stage['module'] == 'patch_guard':
            require(state.get('profile') == 'guard', 'APK guard evidence profile differs')


def migration_matches(decoded, evidence, profile, package, tree=None):
    """Distinguish recorded patched input from a new stock input, read-only.

    Partial recorded output is refused. With no recorded output present the
    caller must use current-input semantic locators, which still reject missing
    anchors and ambiguity. VersionCode never proves migration or completion.
    """
    _validate_envelope(evidence, profile, package, allow_upgrade=True)
    if tree is None:
        tree = Tree(Path(decoded))
    total, matched = 0, 0
    for stage in evidence['stages']:
        for identity, item in _state_items(stage['state']):
            total += 1
            method = tree.by_id.get(identity)
            if method is not None and canonical(method.text) == canonical(item['after']):
                matched += 1
    require(total, 'Empty migration evidence')
    require(matched in (0, total), 'Partial or changed recorded privacy patch; refusing migration')
    return matched == total


def read(decoded, profile, package):
    return read_from_tree(Tree(Path(decoded)), profile, package)


def read_from_tree(tree, profile, package):
    """Read APK-owned evidence from a caller-owned current parsed Tree."""
    if OWNER not in tree.classes:
        return None
    path = tree.classes[OWNER][0]
    text = tree.files[path]
    lines = _code_lines(text)
    require(lines[:2] == ['.class public final ' + OWNER, '.super Ljava/lang/Object;'],
            'Evidence class identity collision')
    require(len(lines) >= 4 and lines.count('.field public static final schema:I = 0x1') == 1,
            'Evidence class schema differs')
    parts = {}
    for line in lines[2:]:
        if line == '.field public static final schema:I = 0x1':
            continue
        match = re.fullmatch(r'\.field public static final part(\d{4}):Ljava/lang/String; = "([A-Za-z0-9+/=]+)"', line)
        require(match is not None and int(match[1]) not in parts and len(match[2]) <= CHUNK,
                'Evidence class malformed, reordered or executable')
        parts[int(match[1])] = match[2]
    require(parts and sorted(parts) == list(range(len(parts))), 'Empty/noncontiguous evidence class')
    try:
        compressed = base64.b64decode(''.join(parts[index] for index in sorted(parts)), validate=True)
        inflater = zlib.decompressobj()
        payload = inflater.decompress(compressed, MAX_JSON + 1)
        require(len(payload) <= MAX_JSON and inflater.eof and not inflater.unused_data
                and not inflater.unconsumed_tail, 'Evidence payload bounds/trailer invalid')
        evidence = json.loads(payload.decode('utf-8'))
    except (ValueError, zlib.error, UnicodeError) as exc:
        raise RuntimeError('Malformed APK method evidence: ' + str(exc)) from exc
    _validate_envelope(evidence, profile, package, allow_upgrade=True)
    return evidence


def write(decoded, evidence, previous_evidence=None, tree=None):
    """Emit only a data class; no constructor, method or registration exists."""
    decoded = Path(decoded)
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if OWNER in tree.classes:
        current = read_from_tree(tree, evidence['profile'], evidence['package'])
        if previous_evidence is None:
            require(current == evidence, 'Existing evidence payload conflict')
            path = tree.classes[OWNER][0]
            dexroot = path.relative_to(decoded).parts[0]
            return ('classes.dex' if dexroot == 'smali' else dexroot[6:] + '.dex'), False
        require(current == previous_evidence, 'Input evidence drift during upgrade')
        _validate_envelope(evidence, evidence['profile'], evidence['package'])
    raw = json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    require(len(raw) <= MAX_JSON, 'Evidence exceeds reviewed size limit')
    data = base64.b64encode(zlib.compress(raw, 9)).decode('ascii')
    parts = [data[i:i+CHUNK] for i in range(0, len(data), CHUNK)]
    require(len(parts) < 10000, 'Evidence has too many fragments')
    text = '.class public final ' + OWNER + '\n.super Ljava/lang/Object;\n\n'
    text += '.field public static final schema:I = 0x1\n'
    text += '\n'.join('.field public static final part%04d:Ljava/lang/String; = "%s"' % (i, part)
                      for i, part in enumerate(parts)) + '\n'
    first = sorted(p for p in decoded.iterdir() if p.is_dir() and re.fullmatch(r'smali(?:_classes\d+)?', p.name))[0]
    path = tree.classes[OWNER][0] if OWNER in tree.classes else first / (OWNER[1:-1] + '.smali')
    require(previous_evidence is not None or not path.exists(), 'Evidence output path collision')
    before = path.read_text(encoding='utf-8') if path.exists() else None
    if before != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
        if not own_tree:
            tree.update_file(path, text)
    dexroot = path.relative_to(decoded).parts[0]
    entry = 'classes.dex' if dexroot == 'smali' else dexroot[6:] + '.dex'
    return entry, before != text


def _remap_state(state, tree):
    state = copy.deepcopy(state)
    items = _state_items(state)
    if state.get('retired_upstream') is True:
        require(not items and bool(state.get('witnesses')), 'Invalid retired-upstream method evidence')
    else:
        require(items and len({ident for ident, _ in items}) == len(items), 'Incomplete/duplicate method evidence')
    for identity, item in items:
        method = tree.by_id.get(identity)
        require(method is not None, 'Evidence current method missing: ' + identity)
        same_method(method.text, item.get('after'), identity)
        item['file'] = method.path.relative_to(tree.root).as_posix()
        require(item.get('before') is None or isinstance(item['before'], str), 'Invalid original method evidence')
    for witness in state.get('witnesses', []):
        identity = witness['class'] + '->' + witness['signature']
        method = tree.by_id.get(identity)
        require(method is not None, 'Current witness missing: ' + identity)
        if 'file' in witness:
            witness['file'] = method.path.relative_to(tree.root).as_posix()
        exact = witness.get('exact')
        if isinstance(exact, str):
            same_method(method.text, exact, identity + ' witness')
        elif isinstance(exact, list):
            same_method(method.text, '\n'.join(exact), identity + ' witness')
        require(all(s in method.text for s in witness.get('strings', []) + witness.get('calls', [])),
                'Current witness semantic anchors differ: ' + identity)
    return state


def _compare_changes(actual, saved):
    require(len(actual) == len(saved) and {c['identity'] for c in actual} == {c['identity'] for c in saved},
            'Evidence full semantic target set differs')
    lookup = {c['identity']: c for c in saved}
    for change in actual:
        old = lookup[change['identity']]
        for key in ('rule', 'action', 'identity', 'file'):
            require(change.get(key) == old.get(key), 'Evidence semantic plan metadata differs: ' + change['identity'])
        require((change.get('before') is None) == (old.get('before') is None), 'Evidence addition/replacement differs')
        if old.get('before') is not None:
            same_method(change['before'], old['before'], change['identity'] + ' original replay')
        same_method(change['after'], old['after'], change['identity'] + ' generated replay')


def _generic_replay(tree, module, builder, state):
    """Snapshot & restore only active targets/witnesses and added/removed entries."""
    saved = state['changes']
    additions = {change['identity'] for change in saved if change['before'] is None}
    generated = {}
    generated_before = state.get('generated_files', {})
    for rel, content in generated_before.items():
        owner_match = CLASS_RE.search(content)
        require(owner_match is not None and owner_match[1] in tree.classes, 'Generated helper class missing')
        path = tree.classes[owner_match[1]][0]
        # Full generated classes must retain their data declarations and exact
        # method set; unrelated new methods are allowed only in existing classes.
        current = tree.files[path]
        old_nonmethods = METHOD_RE.sub('', content)
        current_nonmethods = METHOD_RE.sub('', current)
        require(declarations(old_nonmethods) == declarations(current_nonmethods), 'Generated helper class declarations differ')
        expected_ids = {owner_match[1] + '->' + m['head'].split()[-1] for m in METHOD_RE.finditer(content)}
        current_ids = {m.identity for m in tree.by_owner.get(owner_match[1], ())}
        require(expected_ids == current_ids and current_ids <= additions, 'Generated helper methods differ')
        generated[path] = owner_match[1]

    saved_methods = {}
    removed_additions = {}
    saved_owner_lists = {}
    removed_classes = {}
    removed_files = {}
    removed_by_owner = {}
    orig_methods = tree.methods

    def _snapshot_method(m):
        key = id(m)
        if key not in saved_methods:
            saved_methods[key] = (
                m, m.text, m.head, m.body, m.name, m.params, m.ret,
                m.signature, m.identity, set(m.calls), list(m.strings), m.static,
            )

    try:
        for witness in state.get('witnesses', []):
            if isinstance(witness.get('exact'), str):
                method = tree.by_id[witness['class'] + '->' + witness['signature']]
                _snapshot_method(method)
                # The checked original representation supplies stable formatting to
                # old exact-witness builders, exclusively in the in-memory Tree.
                tree.set_method_text(method, witness['exact'])
        for change in saved:
            method = tree.by_id[change['identity']]
            if change['before'] is not None:
                _snapshot_method(method)
                tree.set_method_text(method, change['before'])
        if additions:
            callers_of = tree.callers_of
            for ident in additions:
                m = tree.by_id.pop(ident)
                removed_additions[ident] = m
                owner = m.owner
                if owner not in saved_owner_lists and owner in tree.by_owner:
                    saved_owner_lists[owner] = list(tree.by_owner[owner])
                if owner in tree.by_owner:
                    try:
                        tree.by_owner[owner].remove(m)
                    except ValueError:
                        pass
                for c in m.calls:
                    lst = callers_of.get(c)
                    if lst is not None:
                        try:
                            lst.remove(m)
                        except ValueError:
                            pass
                        if not lst:
                            del callers_of[c]
            tree.methods = [m for m in orig_methods if m.identity not in additions]
        if generated:
            for path, owner in generated.items():
                removed_classes[owner] = tree.classes.pop(owner)
                removed_files[path] = tree.files.pop(path)
                if owner in tree.by_owner:
                    removed_by_owner[owner] = tree.by_owner.pop(owner)
        plan = getattr(module, builder)(tree)
        require(bool(getattr(plan, 'retired_upstream', False)) is (state.get('retired_upstream') is True),
                'Evidence retired-upstream contract differs')
        _compare_changes(plan.changes, saved)
        if 'notes' in state:
            require(plan.notes == state['notes'], 'Evidence semantic plan notes differ')
        if 'witnesses' in state:
            require(plan.witnesses == state['witnesses'], 'Evidence preserved witness plan differs')
        planned_generated = getattr(plan, 'generated_files', {})
        require(len(planned_generated) == len(generated_before), 'Generated class plan differs')
        # File paths may change with DEX migration; class identity and declaration
        # content are checked above, method bodies by _compare_changes.
        for text in planned_generated.values():
            owner = CLASS_RE.search(text)[1]
            require(owner in generated.values(), 'Unexpected generated helper class')
            prior = next(content for content in generated_before.values() if CLASS_RE.search(content)[1] == owner)
            require(declarations(text) == declarations(prior),
                    'Generated class semantic declarations differ')
    finally:
        if removed_classes:
            tree.classes.update(removed_classes)
        if removed_files:
            tree.files.update(removed_files)
        if removed_by_owner:
            tree.by_owner.update(removed_by_owner)
        if saved_owner_lists:
            tree.by_owner.update(saved_owner_lists)
        if additions:
            tree.methods = orig_methods
            callers_of = tree.callers_of
            for ident, m in removed_additions.items():
                tree.by_id[ident] = m
                for c in m.calls:
                    lst = callers_of.get(c)
                    if lst is None:
                        callers_of[c] = [m]
                    elif m not in lst:
                        lst.append(m)
        callers_of = tree.callers_of
        for (method, orig_text, orig_head, orig_body, orig_name, orig_params,
             orig_ret, orig_sig, orig_id, orig_calls, orig_strings, orig_static) in saved_methods.values():
            cur_calls = method.calls
            if cur_calls != orig_calls:
                for c in cur_calls - orig_calls:
                    lst = callers_of.get(c)
                    if lst is not None:
                        try:
                            lst.remove(method)
                        except ValueError:
                            pass
                        if not lst:
                            del callers_of[c]
                for c in orig_calls - cur_calls:
                    lst = callers_of.get(c)
                    if lst is None:
                        callers_of[c] = [method]
                    elif method not in lst:
                        lst.append(method)
            if method.identity != orig_id:
                if tree.by_id.get(method.identity) is method:
                    del tree.by_id[method.identity]
                tree.by_id[orig_id] = method
            method.text = orig_text
            method.head = orig_head
            method.body = orig_body
            method.name = orig_name
            method.params = orig_params
            method.ret = orig_ret
            method.signature = orig_sig
            method.identity = orig_id
            method.calls = orig_calls
            method.strings = orig_strings
            method.static = orig_static
    return _result(state.get('profile', 'onetrack'), saved, plan.notes, 'already-patched-fresh-method-verified')


def _guard_replay(decoded, tree, state):
    import patch_guard
    state = copy.deepcopy(state)
    patch = patch_guard.Patch(Path(decoded), tree=tree)
    for record in state['records']:
        file = patch.by_cls[record['class']]
        method = file.method(record['signature'])
        # Current body was checked first. Canonical recorded representation is
        # installed only in this in-memory Smali object for legacy marker checks.
        file.replace(method, record['after'])
    for witness in state['witnesses']:
        if isinstance(witness.get('exact'), list):
            method = patch.by_cls[witness['class']].method(witness['signature'])
            witness['exact'] = patch_guard.instructions(method.body)
    mapping = {r['class'] + '->' + r['signature']: r['file'].split('/')[0] for r in state['records']}
    for change in state['changes']:
        root = mapping[change['methods'][0]]
        change['dex_entries'] = ['classes.dex' if root == 'smali' else root[6:] + '.dex']
    patch_guard.replay(patch, state)
    changes = [dict(c, changed=False, already_patched=True) for c in state['changes']]
    return {'profile': 'guard', 'changed': False, 'already_patched': True,
            'status': 'already-patched-fresh-method-verified', 'changes': changes,
            'files': sorted({r['file'] for r in state['records']}),
            'changed_entries': sorted({e for c in changes for e in c['dex_entries']}),
            'runtime_verified': False}


def replay(decoded, evidence, profile, package):
    """Validate all real targets before any builder sees original evidence."""
    _validate_envelope(evidence, profile, package)
    return replay_from_tree(Tree(Path(decoded)), evidence, profile, package)


def replay_from_tree(tree, evidence, profile, package):
    """Replay current evidence in this Tree; the old API still parses freshly."""
    _validate_envelope(evidence, profile, package)
    decoded = tree.root
    if 'withdrawal' in evidence:
        import selective_withdrawal
        return selective_withdrawal.replay_current(tree, evidence, profile, package)
    states = [_remap_state(stage['state'], tree) for stage in evidence['stages']]
    results = []
    for (module_name, _, builder), state in zip(STAGES[profile], states):
        module = importlib.import_module(module_name)
        if module_name == 'patch_guard':
            result = _guard_replay(decoded, tree, state)
        else:
            result = _generic_replay(tree, module, builder, state)
        results.append(result)
    return results


def compact_session_states(decoded, evidence):
    """Keep only validated method evidence in this transaction's state files."""
    for (_, name, _), stage in zip(STAGES[evidence['profile']], evidence['stages']):
        path = Path(decoded) / name
        require(path.is_file() and not path.is_symlink(), 'Unsafe current session state')
        path.write_text(json.dumps(stage['state'], ensure_ascii=False, indent=2)+'\n',
                        encoding='utf-8', newline='\n')
