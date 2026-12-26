"""Shared decoded-tree transaction and normalized, read-only evidence helpers."""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import Tree, Plan, PatchError, require, annotations, _manifest_package, _result

STR = 'Ljava/lang/String;'
MAP = 'Ljava/util/Map;'
CTX = 'Landroid/content/Context;'
OT = 'Lcom/xiaomi/onetrack/OneTrack;'


def one(values, label):
    require(len(values) == 1, f'{label}: expected one candidate, found {len(values)}')
    return values[0]


def method(tree, identity):
    require(identity in tree.by_id, 'Missing reviewed relationship: ' + identity)
    return tree.by_id[identity]


def callers(tree, targets, witnesses):
    """Capture all direct callers; added/changed caller logic requires review."""
    selected = {m.identity for m in targets.values()}
    rows = dict(witnesses)
    present = selected | {m.identity for m in rows.values()}
    for role, target in sorted(targets.items()):
        candidates = sorted(tree.callers_of.get(target.identity, ()),
                            key=lambda m: (m.owner, m.signature))
        for index, candidate in enumerate(candidates):
            if candidate.identity not in present:
                rows[f'caller:{role}:{index}'] = candidate
                present.add(candidate.identity)
    return rows


def field_consumers(tree, targets, witnesses, fields):
    """Track every field consumer, including new direct access bypassing getters."""
    rows = dict(witnesses)
    present = {m.identity for m in targets.values()} | {m.identity for m in rows.values()}
    for role, field in sorted(fields.items()):
        candidates = sorted((m for m in tree.methods if field in m.body),
                            key=lambda m:(m.owner, m.signature))
        for index, candidate in enumerate(candidates):
            if candidate.identity not in present:
                rows[f'field:{role}:{index}'] = candidate
                present.add(candidate.identity)
            # A new getter consumer could use a now-uninitialized SDK/Handler
            # without directly mentioning the field. Preserve that edge too.
            if candidate.ret.startswith(('L', '[')) and not candidate.calls:
                uses = sorted(tree.callers_of.get(candidate.identity, ()),
                              key=lambda m:(m.owner,m.signature))
                for use_index, consumer in enumerate(uses):
                    if consumer.identity not in present:
                        rows[f'field-caller:{role}:{index}:{use_index}'] = consumer
                        present.add(consumer.identity)
    return rows


def normalized_contract(targets, witnesses):
    """Normalize private symbols; retain register allocation and geometry."""
    from fresh_evidence import canonical
    rows = [(key, targets[key]) for key in sorted(targets)]
    rows += [('witness:' + key, witnesses[key]) for key in sorted(witnesses)]
    classes, members = {}, {}
    stable = ('Landroid/', 'Landroidx/', 'Ljava/', 'Ljavax/', 'Ldalvik/',
              'Lkotlin/', 'Lorg/', 'Lcom/google/', 'Lcom/xiaomi/onetrack/')

    def owner(value):
        if value.startswith(stable):
            return value
        if value not in classes:
            classes[value] = f'Lprivate/C{len(classes)};'
        return classes[value]

    for index, (_, item) in enumerate(rows):
        owner(item.owner)
        members[(item.owner, 'method', item.name)] = f'method{index}'

    def member(match):
        cls, name, delim = match.groups()
        if cls.startswith(stable) or name.startswith('<'):
            return match[0]
        kind = 'method' if delim == '(' else 'field'
        key = (cls, kind, name)
        if key not in members:
            members[key] = kind + str(len(members))
        return cls + '->' + members[key] + delim

    output = {}
    for index, (role, item) in enumerate(rows):
        lines = []
        for line in canonical(item.text):
            if line.startswith('.method '):
                line = re.sub(r'[^\s(]+(?=\()', f'method{index}', line, count=1)
            pieces = re.split(r'("(?:\\.|[^"\\])*")', line)
            for i in range(0, len(pieces), 2):
                value = re.sub(r'(L[^;\s]+;)->([^\s(:]+)([(:])', member, pieces[i])
                value = re.sub(r'L[^;\s]+;', lambda match: owner(match[0]), value)

                # wide values and invoke-range use physical adjacency. Only
                # canonical .registers/v-parameter aliases are interchangeable.
                pieces[i] = value
            lines.append(''.join(pieces))
        output[role] = '\n'.join(lines)
    return output


def verify_and_plan(tree, targets, witnesses, reviewed):
    require(len({m.identity for m in targets.values()}) == len(targets),
            'Overlapping diagnostic targets')
    require(not ({m.identity for m in targets.values()} & {m.identity for m in witnesses.values()}),
            'Target/witness overlap')
    require(normalized_contract(targets, witnesses) == reviewed,
            'Reviewed diagnostic instruction/call/control-flow contract changed; review current APK')
    for item in targets.values():
        require(not re.search(r'^\s*\.param\b(?:(?!^\s*\.end param).)*^\s*\.annotation\b',
                              item.body, re.M | re.S),
                'Annotated parameters require preservation review')
    plan = Plan(tree)
    plan.witnesses = [{'class': m.owner, 'signature': m.signature, 'exact': m.text}
                      for _, m in sorted(witnesses.items())]
    return plan


def integer(plan, role, target, value, action):
    require(target.ret == 'I' and -8 <= value <= 7, 'Invalid diagnostic integer stub')
    text = (f'.method {target.head}\n    .locals 1\n\n' + annotations(target.body)
            + f'    const/4 v0, {hex(value)}\n\n    return v0\n.end method')
    plan.add(role, target, text, action)


def apply_stage(decoded, module, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == module.PACKAGE, 'Wrong package for ' + module.PROFILE)
    state_path = decoded / module.STATE
    require(not state_path.is_symlink(), 'Diagnostic state cannot be a symlink')
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise PatchError('Invalid diagnostic state: ' + str(exc)) from exc
        require(isinstance(state, dict) and state.get('version') == module.VERSION
                and state.get('profile') == module.PROFILE and state.get('package') == module.PACKAGE,
                'Diagnostic state identity mismatch')
        changes = state.get('changes')
        require(isinstance(changes, list) and len(changes) == module.TARGET_COUNT
                and all(isinstance(item, dict) for item in changes), 'Diagnostic state target count changed')
        identities = [item.get('identity') for item in changes]
        require(len(set(identities)) == len(changes), 'Duplicate diagnostic recorded targets')
        restored = []
        try:
            for item in changes:
                m = tree.by_id.get(item.get('identity'))
                require(m is not None and m.path.relative_to(tree.root).as_posix() == item.get('file'),
                        'Recorded diagnostic target missing or moved')
                require(m.text == item.get('after') and isinstance(item.get('before'), str),
                        'Patched diagnostic body or original evidence changed')
                restored.append((m, m.text))
                tree.set_method_text(m, item['before'])
                require(m.identity == item['identity'], 'Diagnostic evidence prototype changed')
            plan = module.build(tree)
            require(plan.changes == changes and plan.witnesses == state.get('witnesses')
                    and plan.notes == state.get('notes'), 'Diagnostic state no longer satisfies semantic plan')
            return _result(module.PROFILE, plan.changes, plan.notes, 'already-patched-verified')
        finally:
            if not own_tree:
                for m, after_text in restored:
                    tree.set_method_text(m, after_text)
    plan = module.build(tree)
    require(len(plan.changes) == module.TARGET_COUNT, 'Incomplete diagnostic plan')
    outputs = {}
    for change in plan.changes:
        m = tree.by_id[change['identity']]
        require(not m.path.is_symlink(), 'Diagnostic target cannot be a symlink')
        outputs.setdefault(m.path, []).append((m.start, m.end, change['after']))
    for path, edits in outputs.items():
        content = tree.files[path]
        for start, end, replacement in sorted(edits, reverse=True):
            content = content[:start] + replacement + content[end:]
        path.write_text(content, encoding='utf-8', newline='\n')
        if not own_tree:
            tree.update_file(path, content)
    state = {'version': module.VERSION, 'profile': module.PROFILE, 'package': module.PACKAGE,
             'changes': plan.changes, 'witnesses': plan.witnesses, 'notes': plan.notes}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n',
                          encoding='utf-8', newline='\n')
    return _result(module.PROFILE, plan.changes, plan.notes, 'patched')
