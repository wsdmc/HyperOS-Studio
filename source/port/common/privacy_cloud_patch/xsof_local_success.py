"""Reviewed local XSOF callback; no environment assertion or signer is created.

The empty body / code 0 contract intentionally matches the reference risk-data
fallback and the user-supplied Hunter callback acceptance, not a signed Trust
status schema. The local replacement preserves the stock declaration-permission,
request-shape and caller-package gates, then returns before cloud authorization,
event recording, task queues or TrustService invocation.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import require, annotations
from fresh_evidence import canonical

VERSION = 2
PROFILE = 'xsof-local-callback-success'
CONTRACT = Path(__file__).with_name('xsof_local_success_reviewed_contract.json')
STR = 'Ljava/lang/String;'
OBJ = 'Ljava/lang/Object;'
CB = 'Lcom/xiaomi/security/xsof/IMiSafetyDetectCallback;'
SERVER = 'Lcom/xiaomi/security/xsof/IMiSafetyDetectServer;'
SAFETY = 'Lcom/xiaomi/security/xsof/MiSafetyDetectService;'
REFERENCE = re.compile(r'L[^;\s]+;(?:->[^\s,{}()]+\([^\s]*?\)[\[A-Za-z][^\s,{}]*|->[^\s,:{}]+:[^\s,{}]+)?')
_ALLOWED_PARCEL_CALLS = frozenset((
    'Landroid/os/Parcel;->readString()Ljava/lang/String;',
    'Landroid/os/Parcel;->readInt()I',
    'Landroid/os/Parcel;->readLong()J',
    'Landroid/os/Parcel;->createIntArray()[I',
    'Landroid/os/Parcel;->readStrongBinder()Landroid/os/IBinder;',
    CB[:-1] + '$Stub;->asInterface(Landroid/os/IBinder;)' + CB,
))


def one(items, label):
    require(len(items) == 1, label + ': expected exactly one reviewed relation')
    return items[0]


def server_transactions(tree):
    """Resolve IMiSafetyDetectServer signatures by AIDL Stub.onTransact codes 1..7."""
    stub_cls = SERVER[:-1] + '$Stub;'
    on_tx = tree.one('xsof_stub_on_transact', owner=stub_cls, name='onTransact',
                     params='ILandroid/os/Parcel;Landroid/os/Parcel;I', ret='Z', static=False)
    require('com.xiaomi.security.xsof.IMiSafetyDetectServer' in on_tx.strings
            and '0x5f4e5446' in on_tx.body,
            'IMiSafetyDetectServer$Stub.onTransact interface descriptor guard changed')
    lines = canonical(on_tx.text)
    switch_insns = [m[1] for line in lines if (m := re.fullmatch(r'packed-switch p1, (:label_\d+)', line))]
    table_label = one(switch_insns, 'Stub.onTransact packed-switch')
    table_idx = one([i for i, line in enumerate(lines) if line == table_label], 'Stub.onTransact switch table')
    require(table_idx + 1 < len(lines) and lines[table_idx + 1] == '.packed-switch 0x1',
            'Stub.onTransact switch base is no longer FIRST_CALL_TRANSACTION (1)')
    end_idx = one([i for i in range(table_idx + 2, len(lines)) if lines[i] == '.end packed-switch'],
                  'Stub.onTransact switch end')
    case_labels = lines[table_idx + 2:end_idx]
    require(len(case_labels) == 7 and all(re.fullmatch(r':label_\d+', lbl) for lbl in case_labels),
            'Stub.onTransact transaction count changed')
    call_re = re.compile(r'^invoke-interface(?:/range)? \{[^}]+\}, ' + re.escape(SERVER) + r'->([^\s]+)$')
    other_call_re = re.compile(r'^invoke-\S+ \{[^}]*\}, (\S+)$')
    tx_map = {}
    for code, case_lbl in enumerate(case_labels, 1):
        start = one([i for i, line in enumerate(lines[:table_idx]) if line == case_lbl],
                    f'Stub.onTransact case label {code}')
        stop = next((i for i in range(start + 1, table_idx)
                     if lines[i] == 'invoke-virtual {p3}, Landroid/os/Parcel;->writeNoException()V'), None)
        require(stop is not None, f'Stub.onTransact case {code} missing writeNoException')
        segment = lines[start + 1:stop]
        require(not any(line.startswith(('if-', 'goto', 'return', 'throw', 'packed-switch', 'sparse-switch', ':'))
                        for line in segment),
                f'Stub.onTransact case {code} has unexpected control flow')
        server_calls = []
        for line in segment:
            m_srv = call_re.fullmatch(line)
            if m_srv is not None:
                server_calls.append(m_srv[1])
                continue
            m_other = other_call_re.fullmatch(line)
            if m_other is not None:
                require(m_other[1] in _ALLOWED_PARCEL_CALLS,
                        f'Stub.onTransact case {code} acquired unreviewed call: {m_other[1]}')
        tx_map[code] = one(server_calls, f'Stub.onTransact transaction {code} target')
    declared = {m.signature for m in tree.find(owner=SERVER)}
    require(len(set(tx_map.values())) == 7 and set(tx_map.values()) == declared,
            'Stub.onTransact transaction set does not match IMiSafetyDetectServer')
    return tx_map


def locate(tree):
    tx_sigs = server_transactions(tree)
    cb_methods = tree.find(owner=CB)
    require(len(cb_methods) == 1, 'IMiSafetyDetectCallback method count changed')
    callback = tree.one('local_xsof_callback', owner=CB, params=STR+'I', ret='V')
    require('abstract' in callback.head.split(), 'Callback contract must remain abstract')
    helper = tree.one('local_xsof_safe_callback', superclass=SERVER[:-1]+'$Stub;',
                      params=CB+STR+'I', ret='V', static=False,
                      calls=(callback.identity,), contains=('.catch Ljava/lang/Exception;',))
    require('private' in helper.head.split(), 'Local callback helper must remain private')
    trust_name = tx_sigs[1].split('(', 1)[0]
    entry = tree.one('local_xsof_device_trust', owner=helper.owner, name=trust_name,
                     strings=('xsof_device_trust',), params=STR+STR+'I'+CB,
                     ret='V', static=False, calls=(helper.identity,))
    require(entry.signature == tx_sigs[1] and 'public' in entry.head.split(),
            'Device trust entry must remain public and bound to Stub transaction 1')
    local = [tree.by_id[identity] for identity in entry.calls if identity in tree.by_id]
    roles = {'entry': entry, 'safe_callback': helper, 'callback': callback}
    roles['caller_package_bridge'] = one([m for m in local if m.owner == SAFETY
                                         and m.params == SAFETY+'I' and m.ret == STR], 'caller package bridge')
    roles['permission_gate'] = one([m for m in local if m.owner == helper.owner
                                    and m.params == 'I'+STR and m.ret == 'Z'], 'permission gate')
    roles['request_parser'] = one([m for m in local if m.params == STR+'I'
                                  and m.ret.startswith('L')], 'request parser')
    roles['request_package'] = one([m for m in local if m.params == '' and m.ret == STR], 'request package')
    roles['entry_telemetry'] = one([m for m in local if m.params == STR*2 and m.ret == 'V'
                                   and 'xsof_app_auth' in tree.files[m.path]], 'entry telemetry')
    roles['entry_log'] = one([m for m in local if m.params == STR*2 and m.ret == 'V'
                             and m.identity != roles['entry_telemetry'].identity], 'entry log')
    roles['handler_bridge'] = one([m for m in local if m.owner == SAFETY and m.params == SAFETY
                                   and m.ret.startswith('L')], 'handler bridge')
    roles['nonce_setter'] = one([m for m in local if m.params == STR and m.ret == 'V'], 'nonce setter')
    roles['mode_setter'] = one([m for m in local if m.params == 'I' and m.ret == 'V'], 'mode setter')
    roles['task_constructor'] = one([m for m in local if m.name == '<init>'], 'task constructor')
    roles['queue_bridge'] = one([m for m in local if m.owner == SAFETY and m.ret == 'V'
                                 and m.params.startswith(SAFETY)], 'queue bridge')
    require({m.identity for m in local} == {m.identity for m in roles.values()
                                          if m.identity in entry.calls},
            'Device trust entry has an unknown APK-local callee')
    require(roles['request_parser'].ret == roles['request_package'].owner,
            'Request parser/package owner relationship changed')
    require(roles['nonce_setter'].owner == roles['mode_setter'].owner,
            'Nonce/mode request owner relationship changed')
    require(tree.classes[roles['nonce_setter'].owner][1] == roles['request_parser'].ret,
            'Device trust request subtype relationship changed')
    # Follow only the pure-local gates retained in the replacement, and the
    # request constructors selected by the parser. Unknown calls stay literal.
    bridge = roles['caller_package_bridge']
    roles['caller_package_resolver'] = one([tree.by_id[c] for c in bridge.calls if c in tree.by_id
                                           and tree.by_id[c].owner == SAFETY
                                           and tree.by_id[c].params == 'I' and tree.by_id[c].ret == STR],
                                          'caller package resolver')
    permission = roles['permission_gate']
    roles['permission_declaration_reader'] = one([tree.by_id[c] for c in permission.calls if c in tree.by_id
                                                and tree.by_id[c].params == 'Landroid/content/Context;'+STR*2
                                                and tree.by_id[c].ret == 'Z'], 'permission declaration reader')
    parser = roles['request_parser']
    constructors = [tree.by_id[c] for c in parser.calls if c in tree.by_id and tree.by_id[c].name == '<init>']
    require(len(constructors) == 7, 'Request parser constructor set changed')
    # Ordered by their literal invocation position, rather than obfuscated name.
    constructors.sort(key=lambda m: parser.text.index(m.identity))
    for index, ctor in enumerate(constructors):
        roles['request_constructor_' + str(index)] = ctor
    base_ctor = tree.one('local_xsof_request_base_constructor', owner=parser.ret,
                         name='<init>', params=STR*3, ret='V')
    roles['request_base_constructor'] = base_ctor
    impl_ctor = tree.one('local_xsof_impl_constructor', owner=helper.owner,
                         name='<init>', params=SAFETY, ret='V', static=False)
    roles['impl_constructor'] = impl_ctor
    # The live Binder instance must read the outer Service field initialized by
    # its own constructor. Same-type fields are not evidence of the same role.
    def service_fields(method, opcode):
        pattern = (r'^' + opcode + r' [vp]\d+, [vp]\d+, (' + re.escape(helper.owner)
                   + r'->[^\s:]+:' + re.escape(SAFETY) + r')$')
        return {match[1] for line in canonical(method.text)
                if (match := re.fullmatch(pattern, line))}
    initialized = one(list(service_fields(impl_ctor, 'iput-object')), 'initialized outer-service field')
    require(f'iput-object p1, p0, {initialized}' in canonical(impl_ctor.text),
            'Binder constructor must initialize the Service field from its Service parameter')
    require(service_fields(entry, 'iget-object') == {initialized}
            and service_fields(permission, 'iget-object') == {initialized},
            'Binder entry/permission gate must read the constructor-initialized Service field')
    roles['binder_stub_constructor'] = tree.one('local_xsof_binder_stub_constructor',
        owner=helper.super, name='<init>', params='', ret='V', static=False)
    roles['service_constructor'] = tree.one('local_xsof_service_constructor',
        owner=SAFETY, name='<init>', params='', ret='V', static=False)
    roles['service_bind'] = tree.one('local_xsof_service_bind', owner=SAFETY,
        name='onBind', params='Landroid/content/Intent;', ret='Landroid/os/IBinder;', static=False)

    # Permission denial still executes the original debug logger. Close its
    # small property-read chain, including class initialization and reflection.
    flag_fields = [match[1] for line in canonical(roles['entry_log'].text)
                   if (match := re.fullmatch(r'sget-boolean [vp]\d+, (L[^;]+;->[^:]+:Z)', line))]
    flag_owner = one(flag_fields, 'debug flag field').split('->', 1)[0]
    roles['debug_flag_initializer'] = tree.one('local_xsof_debug_flag_initializer',
        owner=flag_owner, name='<clinit>', params='', ret='V', static=True)
    roles['property_boolean_reader'] = one([tree.by_id[c] for c in roles['debug_flag_initializer'].calls
        if c in tree.by_id and tree.by_id[c].params == STR+'Z' and tree.by_id[c].ret == 'Z'],
        'debug property boolean reader')
    property_owner = roles['property_boolean_reader'].owner
    roles['property_initializer'] = tree.one('local_xsof_property_initializer',
        owner=property_owner, name='<clinit>', params='', ret='V', static=True)
    roles['property_string_reader'] = one([tree.by_id[c] for c in roles['property_initializer'].calls
        if c in tree.by_id and tree.by_id[c].params == STR*2 and tree.by_id[c].ret == STR],
        'property string reader')
    roles['property_reflection'] = one([tree.by_id[c] for c in roles['property_boolean_reader'].calls
        if c in tree.by_id], 'property reflection helper')

    # Type 10 constructs this exact request class. Its virtual package getter
    # must resolve to the reviewed base implementation, never a new override.
    getter = roles['request_package']
    request_class = roles['nonce_setter'].owner
    require(request_class + '-><init>('+STR*3+')V' in parser.calls,
            'Parser no longer directly constructs the device-trust request type')
    require(dispatch_target(tree, request_class, getter.signature) == getter.identity,
            'Device-trust request package getter has an unreviewed virtual override')
    require(dispatch_target(tree, SAFETY, 'getApplicationContext()Landroid/content/Context;') is None,
            'Service has an unreviewed getApplicationContext override')
    require(dispatch_target(tree, helper.owner,
        'attachInterface(Landroid/os/IInterface;Ljava/lang/String;)V') is None,
        'Binder has an unreviewed attachInterface override')

    # Initializer presence is itself behavior. Existing initializer methods
    # become witnesses, while a new initializer adds a role and fails the fixed
    # contract. Keep absent initializers explicit in the contract below.
    for owner in sorted(initialization_classes(tree, roles)):
        initializers = tree.find(owner=owner, name='<clinit>', params='', ret='V', static=True)
        require(len(initializers) <= 1, 'Multiple class initializers')
        if initializers and initializers[0].identity not in {m.identity for m in roles.values()}:
            roles['class_initializer_' + owner] = initializers[0]
    # Device trust is itself the parent of four fraud request classes. The
    # complete fixed constructor bodies establish their field-only behavior.
    return roles


def dispatch_target(tree, owner, signature):
    """Resolve the known APK-local receiver hierarchy; framework end is literal."""
    seen = set()
    while owner in tree.classes:
        require(owner not in seen, 'Cyclic class hierarchy')
        seen.add(owner)
        method = tree.by_id.get(owner+'->'+signature)
        if method is not None:
            require(not method.static and 'private' not in method.head.split(),
                    'Virtual receiver signature has incompatible access')
            return method.identity
        owner = tree.classes[owner][1]
    return None


def initialization_classes(tree, roles):
    retained_roles = ('entry', 'safe_callback', 'caller_package_bridge', 'caller_package_resolver',
                     'permission_gate', 'permission_declaration_reader', 'entry_log',
                     'request_parser', 'request_package', 'request_base_constructor', 'nonce_setter',
                     'impl_constructor', 'binder_stub_constructor', 'service_constructor', 'service_bind',
                     'debug_flag_initializer', 'property_boolean_reader', 'property_initializer',
                     'property_string_reader', 'property_reflection')
    classes = set()
    for role in retained_roles:
        owner = roles[role].owner
        require(owner in tree.classes, 'Retained local class missing: '+role)
        seen = set()
        while owner in tree.classes:
            require(owner not in seen, 'Cyclic initializer class hierarchy')
            seen.add(owner)
            classes.add(owner)
            owner = tree.classes[owner][1]
    return classes


def outside_literals(value, fn):
    pieces = re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', value)
    return ''.join(fn(piece) if index % 2 == 0 else piece for index, piece in enumerate(pieces))


def _prove_supporting_symbols(tree, roles):
    """Prove intermediate fraud-request base, Kotlin null-guard, and queue target."""
    fraud_base = roles['request_constructor_0'].super
    require({roles[f'request_constructor_{i}'].super for i in range(4)} == {fraud_base},
            'Fraud request constructors no longer share intermediate base')
    require(tree.classes.get(fraud_base, (None, None))[1] == roles['mode_setter'].owner,
            'Fraud request base no longer extends device-trust request')
    require(tree.by_id.get(fraud_base + '-><clinit>()V') is None,
            'Fraud request base acquired class initializer')
    fraud_base_ctor = tree.one('local_xsof_fraud_request_base_ctor', owner=fraud_base,
                               name='<init>', params=STR*3, ret='V')

    intrinsics_check = one([tree.by_id[c] for c in fraud_base_ctor.calls if c in tree.by_id
                            and tree.by_id[c].static and tree.by_id[c].params == OBJ + STR
                            and tree.by_id[c].ret == 'V'], 'request null-parameter guard')
    check_lines = canonical(intrinsics_check.text)
    require(len(check_lines) == 7
            and check_lines[:3] == [f'.method public static {intrinsics_check.signature}',
                                    '.locals 0', 'if-nez p0, :label_4']
            and check_lines[4:] == [':label_4', 'return-void', '.end method'],
            'Null-parameter guard structure changed')
    throw_match = re.fullmatch(
        r'invoke-static \{p1\}, (' + re.escape(intrinsics_check.owner) + r'->[^\s(]+\(Ljava/lang/String;\)V)',
        check_lines[3],
    )
    require(throw_match is not None and throw_match[1] in tree.by_id,
            'Null-parameter guard throw helper missing')
    throw_helper = tree.by_id[throw_match[1]]
    require(throw_helper.static and 'throw ' in throw_helper.body
            and any('NullPointerException' in c for c in throw_helper.calls),
            'Null-parameter throw helper no longer throws NullPointerException')
    require(tree.by_id.get(intrinsics_check.owner + '-><clinit>()V') is None,
            'Null-parameter guard owner acquired class initializer')

    queue_target = one([tree.by_id[c] for c in roles['queue_bridge'].calls if c in tree.by_id],
                       'queue bridge target')
    require(queue_target.owner == SAFETY and not queue_target.static
            and 'private' in queue_target.head.split()
            and queue_target.params == roles['task_constructor'].owner and queue_target.ret == 'V',
            'Queue bridge target contract changed')
    return fraud_base, fraud_base_ctor, intrinsics_check, queue_target


def contract(tree, roles):
    """Only proved role members/owners/fields may normalize; unknown references stay exact."""
    fraud_base, fraud_base_ctor, intrinsics_check, queue_target = _prove_supporting_symbols(tree, roles)

    owners = {}
    for role, m in sorted(roles.items()):
        if not role.startswith('class_initializer_'):
            owners.setdefault(m.owner, 'Lreviewed/' + role + ';')
    for role, m in sorted(roles.items()):
        if role.startswith('class_initializer_'):
            require(m.owner in owners, 'Class initializer owner outside reviewed roles: ' + m.owner)
    require(fraud_base not in owners and intrinsics_check.owner not in owners,
            'Supporting XSOF role owner collision')
    owners[fraud_base] = 'Lreviewed/fraud_request_base;'
    owners[intrinsics_check.owner] = 'Lreviewed/kotlin_intrinsics;'

    # Related return types are normalized deterministically in sorted descriptor order.
    types = {m.ret for m in roles.values() if m.ret.startswith('L')}
    rel_idx = 0
    for descriptor in sorted(types):
        if descriptor != STR and descriptor not in owners:
            owners[descriptor] = f'Lreviewed/related_{rel_idx};'
            rel_idx += 1

    def role_key(role, m):
        if role.startswith('class_initializer_'):
            return 'class_initializer_' + owners[m.owner]
        return role

    all_methods = sorted([(role_key(role, m), m) for role, m in roles.items()]
                         + [('fraud_request_base_constructor', fraud_base_ctor)],
                         key=lambda pair: pair[0])

    members = {m.identity: 'method_' + rkey for rkey, m in all_methods if m.name != '<init>'}
    members[intrinsics_check.identity] = 'method_check_not_null_parameter'
    members[queue_target.identity] = 'method_queue_target'
    ctors = {m.identity for _, m in all_methods if m.name == '<init>'}

    def type_names(text):
        return re.sub(r'L[^;\s]+;', lambda match: owners.get(match[0], match[0]), text)

    # Assign deterministic per-owner canonical field names in first-reference order
    # across the sorted role bodies so R8 field renamings normalize without hiding
    # field aliasing, cross-method sharing, type, or access-modifier changes.
    field_map = {}
    field_order = []
    per_owner_counts = {}
    for _, m in all_methods:
        for line in canonical(m.text):
            for piece_idx, piece in enumerate(re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', line)):
                if piece_idx % 2 == 1:
                    continue
                for match in REFERENCE.finditer(piece):
                    token = match[0]
                    if '->' in token and '(' not in token:
                        f_owner, f_sig = token.split('->', 1)
                        if f_owner in owners and token not in field_map:
                            _, f_type = f_sig.split(':', 1)
                            norm_owner = owners[f_owner]
                            idx = per_owner_counts.get(norm_owner, 0)
                            per_owner_counts[norm_owner] = idx + 1
                            field_map[token] = f'{norm_owner}->field_{idx}:{type_names(f_type)}'
                            field_order.append(token)

    def normalize(text):
        def replace(match):
            token = match[0]
            if '->' not in token:
                return owners.get(token, token)
            owner, signature = token.split('->', 1)
            if token in members:
                return owners[owner] + '->' + members[token] + type_names(signature[signature.index('('):])
            if token in field_map:
                return field_map[token]
            if token in ctors:
                return owners[owner] + '->' + type_names(signature)
            return token
        return REFERENCE.sub(replace, text)

    result = {'methods': {}, 'fields': {}, 'initializers': {}}
    for rkey, m in all_methods:
        lines = canonical(m.text)
        if m.identity in members:
            lines[0] = re.sub(r'[^\s(]+(?=\()', members[m.identity], lines[0], count=1)
        result['methods'][rkey] = {'owner': owners.get(m.owner, m.owner),
                                   'super': owners.get(m.super, m.super),
                                   'code': '\n'.join(outside_literals(line, normalize) for line in lines)}
    for token in field_order:
        f_owner, f_sig = token.split('->', 1)
        path = tree.classes[f_owner][0]
        declaration = one([line.strip() for line in tree.files[path].splitlines()
                           if line.startswith('.field ') and line.split(' = ')[0].split()[-1] == f_sig],
                          'reviewed field declaration')
        norm_token = field_map[token]
        norm_sig = norm_token.split('->', 1)[1]
        parts = declaration.split(' = ', 1)
        head_tokens = parts[0].split()
        require(head_tokens[-1] == f_sig, 'Unexpected field declaration tokens')
        head_tokens[-1] = norm_sig
        norm_decl = ' '.join(head_tokens) + (' = ' + parts[1] if len(parts) == 2 else '')
        result['fields'][norm_token] = norm_decl
    result['fields'] = dict(sorted(result['fields'].items()))

    init_entries = {}
    for owner in initialization_classes(tree, roles):
        norm_owner = owners.get(owner, owner)
        require(norm_owner not in init_entries, 'Duplicate normalized initializer owner')
        initializer = tree.by_id.get(owner+'-><clinit>()V')
        init_entries[norm_owner] = (norm_owner + '->' + members[initializer.identity] + '()V') if initializer else None
    result['initializers'] = dict(sorted(init_entries.items()))
    return result


def validate(tree):
    roles = locate(tree)
    reviewed = json.loads(CONTRACT.read_text(encoding='utf-8'))
    require(reviewed.get('version') == VERSION and reviewed.get('profile') == PROFILE,
            'Local XSOF contract identity changed')
    require(contract(tree, roles) == reviewed.get('contract'),
            'Reviewed XSOF entry/callback instructions, local callees or fields changed')
    return roles


def replacement(tree, entry, helper):
    roles = validate(tree)
    require(roles['entry'].identity == entry.identity and roles['safe_callback'].identity == helper.identity,
            'Local callback and XSOF profile selected different methods')
    lines = canonical(entry.text)
    allocation = one([line for line in lines if line.startswith('.locals ')], 'entry allocation')
    require(int(allocation.split()[1]) >= 2, 'Reviewed entry needs two existing locals')
    # Keep the reviewed operand/register layout and failure branches. The
    # telemetry call is a void call and its sole literal assignment is dead.
    marker = one([i for i, line in enumerate(lines) if line == 'const-string v2, "xsof_device_trust"'],
                 'device-trust telemetry marker')
    require(lines[marker+1] == f'invoke-static {{v2, v1}}, {roles["entry_telemetry"].identity}',
            'Entry telemetry call operands changed')
    del lines[marker:marker+2]
    # The stock log block starts after the permission-success label and ends
    # immediately before task type 10 is assigned for request parsing.
    log_begin = one([i for i, line in enumerate(lines) if line == 'new-instance v0, Ljava/lang/StringBuilder;'],
                    'entry log block')
    parser_type = one([i for i, line in enumerate(lines) if line == 'const/16 v0, 0xa'], 'request type')
    require(log_begin < parser_type, 'Entry log/parser order changed')
    del lines[log_begin:parser_type]
    # The last permission/request branch jumps to the original success block.
    # Preserve that label, replacing everything after it with one safe callback.
    package_compare = one([i for i, line in enumerate(lines) if line ==
                           'invoke-static {v1, v3}, Landroid/text/TextUtils;->equals(Ljava/lang/CharSequence;Ljava/lang/CharSequence;)Z'],
                          'caller package comparison')
    require(lines[package_compare+1] == 'move-result v1' and lines[package_compare+2].startswith('if-nez v1, '),
            'Caller package comparison branch changed')
    last_branch = package_compare + 2
    label = lines[last_branch].rsplit(', ', 1)[1]
    success = one([i for i, line in enumerate(lines) if line == label], 'validated request success block')
    require(success > last_branch, 'Success branch order changed')
    lines = lines[:success+1] + ['const-string v0, ""', 'const/4 v1, 0x0',
                               f'invoke-direct {{p0, p4, v0, v1}}, {helper.identity}',
                               'return-void', '.end method']
    return '\n'.join(line if line.startswith(('.method ', '.end method')) else '    ' + line for line in lines)
