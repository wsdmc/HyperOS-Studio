#!/usr/bin/env python3
"""Semantic native slider patch. Inputs are freshly decoded current-ROM sessions."""
from pathlib import Path
import argparse
import json
import re
import sys
import subprocess

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from semantic_index import SemanticIndex, prove_dispatch
from manifest_contract import validate as validate_manifests
import ui_contract
import policy_entry
import owned_hooks
PAGE = 'Lcom/android/settings/tristate/TristatePage;'
POLICY = 'Lcom/android/internal/tristate/TristatePolicy;'


def helpers(port):
    sys.path.insert(0, str(Path(port) / 'tools'))
    import native_smali
    return native_smali


def descriptor(text):
    return re.search(r'^\.class[^\n]* (L[^;]+;)$', text, re.M)[1]


def discover_dispatch(decoded, n, index=None):
    tokens = ['launch_ai_memory', 'launch_voice_assistant', 'mute', 'zen_mode',
              'launch_peep_protection', 'launch_voice_note', 'launch_camera',
              'turn_on_torch', 'screen_shot', 'launch_calculator', 'launch_screen_recorder']
    index = index or SemanticIndex(decoded, strings=('launch_ai_memory',))
    core = n.one([m for m in index.methods if set(tokens) <= m.strings],
                 'current shortcut dispatcher with all requested presets')
    cls = index.get_class(core.owner)
    if 'static' in core.flags or core.proto != '(Ljava/lang/String;Ljava/lang/String;Landroid/os/Bundle;ZLjava/lang/String;)Z':
        raise RuntimeError('Unsupported shortcut dispatcher signature')
    overload = n.one([m for m in index.callers.get(core.ref, [])
                     if m.owner == core.owner and 'public' in m.flags and 'static' not in m.flags
                     and m.proto == '(Ljava/lang/String;Ljava/lang/String;Landroid/os/Bundle;Z)Z'],
                    'shortcut public overload')
    getter = n.one([m for m in cls.methods if {'public', 'static'} <= m.flags
                   and m.proto == '(Landroid/content/Context;)' + core.owner
                   and core.owner + '-><init>(Landroid/content/Context;)V' in m.calls
                   and 'new-instance' in m.body], 'shortcut context singleton')
    proof = prove_dispatch(core, overload, tokens, n)
    return {'owner': core.owner[1:-1].replace('/', '.'), 'getter': getter.name,
            'method': overload.name, 'tokens': tokens,
            'anchor': str(cls.path.relative_to(decoded)), 'proof': proof, 'index': index.summary()}


def discover_policy(decoded, n, index=None):
    signature = 'interceptKeyBeforeQueueing(Landroid/view/KeyEvent;I)I'
    interface = 'Lcom/android/server/policy/WindowManagerPolicy;'
    index = index or SemanticIndex(decoded, interfaces=(interface,))
    cls = n.one([c for c in index.classes.values() if interface in c.interfaces
                 and {signature, 'systemReady()V'} <= {m.signature for m in c.methods}],
                'AOSP WindowManagerPolicy input owner')
    context = n.one(re.findall(r'^\.field(?![^\n]*\bstatic\b)[^\n]* ([\w$]+):Landroid/content/Context;$', cls.text, re.M), 'policy context field')
    return cls.path, cls.text, context


def build(port, settings, services, miui, core, hardware, out, discovery=None):
    n = helpers(port)
    out.mkdir(parents=True, exist_ok=True)
    discovery = discovery or discover_all(settings, services, miui, core, n)
    dispatch, policy, settings_contract = discovery
    _, _, context = policy
    manifests = validate_manifests(port, settings, core, settings_contract['activity'])
    config = json.loads(hardware.read_text())
    if (not re.fullmatch(r'[A-Za-z0-9_-]+', config['SLIDER_INPUT'])
            or type(config['SLIDER_SCAN']) is not int or not 1 <= config['SLIDER_SCAN'] <= 767
            or not re.fullmatch(r'/proc/[A-Za-z0-9_/-]+', config['SLIDER_PATH'])):
        raise RuntimeError('Invalid slider hardware profile')
    generated = out / 'generated'
    generated.mkdir(exist_ok=True)
    (generated / 'TristateHardware.java').write_text('''package com.android.internal.tristate;
public final class TristateHardware {
 public static final String INPUT = %s;
 public static final int SCAN = %d;
 public static final String PATH = %s;
 public static final String CONTEXT_FIELD = %s;
}
''' % (json.dumps(config['SLIDER_INPUT']), config['SLIDER_SCAN'], json.dumps(config['SLIDER_PATH']), json.dumps(context)))
    (generated / 'TristateActions.java').write_text('''package com.android.internal.tristate;
import android.content.Context;
import android.os.Bundle;
public final class TristateActions {
 public static boolean execute(Context context, String action, String source, Bundle extras) throws ReflectiveOperationException {
  if (TristateExtraActions.isExtra(action)) return TristateExtraActions.execute(context, action, extras);
  Class<?> owner = Class.forName(%s);
  Object instance = owner.getMethod(%s, Context.class).invoke(null, context);
  return (Boolean) owner.getMethod(%s, String.class, String.class, Bundle.class, boolean.class)
   .invoke(instance, action, source, extras, true);
 }
}
''' % (json.dumps(dispatch['owner']), json.dumps(dispatch['getter']), json.dumps(dispatch['method'])))
    (generated / 'TristateEntryContract.java').write_text(entry_contract(settings_contract))
    ui = ui_contract.discover(core / 'decoded', settings_contract['activity_path'])
    ui['resource_contract'] = ui_contract.validate_xml(port, core, ui)
    (generated / 'TristateUiContract.java').write_text(ui_contract.java(ui))
    payload = n.build_helpers(port, sorted((HERE / 'src').glob('*.java')) + sorted(generated.glob('*.java')), out / 'payload')
    (out / 'anchors.json').write_text(json.dumps({'dispatcher': dispatch, 'hardware': {k: config[k] for k in ('SLIDER_INPUT', 'SLIDER_SCAN', 'SLIDER_PATH')},
        'position_mapping': {'1': 'up', '2': 'middle', '3': 'down'}, 'defaults': ['silent', 'vibrate', 'ring'], 'context_field': context, 'settings': settings_contract, 'official_ui': ui, 'manifest_contracts': manifests}, indent=2))
    return payload


def install_selected(n, session, owner, payload, report, names):
    # Isolate selection in a tiny temporary tree, not a source/session snapshot.
    import tempfile
    with tempfile.TemporaryDirectory(prefix='tristate-helpers-') as tmp:
        selected = Path(tmp)
        for path in payload.glob('smali*/**/*.smali'):
            if any(path.stem == name or path.stem.startswith(name + '$') for name in names):
                target = selected / path.relative_to(payload)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(path.read_text())
        n.install_helpers(session, owner, selected, report)


def patch_services(port, session, payload, report, policy=None):
    n = helpers(port)
    path, before, _ = policy or discover_policy(session / 'decoded', n)
    after = before
    def ready(body):
        call = POLICY + '->initialize(Ljava/lang/Object;)V'
        if owned_hooks.initialization(body, n):
            return body
        updated = n.prepend(body, '    invoke-static/range {p0 .. p0}, ' + call)
        owned_hooks.initialization(updated, n)
        return updated
    after = n.edit_method(after, 'systemReady()V', ready)
    # The retired wake helper must not still invoke its old fixed slider mapping.
    for helper in (session / 'decoded').glob('smali*/**/OplusWakePolicy*.smali'):
        text = helper.read_text()
        for body in (m.group() for m in n.METHOD.finditer(text)):
            if (' inter' in body.splitlines()[0] or ' <init>(' in body.splitlines()[0] or ' refresh(' in body.splitlines()[0]):
                if re.search(r'invoke-[^\n]+->(?:slider|applySlider)\(', body):
                    raise RuntimeError('Retired wake slider branch is active; do not install two handlers')
        if re.search(r'invoke-[^\n]+->slider\(', text):
            raise RuntimeError('Retired wake slider branch is active; do not install two handlers')
        # Retire the owned fixed-ringer method itself. Its unused lambda may remain.
        if n.methods(text, 'applySlider()V'):
            method = n.one(n.methods(text, 'applySlider()V'), 'retired slider method')
            if 'setRingerModeInternal' not in method.group() and 'return-void' not in method.group():
                raise RuntimeError('Unknown retired slider implementation')
            updated = n.edit_method(text, 'applySlider()V', lambda b: b.splitlines()[0] + '\n    .locals 0\n    return-void\n.end method')
            n.record(session, helper, text, updated, report)
    n.record(session, path, before, after, report)
    install_selected(n, session, path, payload, report, ['TristateConfig', 'TristateHardware', 'TristateActions', 'TristateExtraActions', 'TristateInput', 'TristateInputGroups', 'TristatePolicy'])


def discover_settings(decoded, core, n):
    core_index = SemanticIndex(core, strings=('input_shortcut_support_ai_key',))
    activities = []
    for cls in core_index.classes.values():
        if 'input_shortcut_support_ai_key' not in cls.strings: continue
        for method in cls.methods:
            if method.signature != 'onCreate(Landroid/os/Bundle;)V': continue
            # FragmentManager's type/API contract distinguishes Settings from the guide.
            stock = ('ai key not support, finish!' in method.strings
                     and any(c.endswith('()Landroidx/fragment/app/FragmentManager;') for c in method.calls))
            owned = (PAGE + '->show(Landroid/app/Activity;)V' in method.calls
                     or any(c.endswith('()Landroidx/fragment/app/FragmentManager;') for c in method.calls)
                     and any(c.endswith('(Landroidx/fragment/app/FragmentManager;ILandroidx/fragment/app/Fragment;Ljava/lang/String;Z)V') for c in method.calls))
            if (stock or owned) and cls.parent + '->onCreate(Landroid/os/Bundle;)V' in method.calls:
                activities.append(cls)
    activity = n.one(activities, 'current SecurityCore AI settings Activity')
    index = SemanticIndex(decoded, prototypes=('(Ljava/util/List;)V',))
    method = n.one([m for m in index.methods if m.proto == '(Ljava/util/List;)V'
                   and 'static' not in m.flags
                   and 'Ljava/util/List;->remove(Ljava/lang/Object;)Z' in m.calls
                   and {('wifi_settings', 'I'), ('bluetooth_settings', 'I')} <= {(name, typ) for _, name, typ in m.fields}],
                  'Settings home header filtering method')
    owner = index.get_class(method.owner)
    owned_hooks.settings_parameters(method.body, n)
    owned_hooks.settings_exits(method.body, n)
    header_types = {typ for typ, name, kind in method.fields if (name, kind) == ('titleRes', 'I')}
    header = n.one(header_types, 'home Header runtime type')
    header_text = index.get_class(header).text
    for field, field_type in {'id': 'J', 'titleRes': 'I', 'title': 'Ljava/lang/CharSequence;',
                              'summaryRes': 'I', 'summary': 'Ljava/lang/CharSequence;', 'fragment': 'Ljava/lang/String;',
                              'intent': 'Landroid/content/Intent;', 'iconRes': 'I'}.items():
        if not re.search(r'^\.field public ' + re.escape(field + ':' + field_type) + '$', header_text, re.M):
            raise RuntimeError('Unsupported Settings Header field: ' + field)
    constructor = n.one(n.methods(header_text, '<init>()V'), 'Header default constructor')
    if ' public ' not in constructor.group().splitlines()[0]:
        raise RuntimeError('Header default constructor is not public')
    return {'owner': str(owner.path.relative_to(decoded)), 'method': method.signature,
            'header': header[1:-1].replace('/', '.'), 'activity': activity.owner[1:-1].replace('/', '.'),
            'activity_path': str(activity.path.relative_to(core)),
            'settings_index': index.summary(), 'core_index': core_index.summary(),
            'contracts': ['Header public fields and default constructor', 'List remove with WiFi/Bluetooth resource refs',
                          'AI feature string plus Activity lifecycle plus FragmentManager return type']}


def discover_all(settings, services, miui, core, n):
    # Complete semantic preflight before modifying any shared decoded session.
    dispatch = discover_dispatch(miui / 'decoded', n)
    policy = discover_policy(services / 'decoded', n)
    ready = n.one(n.methods(policy[1], 'systemReady()V'), 'base systemReady').group()
    owned_hooks.initialization(ready, n)
    return dispatch, policy, discover_settings(settings / 'decoded', core / 'decoded', n)


def entry_contract(contract):
    return '''package com.android.internal.tristate;
public final class TristateEntryContract {
 public static final String HEADER = %s;
 public static final String ACTIVITY = %s;
}
''' % (json.dumps(contract['header']), json.dumps(contract['activity']))


def patch_settings(port, session, core, payload, report, contract=None):
    n = helpers(port)
    decoded = session / 'decoded'
    contract = contract or discover_settings(decoded, core / 'decoded', n)
    path = decoded / contract['owner']
    before = path.read_text()
    call = 'Lcom/android/internal/tristate/TristateEntry;->ensure(Landroid/content/Context;Ljava/util/List;)V'
    def transform(body):
        if owned_hooks.settings_exits(body, n):
            return body
        # Add/rename after the stock removal gates have finished, on every normal exit.
        returns = list(re.finditer(r'(?m)^    return-void$', body))
        if not returns: raise RuntimeError('Home header filter has no normal exit')
        for match in reversed(returns):
            body = body[:match.start()] + '    invoke-static/range {p0 .. p1}, ' + call + '\n' + body[match.start():]
        owned_hooks.settings_exits(body, n)
        return body
    after = n.edit_method(before, contract['method'], transform)
    n.record(session, path, before, after, report)
    install_selected(n, session, path, payload, report, ['TristateEntry', 'TristateEntryContract'])
    report.mkdir(parents=True, exist_ok=True)
    (report / 'settings.json').write_text(json.dumps({'contract': contract, 'resources_changed': False,
        'missing_home_entry': 'created dynamically after stock filtering', 'search_index': 'unchanged'}, indent=2))


def patch_core(port, settings, session, payload, report, contract=None):
    n = helpers(port)
    contract = contract or discover_settings(settings / 'decoded', session / 'decoded', n)
    path = session / 'decoded' / contract['activity_path']
    before = path.read_text()
    ui = ui_contract.discover(session / 'decoded', contract['activity_path'])
    after = n.edit_method(before, 'onCreate(Landroid/os/Bundle;)V', lambda body: ui['activity_create'])
    n.record(session, path, before, after, report)
    fragment = session / 'decoded' / ui['fragment_path']
    fragment_before = fragment.read_text()
    def preferences(body):
        return (body.splitlines()[0] + '\n    .locals 0\n'
                '    invoke-static/range {p0 .. p0}, ' + PAGE + '->show(Ljava/lang/Object;)V\n'
                '    return-void\n.end method')
    def resume(body):
        return (body.splitlines()[0] + '\n    .locals 0\n'
                '    invoke-super/range {p0 .. p0}, ' + ui['fragment_parent'] + '->onResume()V\n'
                '    invoke-static/range {p0 .. p0}, ' + PAGE + '->refresh(Ljava/lang/Object;)V\n'
                '    return-void\n.end method')
    fragment_after = n.edit_method(fragment_before, ui['on_create_preferences'], preferences)
    fragment_after = n.edit_method(fragment_after, ui['on_resume'], resume)
    n.record(session, fragment, fragment_before, fragment_after, report)
    install_selected(n, session, path, payload, report, ['TristateConfig', 'TristatePage', 'TristateUiContract'])


def patch_all(port, settings, services, miui, core, hardware, report):
    for session in (settings, services, miui, core):
        if not (session/'ready').is_file() or not (session/'original.archive').is_file():
            raise RuntimeError('Expected current framework session: ' + str(session))
        if (session/'finalized').exists():
            raise RuntimeError('Framework session already finalized; open fresh current inputs: ' + str(session))
    report.mkdir(parents=True, exist_ok=True)
    discovery = discover_all(settings, services, miui, core, helpers(port))
    entry = policy_entry.discover(miui / 'decoded', services / 'decoded', helpers(port), discovery[1])
    native = helpers(port)
    # Reject a damaged pre-existing guard before any shared carrier is written.
    outer = (miui / 'decoded' / entry['path']).read_text()
    native.edit_method(outer, policy_entry.SIGNATURE, lambda body: policy_entry.add_outer_intercept(body, native))
    native.edit_method(discovery[1][1], policy_entry.SIGNATURE, lambda body: policy_entry.remove_base_intercept(body, native))
    payload = build(port, settings, services, miui, core, hardware, report / 'build', discovery)
    patch_services(port, services, payload, report / 'services', discovery[1])
    policy_entry.patch_miui_services(port, miui, services, report / 'policy-entry', discovery[1], entry)
    patch_settings(port, settings, core, payload, report / 'settings', discovery[2])
    patch_core(port, settings, core, payload, report / 'core', discovery[2])
    (report / 'result.json').write_text(json.dumps({'status': 'patched_current_shared_sessions',
        'defaults': ['silent', 'vibrate', 'ring'], 'new_signature': False, 'resources_changed': False,
        'finalizer': 'tools/apk_patcher.sh finalize', 'hardware_verified': False}, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('port', 'settings', 'services', 'miui', 'core', 'hardware', 'report'):
        p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args()
    try: patch_all(a.port, a.settings, a.services, a.miui, a.core, a.hardware, a.report)
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as error: raise SystemExit('三段键补丁停止：' + str(error))
