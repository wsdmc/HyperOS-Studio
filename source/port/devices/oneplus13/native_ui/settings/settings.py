#!/usr/bin/env python3
"""Filter three OnePlus entries at Settings' own Activity tile discovery boundary."""
import argparse
import re
import sys
from pathlib import Path


OWNER = 'Lcom/android/settingslib/drawer/TileUtils;'
ACTION = 'com.android.settings.MANUFACTURER_APPLICATION_SETTING'
INTENT = 'Landroid/content/Intent;'
INFO = 'Landroid/content/pm/ActivityInfo;'
LIST = 'Ljava/util/List;'
STRING = 'Ljava/lang/String;'
CONTEXT = 'Landroid/content/Context;'
USER = 'Landroid/os/UserHandle;'
MAP = 'Ljava/util/Map;'
BUNDLE = 'Landroid/os/Bundle;'
ARGS = CONTEXT + USER + MAP + STRING + LIST + INTENT
GET = 'getCategories(' + CONTEXT + MAP + ')' + LIST
DISPATCH = 'loadTilesForAction(' + CONTEXT + USER + STRING + MAP + STRING + LIST + 'Z)V'
ACT = 'loadActivityTiles(' + ARGS + ')V'
PROV = 'loadProviderTiles(' + ARGS + ')V'
TILE = 'loadTile(' + USER + MAP + STRING + LIST + INTENT + BUNDLE + 'Landroid/content/pm/ComponentInfo;)V'
PRED = 'op13SkipManufacturerActivity(' + INTENT + INFO + ')Z'
REG = r'[vp]\d+'
LABEL = r':[\w.$-]+'
ACTION_LINE = rf'const-string(?:/jumbo)? ({REG}), "{re.escape(ACTION)}"'
QUERY = (r'invoke-virtual(?:/range)? \{([^}]+)\}, Landroid/content/pm/PackageManager;'
         r'->queryIntentActivitiesAsUser\(Landroid/content/Intent;(?:I|Landroid/content/pm/PackageManager'
         r'\$ResolveInfoFlags;)I\)Ljava/util/List;')

# No classes are injected. This method reads the exact query Intent and ActivityInfo.
HELPER = f""".method private static {PRED}
    .locals 2

    if-eqz p0, :op13_keep
    if-eqz p1, :op13_keep

    invoke-virtual {{p0}}, Landroid/content/Intent;->getAction()Ljava/lang/String;
    move-result-object v0
    const-string v1, "{ACTION}"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :op13_keep

    invoke-virtual {{p0}}, Landroid/content/Intent;->getPackage()Ljava/lang/String;
    move-result-object v0
    if-nez v0, :op13_keep
    invoke-virtual {{p0}}, Landroid/content/Intent;->getComponent()Landroid/content/ComponentName;
    move-result-object v0
    if-nez v0, :op13_keep
    invoke-virtual {{p0}}, Landroid/content/Intent;->getSelector()Landroid/content/Intent;
    move-result-object v0
    if-nez v0, :op13_keep

    iget-object v0, p1, Landroid/content/pm/PackageItemInfo;->packageName:Ljava/lang/String;
    const-string v1, "com.finshell.wallet"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :op13_hide
    const-string v1, "com.oneplus.gallery"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :op13_hide
    const-string v1, "com.heytap.tas"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :op13_keep
    iget-object v0, p1, Landroid/content/pm/PackageItemInfo;->name:Ljava/lang/String;
    const-string v1, "com.nearme.basewallet.SysSettingWarrantyActivity"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    return v0

    :op13_hide
    const/4 v0, 0x1
    return v0
    :op13_keep
    const/4 v0, 0x0
    return v0
.end method"""


class Unsupported(ValueError):
    pass


def need(check, why):
    if not check:
        raise Unsupported(why)


def method(text, sig):
    pattern = r'^\.method[^\n]* ' + re.escape(sig) + r'[ \t]*\n.*?^\.end method[ \t]*$'
    matches = list(re.finditer(pattern, text, re.M | re.S))
    need(len(matches) == 1, f'expected one method {sig}, found {len(matches)}')
    return matches[0]


def ops(body):
    """Skip debug/directive lines; keep source index for the one insertion."""
    result = []
    annotations = 0
    for i, line in enumerate(body.splitlines(keepends=True)):
        s = line.strip()
        if s.startswith(('.annotation ', '.subannotation ')):
            annotations += 1
        if not annotations and s and not s.startswith(('.', '#')):
            result.append((s, i))
        if s.startswith(('.end annotation', '.end subannotation')):
            annotations -= 1
    need(annotations == 0, 'unbalanced annotation')
    return result


def unique(lines, pattern, hint):
    matches = [(i, m) for i, (s, _) in enumerate(lines) if (m := re.fullmatch(pattern, s))]
    need(len(matches) == 1, f'expected one {hint}, found {len(matches)}')
    return matches[0]


def registers(spec):
    if ' .. ' in spec:
        first, last = spec.split(' .. ')
        need(first[0] == last[0], 'unsupported mixed register range')
        return [first[0] + str(i) for i in range(int(first[1:]), int(last[1:]) + 1)]
    return [r.strip() for r in spec.split(',')]


def static_call(sig):
    return r'invoke-static(?:/range)? \{([^}]+)\}, ' + re.escape(OWNER + '->' + sig)


def check_dispatch(text):
    items = ops(method(text, GET).group())
    i, match = unique(items, ACTION_LINE, 'manufacturer action in getCategories')
    call = re.fullmatch(static_call(DISPATCH), items[i + 1][0])
    need(call and registers(call[1])[2] == match[1], 'manufacturer action no longer feeds loadTilesForAction')
    items = ops(method(text, DISPATCH).group())
    ai, ac = unique(items, static_call(ACT), 'activity dispatch')
    pi, pc = unique(items, static_call(PROV), 'provider dispatch')
    need(ai < pi and registers(ac[1]) == registers(pc[1]), 'activity/provider dispatch no longer shares its intent')
    intent = registers(ac[1])[-1]
    ci, _ = unique(items, r'invoke-direct \{' + intent + ', ' + REG + r'\}, '
                   + re.escape(INTENT + '-><init>(' + STRING + ')V'), 'dispatch Intent constructor')
    need(ci < ai, 'dispatch Intent no longer reaches activity discovery')


def loc_count(body, nargs):
    defs = re.findall(r'^\s*\.(locals|registers)\s+(\d+)\s*$', body, re.M)
    need(len(defs) == 1, 'missing register declaration')
    kind, n = defs[0]
    return int(n) - (nargs if kind == 'registers' else 0)


def physical(reg, locals_):
    return int(reg[1:]) + (locals_ if reg.startswith('p') else 0)


def canonical_helper(body):
    """Baksmali renames branch labels and may render jumbo string instructions."""
    need(re.search(r'^\.method private static ' + re.escape(PRED) + '$', body, re.M),
         'helper declaration changed')
    need(loc_count(body, 2) == 2, 'helper register count changed')
    lines = [s for s, _ in ops(body)]
    labels = {s: str(i) for i, s in enumerate(s for s in lines if s.startswith(':'))}
    norm = []
    for s in lines:
        if s in labels:
            norm.append('@' + labels[s])
        elif s.startswith('if-'):
            head, label = s.rsplit(', ', 1)
            need(label in labels, 'missing helper branch destination')
            norm.append(head + ', @' + labels[label])
        else:
            norm.append(s.replace('const-string/jumbo ', 'const-string '))
    return norm


def update(text):
    need(re.search(r'^\.class [^\n]*' + re.escape(OWNER) + r'[ \t]*$', text, re.M), 'wrong class')
    check_dispatch(text)
    fn = method(text, ACT)
    body = fn.group()
    items = ops(body)
    qi, q = unique(items, QUERY, 'activity query')
    regs = registers(q[1])
    need(len(regs) == 4, 'unsupported activity query argument layout')
    intent = regs[1]
    locals_ = loc_count(body, 6)
    need(physical(intent, locals_) == locals_ + 5, 'query no longer uses the incoming Intent')
    ri, cast = unique(items, rf'check-cast ({REG}), Landroid/content/pm/ResolveInfo;', 'ResolveInfo cast')
    ix, info = unique(items, rf'iget-object ({REG}), ({REG}), Landroid/content/pm/ResolveInfo;'
                      r'->activityInfo:Landroid/content/pm/ActivityInfo;', 'ActivityInfo extraction')
    mi, meta = unique(items, rf'iget-object ({REG}), ({REG}), Landroid/content/pm/ActivityInfo;'
                      r'->metaData:Landroid/os/Bundle;', 'activity metadata read')
    ti, call = unique(items, static_call(TILE), 'activity-to-loadTile handoff')
    tr = registers(call[1])
    need(qi < ri < ix < mi < ti and info[2] == cast[1] and info[1] == meta[2] and
         len(tr) == 7 and tr[-2:] == [meta[1], info[1]], 'unexpected ResolveInfo to activity tile data flow')
    # Continue at the very same iterator head that the original non-system branch and loadTile tail use.
    hi, has = unique(items, r'invoke-interface \{(' + REG + r')\}, Ljava/util/Iterator;->hasNext\(\)Z',
                     'activity iterator head')
    ni, nex = unique(items, r'invoke-interface \{(' + REG + r')\}, Ljava/util/Iterator;->next\(\)Ljava/lang/Object;',
                     'activity iterator next')
    need(0 < hi < ni < ri and has[1] == nex[1], 'changed activity iterator')
    # Baksmali emits different names (:cond_N, :goto_N) for two branches to the
    # same instruction. Collect only consecutive aliases directly on hasNext().
    loop_labels = set()
    li = hi - 1
    while li >= 0 and re.fullmatch(LABEL, items[li][0]):
        loop_labels.add(items[li][0])
        li -= 1
    tail = re.fullmatch(r'goto(?:/16|/32)? (' + LABEL + ')', items[ti + 1][0])
    need(tail and tail[1] in loop_labels, 'missing original loop back edge')
    loop = tail[1]
    # Metadata dest is dead until its next unconditional definition (the original iget).
    # Reusing it avoids shifting any original register, debug range, or parameter.
    scratch, activity = meta[1], info[1]
    ir, ar, sr = (physical(r, locals_) for r in (intent, activity, scratch))
    need(0 <= min(ir, ar, sr) and max(ir, ar) <= 15 and sr <= 255 and sr not in (ir, ar),
         'unencodable or live predicate registers')
    guard = [f'invoke-static {{{intent}, {activity}}}, {OWNER}->{PRED}',
             f'move-result {scratch}', f'if-nez {scratch}, {loop}']
    active = PRED in text
    if active:
        hp = method(text, PRED)
        need(text.count(PRED) == 2 and canonical_helper(hp.group()) == canonical_helper(HELPER),
             'helper altered or used outside its one activity call site')
        seen = [s for s, _ in items[ix + 1:mi]]
        branch = re.fullmatch('if-nez ' + scratch + ', (' + LABEL + ')', seen[-1]) if seen else None
        need(len(seen) == 3 and seen[:2] == guard[:2] and branch and branch[1] in loop_labels,
             'unexpected guard or control flow at activity site')
        return text, False
    need(mi == ix + 1, 'metadata no longer read immediately after ActivityInfo')
    lines = body.splitlines(keepends=True)
    lines[items[ix][1] + 1:items[ix][1] + 1] = ['\n' + '\n'.join('    ' + s for s in guard) + '\n']
    patched = text[:fn.start()] + ''.join(lines) + text[fn.end():]
    return patched.rstrip('\n') + '\n\n' + HELPER + '\n', True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', nargs='?', type=Path)
    p.add_argument('--decoded', type=Path, help='decoded Settings APK or a selected DEX smali directory')
    p.add_argument('--verify', action='store_true', help='only check the patched helper and its call site')
    args = p.parse_args()
    if bool(args.directory) == bool(args.decoded):
        p.error('supply one decoded directory')
    root = args.directory or args.decoded
    try:
        need(root.is_dir(), 'missing decoded directory')
        paths = [f for f in root.rglob('TileUtils.smali') if
                 f.parts[-5:] == ('com', 'android', 'settingslib', 'drawer', 'TileUtils.smali')]
        need(len(paths) == 1, f'expected one TileUtils class, found {len(paths)}')
        path = paths[0]
        text = path.read_text(encoding='utf-8')
        new, changed = update(text)
        if args.verify:
            need(not changed, 'filter has not been applied')
            result = 'verified'
        elif changed:
            need(not update(new)[1], 'generated filter failed its postcondition')
            path.write_text(new, encoding='utf-8')
            result = 'patched'
        else:
            result = 'already patched'
        print(f'Settings: {result}: {path.relative_to(root)}; one activity guard, no provider changes')
    except (Unsupported, OSError, IndexError, UnicodeError) as exc:
        p.exit(1, f'Settings filter: {exc}\n')


if __name__ == '__main__':
    main()
