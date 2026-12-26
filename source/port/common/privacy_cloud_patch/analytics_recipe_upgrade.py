"""Exact old-three-events to current source-filter Analytics migration."""
import copy

import fresh_evidence as fresh
from patch_profiles import require

OLD_SQL = "(event_name IS NULL OR event_name NOT IN ('onetrack_installed_app','onetrack_usage','onetrack_app_stat'))"
OLD_ACTION = 'filter-three-event-names-in-upload-query'
NEW_ACTION = 'filter-privacy-events-and-nonime-sources-in-upload-query'
QUEUE_RULES = {'event_queue', 'message_queue', 'message_compat_queue'}
OLD_NOTES = ['Only installed-app, usage and appstat event creation/collection/enqueue/publish is disabled. Three upload batch SELECTs exclude exactly those event_name values, retaining NULL and other event names. Existing rows are retained. Generic SDK and other event kinds remain.']


def needs_sql_upgrade(evidence):
    return any(stage.get('module') == 'patch_profiles' and
               any(change.get('rule') in QUEUE_RULES and change.get('action') == OLD_ACTION
                   for change in stage.get('state', {}).get('changes', []))
               for stage in evidence.get('stages', []))


def legacy_plan(current, module_name, current_sql):
    """Derive only the reviewed legacy predicate and diagnostic metadata."""
    require(current_sql.startswith(OLD_SQL + ' AND '), 'Current SQL no longer extends reviewed legacy predicate')
    old = copy.copy(current)
    old.changes = copy.deepcopy(current.changes)
    expected_rules = QUEUE_RULES if module_name == 'patch_profiles' else {'direct-event-upload-queue'}
    actual_rules = set()
    for change in old.changes:
        if change['rule'] not in expected_rules:
            continue
        require(change['after'].count(current_sql) == 1, 'Current query filter occurrence differs')
        change['after'] = change['after'].replace(current_sql, OLD_SQL)
        if module_name == 'patch_profiles':
            require(change['action'] == NEW_ACTION, 'Current Analytics query action differs')
            change['action'] = OLD_ACTION
        actual_rules.add(change['rule'])
    require(actual_rules == expected_rules, 'Legacy Analytics query method set differs')
    if module_name == 'patch_profiles':
        old.notes = OLD_NOTES
    return old


def plan_stage(tree, module, builder, state):
    name = module.__name__
    require(name in ('patch_profiles','patch_analytics_queue') and state.get('version') == 1
            and state.get('package') == 'com.miui.analytics', 'Unknown Analytics SQL stage migration')
    saved = state.get('changes', [])
    require(len(saved) == (25 if name == 'patch_profiles' else 1), 'Legacy Analytics complete method count differs')
    original = tree.shallow_copy()
    copies = {}
    for change in saved:
        method = tree.by_id.get(change['identity'])
        require(method is not None, 'Analytics current method missing')
        fresh.same_method(method.text, change['after'], change['identity'] + ' current legacy output')
        require(isinstance(change.get('before'), str), 'Analytics original method evidence missing')
        method = copy.copy(method)
        method.text = change['before']
        method.refresh()
        copies[method.identity] = method
    original.methods = [copies.get(method.identity, method) for method in tree.methods]
    original.by_id.update(copies)
    original.rebuild_indexes()
    plan = getattr(module, builder)(original)
    legacy = legacy_plan(plan, name, module.EXCLUDE_SQL)
    fresh._compare_changes(legacy.changes, saved)
    require(legacy.notes == state.get('notes'), 'Legacy Analytics reviewed notes differ')
    require(not state.get('witnesses') and not state.get('generated_files'),
            'Unexpected legacy Analytics witnesses/helpers')
    delta = []
    for change in plan.changes:
        old = next(item for item in saved if item['identity'] == change['identity'])
        if fresh.canonical(change['after']) != fresh.canonical(old['after']):
            delta.append(dict(change,before=tree.by_id[change['identity']].text))
    require(len(delta) == (3 if name == 'patch_profiles' else 1),
            'Analytics SQL migration must change only reviewed queue predicates')
    state = {'version':module.VERSION,'profile':state['profile'],'package':state['package'],
             'changes':plan.changes,'notes':plan.notes}
    return state, plan, delta
