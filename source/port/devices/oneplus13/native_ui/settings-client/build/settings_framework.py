#!/usr/bin/env python3
"""Scope the ported Settings manufacturer query to its own client process/context."""
import argparse
import re
from pathlib import Path

OWNER = 'Landroid/app/ApplicationPackageManager;'
CTX = 'Landroid/app/ContextImpl;'
INTENT = 'Landroid/content/Intent;'
LIST = 'Ljava/util/List;'
STRING = 'Ljava/lang/String;'
RI = 'Landroid/content/pm/ResolveInfo;'
INFO = 'Landroid/content/pm/ActivityInfo;'
FLAGS = 'Landroid/content/pm/PackageManager$ResolveInfoFlags;'
PUBLIC = 'queryIntentActivitiesAsUser(' + INTENT + FLAGS + 'I)' + LIST
IMPL = 'op13QueryActivitiesUnfiltered(' + INTENT + FLAGS + 'I)' + LIST
FILTER = 'op13FilterManufacturerQuery(' + OWNER + INTENT + LIST + ')' + LIST
PRED = 'op13HiddenManufacturerActivity(' + INFO + ')Z'
ACTION = 'com.android.settings.MANUFACTURER_APPLICATION_SETTING'
WALLET, GALLERY = 'com.finshell.wallet', 'com.oneplus.gallery'
COMPANION, WARRANTY = 'com.heytap.tas', 'com.nearme.basewallet.SysSettingWarrantyActivity'

# The original public member keeps its signature, annotations and hiddenapi classification.
# Its complete original implementation moves unedited into a private method, so every
# cache/direct return, OEM DownloadManager postprocess and exception path runs first.
WRAP = f'''    invoke-direct {{p0, p1, p2, p3}}, {OWNER}->{IMPL}
    move-result-object v0
    invoke-static {{p0, p1, v0}}, {OWNER}->{FILTER}
    move-result-object v0
    return-object v0'''

HELPER = f'''.method private static blacklist {FILTER}
    .locals 5

    if-eqz p2, :original
    if-eqz p1, :original
    invoke-virtual {{p1}}, {INTENT}->getAction(){STRING}
    move-result-object v0
    const-string v1, "{ACTION}"
    invoke-virtual {{v1, v0}}, {STRING}->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :original
    invoke-virtual {{p1}}, {INTENT}->getPackage(){STRING}
    move-result-object v0
    if-nez v0, :original
    invoke-virtual {{p1}}, {INTENT}->getComponent()Landroid/content/ComponentName;
    move-result-object v0
    if-nez v0, :original
    invoke-virtual {{p1}}, {INTENT}->getSelector(){INTENT}
    move-result-object v0
    if-nez v0, :original
    invoke-static {{}}, Landroid/app/Application;->getProcessName(){STRING}
    move-result-object v0
    const-string v1, "com.android.settings"
    invoke-virtual {{v1, v0}}, {STRING}->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :original
    iget-object v0, p0, {OWNER}->mContext:{CTX}
    if-eqz v0, :original
    invoke-virtual {{v0}}, {CTX}->getPackageName(){STRING}
    move-result-object v0
    invoke-virtual {{v1, v0}}, {STRING}->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :original

    const/4 v0, 0x0
    const/4 v1, 0x0
    invoke-interface {{p2}}, {LIST}->size()I
    move-result v2
    :loop
    if-ge v1, v2, :done
    invoke-interface {{p2, v1}}, {LIST}->get(I)Ljava/lang/Object;
    move-result-object v3
    instance-of v4, v3, {RI}
    if-eqz v4, :keep
    move-object v4, v3
    check-cast v4, {RI}
    iget-object v4, v4, {RI}->activityInfo:{INFO}
    invoke-static {{v4}}, {OWNER}->{PRED}
    move-result v4
    if-eqz v4, :keep
    if-nez v0, :next
    add-int/lit8 v4, v2, -0x1
    new-instance v0, Ljava/util/ArrayList;
    invoke-direct {{v0, v4}}, Ljava/util/ArrayList;-><init>(I)V
    const/4 v4, 0x0
    invoke-interface {{p2, v4, v1}}, {LIST}->subList(II){LIST}
    move-result-object v4
    invoke-virtual {{v0, v4}}, Ljava/util/ArrayList;->addAll(Ljava/util/Collection;)Z
    goto :next
    :keep
    if-eqz v0, :next
    invoke-virtual {{v0, v3}}, Ljava/util/ArrayList;->add(Ljava/lang/Object;)Z
    :next
    add-int/lit8 v1, v1, 0x1
    goto :loop
    :done
    if-eqz v0, :original
    return-object v0
    :original
    return-object p2
.end method'''

MATCHER = f'''.method private static blacklist {PRED}
    .locals 2
    if-eqz p0, :no
    iget-object v0, p0, Landroid/content/pm/PackageItemInfo;->packageName:{STRING}
    const-string v1, "{WALLET}"
    invoke-virtual {{v1, v0}}, {STRING}->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :yes
    const-string v1, "{GALLERY}"
    invoke-virtual {{v1, v0}}, {STRING}->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :yes
    const-string v1, "{COMPANION}"
    invoke-virtual {{v1, v0}}, {STRING}->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :no
    iget-object v0, p0, Landroid/content/pm/PackageItemInfo;->name:{STRING}
    const-string v1, "{WARRANTY}"
    invoke-virtual {{v1, v0}}, {STRING}->equals(Ljava/lang/Object;)Z
    move-result v0
    return v0
    :yes
    const/4 v0, 0x1
    return v0
    :no
    const/4 v0, 0x0
    return v0
.end method'''


class Layout(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise Layout(reason)


def method(text, sig):
    found = list(re.finditer(r'^\.method[^\n]* ' + re.escape(sig) + r'[ \t]*\n.*?^\.end method[ \t]*$',
                             text, re.M | re.S))
    need(len(found) == 1, f'expected one {sig}, found {len(found)}')
    return found[0]


def instructions(body):
    ann = 0
    out = []
    for line in body.splitlines():
        s = line.strip()
        if s.startswith(('.annotation ', '.subannotation ')):
            ann += 1
        if not ann and s and not s.startswith(('.', '#')):
            out.append(s)
        if s.startswith(('.end annotation', '.end subannotation')):
            ann -= 1
    need(ann == 0, 'unbalanced annotations')
    return out


def canonical(body):
    ops = instructions(body)
    dest = {}
    pc = 0
    for s in ops:
        if s.startswith(':'):
            dest[s] = pc
        else:
            pc += 1
    out = []
    for s in ops:
        if s.startswith(':'):
            continue
        if s.startswith(('if-', 'goto')):
            s = re.sub(r':[\w.$-]+$', lambda m: '@' + str(dest[m[0]]), s)
        out.append(s.replace('const-string/jumbo ', 'const-string '))
    return out


def vendor_body(body):
    ops = instructions(body)
    marks = ['->cacheQueryIntentActivitiesInClientSide()Z', OWNER + '->sQueryIntentActivitiesCache:',
             'Landroid/app/PropertyInvalidatedCache;->query(',
             'Landroid/app/DownloadManagerStub;->fitDownloadUiResolveInfo(',
             'Landroid/content/pm/IPackageManager;->queryIntentActivities(',
             'Landroid/content/pm/ParceledListSlice;->getList()',
             'Landroid/app/DownloadManagerStub;->fitDownloadUiResolveInfo(']
    j = 0
    for s in ops:
        if j < len(marks) and marks[j] in s:
            j += 1
    need(j == len(marks) and sum('Ljava/util/Collections;->emptyList()' in s for s in ops) == 2 and
         sum('Ljava/util/List;->remove(Ljava/lang/Object;)Z' in s for s in ops) == 2 and
         sum('->fitDownloadUiResolveInfo(' in s for s in ops) == 2 and
         any('->rethrowFromSystemServer()' in s for s in ops), 'unsupported client/cache/direct/download layout')


def patch(text):
    need(re.search(r'^\.class [^\n]*' + re.escape(OWNER) + r'$', text, re.M), 'wrong framework class')
    need(re.search(r'^\.field [^\n]* mContext:' + re.escape(CTX) + r'$', text, re.M), 'missing mContext')
    for sig in ('queryIntentActivitiesAsUser(' + INTENT + 'II)' + LIST,
                'queryIntentActivities(' + INTENT + FLAGS + ')' + LIST):
        caller = method(text, sig).group()
        need(caller.count(OWNER + '->' + PUBLIC) == 1, 'public overload no longer delegates as expected')
    fn = method(text, PUBLIC)
    original = fn.group()
    public_header = original.split('\n', 1)[0]
    need(public_header == '.method public blacklist ' + PUBLIC, 'unexpected public method flags')
    hidden = (IMPL, FILTER, PRED)
    if any(s in text for s in hidden):
        for sig in hidden:
            need(text.count(sig) == 2, f'partial installation or extra call: {sig}')
        for sig, expect in ((FILTER, HELPER), (PRED, MATCHER)):
            got = method(text, sig).group()
            need(got.splitlines()[0] == expect.splitlines()[0] and
                 canonical(got) == canonical(expect), 'changed private policy: ' + sig)
        vendor = method(text, IMPL).group()
        need(vendor.splitlines()[0] == '.method private blacklist ' + IMPL, 'changed private vendor access')
        vendor_body(vendor)
        need(canonical(original) == canonical(WRAP), 'unexpected public routing')
        return text, False
    vendor_body(original)
    # Only descriptive directives are allowed in the portion copied to the wrapper.
    # No original labels, try blocks or instructions may be discarded.
    first = instructions(original)[0]
    need(first.endswith('->cacheQueryIntentActivitiesInClientSide()Z'), 'unknown method preamble')
    match = re.search(r'^[ \t]*' + re.escape(first) + r'[ \t]*$', original, re.M)
    prefix = original[:match.start()]
    need(not re.search(r'^\s*\.(?:catch|local |restart |end local|prologue|epilogue)', prefix, re.M),
         'unsupported debug preamble')
    prefix, n = re.subn(r'(?m)^([ \t]*)\.(?:locals|registers) \d+[ \t]*$', r'\1.locals 1', prefix)
    need(n == 1, 'missing wrapper locals')
    prefix = re.sub(r'(?m)^[ \t]*\.line \d+\n', '', prefix).rstrip()
    wrapper = prefix + '\n\n' + WRAP + '\n.end method'
    vendor = original.replace(public_header, '.method private blacklist ' + IMPL, 1)
    out = text[:fn.start()] + wrapper + text[fn.end():]
    return out.rstrip('\n') + '\n\n' + vendor + '\n\n' + HELPER + '\n\n' + MATCHER + '\n', True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path, nargs='?')
    p.add_argument('--decoded', type=Path)
    p.add_argument('--verify', action='store_true')
    args = p.parse_args()
    if bool(args.directory) == bool(args.decoded):
        p.error('provide one decoded root')
    root = args.directory or args.decoded
    try:
        found = [q for q in root.rglob('ApplicationPackageManager.smali') if
                 q.parts[-3:] == ('android', 'app', 'ApplicationPackageManager.smali')]
        need(len(found) == 1, f'expected one framework client, found {len(found)}')
        f, = found
        text = f.read_text(encoding='utf-8')
        new, changed = patch(text)
        if args.verify:
            need(not changed, 'framework client filter not applied')
            state = 'verified'
        elif changed:
            need(not patch(new)[1], 'new framework client failed checks')
            f.write_text(new, encoding='utf-8')
            state = 'patched'
        else:
            state = 'already patched'
        print(f'Settings framework client: {state}: {f.relative_to(root)}')
    except (Layout, OSError, UnicodeError, IndexError, KeyError) as exc:
        p.exit(1, f'Settings framework client: {exc}\n')


if __name__ == '__main__':
    main()
