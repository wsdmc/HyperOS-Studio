"""Known evidence migrations; only current-session methods are emitted.

No original method, original class or old DEX is restored to disk. Unrecognized
stage combinations fail. Unchanged methods keep their current representation.
"""
from __future__ import annotations

import copy
import importlib
import re
from pathlib import Path

import fresh_evidence as fresh
from patch_profiles import CLASS_RE, METHOD_RE, SUPER_RE, Method, _result, require

PACKAGE = 'com.miui.securitycenter'
TRUST_RULE = 'xsof_api_device_trust'
KNOWN_OLD = {'security': 9, 'analytics': 2}


def needs_upgrade(evidence, profile, package):
    if not isinstance(evidence, dict):
        return False
    if profile not in KNOWN_OLD:
        return False
    stages = evidence.get('stages', [])
    require(isinstance(stages, list) and all(isinstance(stage, dict) for stage in stages),
            'Upgrade evidence stages malformed')
    current = [stage[0] for stage in fresh.STAGES[profile]]
    from analytics_recipe_upgrade import needs_sql_upgrade
    return ((profile == 'analytics' and needs_sql_upgrade(evidence)) or
            [stage.get('module') for stage in stages] != current or
            any(stage.get('module') == 'patch_xsof' and stage.get('state', {}).get('version') != 2
                for stage in stages))


def collect_known_sidecars(profile, decoded, package):
    decoded = Path(decoded)
    import selective_withdrawal
    if profile in selective_withdrawal.TARGETS:
        entries = fresh.EXPANDED_STAGES[profile]
        removed_names = {entry[1] for entry in selective_withdrawal.removed_entries(profile)}
        if any((decoded / name).exists() for name in removed_names):
            # Reviewed pre-OWNER records can migrate only as a complete old
            # recipe. The current input must subsequently match every output.
            import json
            stages = []
            for name, filename, _ in entries:
                path = decoded / filename
                require(path.is_file() and not path.is_symlink(),
                        'Incomplete legacy withdrawal method sidecars: ' + filename)
                stages.append({'module': name, 'state': json.loads(path.read_text(encoding='utf-8'))})
            evidence = {'schema': fresh.SCHEMA, 'profile': profile, 'package': package,
                        'stages': stages, 'contract': 'verify current methods; original semantic locator replay only in memory'}
            selective_withdrawal.validate_legacy(evidence, profile, package)
            return evidence
        require(profile not in selective_withdrawal.WITHDRAW_ONLY,
                'Withdraw-only migration requires complete reviewed method evidence')
    if profile not in KNOWN_OLD or (decoded / fresh.STAGES[profile][KNOWN_OLD[profile]][1]).is_file():
        return fresh.collect(profile, decoded, package)
    import json
    stages = []
    for name, filename, _ in fresh.STAGES[profile][:KNOWN_OLD[profile]]:
        path = decoded / filename
        require(path.is_file() and not path.is_symlink(), 'Missing known old method state')
        state = json.loads(path.read_text(encoding='utf-8'))
        if name == 'patch_security_completion' and 'original_files' in state:
            originals, outputs = state.pop('original_files'), state.pop('output_files')
            state['generated_files'] = {rel: text for rel, text in outputs.items() if rel not in originals}
        stages.append({'module': name, 'state': state})
    evidence = {'schema': fresh.SCHEMA, 'profile': profile, 'package': package,
                'stages': stages, 'contract': 'verify current methods; original semantic locator replay only in memory'}
    validate_supported(evidence, profile, package)
    return evidence


def validate_supported(evidence, profile, package):
    require(profile in KNOWN_OLD,
            'Profile has no reviewed method-evidence upgrade')
    import json
    configs = json.loads((Path(fresh.__file__).parent / 'profiles.json').read_text(encoding='utf-8')) if (Path(fresh.__file__).parent / 'profiles.json').is_file() else None
    # Candidate module resides beside hook files; tests may import original
    # profile config from the caller's plugin path.
    if configs is None:
        import patch_profiles
        configs = json.loads((Path(patch_profiles.__file__).parent / 'profiles.json').read_text(encoding='utf-8'))
    require(package == configs['profiles'][profile]['package'], 'Upgrade package differs')
    require(evidence.get('schema') == fresh.SCHEMA and evidence.get('profile') == profile
            and evidence.get('package') == package, 'Upgrade evidence identity differs')
    stages = evidence.get('stages')
    require(isinstance(stages, list), 'Upgrade stages malformed')
    names = [stage.get('module') for stage in stages]
    current = [stage[0] for stage in fresh.STAGES[profile]]
    require(names in (current[:KNOWN_OLD[profile]], current), 'Unknown profile evidence stage set')
    for stage in stages:
        module = importlib.import_module(stage['module'])
        state = stage.get('state')
        expected = getattr(module, 'VERSION', 1)
        require(isinstance(state, dict) and state.get('package', package) == package,
                'Upgrade state identity malformed')
        require(state.get('version') == expected or
                (stage['module'] == 'patch_xsof' and state.get('version') == 1 and expected == 2),
                'Unknown upgrade stage version: ' + stage['module'])
        wanted_profile = getattr(module, 'PROFILE', profile if stage['module'] == 'patch_profiles' else None)
        require(wanted_profile is None or state.get('profile') == wanted_profile,
                'Upgrade stage profile differs')
    require(len(stages) == KNOWN_OLD[profile] or
            (profile == 'security' and stages[2]['state']['version'] == 1) or
            (profile == 'analytics' and __import__('analytics_recipe_upgrade').needs_sql_upgrade(evidence)),
            'Current evidence does not need a migration')


def _replace_in_memory(tree, changes, generated_files=None):
    """Build a virtual current tree, keeping unrelated class contents exactly."""
    outputs, replacements = {}, {}
    for change in changes:
        if change['before'] is not None:
            method = tree.by_id.get(change['identity'])
            require(method is not None, 'Upgrade replacement method missing')
            fresh.same_method(method.text, change['before'], change['identity'] + ' upgrade input')
            replacements.setdefault(method.path, []).append((method.start, method.end, change['after']))
    for path, edits in replacements.items():
        content = tree.files[path]
        for start, end, text in sorted(edits, reverse=True):
            content = content[:start] + text + content[end:]
        outputs[path] = content
    generated_files = generated_files or {}
    for change in changes:
        if change['before'] is not None or change['file'] in generated_files:
            continue
        require(change['identity'] not in tree.by_id, 'Upgrade added method collision')
        path = tree.root / change['file']
        require(path in tree.files, 'Upgrade bridge owner missing')
        outputs[path] = outputs.get(path, tree.files[path]).rstrip() + '\n\n' + change['after'] + '\n'
    for rel, content in generated_files.items():
        path = tree.root / rel
        require(path not in tree.files and not path.exists(), 'Upgrade helper path collision')
        outputs[path] = content
    for path, content in outputs.items():
        cls, superclass = CLASS_RE.search(content), SUPER_RE.search(content)
        require(cls is not None and superclass is not None, 'Upgrade class declarations malformed')
        tree.update_file(path, content)
    require(len(tree.by_id) == len(tree.methods), 'Upgrade duplicate method')
    return outputs


def _xsof_plan(tree, state):
    module = importlib.import_module('patch_xsof')
    require(state.get('version') == 1 and len(state['changes']) == 41,
            'Unsupported XSOF v1 method set')
    original = tree.shallow_copy()
    copied = {}
    for change in state['changes']:
        copied[change['identity']] = copy.copy(tree.by_id[change['identity']])
    original.methods = [copied.get(method.identity, method) for method in tree.methods]
    original.by_id.update(copied)
    for change in state['changes']:
        require(isinstance(change.get('before'), str), 'XSOF original method evidence missing')
        method = original.by_id[change['identity']]
        method.text = change['before']
        method.refresh()
    original.rebuild_indexes()
    plan = module.make_plan(original)
    require(len(plan.changes) == len(state['changes']) == 41,
            'XSOF upgrade method count differs')
    lookup = {change['identity']: change for change in state['changes']}
    require(set(lookup) == {change['identity'] for change in plan.changes},
            'XSOF upgrade semantic target set differs')
    trust = []
    for change in plan.changes:
        old = lookup[change['identity']]
        for key in ('rule', 'identity', 'file'):
            require(change[key] == old[key], 'XSOF migration metadata differs')
        fresh.same_method(change['before'], old['before'], change['identity'] + ' reviewed original')
        if change['rule'] != TRUST_RULE:
            require(change['action'] == old['action'], 'XSOF migration action differs')
            fresh.same_method(change['after'], old['after'], change['identity'] + ' preserved privacy output')
            continue
        require(old['action'] == 'callback-unavailable-1013', 'XSOF v1 trust action differs')
        method = original.by_id[change['identity']]
        helper = original.one('upgrade_safe_callback', superclass=module.SERVER[:-1] + '$Stub;',
                              params=module.CB + module.STR + 'I', ret='V', static=False,
                              calls=(original.one('upgrade_callback', owner=module.CB,
                                                  params=module.STR+'I', ret='V').identity,),
                              contains=('.catch Ljava/lang/Exception;',))
        old_expected = ('.method ' + method.head + '\n    .locals 2\n\n'
                        + module.annotations(method.body)
                        + '    const/4 v0, 0x0\n\n    const/16 v1, 0x3f5\n\n'
                        + '    invoke-direct {p0, ' + module.callback_register(method)
                        + ', v0, v1}, ' + helper.identity + '\n\n    return-void\n.end method')
        fresh.same_method(old['after'], old_expected, old['identity'] + ' reviewed v1 unavailable body')
        trust.append(dict(change, before=tree.by_id[change['identity']].text))
    require(len(trust) == 1, 'XSOF migration must change exactly device_trust')
    return plan, trust


def plan_upgrade(decoded, evidence, profile, package, tree=None):
    validate_supported(evidence, profile, package)
    current = tree if tree is not None else fresh.Tree(Path(decoded))
    virtual = current.shallow_copy()
    states = [fresh._remap_state(stage['state'], current) for stage in evidence['stages']]
    results, upgraded, outputs = [], [], {}
    # Verify every old current method before invoking any old-original builder.
    for (name, _, builder), state in zip(fresh.STAGES[profile], states):
        module = importlib.import_module(name)
        if profile == 'analytics' and __import__('analytics_recipe_upgrade').needs_sql_upgrade(evidence) and name in ('patch_profiles','patch_analytics_queue'):
            from analytics_recipe_upgrade import plan_stage
            state, plan, delta = plan_stage(virtual, module, builder, state)
            outputs.update(_replace_in_memory(virtual, delta))
            result = _result(state['profile'], plan.changes, plan.notes, 'upgraded-current-analytics-query-filters')
            result['changed_entries'] = sorted({fresh_entry(change['file']) for change in delta})
        elif name == 'patch_xsof' and state['version'] == 1:
            plan, delta = _xsof_plan(virtual, state)
            outputs.update(_replace_in_memory(virtual, delta))
            state = {'version': module.VERSION, 'profile': module.PROFILE, 'package': package,
                     'changes': plan.changes, 'notes': plan.notes, 'witnesses': plan.witnesses}
            result = _result(module.PROFILE, plan.changes, plan.notes, 'upgraded-xsof-v1-current-methods')
            result['changed_entries'] = sorted({fresh_entry(change['file']) for change in delta})
        else:
            result = fresh._generic_replay(virtual, module, builder, state)
            result['changed_entries'] = []
        upgraded.append({'module': name, 'state': state})
        results.append(result)
    for name, _, builder in fresh.STAGES[profile][len(states):]:
        module = importlib.import_module(name)
        plan = getattr(module, builder)(virtual)
        generated = getattr(plan, 'generated_files', {})
        outputs.update(_replace_in_memory(virtual, plan.changes, generated))
        state = {'version': getattr(module, 'VERSION', 1), 'profile': module.PROFILE,
                 'package': package, 'changes': plan.changes, 'notes': plan.notes,
                 'witnesses': getattr(plan, 'witnesses', [])}
        if generated:
            state['generated_files'] = generated
        upgraded.append({'module': name, 'state': state})
        results.append(_result(module.PROFILE, plan.changes, plan.notes, 'added-current-security-stage'))
    completed = {**evidence, 'stages': upgraded}
    fresh._validate_envelope(completed, profile, package)
    # Complete current recipe must pass before the first output is written.
    for (name, _, builder), stage in zip(fresh.STAGES[profile], completed['stages']):
        remapped = fresh._remap_state(stage['state'], virtual)
        fresh._generic_replay(virtual, importlib.import_module(name), builder, remapped)
    for path in outputs:
        require(path.is_relative_to(current.root) and not path.is_symlink(), 'Unsafe upgrade output')
        probe = path.parent
        while probe != current.root:
            require(not probe.is_symlink(), 'Unsafe upgrade output parent')
            probe = probe.parent
    return completed, results, outputs


def fresh_entry(relative):
    root = Path(relative).parts[0]
    require(re.fullmatch(r'smali(?:_classes\d+)?', root) is not None, 'Invalid upgraded DEX root')
    return 'classes.dex' if root == 'smali' else root[6:] + '.dex'


def apply_upgrade(decoded, evidence, profile, package, tree=None):
    completed, results, outputs = plan_upgrade(decoded, evidence, profile, package, tree=tree)
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8', newline='\n')
        if tree is not None:
            tree.update_file(path, content)
    return completed, results
