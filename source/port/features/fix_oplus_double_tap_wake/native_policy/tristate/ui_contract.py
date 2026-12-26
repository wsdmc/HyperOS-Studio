"""Discover the current ROM's official AI-key preference and MIUIX adapters."""
from collections import deque
from pathlib import Path
import json
import os
import re
import subprocess
import tempfile
import zipfile

from semantic_index import ClassInfo, INVOKE, one, resolve_class_paths

PAGE = 'Lcom/android/settings/tristate/TristatePage;'
CONTRACT = 'Lcom/android/settings/tristate/TristateUiContract;'


def _class(decoded, owner):
    path = one(resolve_class_paths(decoded, owner), owner)
    return ClassInfo(path, path.read_text())


def _optional_class(decoded, owner):
    paths = resolve_class_paths(decoded, owner)
    if not paths:
        return None
    path = one(paths, owner)
    return ClassInfo(path, path.read_text())


def _public(cls, signature):
    method = one((m for m in cls.methods if m.signature == signature), cls.owner + signature)
    if 'public' not in method.flags:
        raise RuntimeError('Official UI API is not public: ' + method.ref)
    return method


def _adapter(decoded, preference_owner, dropdown, group, xml):
    """Prove the live implementations, including when an owned contract exists."""
    pref = _class(decoded, preference_owner)
    if 'Lmiuix/appcompat/widget/Spinner;' not in dropdown.text:
        raise RuntimeError('Current drop-down no longer implements the MIUIX spinner contract')
    entries = one((m for m in dropdown.methods if m.proto == '([Ljava/lang/CharSequence;)V'
                   and 'Landroid/widget/ArrayAdapter;->clear()V' in m.calls
                   and 'Landroid/widget/ArrayAdapter;->addAll([Ljava/lang/Object;)V' in m.calls), 'drop-down display entries')
    values = one((m for m in dropdown.methods if m.proto == '([Ljava/lang/CharSequence;)V'
                  and any(c.endswith('->notifyDataSetChanged()V') for c in m.calls)
                  and 'Landroid/widget/ArrayAdapter;->clear()V' not in m.calls), 'drop-down stored values')
    selected = one((m for m in dropdown.methods if m.proto == '(Ljava/lang/String;)V'
                    and preference_owner + '->persistString(Ljava/lang/String;)Z' in m.calls), 'drop-down selected value')
    add = one((m for m in group.methods if m.proto == '(' + preference_owner + ')Z'
               and 'Ljava/util/ArrayList;->add(ILjava/lang/Object;)V' in m.calls
               and any('->onAttachedToHierarchy(' in c for c in m.calls)), 'add preference')
    clear = one((m for m in group.methods if m.proto == '()V'
                 and 'Ljava/util/ArrayList;->get(I)Ljava/lang/Object;' in m.calls
                 and preference_owner + '->notifyHierarchyChanged()V' in m.calls
                 and any(c.startswith(group.owner + '->') and c.endswith('(' + preference_owner + ')Z') for c in m.calls)), 'remove all preferences')
    for method in (entries, values, selected, add, clear):
        if 'public' not in method.flags or {'static', 'abstract'} & method.flags:
            raise RuntimeError('MIUIX adapter is not a public instance implementation: ' + method.ref)
    _public(dropdown, '<init>(Landroid/content/Context;)V')
    _public(pref, '<init>(Landroid/content/Context;Landroid/util/AttributeSet;)V')
    for signature in ('setKey(Ljava/lang/String;)V', 'setTitle(Ljava/lang/CharSequence;)V', 'setSummary(Ljava/lang/CharSequence;)V',
                      'setOrder(I)V', 'setPersistent(Z)V', 'setSelectable(Z)V', 'setIconSpaceReserved(Z)V'):
        method = _public(pref, signature)
        if 'static' in method.flags:
            raise RuntimeError('Preference setter is static: ' + method.ref)
    for setter in ('setOnPreferenceChangeListener', 'setOnPreferenceClickListener'):
        method = one((m for m in pref.methods if m.name == setter), setter)
        if 'public' not in method.flags or 'static' in method.flags:
            raise RuntimeError('Preference listener setter is not a public instance API: ' + method.ref)
        listener = _class(decoded, one(re.findall(r'\((L[^;]+;)\)V', method.proto), setter + ' type'))
        callback = one((m for m in listener.methods if m.proto.endswith(')Z') and 'abstract' in m.flags), setter + ' callback')
        expected = '(' + preference_owner + ('Ljava/lang/Object;' if setter == 'setOnPreferenceChangeListener' else '') + ')Z'
        if callback.proto != expected or 'public' not in callback.flags or 'interface' not in listener.text.splitlines()[0].split():
            raise RuntimeError('Unsupported Preference listener callback: ' + callback.ref)
    return {'PREFERENCE': preference_owner[1:-1].replace('/', '.'), 'DROPDOWN': dropdown.owner[1:-1].replace('/', '.'),
            'ADD': add.name, 'REMOVE_ALL': clear.name, 'SET_ENTRIES': entries.name,
            'SET_VALUES': values.name, 'SET_VALUE': selected.name, 'XML': xml}


def _owned_lifecycle(method, targets):
    """An owned marker cannot authorize discarding later ROM/patch additions."""
    if 'public' not in method.flags or {'static', 'abstract'} & method.flags:
        raise RuntimeError('Owned UI lifecycle is not a public instance override: ' + method.ref)
    count = one(re.findall(r'^\s*\.(locals|registers) (\d+)\s*$', method.body, re.M), 'owned lifecycle registers')
    words = 3 if method.name == 'onCreatePreferences' else 1
    locals_count = int(count[1]) if count[0] == 'locals' else int(count[1]) - words
    if locals_count < 0:
        raise RuntimeError('Invalid owned lifecycle registers')
    rows = []
    depth = 0
    for line in method.body.splitlines()[1:]:
        line = line.strip()
        if line.startswith(('.annotation', '.subannotation')):
            depth += 1
        elif line.startswith(('.end annotation', '.end subannotation')):
            depth -= 1
        elif not depth and line and not line.startswith(('.', '#')):
            rows.append(line)
    if len(rows) != len(targets) + 1 or rows[-1] != 'return-void':
        raise RuntimeError('Owned UI lifecycle has additional or incomplete logic: ' + method.ref)
    for row, (kind, target) in zip(rows, targets):
        match = re.fullmatch(r'invoke-' + kind + r'(?:/range)? \{([vp]\d+)(?: \.\. ([vp]\d+))?\}, ' + re.escape(target), row)
        def receiver(reg):
            return reg == 'p0' or reg == 'v' + str(locals_count)
        if not match or not receiver(match[1]) or match[2] and not receiver(match[2]):
            raise RuntimeError('Owned UI lifecycle invocation changed: ' + method.ref)


def discover(decoded, activity_path):
    """Returns current method names; never reuses a stored ROM's obfuscated names."""
    decoded = Path(decoded)
    activity = ClassInfo(decoded / activity_path, (decoded / activity_path).read_text())
    create = one((m for m in activity.methods if m.signature == 'onCreate(Landroid/os/Bundle;)V'), 'Activity onCreate')
    const_owners = sorted(set(re.findall(r'const-class [vp]\d+, (L[^;]+;)', create.body)))
    pref_fragments = []
    for owner in const_owners:
        cls = _optional_class(decoded, owner)
        if cls is not None and any(m.signature == 'onCreatePreferences(Landroid/os/Bundle;Ljava/lang/String;)V' for m in cls.methods):
            pref_fragments.append(cls)
    if len(pref_fragments) > 1:
        def _is_target_fragment(cls):
            m = cls.method('onCreatePreferences(Landroid/os/Bundle;Ljava/lang/String;)V')
            return (PAGE + '->show(Ljava/lang/Object;)V' in m.calls
                    or ({'gesture_shortcut_ai_key_option1', 'gesture_shortcut_ai_key_option2'} <= m.strings
                        and any(c.endswith('->addPreferencesFromResource(I)V') for c in m.calls)))
        pref_fragments = [cls for cls in pref_fragments if _is_target_fragment(cls)]
    fragment = one(pref_fragments, 'official AI key PreferenceFragment')
    preferences = one((m for m in fragment.methods if m.signature == 'onCreatePreferences(Landroid/os/Bundle;Ljava/lang/String;)V'), 'Preference lifecycle')
    owned = PAGE + '->show(Ljava/lang/Object;)V' in preferences.calls
    if owned:
        _owned_lifecycle(preferences, [('static', PAGE + '->show(Ljava/lang/Object;)V')])
        resume = one((m for m in fragment.methods if m.signature == 'onResume()V'), 'owned Fragment onResume')
        _owned_lifecycle(resume, [('super', fragment.parent + '->onResume()V'),
                                  ('static', PAGE + '->refresh(Ljava/lang/Object;)V')])
        # A repeated patch reads only the named contract installed in this same
        # shared session. This supports idempotence, not an archived DEX fallback.
        previous = _class(decoded, CONTRACT)
        strings = dict(re.findall(r'^\.field public static final (\w+):Ljava/lang/String; = "([^"\n]+)"$', previous.text, re.M))
        xml = int(one(re.findall(r'^\.field public static final XML:I = (0x[0-9a-f]+|\d+)$', previous.text, re.M), 'owned XML'), 0)
        required = {'PREFERENCE', 'DROPDOWN', 'ADD', 'REMOVE_ALL', 'SET_ENTRIES', 'SET_VALUES', 'SET_VALUE'}
        if set(strings) != required:
            raise RuntimeError('Incomplete current-session official UI contract')
        # Old names only seed local class lookups. Recompute every method name
        # from this input's implementations; missing/ambiguous APIs stop the patch.
        preference_owner = 'L' + strings['PREFERENCE'].replace('.', '/') + ';'
        dropdown = _class(decoded, 'L' + strings['DROPDOWN'].replace('.', '/') + ';')
        pref = _class(decoded, preference_owner)
        parent = _public(pref, 'getParent()' + one(
            (m.proto.split(')')[1] for m in pref.methods if m.name == 'getParent' and m.proto.startswith('()')),
            'current PreferenceGroup return type'))
        if 'static' in parent.flags:
            raise RuntimeError('Current Preference getParent is static')
        group = _class(decoded, parent.proto.split(')')[1])
        adapter = _adapter(decoded, preference_owner, dropdown, group, xml)
    else:
        if not {'gesture_shortcut_ai_key_option1', 'gesture_shortcut_ai_key_option2'} <= preferences.strings:
            raise RuntimeError('Expected official AI key preference rows')
        # Locate the XML by the argument loaded immediately before inflation;
        # neither the resource ID nor parameter register names are hardcoded.
        loads = re.findall(r'const(?:/16)? ([vp]\d+), (0x[0-9a-f]+)\s+invoke-virtual(?:/range)? \{([^}]+)\}, L[^;]+;->addPreferencesFromResource\(I\)V', preferences.body)
        xml = int(one((value for reg, value, args in loads if args.strip().split(',')[-1].strip() == reg), 'official XML resource'), 0)
        calls = list(INVOKE.finditer(preferences.body))
        preference_owner = one({m[4].split(')')[1] for m in calls if m[3] == 'findPreference'}, 'Preference API owner')
        dropdown_owners = {m[2] for m in calls if m[4] == '([Ljava/lang/CharSequence;)V'}
        dropdown = one((_class(decoded, owner) for owner in dropdown_owners
                        if 'Lmiuix/appcompat/widget/Spinner;' in _class(decoded, owner).text), 'MIUIX spinner preference')
        group_owner = one({m[2] for m in calls if m[4] == '(' + preference_owner + ')Z'
                           and any(x.endswith('->getParent()' + m[2]) for method in _class(decoded, m[2]).methods for x in method.calls)}, 'PreferenceGroup owner')
        group = _class(decoded, group_owner)
        adapter = _adapter(decoded, preference_owner, dropdown, group, xml)
    return {'fragment': fragment.owner, 'fragment_path': fragment.path.relative_to(decoded).as_posix(),
            'fragment_parent': fragment.parent, 'adapter': adapter,
            'activity_create': activity_create(create.body, fragment.owner),
            'on_create_preferences': 'onCreatePreferences(Landroid/os/Bundle;Ljava/lang/String;)V',
            'on_resume': 'onResume()V', 'owned': owned}


def _verify_activity_create(body):
    """Ensure no dangling branch/catch labels and all read registers are initialized."""
    if re.search(r'^\s*\.(?:packed|sparse)-switch', body, re.M):
        raise RuntimeError('Unsupported switch in Activity onCreate')
    decl = one(re.findall(r'^\s*\.(locals|registers)\s+(\d+)\s*(?:#[^\n]*)?$', body, re.M), 'Activity onCreate registers')
    param_words = 2
    locals_count = int(decl[1]) if decl[0] == 'locals' else int(decl[1]) - param_words
    if locals_count < 0:
        raise RuntimeError('Invalid Activity onCreate register frame')

    def phys(reg):
        idx = int(reg[1:]) + (locals_count if reg.startswith('p') else 0)
        if idx < 0 or idx >= locals_count + param_words:
            raise RuntimeError('Register outside Activity onCreate frame: ' + reg)
        return idx

    code, labels = [], {}
    depth = 0
    for raw in body.splitlines()[1:]:
        line = re.sub(r'#[^\n]*', '', raw).strip()
        if line.startswith(('.annotation', '.subannotation', '.array-data')):
            depth += 1
        elif line.startswith(('.end annotation', '.end subannotation', '.end array-data')):
            depth -= 1
        elif not depth and line.startswith(':'):
            labels[line.split()[0]] = len(code)
        elif not depth and line and not line.startswith('.'):
            code.append(line)
    if not code:
        raise RuntimeError('Empty Activity onCreate')

    for catch_lbl in re.findall(r'^\s*\.catch[^\n]*\}\s*(:\S+)', body, re.M):
        if catch_lbl not in labels:
            raise RuntimeError('Dangling catch target in Activity onCreate: ' + catch_lbl)
    for try_lbl in re.findall(r'^\s*\.catch[^\n]*\{(:\S+)\s*\.\.\s*(:\S+)\}', body, re.M):
        if try_lbl[0] not in labels or try_lbl[1] not in labels:
            raise RuntimeError('Dangling try range in Activity onCreate')

    states = {0: frozenset({locals_count, locals_count + 1})}
    work = deque([0])
    while work:
        i = work.popleft()
        if i >= len(code):
            raise RuntimeError('Activity onCreate falls off end')
        line = code[i]
        cur = states[i]
        nxt = set(cur)
        op = line.split()[0]
        m_inv = INVOKE.match(line)
        if m_inv:
            raw_args = m_inv[1].strip()
            if '..' in raw_args:
                a, b = [phys(x.strip()) for x in raw_args.split('..')]
                used = list(range(a, b + 1))
            else:
                used = [phys(x.strip()) for x in raw_args.split(',') if x.strip()]
            if not set(used) <= cur:
                raise RuntimeError('Uninitialized register in Activity onCreate invoke: ' + line)
        elif op in ('return-void', 'nop') or op.startswith('goto'):
            pass
        elif op.startswith(('return-', 'throw', 'monitor-', 'check-cast', 'sput')):
            r = re.match(r'\S+\s+([vp]\d+)\b', line)[1]
            if phys(r) not in cur:
                raise RuntimeError('Uninitialized register in Activity onCreate: ' + line)
            if '-wide' in op and (phys(r) + 1) not in cur:
                raise RuntimeError('Uninitialized wide register in Activity onCreate: ' + line)
        elif op.startswith(('if-eqz', 'if-nez', 'if-ltz', 'if-gez', 'if-gtz', 'if-lez')):
            r = re.match(r'\S+\s+([vp]\d+),', line)[1]
            if phys(r) not in cur:
                raise RuntimeError('Uninitialized branch register in Activity onCreate: ' + line)
        elif op.startswith(('if-', 'iput')):
            m2 = re.match(r'\S+\s+([vp]\d+),\s*([vp]\d+),', line)
            if phys(m2[1]) not in cur or phys(m2[2]) not in cur:
                raise RuntimeError('Uninitialized registers in Activity onCreate: ' + line)
        elif op.startswith(('const', 'sget', 'new-instance', 'move-result', 'move-exception')):
            r = re.match(r'\S+\s+([vp]\d+)\b', line)[1]
            p = phys(r)
            nxt.add(p)
            if '-wide' in op:
                nxt.add(p + 1)
        elif op.startswith(('move', 'iget', 'new-array', 'instance-of', 'array-length', 'neg-', 'not-',
                            'int-to-', 'long-to-', 'float-to-', 'double-to-')):
            m2 = re.match(r'\S+\s+([vp]\d+),\s*([vp]\d+)\b', line)
            if phys(m2[2]) not in cur:
                raise RuntimeError('Uninitialized source register in Activity onCreate: ' + line)
            p = phys(m2[1])
            nxt.add(p)
            if '-wide' in op or op.endswith(('-long', '-double')):
                nxt.add(p + 1)
        elif '/2addr' in op:
            m2 = re.match(r'\S+\s+([vp]\d+),\s*([vp]\d+)\b', line)
            if phys(m2[1]) not in cur or phys(m2[2]) not in cur:
                raise RuntimeError('Uninitialized 2addr register in Activity onCreate: ' + line)
            nxt.add(phys(m2[1]))
        elif '/lit' in op:
            m2 = re.match(r'\S+\s+([vp]\d+),\s*([vp]\d+),', line)
            if phys(m2[2]) not in cur:
                raise RuntimeError('Uninitialized lit register in Activity onCreate: ' + line)
            nxt.add(phys(m2[1]))

        if op.startswith(('return', 'throw')):
            succ = []
        elif op.startswith('goto'):
            lbl = line.split()[-1]
            if lbl not in labels:
                raise RuntimeError('Dangling goto label in Activity onCreate: ' + lbl)
            succ = [labels[lbl]]
        elif op.startswith('if-'):
            lbl = line.split()[-1]
            if lbl not in labels:
                raise RuntimeError('Dangling branch label in Activity onCreate: ' + lbl)
            succ = [i + 1, labels[lbl]]
        else:
            succ = [i + 1]

        frozen = frozenset(nxt)
        for s in succ:
            joined = frozen if s not in states else (states[s] & frozen)
            if s not in states or joined != states[s]:
                states[s] = joined
                work.append(s)


def activity_create(body, fragment_owner=None):
    """Keep the official FragmentManager path, removing feature gate and optional V2/MiAiItemUtils redirect."""
    if 'ai key not support, finish!' not in body:
        if PAGE + '->show' in body:
            raise RuntimeError('Use the unmodified current ROM Activity, not the retired custom UI')
        if 'miui.hardware.input.shortcut.MiAiItemUtils' in body:
            raise RuntimeError('Activity retains MiAiItemUtils branch without feature gate')
        if fragment_owner is not None:
            owners = set(re.findall(r'const-class [vp]\d+, (L[^;]+;)', body))
            if owners != {fragment_owner}:
                raise RuntimeError('Activity onCreate does not uniquely select official fragment')
        _verify_activity_create(body)
        return body
    gate = re.compile(r'(?ms)^    sget-boolean ([vp]\d+), L[^;]+;->[\w$]+:Z\s+if-nez \1, (:\w+).*?^    \2\s*\n')
    match = one(gate.finditer(body), 'official Activity feature gate')
    if '"ai key not support, finish!"' not in match.group():
        raise RuntimeError('Unsupported official Activity feature gate')
    calls = list(INVOKE.finditer(match.group()))
    if len(calls) != 2 or not all(m[3] in {'i', 'finish'} for m in calls):
        raise RuntimeError('Additional logic inside official Activity feature gate')
    tail = body[match.end():]
    if fragment_owner is None:
        fragment_owner = one(set(re.findall(r'const-class [vp]\d+, (L[^;]+;)', tail)), 'official Activity fragment')
    if (re.match(r'    const-class [vp]\d+, ' + re.escape(fragment_owner) + r'\s*\n', tail)
            and 'miui.hardware.input.shortcut.MiAiItemUtils' not in tail
            and set(re.findall(r'const-class [vp]\d+, (L[^;]+;)', tail)) == {fragment_owner}):
        updated = body[:match.start()] + tail
        _verify_activity_create(updated)
        return updated
    fm_re = re.compile(r'(?m)^    invoke-virtual(?:/range)? \{[^}]+\}, L[^;]+;->[\w$]+\(\)Landroidx/fragment/app/FragmentManager;$')
    fm_match = one(fm_re.finditer(body, match.end()), 'official Activity FragmentManager lookup')
    pre_fm = body[match.end():fm_match.start()]
    for raw in pre_fm.splitlines():
        s = re.sub(r'#[^\n]*', '', raw).strip()
        if not s or s.startswith(':'):
            continue
        if s.startswith(('.catch', '.packed-switch', '.sparse-switch')):
            raise RuntimeError('Unsupported exception/switch block before FragmentManager')
        if not s.startswith('.') and s.split()[0].startswith(('iput', 'sput', 'aput', 'monitor-', 'throw', 'new-instance', 'new-array', 'filled-new-array')):
            raise RuntimeError('Unexpected state mutation before FragmentManager: ' + s)
    for m in INVOKE.finditer(pre_fm):
        _, inv_owner, inv_name, inv_proto = m[1], m[2], m[3], m[4]
        allowed = ((inv_name == 'getIntent' and inv_proto == '()Landroid/content/Intent;')
                   or inv_proto == '(Landroid/content/Intent;)Z'
                   or (inv_name == 'finish' and inv_proto == '()V')
                   or (inv_proto == '(Ljava/lang/String;)Ljava/lang/Class;'
                       and 'miui.hardware.input.shortcut.MiAiItemUtils' in pre_fm)
                   or (inv_owner == 'Ljava/lang/Class;' and inv_name == 'getName' and inv_proto == '()Ljava/lang/String;'))
        if not allowed:
            raise RuntimeError('Additional logic before FragmentManager: ' + inv_owner + '->' + inv_name + inv_proto)
    direct_re = re.compile(
        r'const-class ([vp]\d+), ' + re.escape(fragment_owner) +
        r'(?:\s|\.(?:line)\b[^\n]*|#[^\n]*)*'
        r'invoke-virtual(?:/range)? \{\1(?: \.\. \1)?\}, Ljava/lang/Class;->getName\(\)Ljava/lang/String;'
        r'(?:\s|\.(?:line)\b[^\n]*|#[^\n]*)*'
        r'move-result-object ([vp]\d+)'
    )
    dm = list(direct_re.finditer(pre_fm))
    if len(dm) == 1:
        cls_reg, name_reg = dm[0][1], dm[0][2]
    else:
        cm = one(re.finditer(r'const-class ([vp]\d+), ' + re.escape(fragment_owner), pre_fm), 'target fragment const-class')
        tm = one(re.finditer(
            r'invoke-virtual(?:/range)? \{([vp]\d+)(?: \.\. \1)?\}, Ljava/lang/Class;->getName\(\)Ljava/lang/String;'
            r'(?:\s|\.(?:line)\b[^\n]*|#[^\n]*)*'
            r'move-result-object ([vp]\d+)\s*(?::\w+\s*)*$',
            pre_fm
        ), 'shared fragment Class.getName')
        if cm[1] != tm[1]:
            raise RuntimeError('Mismatched fragment class register before Class.getName')
        cls_reg, name_reg = cm[1], tm[2]
    replacement = (
        f'    const-class {cls_reg}, {fragment_owner}\n\n'
        f'    invoke-virtual {{{cls_reg}}}, Ljava/lang/Class;->getName()Ljava/lang/String;\n\n'
        f'    move-result-object {name_reg}\n\n'
    )
    updated = body[:match.start()] + replacement + body[fm_match.start():]
    _verify_activity_create(updated)
    return updated


def java(contract):
    lines = ['package com.android.settings.tristate;', 'public final class TristateUiContract {']
    for key, value in sorted(contract['adapter'].items()):
        kind = 'int' if type(value) is int else 'String'
        lines.append(' public static final %s %s = %s;' % (kind, key, json.dumps(value)))
    return '\n'.join(lines + ['}', ''])


def validate_xml_dump(resources, xml):
    """Resolve the actual ID's file entries; resource names and offsets may move."""
    entries = []
    active = False
    matches = 0
    for line in resources.splitlines():
        resource = re.fullmatch(r'    resource (0x[0-9a-fA-F]+) (\S+)(?: .*)?', line)
        if resource:
            active = int(resource[1], 16) == xml
            matches += int(active)
            if active and not resource[2].startswith('xml/'):
                raise RuntimeError('Current AI preference resource is not XML')
        elif active and '(file)' in line:
            match = re.fullmatch(r'      \([^)]*\) \(file\) (res/\S+)(?: type=XML)?', line)
            if not match or '..' in match[1].split('/'):
                raise RuntimeError('Unsupported current XML resource entry')
            entries.append(match[1])
    if not entries or matches != 1:
        raise RuntimeError('Current AI preference XML resource missing or ambiguous')
    return sorted(set(entries))


def validate_xml_tree(tree):
    from manifest_contract import elements
    nodes = elements(tree)
    for key in ('gesture_shortcut_ai_key_option1', 'gesture_shortcut_ai_key_option2'):
        matches = [node for node in nodes if node['attrs'].get('android:key') == key]
        if len(matches) != 1 or not matches[0]['tag'].endswith('DropDownPreference'):
            raise RuntimeError('Current AI preference XML row missing/ambiguous/unsupported: ' + key)


def validate_xml(port, core, contract):
    """Use the framework's aapt2 against this run's original APK before mutation."""
    archive = Path(core) / 'original.archive'
    commands = []
    with tempfile.TemporaryDirectory(prefix='tristate-ui-resource-') as tmp:
        aapt_entry = 'prebuilt/windows/aapt2.exe' if os.name == 'nt' else 'prebuilt/linux/aapt2'
        aapt = Path(tmp) / ('aapt2.exe' if os.name == 'nt' else 'aapt2')
        with zipfile.ZipFile(Path(port) / 'host_tools/apktool_3.0.3.jar') as tool:
            aapt.write_bytes(tool.read(aapt_entry))
        aapt.chmod(0o755)
        def dump(*arguments):
            command = [str(aapt), 'dump', *arguments]
            result = subprocess.run(command, text=True, encoding='utf-8', errors='replace', capture_output=True, check=True)
            commands.append({'command': command, 'exit_code': result.returncode})
            return result.stdout
        entries = validate_xml_dump(dump('resources', str(archive)), contract['adapter']['XML'])
        for entry in entries:
            validate_xml_tree(dump('xmltree', str(archive), '--file', entry))
    return {'xml': contract['adapter']['XML'], 'entries': entries, 'current_original_archive': True,
            'rows': ['gesture_shortcut_ai_key_option1', 'gesture_shortcut_ai_key_option2'], 'commands': commands}
