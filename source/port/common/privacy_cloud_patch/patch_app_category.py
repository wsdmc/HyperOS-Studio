"""Stop two app-inventory category requests while retaining local privacy controls.

No blanket networking hook: stop V2 inventory uploads, retain downloaded local
classification import, preserve its DB during invalidation, and apply thumbnail
privacy rules from the existing local cache without sending an inventory.
"""
from pathlib import Path
import json
import re

from patch_profiles import Tree, Plan, annotations, require

PROFILE = 'security-app-category'
PACKAGE = 'com.miui.securitycenter'
VERSION = 2
CTX = 'Landroid/content/Context;'
STR = 'Ljava/lang/String;'
MAP = 'Ljava/util/Map;'
LIST = 'Ljava/util/List;'


def _code(method):
    return '\n'.join(line.strip() for line in method.body.splitlines()
                     if line.strip() and not line.lstrip().startswith((
                         '#', '.locals ', '.registers ', '.line ', '.prologue', '.epilogue')))


def _remember(plan, *methods):
    for method in methods:
        plan.witnesses[method.identity] = {
            'class': method.owner, 'signature': method.signature,
            'exact': method.text,
        }


def preserve_local_invalidation(plan, refresh, batch):
    tree = plan.tree
    owner = refresh.owner
    assets = tree.one('category_assets_preserved', owner=owner, params=CTX, ret=MAP,
                      strings=('peep_protection_default_app_tags.json',))
    database = tree.one('category_database_preserved', owner=owner, params=CTX, ret=MAP,
                        strings=('loadFromDb failed', 'peep_protection_app_tags'))
    source = tree.one('category_config_preserved', owner=owner, params=CTX, ret=MAP,
                      strings=('PeepProtectionV2', 'app_category_tags'))
    require(source.identity in refresh.calls and
            not any('getInstalled' in c or 'openConnection' in c for c in source.calls),
            'Category downloaded config must remain separate from inventory')
    getters = [tree.by_id[c] for c in source.calls if c in tree.by_id and
               tree.by_id[c].params == CTX+STR*3 and tree.by_id[c].ret == STR]
    require(len(getters) == 1, 'Category config getter changed')
    getter = getters[0]
    require(set(getter.strings) == {'android.provider.MiuiSettings$SettingsCloudData',
                                   'getCloudDataString'} and
            getter.calls == {'Ljava/lang/Class;->forName(Ljava/lang/String;)Ljava/lang/Class;',
                             'Landroid/content/Context;->getContentResolver()Landroid/content/ContentResolver;',
                             next((c for c in getter.calls if c.endswith(
                                 '(Ljava/lang/Class;Ljava/lang/Class;Ljava/lang/String;[Ljava/lang/Class;[Ljava/lang/Object;)Ljava/lang/Object;')), '')},
            'Downloaded category source acquired unrelated calls')
    config_call = getter.identity
    require(re.search(r'const-string v1, "PeepProtectionV2"\s+'
                      r'const-string v2, "app_category_tags"\s+'
                      r'const-string v3, "\{\}"\s+'
                      r'invoke-static \{p0, v1, v2, v3\}, '+re.escape(config_call), source.body),
            'Downloaded category source arguments changed')
    require(source.calls == {config_call, 'Ljava/util/HashMap;-><init>()V',
        'Lorg/json/JSONObject;-><init>(Ljava/lang/String;)V',
        'Lorg/json/JSONObject;->keys()Ljava/util/Iterator;',
        'Ljava/util/Iterator;->hasNext()Z', 'Ljava/util/Iterator;->next()Ljava/lang/Object;',
        'Lorg/json/JSONObject;->optInt(Ljava/lang/String;I)I',
        'Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;',
        'Ljava/util/Map;->put(Ljava/lang/Object;Ljava/lang/Object;)Ljava/lang/Object;',
        'Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I'},
        'Downloaded category source acquired another data source or side effect')
    normalize = tree.one('category_local_normalize', owner=owner, params=MAP, ret='V')
    cache_get = tree.one('category_local_get', owner=owner, params='', ret=MAP,
                         calls=(assets.identity, database.identity, normalize.identity))
    invalidator = tree.one('category_invalidator', owner=owner, params=CTX, ret='V',
                           strings=('invalidateCacheAndDb: cleared',))
    fields = re.findall(r'sput-object\s+v1,\s*('+re.escape(owner)+r'->[^\s:]+:'+re.escape(MAP)+')',
                        invalidator.body)
    require(len(fields) == 1, 'Category invalidation cache field changed')
    cache_field = fields[0]
    require(_code(cache_get).startswith(
        'sget-object v0, '+cache_field+'\nif-eqz v0, :cond_0\nsget-object v0, '+cache_field+'\nreturn-object v0\n'),
        'Category cache hit must return before refresh scheduling')
    scheduler = tree.one('category_refresh_schedule', owner=owner, params=CTX, ret='V',
                         calls=('Ljava/util/concurrent/atomic/AtomicBoolean;->compareAndSet(ZZ)Z',))
    require(scheduler.identity in cache_get.calls and
            re.search(r'const/4 v1, 0x0\s+const/4 v2, 0x1\s+'
                      r'invoke-virtual \{v0, v1, v2\}, Ljava/util/concurrent/atomic/AtomicBoolean;->compareAndSet\(ZZ\)Z\s+'
                      r'move-result v0\s+if-nez v0, :cond_1\s+:goto_0\s+return-void', scheduler.body),
            'Category scheduling lock/early-return contract changed')
    runnable = [tree.by_id[c] for c in scheduler.calls if c in tree.by_id and
                tree.by_id[c].name == '<init>' and tree.by_id[c].params == CTX]
    require(len(runnable) == 1, 'Category scheduler task changed')
    runner = tree.one('category_refresh_runner', owner=runnable[0].owner, name='run', params='', ret='V')
    require(runner.calls == {refresh.identity}, 'Category task has new behavior')
    executor_calls = [c for c in scheduler.calls if c.endswith('(Ljava/lang/Runnable;)V')]
    singleton_calls = [c for c in scheduler.calls if re.search(r'->[^\s(]+\(\)L[^;]+;$', c)]
    require(len(executor_calls) == len(singleton_calls) == 1 and
            scheduler.calls == {'Ljava/util/concurrent/atomic/AtomicBoolean;->compareAndSet(ZZ)Z',
                               runnable[0].identity, singleton_calls[0], executor_calls[0]},
            'Category scheduler acquired extra calls')
    require(_code(scheduler).count(runnable[0].identity) == 1 and
            _code(scheduler).count('(Ljava/lang/Runnable;)V') == 1,
            'Category scheduler creates or queues duplicate work')
    callers = list(tree.callers_of.get(invalidator.identity, ()))
    require(len(callers) == 1 and cache_get.identity in callers[0].calls,
            'Category invalidation has new caller or lost local reload')
    outer = callers[0]
    require(re.search(r'invoke-static \{p0\}, '+re.escape(invalidator.identity)+r'\s+'
                      r'invoke-static \{\}, '+re.escape(cache_get.identity), outer.body),
            'Category invalidation/reload ordering changed')
    require('PEEP_PROTECTION_CLOUD_UPDATED' in '\n'.join(outer.strings),
            'Category outer invalidation is no longer config update')
    require(len(invalidator.calls) == 5 and
        'Landroid/database/sqlite/SQLiteDatabase;->delete(Ljava/lang/String;Ljava/lang/String;[Ljava/lang/String;)I' in invalidator.calls and
        'Landroid/database/sqlite/SQLiteOpenHelper;->getWritableDatabase()Landroid/database/sqlite/SQLiteDatabase;' in invalidator.calls and
        'Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I' in invalidator.calls and
        'Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I' in invalidator.calls,
        'Category invalidator acquired unrelated behavior')
    db_factory = next(c for c in invalidator.calls if c not in {
        'Landroid/database/sqlite/SQLiteDatabase;->delete(Ljava/lang/String;Ljava/lang/String;[Ljava/lang/String;)I',
        'Landroid/database/sqlite/SQLiteOpenHelper;->getWritableDatabase()Landroid/database/sqlite/SQLiteDatabase;',
        'Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I',
        'Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I'})
    expected_invalidation = f'''const-string v0, "ANTI.V2CloudManager"
const/4 v1, 0x0
sput-object v1, {cache_field}
:try_start_0
invoke-static {{p0}}, {db_factory}
move-result-object p0
invoke-virtual {{p0}}, Landroid/database/sqlite/SQLiteOpenHelper;->getWritableDatabase()Landroid/database/sqlite/SQLiteDatabase;
move-result-object p0
const-string v2, "peep_protection_app_tags"
invoke-virtual {{p0, v2, v1, v1}}, Landroid/database/sqlite/SQLiteDatabase;->delete(Ljava/lang/String;Ljava/lang/String;[Ljava/lang/String;)I
const-string p0, "invalidateCacheAndDb: cleared"
invoke-static {{v0, p0}}, Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I
:try_end_0
.catch Ljava/lang/Exception; {{:try_start_0 .. :try_end_0}} :catch_0
return-void
:catch_0
move-exception p0
const-string v1, "invalidateCacheAndDb failed"
invoke-static {{v0, v1, p0}}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
return-void'''
    require(_code(invalidator) == expected_invalidation,
            'Category invalidator has changed control flow or unrelated work')
    # Publish a local-only snapshot before one original t() call. The outer c()
    # then takes its cache-hit return even if an empty refresh finishes quickly.
    body = f'''.method {invalidator.head}
    .locals 3

    invoke-static {{p0}}, {assets.identity}
    move-result-object v0
    new-instance v1, Ljava/util/HashMap;
    invoke-direct {{v1, v0}}, Ljava/util/HashMap;-><init>(Ljava/util/Map;)V
    invoke-static {{p0}}, {database.identity}
    move-result-object v2
    invoke-interface {{v1, v2}}, Ljava/util/Map;->putAll(Ljava/util/Map;)V
    invoke-static {{v1}}, {normalize.identity}
    invoke-static {{v1}}, Ljava/util/Collections;->unmodifiableMap(Ljava/util/Map;)Ljava/util/Map;
    move-result-object v1
    sput-object v1, {cache_field}
    invoke-static {{p0}}, {scheduler.identity}
    return-void
.end method'''
    plan.add('category_preserve_db_on_invalidation', invalidator, body,
             'reload-local-snapshot-before-single-guarded-config-refresh')
    _remember(plan, source, getter, assets, database, normalize, cache_get, scheduler,
              runnable[0], runner, outer, refresh)
    _remember(plan, *(tree.by_id[c] for c in refresh.calls if c in tree.by_id and
                      tree.by_id[c].owner == owner and c != batch.identity))


def preserve_thumbnail_cache(plan, monthly):
    tree = plan.tree
    owner = monthly.owner
    cached = tree.one('thumbnail_local_json', owner=owner, static=True, params='', ret=STR,
                      strings=('privacy_thumbnail_blur_category', ''))
    require(len(cached.calls) == 1 and
            re.fullmatch(r'const-string v0, "privacy_thumbnail_blur_category"\n'
                         r'const-string v1, ""\ninvoke-static \{v0, v1\}, L[^\s]+;->[^\s]+\('
                         +re.escape(STR*2)+r'\)'+re.escape(STR)+
                         r'\nmove-result-object v0\nreturn-object v0', _code(cached)),
            'Thumbnail cached JSON getter contract changed')
    predicate = tree.one('thumbnail_protection_categories', static=True, params=STR, ret='Z',
                         strings=('6', '1'),
                         calls=('Ljava/lang/String;->equals(Ljava/lang/Object;)Z',))
    require(_code(predicate) == '''const-string v0, "6"
invoke-virtual {v0, p0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
move-result v0
if-nez v0, :cond_1
const-string v0, "1"
invoke-virtual {v0, p0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
move-result p0
if-eqz p0, :cond_0
goto :goto_0
:cond_0
const/4 p0, 0x0
return p0
:cond_1
:goto_0
const/4 p0, 0x1
return p0''', 'Thumbnail accepted category values/branches changed')
    alias = tree.one('thumbnail_alias', owner=owner, static=True, params=STR, ret=STR,
                     calls=('Ljava/util/Map;->containsKey(Ljava/lang/Object;)Z',
                            'Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;'))
    require(re.fullmatch(r'sget-object v0, '+re.escape(owner)+r'->[^\s:]+:Ljava/util/Map;\n'
                         r'invoke-interface \{v0, p0\}, Ljava/util/Map;->containsKey\(Ljava/lang/Object;\)Z\n'
                         r'move-result v1\nif-eqz v1, :cond_0\n'
                         r'invoke-interface \{v0, p0\}, Ljava/util/Map;->get\(Ljava/lang/Object;\)Ljava/lang/Object;\n'
                         r'move-result-object p0\ncheck-cast p0, Ljava/lang/String;\n:cond_0\nreturn-object p0',
                         _code(alias)), 'Thumbnail alias mapping/fallback changed')
    setting = tree.one('thumbnail_preserved_setting', owner=owner, static=True,
                       params=CTX+STR+'Z', ret='V',
                       calls=('Landroid/provider/Settings$System;->putString(Landroid/content/ContentResolver;Ljava/lang/String;Ljava/lang/String;)Z',),
                       contains=('invoke-virtual {v0, p1}, Ljava/util/HashSet;->add(Ljava/lang/Object;)Z',))
    require(predicate.identity in monthly.calls and alias.identity in monthly.calls and
            setting.identity in monthly.calls, 'Thumbnail category consumer changed')
    close_call = next((c for c in monthly.calls if c.endswith(
        '(Ljava/lang/String;Ljava/util/ArrayList;)Ljava/util/ArrayList;')), None)
    require(close_call, 'Thumbnail opt-out list getter missing')
    expected_tail = f''':try_start_0
new-instance v0, Lorg/json/JSONObject;
invoke-direct {{v0, p0}}, Lorg/json/JSONObject;-><init>(Ljava/lang/String;)V
invoke-virtual {{v0}}, Lorg/json/JSONObject;->keys()Ljava/util/Iterator;
move-result-object p0
const-string v2, "miui_recents_privacy_thumbnail_blur_close"
new-instance v3, Ljava/util/ArrayList;
invoke-direct {{v3}}, Ljava/util/ArrayList;-><init>()V
invoke-static {{v2, v3}}, {close_call}
move-result-object v2
:cond_1
:goto_0
invoke-interface {{p0}}, Ljava/util/Iterator;->hasNext()Z
move-result v3
if-eqz v3, :cond_2
invoke-interface {{p0}}, Ljava/util/Iterator;->next()Ljava/lang/Object;
move-result-object v3
check-cast v3, Ljava/lang/String;
invoke-virtual {{v0, v3}}, Lorg/json/JSONObject;->optString(Ljava/lang/String;)Ljava/lang/String;
move-result-object v4
invoke-virtual {{v2, v3}}, Ljava/util/ArrayList;->contains(Ljava/lang/Object;)Z
move-result v5
if-nez v5, :cond_1
invoke-static {{v4}}, {predicate.identity}
move-result v4
if-eqz v4, :cond_1
invoke-static {{v3}}, {alias.identity}
move-result-object v3
const/4 v4, 0x1
invoke-static {{p1, v3, v4}}, {setting.identity}
:try_end_0
.catch Ljava/lang/Exception; {{:try_start_0 .. :try_end_0}} :catch_0
goto :goto_0
:catch_0
move-exception p0
const-string p1, "changeThumbnailBlurEnable"
invoke-static {{v1, p1, p0}}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
:cond_2
return-void'''
    original = _code(monthly)
    require(original.count(':try_start_0\n') == 1 and
            original[original.index(':try_start_0\n'):] == expected_tail,
            'Thumbnail cached-category application/opt-out/alias/enable flow changed')
    callers = list(tree.callers_of.get(monthly.identity, ()))
    require(len(callers) == 1 and callers[0].name == 'run' and callers[0].calls == {monthly.identity},
            'Thumbnail worker acquired direct callers or extra work')
    runner = callers[0]
    ctor = tree.one('thumbnail_runner_ctor', owner=runner.owner, name='<init>', params='Z'+CTX, ret='V')
    schedulers = list(tree.callers_of.get(ctor.identity, ()))
    require(len(schedulers) == 1, 'Thumbnail task has new construction sites')
    scheduler = schedulers[0]
    require(scheduler.owner == owner and scheduler.params == CTX+'Z' and scheduler.ret == 'V' and
            re.search(r'sget-boolean v0, '+re.escape(owner)+r'->[^\s:]+:Z\s+'
                      r'if-nez v0, :cond_0\s+return-void\s+:cond_0', scheduler.body),
            'Thumbnail feature gate changed')
    # Retain the original category loop verbatim. It uses only old locally
    # stored JSON; no model-generated category or upload-success timestamp.
    head = f'''.method {monthly.head}
    .locals 6

    const-string v1, "ThumbnailBlurUtils"
    invoke-static {{}}, {cached.identity}
    move-result-object p0
    invoke-static {{p0}}, Landroid/text/TextUtils;->isEmpty(Ljava/lang/CharSequence;)Z
    move-result v0
    if-nez v0, :cond_2
'''
    new_text = head+'\n'.join('    '+line for line in expected_tail.splitlines())+'\n.end method'
    plan.add('thumbnail_local_cached_protection_without_upload', monthly, new_text,
             'apply-original-known-cache-categories-and-user-opt-outs-without-inventory')
    _remember(plan, cached, predicate, alias, setting, runner, ctor, scheduler)


def empty_map(plan, name, method):
    require(method.ret == MAP, 'Expected nullable-free Map contract')
    body = (f'.method {method.head}\n    .locals 1\n\n{annotations(method.body)}'
            '    new-instance v0, Ljava/util/HashMap;\n\n'
            '    invoke-direct {v0}, Ljava/util/HashMap;-><init>()V\n\n'
            '    return-object v0\n.end method')
    plan.add(name, method, body, 'empty-category-map-no-request')


def _verify_refresh_contract(tree, refresh, batch):
    """Prove the empty-map path and both finally exits before changing producers.

    Match the reviewed control flow, with symbolic registers, labels, helpers
    and fields. Logs or a set() call elsewhere in the method are insufficient:
    an inverted empty test can otherwise rebuild the local category snapshot.
    A changed instruction/exception layout requires review, not a best guess.
    """
    def called(rule, params, ret, exclude=()):
        found = [m for m in tree.find(owner=refresh.owner, static=True,
                                     params=params, ret=ret)
                 if m.identity in refresh.calls and m.identity not in exclude]
        require(len(found) == 1, rule + ': expected one reviewed helper')
        return found[0]

    source_m = called('Category refresh source', CTX, MAP, (batch.identity,))
    save_m = called('Category refresh persistence', CTX + MAP, 'V')
    stamp_m = called('Category refresh success state', CTX, 'V')
    source = re.escape(source_m.identity)
    save = re.escape(save_m.identity)
    stamp = re.escape(stamp_m.identity)
    owner = re.escape(refresh.owner)
    atom = r'Ljava/util/concurrent/atomic/AtomicBoolean;'
    builder = r'Ljava/lang/StringBuilder;'
    # Keep exception directives and labels; discard only non-executable debug
    # metadata. A full match rejects inserted work even in the empty branch.
    lines = [line.strip() for line in refresh.body.splitlines()
             if line.strip() and not line.lstrip().startswith(('#', '.locals ',
                 '.registers ', '.line ', '.prologue', '.epilogue'))]
    pattern = [
        r'const-string(?:/jumbo)? (?P<tag>v\d+), "ANTI\.V2CloudManager"',
        r'const/(?:4|16) (?P<zero>v\d+), 0x0',
        r'(?P<try_main>:\w+)',
        rf'invoke-static \{{p0\}}, {source}',
        r'move-result-object (?P<value>v\d+)',
        r'invoke-interface \{(?P=value)\}, Ljava/util/Map;->isEmpty\(\)Z',
        r'move-result (?P<check>v\d+)',
        r'if-eqz (?P=check), (?P<source_ready>:\w+)',
        rf'invoke-static \{{p0\}}, {re.escape(batch.identity)}',
        r'move-result-object (?P=value)',
        r'goto(?:/16|/32)? (?P<check_result>:\w+)',
        r'(?P<catch_all>:\w+)',
        r'move-exception p0',
        r'goto(?:/16|/32)? (?P<finally_throw>:\w+)',
        r'(?P<catch_exception>:\w+)',
        r'move-exception p0',
        r'goto(?:/16|/32)? (?P<log_exception>:\w+)',
        r'(?P=source_ready)',
        r'(?P=check_result)',
        r'invoke-interface \{(?P=value)\}, Ljava/util/Map;->isEmpty\(\)Z',
        r'move-result (?P=check)',
        r'if-nez (?P=check), (?P<empty>:\w+)',
        r'(?P<nonempty>(?:[^\n]+\n)*[^\n]+)',
        r'goto(?:/16|/32)? (?P<finally_return>:\w+)',
        r'(?P=empty)',
        r'const-string(?:/jumbo)? p0, "refreshFromCloudAsync: cloud empty, keep last snapshot"',
        r'invoke-static \{(?P=tag), p0\}, Landroid/util/Log;->i\(Ljava/lang/String;Ljava/lang/String;\)I',
        r'(?P<try_main_end>:\w+)',
        r'\.catch Ljava/lang/Exception; \{(?P=try_main) \.\. (?P=try_main_end)\} (?P=catch_exception)',
        r'\.catchall \{(?P=try_main) \.\. (?P=try_main_end)\} (?P=catch_all)',
        r'(?P=finally_return)',
        rf'sget-object p0, (?P<latch>{owner}->[^\s:]+:{atom})',
        rf'invoke-virtual \{{p0, (?P=zero)\}}, {atom}->set\(Z\)V',
        r'return-void',
        r'(?P=log_exception)',
        r'(?P<try_log>:\w+)',
        r'const-string(?:/jumbo)? (?P<err_msg>v\d+), "refreshFromCloudAsync failed"',
        r'invoke-static \{(?P=tag), (?P=err_msg), p0\}, Landroid/util/Log;->e\(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;\)I',
        r'(?P<try_log_end>:\w+)',
        r'\.catchall \{(?P=try_log) \.\. (?P=try_log_end)\} (?P=catch_all)',
        r'goto(?:/16|/32)? (?P=finally_return)',
        r'(?P=finally_throw)',
        r'sget-object (?P=tag), (?P=latch)',
        rf'invoke-virtual \{{(?P=tag), (?P=zero)\}}, {atom}->set\(Z\)V',
        r'throw p0',
    ]
    match = re.fullmatch('\n'.join(pattern), '\n'.join(lines))
    require(match is not None,
            'Category refresh empty-map/finally control flow changed; review required')
    roles = ('tag', 'zero', 'value', 'check')
    require(len({match[name] for name in roles}) == len(roles) and
            match['err_msg'] not in (match['tag'], match['zero']),
            'Category refresh register roles unexpectedly alias')
    outer_labels = [value for key, value in match.groupdict().items()
                    if key != 'nonempty' and value.startswith(':')]
    require(len(set(outer_labels)) == len(outer_labels),
            'Category refresh control labels unexpectedly alias')
    nonempty_text = match['nonempty']
    nonempty_lines = nonempty_text.splitlines()
    require(not any(l.startswith('.') or re.match(r'(?:return|throw|[a-z-]*switch)\b', l)
                    for l in nonempty_lines),
            'Category refresh non-empty branch changed exception/exit structure')
    inner_defs = [l for l in nonempty_lines if l.startswith(':')]
    require(all(re.fullmatch(r':\w+', l) for l in inner_defs) and
            len(set(inner_defs)) == len(inner_defs) and
            not (set(inner_defs) & set(outer_labels)),
            'Category refresh non-empty labels alias outer flow')
    inner_refs = {ref for l in nonempty_lines if not l.startswith(':')
                  for ref in re.findall(r'(?<![\w$;]):\w+', re.sub(r'"(?:\\.|[^"\\])*"', '""', l))}
    require(inner_refs <= set(inner_defs),
            'Category refresh non-empty branch jumps outside its block')
    save_line = f'invoke-static {{p0, {match["value"]}}}, {save_m.identity}'
    seen_save = False
    protected = {'p0', match['tag'], match['zero']}
    for l in nonempty_lines:
        if l.startswith(':'):
            continue
        if l == save_line:
            seen_save = True
            continue
        if l.startswith(('invoke-', 'if-', 'goto', 'return', 'iput', 'sput',
                         'aput', 'filled-new-array', 'monitor-', 'throw', 'nop')):
            continue
        op_reg = re.match(r'([\w/-]+)\s+([vp]\d+)\b', l)
        require(op_reg is not None, 'Unrecognized instruction in category refresh: ' + l)
        written = {op_reg[2]}
        if (op_reg[2].startswith('v') and
                ('wide' in op_reg[1] or re.search(r'(?:-long|-double)(?:/|$)', op_reg[1]))):
            written.add(f'v{int(op_reg[2][1:]) + 1}')
        require(not (written & protected),
                'Category refresh non-empty branch overwrites preserved lock/tag/context register')
        require(seen_save or match['value'] not in written,
                'Category refresh non-empty branch overwrites map before persistence')
    save_hits = list(re.finditer(
        rf'(?m)^invoke-static \{{p0, {re.escape(match["value"])}\}}, {save}\n'
        r'const/(?:4|16) (?P<null_reg>v\d+), 0x0\n'
        rf'sput-object (?P=null_reg), (?P<cache>{owner}->[^\s:]+:Ljava/util/Map;)$',
        nonempty_text))
    require(len(save_hits) == 1, 'Category refresh non-empty persistence/cache reset changed')
    tail_re = re.compile(
        rf'new-instance (?P<sb>v\d+), {builder}\n'
        rf'invoke-direct \{{(?P=sb)\}}, {builder}-><init>\(\)V\n'
        r'const-string(?:/jumbo)? (?P<msg>v\d+), "refreshFromCloudAsync: refreshed "\n'
        rf'invoke-virtual \{{(?P=sb), (?P=msg)\}}, {builder}->append\(Ljava/lang/String;\){builder}\n'
        rf'invoke-interface \{{{re.escape(match["value"])}\}}, Ljava/util/Map;->size\(\)I\n'
        r'move-result (?P<sz>v\d+)\n'
        rf'invoke-virtual \{{(?P=sb), (?P=sz)\}}, {builder}->append\(I\){builder}\n'
        r'const-string(?:/jumbo)? (?P<ent>v\d+), " entries"\n'
        rf'invoke-virtual \{{(?P=sb), (?P=ent)\}}, {builder}->append\(Ljava/lang/String;\){builder}\n'
        rf'invoke-virtual \{{(?P=sb)\}}, {builder}->toString\(\)Ljava/lang/String;\n'
        r'move-result-object (?P<out>v\d+)\n'
        rf'invoke-static \{{{re.escape(match["tag"])}, (?P=out)\}}, Landroid/util/Log;->i\(Ljava/lang/String;Ljava/lang/String;\)I\n'
        rf'invoke-static \{{p0\}}, {stamp}\Z'
    )
    require(tail_re.search(nonempty_text) is not None,
            'Category refresh non-empty summary/stamp tail changed')
    invokes = [re.search(r',\s*(L[^\s]+)$', l) for l in nonempty_lines if l.startswith('invoke-')]
    require(all(m is not None for m in invokes), 'Malformed invoke in category refresh')
    for inv in (m[1] for m in invokes):
        if inv in (save_m.identity, stamp_m.identity):
            continue
        if inv.startswith(('Ljava/lang/', 'Ljava/util/', 'Landroid/util/Log;->i(')):
            continue
        callee = tree.by_id.get(inv)
        require(callee is not None and callee.static,
                'Category refresh non-empty branch acquired unreviewed call: ' + inv)
        if callee.owner == refresh.owner:
            require(callee.params == CTX and callee.ret == 'Ljava/util/Set;' and
                    not any('getInstalled' in c or 'openConnection' in c for c in callee.calls),
                    'Category refresh owner helper changed contract: ' + inv)
        else:
            owner_methods = tree.by_owner.get(callee.owner, ())
            owner_calls = {c for m in owner_methods for c in m.calls}
            owner_strings = {s for m in owner_methods for s in m.strings}
            require(callee.params == CTX + STR * 2 and callee.ret == 'V' and
                    'ANTI.V2SioClient' in owner_strings and
                    not any('getInstalled' in c or 'openConnection' in c for c in owner_calls),
                    'Category refresh external helper changed contract: ' + inv)


def make_plan(tree):
    plan = Plan(tree)
    plan.witnesses = {}
    request = tree.one('category_v2_request', static=True, params=CTX+LIST+'I', ret=MAP,
        strings=('ANTI.V2CloudManager', 'apps', 'biz_id', 'rivacy_risk_check',
                 'https://flash.sec.miui.com/user/cat', 'fetchFromCategoryApi failed'),
        calls=('Ljava/util/HashMap;-><init>()V',))
    enumerate_apps = tree.one('category_v2_enumerate', owner=request.owner, static=True,
        params=CTX, ret=LIST, strings=('getInstalledPackages failed',),
        calls=('Landroid/content/pm/PackageManager;->getInstalledApplications(I)Ljava/util/List;',))
    batch = tree.one('category_v2_batch', owner=request.owner, static=True,
        params=CTX, ret=MAP, calls=(request.identity, enumerate_apps.identity))
    require(batch.calls == {request.identity, enumerate_apps.identity},
            'V2 batch has new behavior; manual review required')
    refresh = tree.one('category_v2_refresh_preserved', owner=request.owner,
        static=True, params=CTX, ret='V', calls=(batch.identity, MAP+'->isEmpty()Z'),
        strings=('refreshFromCloudAsync: cloud empty, keep last snapshot',),
        contains=('.catchall', 'Ljava/util/concurrent/atomic/AtomicBoolean;->set(Z)V'))
    _verify_refresh_contract(tree, refresh, batch)
    single = tree.one('category_v2_single_unknown_preserved', owner=request.owner,
        static=True, params=CTX+STR, ret='I', calls=(request.identity, MAP+'->get(Ljava/lang/Object;)Ljava/lang/Object;'),
        strings=('fetchSingleAppTag:',), contains=('const/4 v1, -0x1',))
    require(re.search(r'move-result-object v2\s+check-cast v2, Ljava/lang/Integer;\s+'
                      r'if-nez v2, :\w+\s+return v1', single.body),
            'Single-app empty category must return unknown before persistence')
    require({m.identity for m in tree.callers_of.get(request.identity, ())} ==
            {batch.identity, single.identity}, 'V2 category request has new callers')
    require({m.identity for m in tree.callers_of.get(enumerate_apps.identity, ())} ==
            {batch.identity}, 'Inventory enumeration has additional callers')
    require({m.identity for m in tree.callers_of.get(batch.identity, ())} ==
            {refresh.identity}, 'V2 category batch has new callers')

    # The thumbnail request helper shares HTTP with a separate risk checker
    # (when /user/ra is still present upstream) or stands alone alongside the
    # HTTP key field. Find its category field from the actual <clinit> path
    # construction and preserve this helper: its only category caller will be
    # stopped upstream.
    urls = tree.one('thumbnail_category_paths', name='<clinit>', params='', ret='V',
                    static=True, strings=('/user/cat',),
                    calls=('Lcom/miui/securitykey/ConfigManager;->getSecurityHttpKey()Ljava/lang/String;',))
    cat_section = urls.body.split('"/user/cat"', 1)[1]
    for stop_marker in ('"/user/ra"', 'Lcom/miui/securitykey/ConfigManager;->getSecurityHttpKey()Ljava/lang/String;'):
        if stop_marker in cat_section:
            cat_section = cat_section.split(stop_marker, 1)[0]
    fields = re.findall(r'sput-object\s+[vp]\d+,\s*('+re.escape(urls.owner)+r'->[^\s:]+:'+re.escape(STR)+r')', cat_section)
    require(len(fields) == 1, 'Category path field assignment changed')
    cat_call = tree.one('thumbnail_category_only_request', owner=urls.owner, static=True,
        params=STR, ret=STR, contains=(fields[0],))
    require(len(cat_call.calls) == 1, 'Category transport wrapper acquired side effects')
    transport_id = next(iter(cat_call.calls))
    transport = tree.by_id.get(transport_id)
    require(transport is not None and transport.owner == urls.owner and
            'Ljava/net/URL;->openConnection()Ljava/net/URLConnection;' in transport.calls,
            'Shared category HTTP transport contract changed')
    monthly = tree.one('thumbnail_category_monthly', static=True, params='Z'+CTX, ret='V',
        calls=(cat_call.identity, 'Landroid/text/TextUtils;->isEmpty(Ljava/lang/CharSequence;)Z'),
        strings=('loadPrivacyThumbnailBlurMonthly successd', 'ThumbnailBlurUtils',
                 'miui_recents_privacy_thumbnail_blur_close'))
    inventory_candidates = [m for m in tree.find(owner=monthly.owner, static=True,
                            params=CTX, ret=LIST) if m.identity in monthly.calls]
    require(len(inventory_candidates) == 1, 'Thumbnail inventory call is missing/ambiguous')
    inventory = inventory_candidates[0]
    require(any('Lcom/miui/permcenter/model/LocalAppInfoBean;' in c or
                c.endswith('('+CTX+')'+LIST) for c in inventory.calls),
            'Thumbnail inventory source contract changed')
    require({m.identity for m in tree.callers_of.get(cat_call.identity, ())} ==
            {monthly.identity}, 'Thumbnail category wrapper has new callers')
    require(not any(m.name == 'onCreate' for m in tree.by_owner.get(monthly.owner, ())),
            'Monthly owner unexpectedly became an Android lifecycle class')

    empty_map(plan, 'category_v2_batch_before_enumeration', batch)
    empty_map(plan, 'category_v2_request_and_single_fallback', request)
    preserve_local_invalidation(plan, refresh, batch)
    preserve_thumbnail_cache(plan, monthly)
    plan.notes.extend([
        'V2 batch returns an empty Map before enumerating installed apps; the dedicated request also returns an empty Map for its single-package fallback.',
        'Original async refresh keeps the previous snapshot on empty results and releases its AtomicBoolean; single-package lookup returns existing unknown=-1 before writing a new classification.',
        'Downloaded PeepProtectionV2 configuration import, assets/DB classification, original nonempty-result import and automatic reclassification remain. Invalidation publishes an assets-plus-DB snapshot before one guarded refresh instead of deleting the DB.',
        'Thumbnail refresh applies only its original cached JSON categories 1/6, honoring the original user opt-out list and alias mapping. No inventory, POST, upload-success time, fake category or blanket enable is introduced.',
        'Completely unknown apps remain unknown/other without cloud lookup; manual choices and existing rendering remain. Existing nonempty downloaded config imports retain their original replacement semantics, so this does not freeze all historical classifications.',
        'Four methods are changed; shared HTTP and /user/ra helpers are not redundantly patched. This is static fresh-process behavior, not a device/UI proof.',
    ])
    plan.witnesses = [v for k, v in sorted(plan.witnesses.items()) if k not in plan.targets]
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / '.privacy-security-app-category-state.json'
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding='utf-8'))
        require(state.get('version') == VERSION and state.get('package') == PACKAGE and
                state.get('profile') == PROFILE, 'Category patch state identity mismatch')
        saved = state.get('changes')
        require(isinstance(saved, list) and len(saved) == 4, 'Category patch state incomplete')
        seen = set()
        restored = []
        try:
            for item in saved:
                identity = item.get('identity')
                require(identity not in seen and identity in tree.by_id, 'Duplicate/missing category method')
                seen.add(identity)
                method = tree.by_id[identity]
                require(method.path.relative_to(decoded).as_posix() == item.get('file') and
                        method.text == item.get('after'), 'Category method altered after patch: '+identity)
                restored.append((method, method.text))
                tree.set_method_text(method, item['before'])
            plan = make_plan(tree)
            require(plan.changes == saved and plan.witnesses == state.get('witnesses') and
                    plan.notes == state.get('notes'), 'Category evidence no longer satisfies semantic plan')
            status = 'already-patched-verified'
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    else:
        plan = make_plan(tree)
        edits = {}
        for item in plan.changes:
            method = tree.by_id[item['identity']]
            edits.setdefault(method.path, []).append((method.start, method.end, item['after']))
        for path, replacements in edits.items():
            content = tree.files[path]
            for start, end, after in sorted(replacements, reverse=True):
                content = content[:start] + after + content[end:]
            path.write_text(content, encoding='utf-8', newline='\n')
            if not own_tree:
                tree.update_file(path, content)
        state_path.write_text(json.dumps({'version': VERSION, 'package': PACKAGE,
            'profile': PROFILE, 'changes': plan.changes, 'witnesses': plan.witnesses,
            'notes': plan.notes}, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        status = 'patched'
    files = sorted({item['file'] for item in plan.changes})
    dex = sorted({'classes.dex' if p.split('/')[0] == 'smali' else
                  p.split('/')[0][6:]+'.dex' for p in files})
    return {'profile': PROFILE, 'status': status, 'files': files, 'changed_entries': dex,
            'changes': [{k: v for k, v in c.items() if k not in ('before', 'after')}
                        for c in plan.changes], 'notes': plan.notes}
