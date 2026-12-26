"""Installer privacy boundaries; preserve installation and truthful failure callbacks.

Only decoded candidates are modified. Discovery is semantic, all checks precede
mutation, and replay reconstructs the original methods before checking again.
"""
from __future__ import annotations

import json
import re
import struct
import zipfile
from pathlib import Path

from patch_profiles import Tree, Plan, require, annotations, _manifest_package, _result

PROFILE = 'installer'
PACKAGE = 'com.miui.packageinstaller'
VERSION = 2
STR = 'Ljava/lang/String;'
OBJ = 'Ljava/lang/Object;'
CTX = 'Landroid/content/Context;'
INTENT = 'Landroid/content/Intent;'
MAP = 'Ljava/util/Map;'
LIST = 'Ljava/util/List;'
JSON = 'Lorg/json/JSONObject;'
ARRAY = 'Lorg/json/JSONArray;'
RUN = 'Ljava/lang/Runnable;'
VIEW = 'Landroid/view/View;'
APK = 'Lcom/miui/packageInstaller/model/ApkInfo;'
CLOUD = 'Lcom/miui/packageInstaller/model/CloudParams;'
VIRUS = 'Lcom/miui/packageInstaller/model/Virus;'
CALLING = 'Lcom/miui/packageInstaller/CallingPackage;'
APP = 'Lcom/android/packageinstaller/InstallerApplication;'
WORKER = 'Lcom/android/packageinstaller/job/AppSecuritySyncWorker;'
ACTIVE = 'Lcom/android/packageinstaller/AppActiveStatService;'
RECEIVER = 'Lcom/android/packageinstaller/AppActiveReceiver;'
OTHER = 'Lcom/miui/packageInstaller/model/CloudResult$OtherError;'
SUCCESS = 'Lcom/miui/packageInstaller/model/CloudResult$Success;'
CARD = 'Lcom/miui/packageInstaller/ui/listcomponets/NetworkErrorObject;'
HOLDER = CARD[:-1] + '$ViewHolder;'
MESSAGE = '云端检查已停用，无法提供云端安全结论'
DIALOG_MESSAGE = ('云端检查已停用，无法提供云端安全结论。'
                  '继续操作仍需完成系统原有的安装授权与验证，请确认应用来源可信。')


def types(params):
    result = re.findall(r'\[*L[^;]+;|\[*[ZBSCIJFD]', params)
    require(''.join(result) == params, 'Invalid installer descriptor')
    return result


def body(plan, rule, method, registers, code, action):
    plan.add(rule, method, f'.method {method.head}\n    .locals {registers}\n\n'
             + annotations(method.body) + code + '\n.end method', action)


def unique(items, rule):
    require(len(items) == 1, f'{rule}: expected 1 candidate, found {len(items)}')
    return items[0]


def endpoint(tree, path, params=None, ret=None):
    method = tree.one('installer_endpoint_' + path, contains=('value = "' + path + '"',),
                      params=params, ret=ret)
    require('abstract' in method.head.split(), 'Retrofit endpoint is no longer abstract: ' + path)
    return method


def chain(tree, start, target, depth=5):
    """Bounded evidence for generated Runnable/synthetic wrappers, never a patch."""
    if start.identity == target.identity:
        return True
    if depth == 0:
        return False
    return any(c in tree.by_id and chain(tree, tree.by_id[c], target, depth-1)
               for c in start.calls)


def chunks(data, start, end):
    while start < end:
        require(start+8 <= end, 'Truncated installer resource chunk')
        kind, header, size = struct.unpack_from('<HHI', data, start)
        require(8 <= header <= size and start+size <= end, 'Invalid installer resource chunk')
        yield start, kind, header, size
        start += size


def string_pool(data, pos):
    kind, header, size = struct.unpack_from('<HHI', data, pos)
    require(kind == 1 and header >= 28, 'Installer resource string pool missing')
    count, _, flags, start, _ = struct.unpack_from('<5I', data, pos+8)
    require(header+4*count <= size, 'Invalid installer resource string index')
    def length(at, wide):
        value = struct.unpack_from('<H' if wide else '<B', data, at)[0]
        at += 2 if wide else 1
        mask = 0x8000 if wide else 0x80
        if value & mask:
            low = struct.unpack_from('<H' if wide else '<B', data, at)[0]
            at += 2 if wide else 1
            value = ((value & (mask-1)) << (16 if wide else 8)) | low
        return value, at
    result = []
    for i in range(count):
        at = pos+start+struct.unpack_from('<I', data, pos+header+4*i)[0]
        if flags & 0x100:
            _, at = length(at, False)
            n, at = length(at, False)
            width, encoding = 1, 'utf-8'
        else:
            n, at = length(at, True)
            width, encoding = 2, 'utf-16le'
        require(pos <= at and at+n*width+width <= pos+size, 'Installer resource string out of bounds')
        result.append(data[at:at+n*width].decode(encoding))
    return result


def resource_values(data, resource_id):
    kind, header, total = struct.unpack_from('<HHI', data)
    require(kind == 2 and total == len(data), 'Invalid installer resources.arsc')
    pools = [p for p, k, _, _ in chunks(data, header, total) if k == 1]
    require(len(pools) == 1, 'Installer global resource string pool changed')
    global_strings = string_pool(data, pools[0])
    result = []
    for pkg, kind, ph, ps in chunks(data, header, total):
        if kind != 0x200 or struct.unpack_from('<I', data, pkg+8)[0] != resource_id >> 24:
            continue
        require(ph >= 284, 'Unsupported installer resource package header')
        type_strings = string_pool(data, pkg+struct.unpack_from('<I', data, pkg+268)[0])
        key_strings = string_pool(data, pkg+struct.unpack_from('<I', data, pkg+276)[0])
        offset = struct.unpack_from('<I', data, pkg+284)[0] if ph >= 288 else 0
        for pos, kind, th, ts in chunks(data, pkg+ph, pkg+ps):
            if kind != 0x201:
                continue
            type_id, flags = struct.unpack_from('<BB', data, pos+8)
            if type_id+offset != (resource_id >> 16) & 0xff:
                continue
            require(flags == 0, 'Sparse/compact resource offsets require review')
            count, entries = struct.unpack_from('<II', data, pos+12)
            index = resource_id & 0xffff
            if index >= count:
                continue
            entry_offset = struct.unpack_from('<I', data, pos+th+4*index)[0]
            if entry_offset == 0xffffffff:
                continue
            at = pos+entries+entry_offset
            require(pos <= at and at+8 <= pos+ts, 'Installer resource entry out of bounds')
            es, ef, key = struct.unpack_from('<HHI', data, at)
            require(ef & 1 == 0 and es >= 8 and at+es+8 <= pos+ts,
                    'Complex/compact installer resource requires review')
            _, _, dtype, value = struct.unpack_from('<HBBI', data, at+es)
            result.append((type_strings[type_id-1], key_strings[key], dtype,
                           global_strings[value] if dtype == 3 else value))
    require(result, 'Installer resource ID not found: '+hex(resource_id))
    return result


def xml_elements(data):
    kind, header, total = struct.unpack_from('<HHI', data)
    require(kind == 3 and total == len(data), 'Invalid installer binary layout XML')
    strings, stack, result = None, [], []
    for pos, kind, h, size in chunks(data, header, total):
        if kind == 1:
            strings = string_pool(data, pos)
        elif kind == 0x102:
            require(strings is not None and h >= 16, 'Installer layout strings missing')
            ext = pos+h
            _, name, attr_start, attr_size, count = struct.unpack_from('<IIHHH', data, ext)
            require(attr_size >= 20 and ext+attr_start+count*attr_size <= pos+size,
                    'Installer layout attributes invalid')
            attrs = {}
            for i in range(count):
                at = ext+attr_start+i*attr_size
                _, key, _, _, _, dtype, value = struct.unpack_from('<IIIHBBI', data, at)
                attrs[strings[key]] = (dtype, strings[value] if dtype == 3 else value)
            item = {'tag': strings[name], 'parent': stack[-1] if stack else None, 'attrs': attrs}
            stack.append(len(result))
            result.append(item)
        elif kind == 0x103:
            require(stack, 'Installer layout element stack underflow')
            stack.pop()
    require(not stack and result, 'Installer layout element stack incomplete')
    return result


def resource_field(tree, field):
    owner, name = field.split('->')
    path = tree.classes[owner][0]
    values = re.findall(r'^\.field [^\n]*\b'+re.escape(name)+r' = (0x[0-9a-f]+)\s*$', tree.files[path], re.M)
    return int(unique(values, 'installer_resource_field'), 16)


def validate_card_layout(tree, card_ctor):
    layout_method = tree.one('installer_card_layout_resource', owner=CARD, params='', ret='I')
    refs = re.findall(r'sget [vp]\d+, (L[^;]+;->[^\s]+:I)', layout_method.body)
    layout_id = resource_field(tree, unique(refs, 'installer_card_layout_id'))
    holder_ctor = tree.one('installer_card_holder', owner=HOLDER, name='<init>', params=VIEW, ret='V')
    refs = re.findall(r'sget [vp]\d+, (L[^;]+;->[^\s]+:I)\s+invoke-virtual \{[^}]+\}, '
                      +re.escape(VIEW)+r'->requireViewById\(I\)', holder_ctor.body)
    retry_id = resource_field(tree, unique(refs, 'installer_card_retry_id'))
    arsc = (tree.root/'resources.arsc').read_bytes()
    variants = resource_values(arsc, layout_id)
    require(all(t == 'layout' and k == 'layout_network_error' and d == 3 for t, k, d, _ in variants),
            'Installer network error layout resource identity changed')
    paths = sorted({v for _, _, _, v in variants})
    missing = [v for v in paths if not (tree.root/v).is_file()]
    archive = tree.root.parent/'original.archive'
    require(not missing or archive.is_file(), 'Original archive required to verify binary installer layout')
    with zipfile.ZipFile(archive) if missing else _NoArchive() as source:
        if missing:
            require(source.read('resources.arsc') == arsc, 'Installer layout archive and decoded resource table differ')
        for path in paths:
            nodes = xml_elements((tree.root/path).read_bytes() if (tree.root/path).is_file() else source.read(path))
            require(len(nodes) == 4 and nodes[0]['tag'] == 'LinearLayout'
                    and [x['tag'] for x in nodes[1:]] == ['View', 'TextView', 'Button']
                    and all(x['parent'] == 0 for x in nodes[1:]),
                    'Installer cloud unavailable card layout structure changed')
            require(nodes[3]['attrs'].get('id') == (1, retry_id), 'Installer retry button ID changed')
            text_ref = nodes[2]['attrs'].get('text')
            require(text_ref and text_ref[0] == 1, 'Installer unavailable message is no longer a string reference')
            require(all(t == 'string' and k == 'net_work_error_msg'
                        for t, k, _, _ in resource_values(arsc, text_ref[1])),
                    'Installer unavailable card text identity changed')


class _NoArchive:
    def __enter__(self):
        return None

    def __exit__(self, *args):
        return False


def no_register_reassignment(fragment, register, rule):
    # In these short reviewed spans, invokes and field stores only read their
    # operands. Refuse every other instruction with the tracked first operand.
    uses = re.findall(r'^\s*([a-z][a-z0-9/-]*)\s+'+re.escape(register)+r'(?=\s|,|$)', fragment, re.M)
    require(all(op.startswith(('iput', 'sput', 'aput', 'if-')) for op in uses), rule)


def validate_failure_controls(tree, strategy, controls, mode):
    enum_owner = strategy.ret
    enum_init = tree.one('installer_no_network_enum', owner=enum_owner, name='<clinit>',
                         strings=('NO_NETWORK',))
    enum_matches = list(re.finditer(
        r'const-string (?P<string>[vp]\d+), "NO_NETWORK"\s+'
        r'const(?:/4|/16)? (?P<number>[vp]\d+), 0x[0-9a-f]+\s+'
        r'invoke-direct \{(?P<object>[vp]\d+), (?P=string), (?P=number)\}, '
        +re.escape(enum_owner)+r'-><init>\(Ljava/lang/String;I\)V\s+'
        r'sput-object (?P=object), (?P<field>'+re.escape(enum_owner)+r'->[^\s]+)', enum_init.body))
    no_network = unique(enum_matches, 'installer_no_network_field')['field']
    null_branch = re.match(
        r'\s*\.locals \d+\s+if-nez p1, (?P<nonnull>:\w+)\s+'
        r'sget-object (?P<result>[vp]\d+), '+re.escape(no_network)+r'\s+'
        r'goto (?P<done>:\w+)\s+(?P=nonnull)\s+', strategy.body)
    require(null_branch is not None, 'Null CloudParams no longer directly selects NO_NETWORK')
    require(re.search(r'^\s*'+re.escape(null_branch['done'])+r'\s+return-object '
                      +re.escape(null_branch['result'])+r'\s*$', strategy.body, re.M),
            'Null CloudParams strategy no longer returns the selected NO_NETWORK value')
    consumer = unique(tree.find(calls=(strategy.identity,)), 'installer_failure_strategy_consumer')
    require(consumer.owner == controls.owner and consumer.params == '' and consumer.ret == 'V',
            'Failure strategy consumer no longer owns offline controls')
    produced = unique(list(re.finditer(
        r'invoke-virtual \{[^}]+\}, '+re.escape(strategy.identity)
        +r'\s+move-result-object (?P<result>[vp]\d+)', consumer.body)), 'installer_strategy_result')
    selected = unique(list(re.finditer(
        r'sget-object (?P<enum>[vp]\d+), '+re.escape(no_network)+r'\s+'
        r'if-ne '+re.escape(produced['result'])+r', (?P=enum), (?P<other>:\w+)\s+'
        r'invoke-direct \{p0, [vp]\d+\}, '+re.escape(controls.identity)+r'\s+'
        r'goto :\w+\s+(?P=other)\s+', consumer.body)), 'installer_no_network_controls_branch')
    require(produced.end() < selected.start() and selected['enum'] != produced['result'],
            'NO_NETWORK branch no longer compares the produced strategy')
    between = consumer.body[produced.end():selected.start()]
    no_register_reassignment(between, produced['result'], 'Strategy result overwritten before NO_NETWORK branch')
    require(not re.search(r'^\s*(?:if-|goto|return|throw|packed-switch|sparse-switch|:)\S*', between, re.M),
            'Unreviewed control flow before NO_NETWORK branch')
    require({m.identity for m in tree.find(calls=(controls.identity,))} == {consumer.identity},
            'Offline controls gained a caller outside the NO_NETWORK consumer')
    # Reviewed a2 prefix: enhanced mode and the local-virus gate both select the
    # existing hide-controls branch; only the false/false path reaches the button.
    local_gate = unique([tree.by_id[c] for c in controls.calls if c in tree.by_id
                         and tree.by_id[c].params == VIRUS+APK and tree.by_id[c].ret == 'Z'],
                        'installer_offline_local_gate')
    virus_get = unique([tree.by_id[c] for c in controls.calls if c in tree.by_id
                        and tree.by_id[c].params == '' and tree.by_id[c].ret == VIRUS],
                       'installer_offline_virus_getter')
    apk_get = unique([tree.by_id[c] for c in controls.calls if c in tree.by_id
                      and tree.by_id[c].params == '' and tree.by_id[c].ret == APK
                      and tree.by_id[c].owner == virus_get.owner], 'installer_offline_apk_getter')
    prefix = re.match(
        r'\s*\.locals \d+\s+'
        r'sget-object v0, '+re.escape(mode.owner)+r'->[^\s]+:'+re.escape(mode.owner)+r'\s+'
        r'invoke-virtual \{v0\}, '+re.escape(mode.identity)+r'\s+'
        r'move-result v0\s+if-nez v0, (?P<enhanced>:\w+)\s+'
        r'sget-object v0, '+re.escape(local_gate.owner)+r'->[^\s]+:'+re.escape(local_gate.owner)+r'\s+'
        r'invoke-virtual \{p0\}, '+re.escape(virus_get.identity)+r'\s+move-result-object v1\s+'
        r'invoke-virtual \{p0\}, '+re.escape(apk_get.identity)+r'\s+move-result-object v2\s+'
        r'invoke-virtual \{v0, v1, v2\}, '+re.escape(local_gate.identity)+r'\s+'
        r'move-result v0\s+if-eqz v0, (?P<allowed>:\w+)\s+goto (?P<local_blocked>:\w+)\s+'
        r'(?P=allowed)\s+const/16 v7, 0x10\s+const/4 v8, 0x0\s+'
        r'const/4 v2, 0x0\s+const/4 v3, 0x0\s+const/4 v4, 0x0\s+'
        r'const/4 v5, 0x1\s+const/4 v6, 0x0\s+move-object v1, p0\s+'
        r'invoke-static/range \{v1 \.\. v8\}, (?P<visibility>'+re.escape(controls.owner)
        +r'->[^\s]+\('+re.escape(controls.owner)+r'ZZZZZI'+re.escape(OBJ)+r'\)V)\s+', controls.body)
    require(prefix is not None, 'Offline enhanced/local-virus gate prefix changed')
    tail = re.search(
        re.escape(prefix['enhanced'])+r'\s+'+re.escape(prefix['local_blocked'])+r'\s+'
        r'invoke-direct \{p0, p1\}, (?P<hide>'+re.escape(controls.owner)+r'->[^\s]+\('
        +re.escape(controls.params)+r'\)V)\s+(:\w+)\s+(:\w+)\s+'
        r'invoke-direct \{p0\}, (?P<finish>'+re.escape(controls.owner)+r'->[^\s]+\(\)V)\s+'
        r'return-void\s*$', controls.body)
    require(tail is not None and prefix.end() < tail.start(),
            'Enhanced/local-virus branches no longer reach original hidden controls')
    hide = tree.by_id.get(tail['hide'])
    require(hide is not None, 'Offline hide-controls method missing')
    require(re.fullmatch(
        r'\s*\.locals \d+\s+const/16 v6, 0x10\s+const/4 v7, 0x0\s+'
        r'const/4 v1, 0x0\s+const/4 v2, 0x0\s+const/4 v3, 0x0\s+'
        r'const/4 v4, 0x0\s+const/4 v5, 0x0\s+move-object v0, p0\s+'
        r'invoke-static/range \{v0 \.\. v7\}, '+re.escape(prefix['visibility'])+r'\s+'
        r'invoke-direct \{p0\}, '+re.escape(tail['finish'])+r'\s+return-void\s*', hide.body),
        'Offline blocked branch no longer hides all original controls')


def validate_dialog_flow(tree, dialog, dialog_ctor, title, message, offline_field, show, listeners):
    """Finite whole-method contract, not a general smali interpreter."""
    restores = tree.find(owner=dialog.owner, static=True,
                         params=dialog.owner+'Landroid/content/DialogInterface;I', ret='V',
                         calls=('Landroid/view/MenuItem;->setVisible(Z)Landroid/view/MenuItem;',))
    first = unique([m for m in listeners if any(chain(tree, tree.one('installer_offline_listener_role',
                    owner=m.owner, name='onClick', params='Landroid/content/DialogInterface;I', ret='V'),
                    restore, depth=2) for restore in restores)], 'installer_offline_first_listener_role')
    second = unique([m for m in listeners if m.identity != first.identity], 'installer_offline_second_listener_role')
    guard = unique([c for c in dialog.calls if c.endswith('('+OBJ+STR+')V')], 'installer_offline_argument_guard')
    page = unique([tree.by_id[c] for c in dialog.calls if c in tree.by_id
                   and tree.by_id[c].params == '' and tree.by_id[c].ret.startswith('L')
                   and tree.by_id[c].owner != 'Landroidx/fragment/app/Fragment;'], 'installer_offline_page')
    telemetry_ctor = unique([tree.by_id[c] for c in dialog.calls if c in tree.by_id
                             and tree.by_id[c].name == '<init>' and tree.by_id[c].params.startswith(STR*2)],
                            'installer_offline_click_event')
    telemetry_emit = unique([c for c in dialog.calls if c.endswith('()Z')], 'installer_offline_click_event_send')
    # The reviewed locals and alias roles are deliberately finite: p1 changes
    # from nullable Context to first listener only after the dialog is constructed.
    require(title['register'] == 'v1' and message['register'] == 'v2',
            'Offline title/message register roles changed')
    flow = [
        r'\.locals 4', r'const-string p1, "this\$0"',
        r'invoke-static \{p0, p1\}, '+re.escape(guard),
        r'invoke-virtual \{p0\}, Landroidx/fragment/app/Fragment;->getContext\(\)'+re.escape(CTX),
        r'move-result-object p1', r'if-nez p1, (?P<context>:\w+)', r'return-void', r'(?P=context)',
        r'new-instance v0, '+re.escape(telemetry_ctor.owner), r'const-string v1, "button"',
        r'invoke-virtual \{p0\}, '+re.escape(page.identity), r'move-result-object v2',
        r'const-string v3, "install_btn"',
        r'invoke-direct \{v0, v3, v1, v2\}, '+re.escape(telemetry_ctor.identity),
        r'invoke-virtual \{v0\}, '+re.escape(telemetry_emit),
        r'new-instance v0, '+re.escape(dialog_ctor.owner),
        r'sget v1, '+re.escape(title['field']),
        r'invoke-virtual \{p0, v1\}, Landroidx/fragment/app/Fragment;->getString\(I\)'+re.escape(STR),
        r'move-result-object v1', r'sget v2, '+re.escape(message['field']),
        r'invoke-virtual \{p0, v2\}, Landroidx/fragment/app/Fragment;->getString\(I\)'+re.escape(STR),
        r'move-result-object v2', r'sget-object v3, '+re.escape(offline_field),
        r'invoke-direct \{v0, p1, v1, v2, v3\}, '+re.escape(dialog_ctor.identity),
        r'new-instance p1, '+re.escape(first.owner),
        r'invoke-direct \{p1, p0\}, '+re.escape(first.identity),
        r'new-instance v1, '+re.escape(second.owner),
        r'invoke-direct \{v1, p0\}, '+re.escape(second.identity),
        r'invoke-virtual \{v0, p1, v1\}, '+re.escape(show.identity), r'return-void',
    ]
    require(re.fullmatch(r'\s*'+r'\s+'.join(flow)+r'\s*', dialog.body),
            'Offline dialog complete context/title/message/listener/show flow changed')


def patch_offline_dialog(tree, plan, controls):
    """Replace only the dedicated offline click handler's message read."""
    owner = controls.owner
    dialog_ctor = tree.one('installer_offline_dialog_ctor', name='<init>', ret='V',
                           strings=('offline_unregistered_install_popup',
                                    'offline_unregistered_install_popup_continue_btn'))
    dialog = tree.one('installer_offline_dialog_click', owner=owner, static=True,
                      params=owner+VIEW, ret='V', strings=('install_btn',), calls=(dialog_ctor.identity,))
    bridge = tree.one('installer_offline_dialog_bridge', owner=owner, static=True,
                      params=owner+VIEW, ret='V', calls=(dialog.identity,))
    require(bridge.calls == {dialog.identity}, 'Offline click bridge acquired other behavior')
    click = tree.one('installer_offline_button_listener', name='onClick', params=VIEW,
                     ret='V', calls=(bridge.identity,))
    click_ctor = tree.one('installer_offline_button_ctor', owner=click.owner, name='<init>',
                          params=owner, ret='V')
    require({m.identity for m in tree.find(calls=(click_ctor.identity,))} == {controls.identity},
            'Offline button listener is no longer exclusive to reviewed failure controls')
    second_button = unique([tree.by_id[c] for c in controls.calls if c in tree.by_id
                            and tree.by_id[c].name == 'getSecondButton' and tree.by_id[c].params == ''],
                           'installer_offline_second_button')
    button_setter = tree.one('installer_offline_button_binding', owner=second_button.ret,
                             name='setDebounceClick', params='Landroid/view/View$OnClickListener;', ret='V')
    button_read = unique(list(re.finditer(
        r'invoke-virtual \{p1\}, '+re.escape(second_button.identity)
        +r'\s+move-result-object (?P<button>[vp]\d+)\s+if-eqz (?P=button), :\w+', controls.body)),
        'installer_offline_button_value')
    binding = unique(list(re.finditer(
        r'new-instance (?P<listener>[vp]\d+), '+re.escape(click.owner)+r'\s+'
        r'invoke-direct \{(?P=listener), p0\}, '+re.escape(click_ctor.identity)+r'\s+'
        r'invoke-interface \{'+re.escape(button_read['button'])+r', (?P=listener)\}, '
        +re.escape(button_setter.identity), controls.body)), 'installer_offline_listener_bound_to_button')
    require(button_read.end() < binding.start() and button_read['button'] != binding['listener'],
            'Offline listener no longer binds the retrieved second button')
    no_register_reassignment(controls.body[button_read.end():binding.start()], button_read['button'],
                             'Offline second-button value overwritten before binding')
    require({m.identity for m in tree.find(calls=(dialog.identity,))} == {bridge.identity}
            and {m.identity for m in tree.find(calls=(bridge.identity,))} == {click.identity},
            'Offline dialog gained an unreviewed entry point')
    reads = list(re.finditer(
        r'^[ \t]*sget (?P<register>[vp]\d+), (?P<field>L[^;]+;->[^\s]+:I)\s+'
        r'invoke-virtual \{p0, (?P=register)\}, '
        r'Landroidx/fragment/app/Fragment;->getString\(I\)Ljava/lang/String;\s+'
        r'move-result-object (?P=register)', dialog.text, re.M))
    require(len(reads) == 2, 'Offline dialog title/message read shape changed')
    arsc = (tree.root/'resources.arsc').read_bytes()
    keyed = {}
    for read in reads:
        values = resource_values(arsc, resource_field(tree, read['field']))
        keys = {(t, k, d) for t, k, d, _ in values}
        require(len(keys) == 1, 'Offline dialog resource has inconsistent variants')
        kind, key, dtype = next(iter(keys))
        require(kind == 'string' and dtype == 3 and key not in keyed,
                'Offline dialog resource identity changed')
        keyed[key] = read
    require(set(keyed) == {'high_risk_dialog_hint_title', 'high_risk_dialog_network_error_msg'},
            'Offline dialog no longer uses the reviewed title/message resources')
    title, message = keyed['high_risk_dialog_hint_title'], keyed['high_risk_dialog_network_error_msg']
    users = tree.find(contains=(message['field'],))
    require({m.identity for m in users} == {dialog.identity}, 'Offline message resource is no longer exclusive')
    enum_owner = types(dialog_ctor.params)[-1]
    enum_init = tree.one('installer_offline_risk_enum', owner=enum_owner, name='<clinit>',
                         strings=('OFFLINE_UNREGISTERED',))
    offline_field = unique(re.findall(
        r'const-string (?P<string>[vp]\d+), "OFFLINE_UNREGISTERED"\s+'
        r'const(?:/4|/16)? (?P<number>[vp]\d+), 0x[0-9a-f]+\s+'
        r'invoke-direct \{(?P<object>[vp]\d+), (?P=string), (?P=number)\}, '
        +re.escape(enum_owner)+r'-><init>\(Ljava/lang/String;I\)V\s+'
        r'sput-object (?P=object), (?P<field>'+re.escape(enum_owner)+r'->[^\s]+)', enum_init.body),
        'installer_offline_risk_field')[-1]
    ctor_read = re.search(
        r'sget-object (?P<risk>[vp]\d+), '+re.escape(offline_field)+r'\s+'
        r'invoke-direct \{(?P<object>[vp]\d+), p1, '+re.escape(title['register'])+r', '
        +re.escape(message['register'])+r', (?P=risk)\}, '+re.escape(dialog_ctor.identity), dialog.body)
    require(ctor_read is not None, 'Offline title/message/risk constructor argument mapping changed')
    callback_type = 'Landroid/content/DialogInterface$OnClickListener;'
    show = tree.one('installer_offline_dialog_show', owner=dialog_ctor.owner,
                    params=callback_type*2, ret='V', calls=('Landroid/app/Dialog;->show()V',))
    require(show.identity in dialog.calls, 'Offline dialog no longer shows with both original listeners')
    listeners = [tree.by_id[c] for c in dialog.calls if c in tree.by_id
                 and tree.by_id[c].name == '<init>' and tree.by_id[c].params == owner]
    require(len(listeners) == 2, 'Offline dialog listener pair changed')
    for listener in listeners:
        tree.one('installer_offline_retained_listener', owner=listener.owner, name='onClick',
                 params='Landroid/content/DialogInterface;I', ret='V')
    validate_dialog_flow(tree, dialog, dialog_ctor, title, message, offline_field, show, listeners)
    replacement = f'    const-string {message["register"]}, "{DIALOG_MESSAGE}"'
    revised = dialog.text[:message.start()]+replacement+dialog.text[message.end():]
    plan.add('installer_offline_dialog_message', dialog, revised, 'replace-only-offline-dialog-message-read')


def make_plan(tree):
    plan = Plan(tree)
    app_create = tree.one('installer_application', owner=APP, name='onCreate', params='', ret='V')

    # Periodic installed-app enumeration has its own API and persisted WorkManager job.
    query_api = endpoint(tree, '/pkg/info/type/query', ret=OBJ)
    cont = types(query_api.params)[-1]
    require(query_api.params == STR+JSON+cont, 'Inventory endpoint prototype changed')
    tree.one('installer_continuation_contract', owner=cont, name='resumeWith', params=OBJ, ret='V')
    collect = tree.one('installer_inventory_collection', params=CTX, ret=ARRAY,
                       strings=('getInstalledPackages(...)', 'packageName', 'appName'),
                       calls=('Landroid/content/pm/PackageManager;->getInstalledPackages(I)'+LIST,))
    sync = tree.one('installer_inventory_sync', params=cont, ret=OBJ,
                    strings=('pkgs', 'fullSecurityProtectVersion', 'queryAll(...)'),
                    calls=(collect.identity, query_api.identity))
    scheduled = tree.one('installer_inventory_schedule', params='', ret='V', strings=('appSecurity',),
                         contains=('const-class', WORKER, 'Ljava/util/concurrent/TimeUnit;->DAYS:',
                                   'Ljava/util/concurrent/TimeUnit;->MINUTES:'))
    require(scheduled.identity in app_create.calls, 'Inventory schedule no longer starts in application')
    worker = tree.one('installer_inventory_worker', owner=WORKER, params=cont, ret=OBJ,
                      calls=(sync.identity,), strings=('success(...)',))
    success_factory = unique([tree.by_id[c] for c in worker.calls if c in tree.by_id
                              and tree.by_id[c].static and tree.by_id[c].params == ''
                              and tree.by_id[c].ret.startswith('Landroidx/work/')], 'work_result_factory')
    failure_name = tree.one('installer_work_failure_witness', name='toString', params='', ret=STR,
                            superclass=success_factory.ret, strings=('Failure {mOutputData=',))
    failure = tree.one('installer_work_failure_factory', owner=success_factory.owner, params='',
                       ret=success_factory.ret, static=True,
                       calls=(failure_name.owner+'-><init>()V',))
    plan.stub('installer_inventory_schedule', scheduled)
    body(plan, 'installer_inventory_existing_work', worker, 1,
         f'    invoke-static {{}}, {failure.identity}\n\n    move-result-object v0\n\n'
         '    return-object v0', 'work-failure-before-enumeration')

    # First-launch broadcasts and explicit service intents are independent ingress.
    active_api = endpoint(tree, '/statistics/appactive', params=JSON)
    active_upload = tree.one('installer_active_upload_witness', owner=ACTIVE[:-1]+'$a;',
                             params=LIST, ret='V', strings=('details', 'androidSdkVersion'),
                             calls=(active_api.identity,))
    history = tree.one('installer_active_history_read', owner=active_upload.owner,
                       params='', ret='V', static=True, strings=('queryAll(...)',),
                       calls=(active_upload.identity,))
    drain = unique([m for m in tree.find(owner=active_upload.owner, params='', ret='V', static=False)
                    if m.identity in app_create.calls], 'active_history_dispatch')
    runners = [tree.by_id[c].owner for c in drain.calls if c in tree.by_id and '-><init>(' in c]
    require(len(runners) == 1 and chain(tree, tree.one('active_history_runnable', owner=runners[0],
                                                     name='run', params='', ret='V'), history),
            'Active history dispatch no longer reaches reviewed reader')
    receiver = tree.one('installer_active_receiver', owner=RECEIVER, name='onReceive',
                        superclass='Landroid/content/BroadcastReceiver;', params=CTX+INTENT, ret='V')
    tree.one('installer_active_actions', owner=RECEIVER, params=CTX+INTENT, ret='V',
             strings=('android.intent.action.PACKAGE_FIRST_LAUNCH', 'miui.intent.action.PACKAGE_FIRST_LAUNCH'))
    tree.one('installer_active_fields', owner=RECEIVER, params=INTENT+CTX, ret='V',
             strings=('package', 'userId', 'installer', 'miuiActiveId', 'miuiActiveTime'))
    service = tree.one('installer_active_service', owner=ACTIVE, name='onHandleIntent',
                       superclass='Landroid/app/IntentService;', params=INTENT, ret='V', strings=('activeData',))
    for rule, method in [('installer_active_receiver', receiver), ('installer_active_service', service),
                          ('installer_active_history_dispatch', drain)]:
        plan.stub(rule, method)

    # Stop the AVL reporter before allocating its task or reading APK byte segments.
    avl = tree.one('installer_avl_payload', params=None, ret='V', static=True,
                   strings=('appSourcepackageName', 'apkHash', 'apkPath', 'cToken', 'report result: '))
    require(avl.params.startswith(CALLING+APK+'Z') and len(types(avl.params)) == 4,
            'AVL reporter prototype changed')
    avl_http = unique([tree.by_id[c] for c in avl.calls if c in tree.by_id
                       and c.startswith('Lcom/android/packageinstaller/utils/')
                       and tree.by_id[c].static and tree.by_id[c].params == OBJ+STR
                       and tree.by_id[c].ret == STR], 'installer_avl_http_call')
    require('Ljava/net/HttpURLConnection;->getResponseCode()I' in avl_http.calls
            and any('Ljava/net/URL;->openConnection()Ljava/net/URLConnection;' in m.calls
                    for m in tree.by_owner.get(avl_http.owner, ())),
            'AVL HTTP helper no longer uses reviewed HttpURLConnection transport')
    avl_enqueue = tree.one('installer_avl_enqueue', owner=avl.owner, params=avl.params,
                           ret='V', static=False, strings=('callingPackage', 'apkInfo'))
    avl_runners = [tree.by_id[c].owner for c in avl_enqueue.calls if c in tree.by_id and '-><init>(' in c]
    require(len(avl_runners) == 1 and chain(tree, tree.one('installer_avl_runnable', owner=avl_runners[0],
                                                        name='run', params='', ret='V'), avl),
            'AVL enqueue no longer reaches reviewed payload')
    require(any(m.owner != avl.owner for m in tree.find(calls=(avl_enqueue.identity,))),
            'AVL reporter ordinary-install callers missing')
    plan.stub('installer_avl_enqueue', avl_enqueue)

    # Typed failure completes Kotlin suspend calls synchronously; no fake CloudParams.
    intercept_apis = [endpoint(tree, path, params=MAP+cont, ret=OBJ) for path in
                      ('/v4/game/interceptcheck/enhancemode', '/v4/game/interceptcheck/safemode',
                       ' /v4/game/interceptcheck/normal')]
    cloud = tree.one('installer_cloud_request', params=CTX+CALLING+'I'+APK+'Ljava/util/HashMap;'+cont,
                     ret=OBJ, static=False, strings=('device_type', 'packageName', 'installationMode', 'apk_bit'),
                     calls=tuple(m.identity for m in intercept_apis))
    error_field = OTHER+'->INSTANCE:'+OTHER
    require(error_field in cloud.body, 'Existing cloud OtherError branch missing')
    tree.one('installer_other_error_singleton', owner=OTHER, name='<clinit>', params='', ret='V',
             contains=('sput-object', error_field))
    body(plan, 'installer_cloud_request', cloud, 1,
         f'    sget-object v0, {error_field}\n\n    return-object v0', 'return-existing-other-error')
    # Validate actual consumers retain failure/null and complete their original callback.
    consumers = tree.find(name='invokeSuspend', params=OBJ, ret=OBJ,
                           calls=(SUCCESS+'->getData()'+CLOUD,))
    require(len(consumers) == 2, 'Cloud result consumer set changed')
    for consumer in consumers:
        require(re.search(r'instance-of [vp]\d+, [vp]\d+, '+re.escape(SUCCESS), consumer.body)
                and re.search(r'const/4 [vp]\d+, 0x0', consumer.body),
                'Cloud consumer no longer handles non-Success as null')
    require(sum(APK+'->setCloudParams('+CLOUD+')V' in m.calls for m in consumers) == 1,
            'Ordinary InstallTask cloud completion changed')

    # Ad-layout coroutine gets null; callback form receives original UI-thread failure.
    prefix = STR*3+'Ljava/lang/Integer;'+STR*2
    layout_map = tree.one('installer_layout_payload', params=prefix, ret=MAP,
                          strings=('packageName', 'excludeAppIds', 'screen_size', 'isPersonalizedAdEnabled'))
    layout_api = endpoint(tree, '/info/layout/v2', params=MAP+cont, ret=OBJ)
    layout_async_api = endpoint(tree, '/info/layout/v2', params=MAP)
    layout_sync = tree.one('installer_layout_coroutine', owner=layout_map.owner, params=prefix+cont,
                           ret=OBJ, calls=(layout_map.identity, layout_api.identity))
    layout_task = tree.one('installer_layout_network_task', owner=layout_map.owner, ret='V', static=True,
                           calls=(layout_map.identity, layout_async_api.identity))
    callback = types(layout_task.params)[-1]
    require(layout_task.params == prefix+callback, 'Layout callback prototype changed')
    layout_queue = tree.one('installer_layout_queue', owner=layout_map.owner, params=prefix+callback,
                            ret='V', static=False, strings=('channel',))
    cb_contract = tree.one('installer_layout_callback', owner=callback,
                           params='Lcom/miui/packageInstaller/model/AdModel;', ret='V')
    cb_null = tree.one('installer_layout_null_callback', params=callback, ret='V', static=True,
                       calls=(cb_contract.identity,), contains=('if-eqz p0,', 'const/4 v0, 0x0',
                                                              'invoke-interface {p0, v0}'))
    cb_bridge = tree.one('installer_layout_null_bridge', params=callback, ret='V', static=True,
                         calls=(cb_null.identity,))
    cb_runner = tree.one('installer_layout_null_runner', name='run', params='', ret='V',
                         calls=(cb_bridge.identity,))
    cb_ctor = tree.one('installer_layout_null_ctor', owner=cb_runner.owner, name='<init>', params=callback, ret='V')
    failure_ui = tree.one('installer_layout_failure_dispatch', strings=('error on load data',), ret='V',
                          calls=(cb_ctor.identity,))
    scheduler = unique([tree.by_id[c] for c in failure_ui.calls if c in tree.by_id
                        and tree.by_id[c].params == RUN and tree.by_id[c].ret == 'V'], 'layout_ui_scheduler')
    require('Landroid/os/Handler;->post('+RUN+')Z' in scheduler.calls, 'Layout callback no longer posts to Handler')
    tree.one('installer_layout_main_handler', owner=scheduler.owner, name='<init>', params='', ret='V',
             calls=('Landroid/os/Looper;->getMainLooper()Landroid/os/Looper;',))
    scheduler_get = tree.one('installer_layout_scheduler_get', owner=scheduler.owner, params='',
                             ret=scheduler.owner, static=True)
    require(scheduler_get.identity in failure_ui.calls, 'Layout failure scheduler changed')
    plan.stub('installer_layout_coroutine', layout_sync, 'null')
    body(plan, 'installer_layout_callback', layout_queue, 2,
         f'    invoke-static {{}}, {scheduler_get.identity}\n\n    move-result-object v0\n\n'
         f'    new-instance v1, {cb_runner.owner}\n\n    invoke-direct {{v1, p7}}, {cb_ctor.identity}\n\n'
         f'    invoke-virtual {{v0, v1}}, {scheduler.identity}\n\n    return-void', 'dispatch-null-on-original-main-handler')

    # The provider sink in SecurityCenter is already cut. Stop source record creation.
    xsof = tree.one('installer_xsof_record_creation', params='', ret='V', static=False,
                    owner='Lcom/miui/packageInstaller/InstallProgressParentActivity;',
                    strings=('AntiFraud not supported, skip', 'skip write, isOtherVersionInstalled='),
                    calls=(APK+'->getPackageName()'+STR, 'Ljava/lang/System;->currentTimeMillis()J'))
    require(any(m.identity != xsof.identity for m in tree.find(calls=(xsof.identity,))),
            'XSOF source no longer has installation caller')
    plan.stub('installer_xsof_record_creation', xsof)

    # Failure layout always carries an explicit cloud-unavailable card, even with a
    # separate local-virus warning. Mode gates and the original offline dialog stay.
    card_ctor = tree.one('installer_unavailable_card_ctor', owner=CARD, name='<init>', ret='V')
    validate_card_layout(tree, card_ctor)
    card_factory = tree.one('installer_unavailable_card_factory', params=APK, ret=None, static=False,
                            calls=(card_ctor.identity,))
    failure_layout = unique(tree.find(calls=(card_factory.identity,)), 'cloud_null_layout')
    layout_entry = tree.one('installer_null_layout_entry', owner=failure_layout.owner,
                            calls=(failure_layout.identity,), params=CLOUD+APK+types(failure_layout.params)[0], ret='V')
    require(re.search(r'if-(?:eqz|nez) p1,', layout_entry.body), 'Null-cloud layout branch changed')
    card_context = unique([tree.by_id[c] for c in card_factory.calls if c in tree.by_id
                           and tree.by_id[c].ret == CTX and tree.by_id[c].params == ''], 'card_context')
    action_type = types(card_ctor.params)[1]
    card_action = unique([tree.by_id[c] for c in card_factory.calls if c in tree.by_id
                          and tree.by_id[c].ret == action_type and tree.by_id[c].params == ''], 'card_action')
    body(plan, 'installer_unavailable_card_factory', card_factory, 3,
         f'    new-instance v0, {CARD}\n\n    invoke-virtual {{p0}}, {card_context.identity}\n\n'
         f'    move-result-object v1\n\n    invoke-virtual {{p0}}, {card_action.identity}\n\n'
         f'    move-result-object v2\n\n    invoke-direct {{v0, v1, v2}}, {card_ctor.identity}\n\n'
         '    return-object v0', 'show-cloud-unavailable-in-null-cloud-layout')
    retry = tree.one('installer_retry_view', owner=HOLDER, name='getRetryButton', params='', ret=VIEW)
    bind = tree.one('installer_unavailable_card_binding', owner=CARD, params=HOLDER, ret='V',
                    calls=(retry.identity, VIEW+'->setOnClickListener(Landroid/view/View$OnClickListener;)V'),
                    strings=('retry_btn',))
    # Find the dedicated card's text by type, not a resource ID or child index.
    # The existing card has one message TextView and one retry Button. Keep icon.
    body(plan, 'installer_unavailable_card_binding', bind, 6,
         f'    if-eqz p1, :privacy_done\n\n    invoke-virtual {{p1}}, {retry.identity}\n\n'
         '    move-result-object v0\n\n    if-eqz v0, :privacy_done\n\n'
         '    const/16 v1, 0x8\n\n    invoke-virtual {v0, v1}, Landroid/view/View;->setVisibility(I)V\n\n'
         '    const/4 v1, 0x0\n\n    invoke-virtual {v0, v1}, Landroid/view/View;->setOnClickListener(Landroid/view/View$OnClickListener;)V\n\n'
         '    invoke-virtual {v0}, Landroid/view/View;->getParent()Landroid/view/ViewParent;\n\n'
         '    move-result-object v1\n\n    instance-of v2, v1, Landroid/view/ViewGroup;\n\n'
         '    if-eqz v2, :privacy_done\n\n    check-cast v1, Landroid/view/ViewGroup;\n\n'
         f'    const-string v5, "{MESSAGE}"\n\n'
         '    invoke-virtual {v1, v5}, Landroid/view/View;->setContentDescription(Ljava/lang/CharSequence;)V\n\n'
         '    const/4 v2, 0x0\n\n    invoke-virtual {v1}, Landroid/view/ViewGroup;->getChildCount()I\n\n'
         '    move-result v3\n\n    :privacy_next\n    if-ge v2, v3, :privacy_done\n\n'
         '    invoke-virtual {v1, v2}, Landroid/view/ViewGroup;->getChildAt(I)Landroid/view/View;\n\n'
         '    move-result-object v4\n\n    if-eq v4, v0, :privacy_advance\n\n'
         '    instance-of p1, v4, Landroid/widget/TextView;\n\n    if-eqz p1, :privacy_advance\n\n'
         '    check-cast v4, Landroid/widget/TextView;\n\n'
         '    invoke-virtual {v4, v5}, Landroid/widget/TextView;->setText(Ljava/lang/CharSequence;)V\n\n'
         '    :privacy_advance\n    add-int/lit8 v2, v2, 0x1\n\n    goto :privacy_next\n\n'
         '    :privacy_done\n    return-void', 'explicit-cloud-unavailable-hide-retry')
    strategy = tree.one('installer_failure_strategy', params=CLOUD+VIRUS, ret=None, static=False,
                        contains=('->useSystemAppRules:', '->bundleApp:'))
    require(re.search(r'if-nez p1,\s*:\w+\s+sget-object p1,', strategy.body),
            'Null cloud no longer maps directly to failure strategy')
    mode = tree.one('installer_preserved_enhanced_mode', owner=strategy.owner, params='', ret='Z',
                    strings=('enhance',), contains=('if-nez v0,',))
    controls = tree.one('installer_preserved_offline_controls', calls=(mode.identity,), ret='V',
                        strings=('install_btn',), contains=(VIRUS, APK))
    validate_failure_controls(tree, strategy, controls, mode)
    patch_offline_dialog(tree, plan, controls)

    plan.notes.extend([
        'AppSecurity periodic scheduling is disabled; already persisted work returns the native WorkManager Failure before installed-app enumeration, requests or response-driven classification/AppOps changes.',
        'First-launch receiver and exported IntentService ingress stop before record creation/insertion. Application-start history dispatch stops before reading retained records; no database is erased.',
        'AVL report submission stops before its Runnable, metadata collection or optional encrypted APK-byte segment payload. Generic HTTP, installation and permission APIs remain unchanged.',
        'Three interceptcheck modes return existing CloudResult.OtherError synchronously. Both original coroutine consumers retain null CloudParams and complete; no Success or clean result is constructed.',
        'Both layout request forms stop before payload collection: coroutine returns null; callback receives null through the existing main-Looper Handler and original failure Runnable.',
        'The null-cloud layout always shows an explicit cloud-check-disabled card and hides retry. Standard-mode offline acknowledgement and advanced-mode restrictions remain unchanged; local virus warnings remain separate.',
        'Only the dedicated offline dialog message read is replaced with cloud-check-disabled wording. Its title, risk enum, both listeners, shared dialog class and original installation authorization/verification remain unchanged; the cancel callback is not an installation-success callback.',
        'Installer XSOF record construction stops at its dedicated source; the previously patched SecurityCenter provider sink and existing databases are not edited here.',
        'This profile is for APK replacement followed by a fresh process. Static evidence does not establish device runtime behavior or universal suppression of unrelated analytics/configuration traffic.',
    ])
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, 'Wrong manifest package for installer')
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_file = decoded / '.privacy-installer-state.json'
    if state_file.exists():
        state = json.loads(state_file.read_text(encoding='utf-8'))
        require(state.get('version') == VERSION and state.get('profile') == PROFILE
                and state.get('package') == PACKAGE, 'Installer state identity mismatch')
        saved = state.get('changes')
        require(isinstance(saved, list) and saved, 'Empty installer state')
        seen = set()
        restored = []
        try:
            for item in saved:
                ident = item.get('identity')
                require(ident not in seen and ident in tree.by_id, 'Duplicate/missing installer state method')
                seen.add(ident)
                method = tree.by_id[ident]
                require(method.path.relative_to(decoded).as_posix() == item.get('file')
                        and method.text == item.get('after'), 'Patched installer method differs: '+ident)
                require(isinstance(item.get('before'), str), 'Missing installer semantic evidence')
                restored.append((method, method.text))
                tree.set_method_text(method, item['before'])
                require(method.identity == ident, 'Installer state prototype changed')
            plan = make_plan(tree)
            require(plan.changes == saved and plan.notes == state.get('notes'), 'Installer semantic replay mismatch')
            return _result(PROFILE, saved, plan.notes, 'already-patched-verified')
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = make_plan(tree)
    edits = {}
    for item in plan.changes:
        method = tree.by_id[item['identity']]
        edits.setdefault(method.path, []).append((method.start, method.end, item['after']))
    outputs = {}
    for path, replacements in edits.items():
        content = tree.files[path]
        for start, end, replacement in sorted(replacements, reverse=True):
            content = content[:start] + replacement + content[end:]
        outputs[path] = content
    for path, content in outputs.items():
        path.write_text(content, encoding='utf-8', newline='\n')
        if not own_tree:
            tree.update_file(path, content)
    state_file.write_text(json.dumps({'version': VERSION, 'profile': PROFILE, 'package': PACKAGE,
                                      'changes': plan.changes, 'notes': plan.notes},
                                     ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return _result(PROFILE, plan.changes, plan.notes, 'patched')
