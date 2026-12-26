"""XSOF local device-trust callback and unchanged privacy gates, with replay state.

Does not erase existing data, modify global AppOps/telephony/projection APIs, or
change APK signatures. All locators are validated before any file is written.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from patch_profiles import Tree, Plan, require, annotations, _manifest_package, _result
import xsof_local_success


PROFILE = 'xsof'
PACKAGE = 'com.miui.securitycenter'
VERSION = 2
STR = 'Ljava/lang/String;'
CTX = 'Landroid/content/Context;'
SERVICE = 'Landroid/app/Service;'
SQL = 'Landroid/database/sqlite/SQLiteDatabase;'
HELPER = 'Landroid/database/sqlite/SQLiteOpenHelper;'
CB = 'Lcom/xiaomi/security/xsof/IMiSafetyDetectCallback;'
SERVER = 'Lcom/xiaomi/security/xsof/IMiSafetyDetectServer;'
SAFETY = 'Lcom/xiaomi/security/xsof/MiSafetyDetectService;'
FRAUD = 'Lcom/xiaomi/security/xsof/frauddetection/service/MiFraudDetectionService;'
PROVIDER = 'Lcom/xiaomi/security/xsof/frauddetection/provider/FraudDetectionProvider;'
URI = 'Landroid/net/Uri;'
VALUES = 'Landroid/content/ContentValues;'
INSERT = SQL + '->insert(' + STR + STR + VALUES + ')J'
UPDATE = SQL + '->update(' + STR + VALUES + STR + '[' + STR + ')I'
DELETE = SQL + '->delete(' + STR + STR + '[' + STR + ')I'
EXEC = SQL + '->execSQL(' + STR + ')V'
OBTAIN = 'Landroid/os/Message;->obtain()Landroid/os/Message;'
SEND = 'Landroid/os/Handler;->sendMessage(Landroid/os/Message;)Z'
TABLES = {'airplane_mode', 'install_app', 'call_forwarding', 'screen_share',
          'screenshot', 'fraud_phone', 'fraud_url', 'voip_record'}


def parameter_types(params):
    types = re.findall(r'\[*L[^;]+;|\[*[ZBSCIJFD]', params)
    require(''.join(types) == params, 'Invalid descriptor')
    return types


def callback_register(method):
    types = parameter_types(method.params)
    require(types and types[-1] == CB and not method.static, 'Callback must be last argument')
    return 'p' + str(1 + sum(2 if t in ('J', 'D') else 1 for t in types[:-1]))


def make_plan(tree):
    plan = Plan(tree)
    tx_sigs = xsof_local_success.server_transactions(tree)
    require(len(tree.find(owner=CB)) == 1, 'Unexpected IMiSafetyDetectCallback method set')
    callback = tree.one('xsof_callback_contract', owner=CB, params=STR+'I', ret='V')
    require('abstract' in callback.head.split(), 'Unexpected callback contract')
    helper = tree.one('xsof_safe_callback', superclass=SERVER[:-1]+'$Stub;',
                      params=CB+STR+'I', ret='V', static=False,
                      calls=(callback.identity,), contains=('.catch Ljava/lang/Exception;',))
    require('private' in helper.head.split() and re.search(r'if-(?:eqz|nez) p1,', helper.body),
            'Callback helper must safely handle null and dead callbacks')
    require(helper.calls == {callback.identity}, 'Callback helper has additional side effects')

    # 1013 is the existing unavailable-service result, not an invented success.
    trust_bind = tree.one('xsof_trust_owner', strings=('bindMiTrustService!',
                          'com.xiaomi.trustservice.IMiTrustService'), params='', ret='V')
    witness = tree.one('xsof_unavailable_witness', owner=trust_bind.owner, ret='V',
                       contains=('0x3f5',), static=False)
    require(len(parameter_types(witness.params)) == 1, 'Unavailable witness task signature changed')
    task = witness.params
    task_finish = tree.one('xsof_task_callback', owner=task, params=STR+'I', ret='V',
                           calls=(callback.identity,))
    require(task_finish.identity in witness.calls, 'Unavailable result no longer completes a task')
    checks = [tree.by_id[c] for c in witness.calls if c in tree.by_id
              and tree.by_id[c].owner == trust_bind.owner and tree.by_id[c].params == ''
              and tree.by_id[c].ret == 'Z']
    require(len(checks) == 1, 'Unavailable service predicate changed')
    resolve_calls = [tree.by_id[c] for c in checks[0].calls if c in tree.by_id
                     and 'Landroid/content/pm/PackageManager;->queryIntentServices(Landroid/content/Intent;I)Ljava/util/List;'
                     in tree.by_id[c].calls]
    require(len(resolve_calls) == 1, 'Unavailable witness must check installed TrustService')

    api_specs = [
        ('risk_app', STR+CB, 2), ('fraud_detection_current', STR+STR+CB, 4),
        ('simulated_touch', STR+'J'+CB, 3), ('fraud_detection_duration', STR+STR+'[I[I'+CB, 6),
        ('device_trust', STR+STR+'I'+CB, 1), ('fraud_detection_score', STR+STR+CB, 7),
        ('fraud_detection_past', STR+STR+'[I'+CB, 5),
    ]
    apis = []
    for marker, params, tx_code in api_specs:
        tx_name = tx_sigs[tx_code].split('(', 1)[0]
        method = tree.one('xsof_api_'+marker, owner=helper.owner, name=tx_name,
                          strings=('xsof_'+marker,), params=params, ret='V',
                          static=False, calls=(helper.identity,))
        require(method.signature == tx_sigs[tx_code] and 'public' in method.head.split(),
                'Expected public Binder API matching Stub.onTransact')
        apis.append(method)
        code = (f'.method {method.head}\n    .locals 2\n\n{annotations(method.body)}'
                f'    const/4 v0, 0x0\n\n    const/16 v1, 0x3f5\n\n'
                f'    invoke-direct {{p0, {callback_register(method)}, v0, v1}}, {helper.identity}\n\n'
                '    return-void\n.end method')
        action = 'callback-unavailable-1013'
        if marker == 'device_trust':
            code = xsof_local_success.replacement(tree, method, helper)
            action = 'callback-local-empty-success-0'
        plan.add('xsof_api_'+marker, method, code, action)
    declared = tree.find(owner=SERVER)
    require({m.signature for m in declared} == {m.signature for m in apis},
            'XSOF Binder API set changed; refuse incomplete coverage')
    public_impl = [m for m in tree.find(owner=helper.owner) if 'public' in m.head.split()
                   and m.name != '<init>']
    require({m.identity for m in public_impl} == {m.identity for m in apis},
            'Unexpected public XSOF implementation method')

    safety_create = tree.one('xsof_safety_create', owner=SAFETY, name='onCreate', params='', ret='V',
                             superclass=SERVICE, strings=('MiSafetyDetectService',),
                             calls=(trust_bind.owner+'-><init>('+CTX+')V',))
    safety_destroy = tree.one('xsof_safety_destroy', owner=SAFETY, name='onDestroy', params='', ret='V',
                              superclass=SERVICE,
                              calls=('Landroid/os/HandlerThread;->quitSafely()Z',))
    auth = tree.one('xsof_authentication', owner=SAFETY, params=STR*3, ret='I',
                    strings=('Authentication failed, [',))
    require(any(c.endswith('('+CTX+STR*3+')I') for c in auth.calls), 'Authentication path changed')
    # onBind remains a live Binder endpoint so every client can receive failure.
    bind = tree.one('xsof_bind_preserved', owner=SAFETY, name='onBind',
                    params='Landroid/content/Intent;', ret='Landroid/os/IBinder;')
    require(helper.owner+'-><init>('+SAFETY+')V' in bind.calls, 'Binder construction changed')

    fraud_create = tree.one('xsof_fraud_create', owner=FRAUD, name='onCreate', params='', ret='V',
                            superclass=SERVICE)
    fraud_destroy = tree.one('xsof_fraud_destroy', owner=FRAUD, name='onDestroy', params='', ret='V',
                             superclass=SERVICE, calls=('Landroid/os/HandlerThread;->quitSafely()Z',))
    for marker in ('miui.intent.TAKE_SCREENSHOT', 'android.intent.action.SIM_STATE_CHANGED',
                   'android.intent.action.PHONE_STATE', 'android.intent.action.AIRPLANE_MODE',
                   'action_update_sc_network_allow', 'MIUI:10042', 'fraud_detection_handler_thread'):
        registration = tree.one('xsof_registration_'+marker, owner=FRAUD, strings=(marker,),
                                params='', ret='V', static=False)
        require(registration.identity in fraud_create.calls, 'Collector no longer starts in reviewed lifecycle')
    for name, method in [('safety_create', safety_create), ('safety_destroy', safety_destroy),
                         ('fraud_create', fraud_create), ('fraud_destroy', fraud_destroy)]:
        plan.stub('xsof_'+name, method, super_call='invoke-super {p0}, '+SERVICE+'->'+method.name+'()V')
    call_forward = tree.one('xsof_call_forward_collection', owner=FRAUD, params=CTX, ret='V',
                             strings=('checkCallForwarding return, case cta is fail', 'getCallForwarding'))
    require(call_forward.identity in fraud_create.calls, 'Call-forward collector relationship changed')
    plan.stub('xsof_call_forward_collection', call_forward)

    provider_map = tree.one('xsof_provider_routes', owner=PROVIDER, name='<clinit>',
                            strings=('com.xiaomi.security.xsof.FraudDetectionProvider',
                                     'install_app', 'call_forwarding', 'fraud_url'))
    require(provider_map.static, 'Provider route initializer changed')
    provider_insert = tree.one('xsof_provider_insert', owner=PROVIDER, name='insert',
                               params=URI+VALUES, ret=URI, strings=('FraudDetectionProvider',),
                               calls=('Landroid/content/UriMatcher;->match('+URI+')I',))
    plan.stub('xsof_provider_insert', provider_insert, 'null')
    provider_methods = tree.find(owner=PROVIDER)
    require(not any(m.name in ('bulkInsert', 'applyBatch', 'call') for m in provider_methods),
            'New Provider entry point requires review')
    for name, params, ret in [('query', URI+'['+STR+STR+'['+STR+STR, 'Landroid/database/Cursor;'),
                              ('update', URI+VALUES+STR+'['+STR, 'I'),
                              ('delete', URI+STR+'['+STR, 'I')]:
        method = tree.one('xsof_provider_existing_empty_'+name, owner=PROVIDER, name=name, params=params, ret=ret)
        require(all(c.endswith('('+ 'Ljava/lang/Object;'+STR+')V') for c in method.calls)
                and not re.search(r'\b(?:new-instance|iget|sget|iput|sput)', method.body),
                'Provider '+name+' no longer has an empty implementation')

    db_anchor = tree.one('xsof_event_database', name='<clinit>', strings=('fraud_detection_data.db',),
                         superclass=HELPER)
    db = db_anchor.owner
    db_methods = tree.find(owner=db)
    db_create = tree.one('xsof_database_schema', owner=db, name='onCreate', params=SQL, ret='V', calls=(EXEC,))
    schemas = [s for s in db_create.strings if s.startswith('CREATE TABLE ')]
    require(len(schemas) == 8 and {s.split('(')[0].split()[-1] for s in schemas} == TABLES,
            'Event database schema changed')
    insert_methods = []
    for table in sorted(TABLES):
        method = tree.one('xsof_insert_'+table, owner=db, strings=(table,), calls=(INSERT,), ret='V', static=False)
        types = parameter_types(method.params)
        require(len(types) == 1 and types[0].startswith('L'), 'Event insert model signature changed')
        insert_methods.append(method)
        plan.stub('xsof_insert_'+table, method)
    updates = []
    for table, marker in [('screen_share', 'updateScreenShareWhenFinishedInHandlerThread:'),
                           ('fraud_phone', 'updateSimCardFraudStateWhenFinishedInHandlerThread:'),
                           ('voip_record', 'updateVoipRecordWhenFinishedInHandlerThread:')]:
        method = tree.one('xsof_update_'+table, owner=db, strings=(table, marker), calls=(UPDATE,), ret='V', static=False)
        updates.append(method)
        plan.stub('xsof_update_'+table, method)
    cleanup = tree.one('xsof_preserve_old_records', owner=db, params=STR+STR, ret='V',
                       strings=('removeOldInfos ',), calls=(DELETE,), static=False)
    plan.stub('xsof_preserve_old_records', cleanup)
    reviewed_writes = {m.identity for m in insert_methods+updates+[cleanup, db_create]}
    write_pattern = re.compile(r'->(?:insert\w*|replace\w*|update\w*|delete|execSQL|compileStatement)\(')
    actual_writes = {m.identity for m in db_methods
                     if any(c.startswith(SQL) and write_pattern.search(c) for c in m.calls)}
    require(actual_writes == reviewed_writes, 'Unreviewed event database write path')
    # Detect direct callers bypassing both Provider and the queue in this APK.
    sql_write_methods = {m.identity: m for c, ms in tree.callers_of.items()
                         if c.startswith(SQL) and write_pattern.search(c) for m in ms}.values()
    db_prefix = db + '->'
    for method in sql_write_methods:
        if method.owner == db:
            continue
        db_reference = any(c.startswith(db_prefix) for c in method.calls) or any(t in method.strings for t in TABLES)
        require(not db_reference,
                'External direct event DB mutation requires review: '+method.identity)

    write_codes = {101, 201, 202, 301, 401, 501, 601, 701, 702, 801, 802, 901}
    read_codes = {102, 203, 302, 402, 502, 602, 703, 803}
    queues = tree.find(owner=db, ret='V', static=False, calls=(OBTAIN, SEND))
    seen_codes = set()
    for method in queues:
        match = re.findall(r'const(?:/4|/16)?\s+([vp]\d+),\s*(0x[0-9a-f]+)\s+'
                           r'iput\s+\1,\s*[vp]\d+,\s*Landroid/os/Message;->what:I', method.body)
        require(len(match) == 1, 'Cannot identify event queue operation: '+method.identity)
        code = int(match[0][1], 16)
        require(code not in seen_codes and code in write_codes|read_codes, 'New/duplicate database queue code')
        seen_codes.add(code)
        if code in write_codes:
            require('public' in method.head.split() and 'Landroid/os/Message;->obj:Ljava/lang/Object;' in method.body,
                    'Event submission shape changed')
            plan.stub('xsof_stop_event_enqueue_'+str(code), method)
    require(seen_codes == write_codes|read_codes, 'Event database queue coverage changed')

    network_record = tree.one('xsof_network_timestamp', params=CTX, ret='V', static=False,
                              strings=('xsof_network_detector', 'off_time', 'recordEvent'),
                              calls=('Landroid/content/SharedPreferences$Editor;->putLong('+STR+'J)Landroid/content/SharedPreferences$Editor;',))
    plan.stub('xsof_network_timestamp', network_record)
    network_register = tree.one('xsof_network_register', owner=network_record.owner, params=CTX, ret='V',
                                strings=('android.net.conn.CONNECTIVITY_CHANGE',),
                                calls=(CTX+'->registerReceiver(Landroid/content/BroadcastReceiver;Landroid/content/IntentFilter;)Landroid/content/Intent;',))
    require(network_register.identity in fraud_create.calls, 'XSOF network observer lifecycle changed')
    network_unregister = tree.one('xsof_network_unregister', owner=network_record.owner, params=CTX, ret='V',
                                  calls=(CTX+'->unregisterReceiver(Landroid/content/BroadcastReceiver;)V',))
    plan.stub('xsof_network_register', network_register)
    plan.stub('xsof_network_unregister', network_unregister)
    cf_state = tree.one('xsof_call_forward_state', params=CTX+'I', ret='V', static=False,
                        strings=('xsof_cf_enable', 'setSimCardCallForwardStatus status = '),
                        calls=('Landroid/provider/Settings$Secure;->putInt(Landroid/content/ContentResolver;'+STR+'I)Z',))
    plan.stub('xsof_call_forward_state', cf_state)

    plan.notes.extend([
        'Only device_trust completes through the existing safe callback with empty-string result / 0 after the original local declaration-permission, request-shape and caller-package checks; the other six Binder APIs keep null / 1013. Device_trust entry telemetry is removed, and the validated success branch returns before Handler dispatch, task construction, cloud application authorization, queuing or TrustService invocation. This is the user-requested Hunter callback success, not a signed environment-status payload; permission denial retains 1017, malformed/mismatched request retains 1006, and null/dead callback handling stays in the original helper.',
        'Both service lifecycle pairs retain only their Android Service superclass call; onBind remains available. This profile is intended for a fresh process after APK replacement/reboot, not hot patching an already running service.',
        'XSOF Provider insert returns null; its existing empty query/update/delete remain unchanged. Inherited bulkInsert/applyBatch dispatch through the disabled insert/update/delete.',
        'Eight event insert sinks, three update sinks, twelve write queue APIs and old-record pruning are disabled. Existing tables, read APIs and existing data are retained.',
        'Only XSOF-specific listener registration, network-off timestamp and call-forward status recording are stopped. Global AppOps, ordinary screenshot/sharing/calls/install, emergency assistance and NFC implementations are not edited.',
    ])
    roles = xsof_local_success.validate(tree)
    plan.witnesses = [{'class': method.owner, 'signature': method.signature, 'exact': method.text}
                      for role, method in sorted(roles.items()) if role != 'entry']
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, 'Wrong package for XSOF stage')
    state_file = decoded / '.privacy-xsof-state.json'
    require(not state_file.is_symlink(), 'XSOF state cannot be a symlink')
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if state_file.exists():
        from fresh_evidence import _remap_state, _generic_replay
        state = json.loads(state_file.read_text(encoding='utf-8'))
        require(isinstance(state, dict) and state.get('version') == VERSION
                and state.get('package') == PACKAGE and state.get('profile') == PROFILE,
                'XSOF state identity mismatch; v1 must be rebuilt from the reviewed original')
        require(set(state) == {'version', 'profile', 'package', 'changes', 'witnesses', 'notes'},
                'Unexpected XSOF state fields')
        require(isinstance(state.get('changes'), list) and len(state['changes']) == 41
                and all(isinstance(item, dict) and set(item) == {'rule', 'identity', 'file', 'action', 'before', 'after'}
                        and all(isinstance(value, str) for value in item.values()) for item in state['changes']),
                'Invalid XSOF changes')
        require(isinstance(state.get('witnesses'), list) and state['witnesses']
                and all(isinstance(item, dict) and set(item) == {'class', 'signature', 'exact'}
                        and all(isinstance(value, str) for value in item.values()) for item in state['witnesses']),
                'Invalid XSOF witnesses')
        require(isinstance(state.get('notes'), list) and all(isinstance(item, str) for item in state['notes']),
                'Invalid XSOF notes')
        return _generic_replay(tree, sys.modules[__name__], 'make_plan', _remap_state(state, tree))
    plan = make_plan(tree)
    require(len(plan.changes) == 41, 'Incomplete XSOF profile')
    edits = {}
    for item in plan.changes:
        method = tree.by_id[item['identity']]
        require(not method.path.is_symlink(), 'XSOF target cannot be a symlink')
        edits.setdefault(method.path, []).append((method.start, method.end, item['after']))
    for path, replacements in edits.items():
        content = tree.files[path]
        for start, end, replacement in sorted(replacements, reverse=True):
            content = content[:start] + replacement + content[end:]
        path.write_text(content, encoding='utf-8', newline='\n')
        if not own_tree:
            tree.update_file(path, content)
    state = {'version': VERSION, 'profile': PROFILE, 'package': PACKAGE,
             'changes': plan.changes, 'witnesses': plan.witnesses, 'notes': plan.notes}
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return _result(PROFILE, plan.changes, plan.notes, 'patched')
