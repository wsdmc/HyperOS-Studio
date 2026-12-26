"""Withdraw the reviewed Hyper 0.9.8 additions, retaining Analytics and Trust.

Old builders remain only to authenticate APK-owned method evidence. Reversal
never copies an old APK/DEX/class, and writes only the current target methods.
An inert withdrawal payload retains the proof needed for a fresh decode and a
repeat run; it adds no executable class or runtime behavior.
"""
from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path

from patch_profiles import _result, require

POLICY = 'hyper098-withdrawal-analytics-retained-v1'
WITHDRAW_ONLY = frozenset(('misight', 'market', 'aicr', 'wmsvc', 'hypercomm', 'registration'))
PARTIAL = {'msa': ('patch_msa_splash',), 'installer': ('patch_selected_onetrack',)}
TARGETS = WITHDRAW_ONLY | PARTIAL.keys()
RESTORED_COUNTS = {'misight': (16, 18), 'market': (14,), 'aicr': (8,),
                   'wmsvc': (25,), 'hypercomm': (5,), 'registration': (5,),
                   'msa': (3,), 'installer': (8,)}
_COMMON_STATE_FIELDS = frozenset(('version', 'profile', 'package', 'changes', 'notes'))
STATE_FIELDS = {
    'patch_telemetry': frozenset(('version', 'package', 'changes')),
    'patch_msa_privacy': frozenset(('version', 'profile', 'package', 'changes')),
    'patch_installer_privacy': _COMMON_STATE_FIELDS,
    **{name: _COMMON_STATE_FIELDS | {'witnesses'} for name in (
        'patch_misight_privacy', 'patch_market_privacy', 'patch_msa_splash',
        'patch_selected_onetrack', 'patch_wmsvc_telemetry',
        'patch_hypercomm_telemetry', 'patch_registration_network')},
}


def names(stages):
    require(isinstance(stages, list) and all(isinstance(stage, dict) for stage in stages),
            'Withdrawal stages malformed')
    return [stage.get('module') for stage in stages]


def is_legacy(evidence, profile):
    if profile not in TARGETS or not isinstance(evidence, dict) or 'withdrawal' in evidence:
        return False
    import fresh_evidence as fresh
    return names(evidence.get('stages')) == [entry[0] for entry in fresh.EXPANDED_STAGES[profile]]


def _validate_stages(stages, entries, profile, package):
    require(names(stages) == [entry[0] for entry in entries],
            'Unknown selective-withdrawal stage set/order')
    for stage in stages:
        require(set(stage) == {'module', 'state'}, 'Unknown withdrawal stage field')
        module = importlib.import_module(stage['module'])
        state = stage.get('state')
        require(isinstance(state, dict) and type(state.get('version')) is int
                and state.get('version') == getattr(module, 'VERSION', 1)
                and state.get('package') == package, 'Withdrawal stage identity differs')
        # Authenticate the actual writer's shape. Older retained MSA stages
        # never wrote profile/notes or witnesses; removed stages did.
        require(stage['module'] in STATE_FIELDS and set(state) == STATE_FIELDS[stage['module']],
                'Unknown or incomplete withdrawal state fields')
        require(isinstance(state['changes'], list), 'Withdrawal state contents malformed')
        if 'notes' in state:
            require(isinstance(state['notes'], list) and all(isinstance(note, str) for note in state['notes']),
                    'Withdrawal state notes malformed')
        fields = {'rule', 'identity', 'file', 'action', 'before', 'after'}
        for change in state['changes']:
            require(isinstance(change, dict) and set(change) == fields,
                    'Unknown or incomplete withdrawal change fields')
            require(all(isinstance(change[key], str) for key in ('rule','identity','file','action','after')),
                    'Withdrawal change metadata malformed')
        witnesses = state.get('witnesses', [])
        require(isinstance(witnesses, list), 'Withdrawal witnesses malformed')
        for witness in witnesses:
            require(isinstance(witness, dict) and {'class','signature'} <= witness.keys()
                    and witness.keys() <= {'class','signature','file','exact','strings','calls'},
                    'Unknown or incomplete withdrawal witness fields')
        wanted_profile = getattr(module, 'PROFILE', profile if stage['module'] == 'patch_profiles' else None)
        require(wanted_profile is None or state.get('profile') == wanted_profile,
                'Withdrawal subprofile differs')


def removed_entries(profile):
    import fresh_evidence as fresh
    if profile in WITHDRAW_ONLY:
        return fresh.EXPANDED_STAGES[profile]
    return [entry for entry in fresh.EXPANDED_STAGES[profile] if entry[0] in PARTIAL[profile]]


def _validate_identity(evidence, profile, package):
    import fresh_evidence as fresh
    require(profile in TARGETS and evidence.get('schema') == fresh.SCHEMA
            and evidence.get('profile') == profile and evidence.get('package') == package,
            'Withdrawal evidence schema/profile/package differs')
    base = {'schema', 'profile', 'package', 'stages', 'contract'}
    expected = base | ({'withdrawal'} if 'withdrawal' in evidence else set())
    require(set(evidence) == expected and evidence.get('contract') ==
            'verify current methods; original semantic locator replay only in memory',
            'Unknown withdrawal evidence fields or contract')


def validate_legacy(evidence, profile, package):
    import fresh_evidence as fresh
    _validate_identity(evidence, profile, package)
    require('withdrawal' not in evidence, 'Legacy evidence already has a withdrawal policy')
    _validate_stages(evidence.get('stages'), fresh.EXPANDED_STAGES[profile], profile, package)


def validate_current(evidence, profile, package):
    import fresh_evidence as fresh
    _validate_identity(evidence, profile, package)
    withdrawal = evidence.get('withdrawal')
    require(isinstance(withdrawal, dict) and set(withdrawal) == {'policy', 'stages'}
            and withdrawal.get('policy') == POLICY, 'Unknown withdrawal policy/envelope')
    _validate_stages(evidence.get('stages'), fresh.STAGES[profile], profile, package)
    _validate_stages(withdrawal.get('stages'), removed_entries(profile), profile, package)


def _validate_original_registers(stage):
    """Check geometry omitted by the old MSA/Market normalized contracts.

    Values come from independently reviewed pre-patch methods, never from the
    incoming evidence. Current names, paths and DEX numbers remain unbound.
    """
    import fresh_evidence as fresh
    module = stage['module']
    if module not in ('patch_msa_splash', 'patch_market_privacy'):
        return
    contract = json.loads(Path(__file__).with_name('withdrawal_original_registers.json').read_text(encoding='utf-8'))
    require(contract.get('schema') == 1 and set(contract) == {'schema', 'modules'},
            'Unknown original register contract')
    rules = contract['modules'][module]
    changes = stage['state']['changes']
    require(len(changes) == len(rules) and {change['rule'] for change in changes} == set(rules),
            'Unknown reviewed original register rule set')
    for change in changes:
        original = fresh.canonical(change['before'])
        expected = rules[change['rule']]
        require(set(expected) == {'locals', 'prototype'} and type(expected['locals']) is int,
                'Malformed original register contract')
        prototype = '(' + original[0].split('(', 1)[1]
        allocation = [line for line in original if line.startswith('.locals ')]
        require(prototype == expected['prototype']
                and allocation == ['.locals ' + str(expected['locals'])],
                'Reviewed original register geometry differs: ' + change['rule'])


def _checked_removed(states, tree, restored):
    """Authenticate every target and witness before exposing old bodies."""
    import fresh_evidence as fresh
    remapped = []
    for stage in states:
        state = copy.deepcopy(stage['state'])
        require(not state.get('generated_files') and 'records' not in state,
                'Selective withdrawal does not support removed helpers or grouped methods')
        changes = state.get('changes')
        require(isinstance(changes, list) and changes, 'Empty withdrawal method proof')
        for change in changes:
            require(isinstance(change.get('before'), str) and isinstance(change.get('after'), str),
                    'Withdrawal original/output method missing')
            require(fresh.canonical(change['before'])[0] == fresh.canonical(change['after'])[0],
                    'Withdrawal prototype/declaration changed')
        _validate_original_registers(stage)
        if restored:
            # _remap_state validates the restored before text and all witnesses;
            # keep the original forward proof for independent builder replay.
            forward = [change['after'] for change in changes]
            for change in changes:
                change['after'] = change['before']
            state = fresh._remap_state(state, tree)
            for change, after in zip(state['changes'], forward):
                change['after'] = after
        else:
            state = fresh._remap_state(state, tree)
        remapped.append(state)
    return remapped


def _all_unique(active, removed, profile):
    import fresh_evidence as fresh
    identities = [identity for state in active + removed for identity, _ in fresh._state_items(state)]
    require(len(identities) == len(set(identities)), 'Overlapping retained/withdrawn method proofs')
    count = sum(len(state['changes']) for state in removed)
    require(count in RESTORED_COUNTS[profile], 'Unknown reviewed withdrawal method count')


def _virtual(tree):
    return tree.shallow_copy()


def _reversal(state, tree):
    return [dict(change, action='restore-reviewed-original-method',
                 before=tree.by_id[change['identity']].text, after=change['before'])
            for change in state['changes']]


def replay_current(tree, evidence, profile, package):
    """Prove restored methods and the complete retained recipe, without writes."""
    import fresh_evidence as fresh
    from privacy_recipe_upgrade import _replace_in_memory
    validate_current(evidence, profile, package)
    active = [fresh._remap_state(stage['state'], tree) for stage in evidence['stages']]
    removed = _checked_removed(evidence['withdrawal']['stages'], tree, restored=True)
    _all_unique(active, removed, profile)
    results = [fresh._generic_replay(tree, importlib.import_module(name), builder, state)
               for (name, _, builder), state in zip(fresh.STAGES[profile], active)]
    for result in results:
        result['changed_entries'] = []
    virtual = _virtual(tree)
    forward = [dict(change, before=tree.by_id[change['identity']].text)
               for state in removed for change in state['changes']]
    _replace_in_memory(virtual, forward)
    for (name, _, builder), state in zip(removed_entries(profile), removed):
        fresh._generic_replay(virtual, importlib.import_module(name), builder, state)
        changes = _reversal(state, virtual)
        results.append(_result(profile, changes, ['Reviewed Hyper 0.9.8 methods restored; Analytics retained.'],
                               'withdrawn-original-method-verified'))
    return results


def plan(decoded, evidence, profile, package, tree=None):
    """Authenticate the old whole recipe, then verify all reversal outputs."""
    import fresh_evidence as fresh
    from privacy_recipe_upgrade import _replace_in_memory
    validate_legacy(evidence, profile, package)
    if tree is None:
        tree = fresh.Tree(Path(decoded))
    stages = evidence['stages']
    active_names = {entry[0] for entry in fresh.STAGES[profile]}
    removed_stages = [stage for stage in stages if stage['module'] not in active_names]
    active_stages = [stage for stage in stages if stage['module'] in active_names]
    active = [fresh._remap_state(stage['state'], tree) for stage in active_stages]
    removed = _checked_removed(removed_stages, tree, restored=False)
    _all_unique(active, removed, profile)
    # Every current target is checked before the first original builder runs.
    remapped = {stage['module']: state for stage, state in zip(active_stages, active)}
    remapped.update({stage['module']: state for stage, state in zip(removed_stages, removed)})
    for name, _, builder in fresh.EXPANDED_STAGES[profile]:
        fresh._generic_replay(tree, importlib.import_module(name), builder, remapped[name])
    virtual = _virtual(tree)
    changes = [change for state in removed for change in _reversal(state, tree)]
    outputs = _replace_in_memory(virtual, changes)
    completed = {**evidence, 'stages': copy.deepcopy(active_stages),
                 'withdrawal': {'policy': POLICY, 'stages': copy.deepcopy(removed_stages)}}
    results = replay_current(virtual, completed, profile, package)
    # No unrecorded declaration, method, class or DEX move can hide in expected.
    from verify_classes import compare_trees
    compare_trees(tree, virtual, virtual, {change['identity'] for change in changes})
    for path in outputs:
        require(path.is_relative_to(tree.root) and not path.is_symlink(), 'Unsafe withdrawal output')
        parent = path.parent
        while parent != tree.root:
            require(not parent.is_symlink(), 'Unsafe withdrawal output parent')
            parent = parent.parent
    return completed, results, outputs


def apply(decoded, evidence, profile, package, tree=None):
    completed, results, outputs = plan(decoded, evidence, profile, package, tree=tree)
    for path, content in outputs.items():
        path.write_text(content, encoding='utf-8', newline='\n')
        if tree is not None:
            tree.update_file(path, content)
    return completed, results
