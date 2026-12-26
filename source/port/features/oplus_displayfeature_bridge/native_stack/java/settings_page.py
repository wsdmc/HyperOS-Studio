"""Current Settings preference API checks and incremental fragment lifecycle hooks."""
import re

HELPER='Lresearch/flicker/settings/FlickerSettingsPage;'
OWNER='Lcom/android/settings/MiuiDisplaySettings;'


def one(items,label):
    items=list(items)
    if len(items)!=1:raise RuntimeError(label+': expected one, got '+str(len(items)))
    return items[0]


def method(text,signature):
    return one([m for m in re.finditer(r'^\.method[^\n]*\n.*?^\.end method',text,re.M|re.S)
                if m.group().splitlines()[0].endswith(' '+signature)],signature)


def preflight(decoded):
    target=one(decoded.glob('smali*/com/android/settings/MiuiDisplaySettings.smali'),'display page')
    requirements={
        'androidx/preference/Preference.smali':['getContext()Landroid/content/Context;','getParent()Landroidx/preference/PreferenceGroup;','getOrder()I','setOrder(I)V','setKey(Ljava/lang/String;)V','setPersistent(Z)V','setTitle(Ljava/lang/CharSequence;)V','setSummary(Ljava/lang/CharSequence;)V','setEnabled(Z)V','setOnPreferenceChangeListener(Landroidx/preference/Preference$OnPreferenceChangeListener;)V'],
        'androidx/preference/ListPreference.smali':['<init>(Landroid/content/Context;)V','setEntries([Ljava/lang/CharSequence;)V','setEntryValues([Ljava/lang/CharSequence;)V','setValue(Ljava/lang/String;)V'],
        'androidx/preference/PreferenceGroup.smali':['addPreference(Landroidx/preference/Preference;)Z','findPreference(Ljava/lang/CharSequence;)Landroidx/preference/Preference;'],
        'androidx/preference/DialogPreference.smali':['setDialogTitle(Ljava/lang/CharSequence;)V'],
        'androidx/preference/PreferenceFragmentCompat.smali':['getPreferenceScreen()Landroidx/preference/PreferenceScreen;'],
        'com/android/settings/SettingsPreferenceFragment.smali':['onDisplayPreferenceDialog(Landroidx/preference/Preference;)V'],
        'miuix/preference/PreferenceFragment.smali':['onDisplayPreferenceDialog(Landroidx/preference/Preference;)V'],
        'androidx/preference/ListPreferenceDialogFragmentCompat.smali':['onDialogClosed(Z)V']}
    for suffix,signatures in requirements.items():
        text=one(decoded.glob('smali*/'+suffix),suffix).read_text()
        for signature in signatures:method(text,signature)
    settings=one(decoded.glob('smali*/com/android/settings/SettingsPreferenceFragment.smali'),'Settings dialog').read_text()
    if 'Lmiuix/preference/PreferenceFragment;->onDisplayPreferenceDialog' not in settings:raise RuntimeError('Unknown Settings dialog dispatch')
    dialogs=one(decoded.glob('smali*/miuix/preference/PreferenceFragment.smali'),'MIUI dialog').read_text()
    if not re.search(r'instance-of [vp]\d+, p1, Landroidx/preference/ListPreference;',dialogs) or 'Lmiuix/preference/ListPreferenceDialogFragmentCompat;->newInstance' not in dialogs:
        raise RuntimeError('MIUI ListPreference dialog is not supported')
    return target,requirements


def transform(before,n):
    after=before
    for signature,name in [('onCreate(Landroid/os/Bundle;)V','Prepare'),('onResume()V','Resume'),
                           ('onPause()V','Pause'),('onDestroy()V','Pause')]:
        match=method(after,signature);body=match.group();target=OWNER+'->flickerSettings'+name+'(Ljava/lang/Object;)V'
        rows=n.semantic_rows(body)
        existing=[r for r in rows if r[2].startswith('invoke-') and r[2].endswith(', '+target)]
        if name=='Prepare':
            offset=one([r for r in rows if r[2]=='return-void'],'Settings onCreate return')[0]
        elif name=='Resume':
            anchor=one([r for r in rows if r[2]=='invoke-super {p0}, Lcom/android/settings/dashboard/DashboardFragment;->onResume()V'],'Settings resume superclass')
            offset=anchor[1]
        else:offset=n.after_register_shadow(body)
        if re.search(r'^\s*(?:move-result-object|iget-object|move-object[^ ]*)\s+p0[,\s]',body[:offset],re.M):
            raise RuntimeError('Settings fragment argument is overwritten before hook')
        if existing:
            row=one(existing,'Settings '+name+' hook')
            if not re.fullmatch(r'invoke-static(?:/range)? \{p0(?: \.\. p0)?\}, '+re.escape(target),row[2]):raise RuntimeError('Changed Settings lifecycle arguments')
            lo,hi=sorted((row[0],offset))
            if any(not r[2].endswith(', '+target) for r in n.semantic_rows(body[lo:hi])):raise RuntimeError('Moved Settings lifecycle hook')
            changed=body
        else:
            changed=body[:offset]+'\n    invoke-static/range {p0 .. p0}, '+target+'\n'+body[offset:]
        after=after[:match.start()]+changed+after[match.end():]
    for name,op in [('Prepare','prepare'),('Resume','resume'),('Pause','pause')]:
        signature='flickerSettings'+name+'(Ljava/lang/Object;)V'
        wrapper=f'''.method private static {signature}
    .locals 1
    :flicker_start
    invoke-static {{p0}}, {HELPER}->{op}(Ljava/lang/Object;)V
    :flicker_end
    .catch Ljava/lang/LinkageError; {{:flicker_start .. :flicker_end}} :flicker_fail
    .catch Ljava/lang/RuntimeException; {{:flicker_start .. :flicker_end}} :flicker_fail
    return-void
    :flicker_fail
    move-exception v0
    return-void
.end method'''
        matches=n.methods(after,signature)
        if matches:
            old=one(matches,signature).group()
            if n.canonical_code(old)!=n.canonical_code(wrapper) or n.register_layout(old)!=n.register_layout(wrapper):raise RuntimeError('Conflicting Settings wrapper '+signature)
        else:after=after.rstrip()+'\n\n'+wrapper+'\n'
    return after
