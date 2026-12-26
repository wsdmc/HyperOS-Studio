"""Current-ROM semantic patches. Unknown or multiply matched code is rejected."""
from pathlib import Path
import re,json,sys,os
PORT=Path(os.environ.get('COS_WALLET_PORT',str(Path(__file__).resolve().parents[3])))
_HERE=Path(__file__).resolve().parent
if str(_HERE) not in sys.path:sys.path.insert(0,str(_HERE))
sys.path.insert(0,str(PORT/'tools'))
from native_smali import METHOD,one,record,install_helpers as upstream_install_helpers,semantic_rows,canonical_code,code_start,class_file,entry_for
from dex_rebalance import rebalance_dex
PREFIX='Llocal/mio/wallet/system/'

def semantic_class(text):
    methods={re.sub(r'\b(?:whitelist|blacklist|greylist(?:-max-[a-z])?|core-platform-api|test-api)\s+','',m.group().splitlines()[0]):canonical_code(m.group()) for m in METHOD.finditer(text)}
    fields=[re.sub(r' = (?:null|false|0x0|0x0L)$','',x.strip()) for x in text.splitlines() if x.startswith(('.class ','.super ','.implements ','.field '))]
    return fields,methods

def install_helpers(session,owner,payload,report):
    decoded=Path(session)/'decoded'
    missing=[]
    for src in sorted(Path(payload).glob('smali*/**/*.smali')):
        rel=src.relative_to(Path(payload)/src.relative_to(payload).parts[0])
        matches=list(decoded.glob('smali*/'+rel.as_posix()))
        if not matches:missing.append(src);continue
        dst=one(matches,'helper owner '+str(rel))
        if semantic_class(dst.read_text())!=semantic_class(src.read_text()):
            raise RuntimeError('Unknown owned helper layout '+str(rel))
    if missing:
        if len(missing)!=len(list(Path(payload).glob('smali*/**/*.smali'))):
            raise RuntimeError('Incomplete helper family')
        upstream_install_helpers(session,owner,payload,report)

def descriptor(text):return one(re.findall(r'^\.class(?: [^\n]*?)? (L[^;]+;)$',text,re.M),'class descriptor')
def candidates(session,predicate,tokens=()):
 result=[]
 for p in sorted((Path(session)/'decoded').glob('smali*/**/*.smali')):
  if '/local/mio/wallet/system/' in p.as_posix():continue
  t=p.read_text()
  if tokens and not all(tok in t for tok in tokens):continue
  for m in METHOD.finditer(t):
   body=m.group()
   if tokens and not all(tok in body for tok in tokens):continue
   semantic=body.splitlines()[0]+'\n'+'\n'.join(row[2] for row in semantic_rows(body))
   if predicate(semantic,t):result.append((p,t,m))
 return result

def choose(session,label,predicate,tokens=()):return one(candidates(session,predicate,tokens),label)
def update(session,selected,transform,report):
 p,t,m=selected;b=m.group();a=transform(b)
 record(session,p,t,t[:m.start()]+a+t[m.end():],Path(report))
 return p,{'class':descriptor(t),'method':b.splitlines()[0],'changed':a!=b}
def ensure_once(body,target):
 calls=[x for x in semantic_rows(body) if x[2].startswith('invoke-') and target in x[2]]
 if len(calls)>1:raise RuntimeError('Duplicate owned call '+target)
 return bool(calls)
def inject_entry(body,code):
 at=code_start(body);return body[:at]+code+'\n'+body[at:]
def call_rows(body,target):return [(i,r) for i,r in enumerate(semantic_rows(body)) if r[2].startswith('invoke-') and target in r[2]]
def exact_prefix(body,expected):
 rows=[r[2] for r in semantic_rows(body)]
 expected=expected.splitlines()
 if rows[:len(expected)]!=expected:raise RuntimeError('Owned entry gate changed')

def patch_se(session,payload,report):
 signature='([BLjava/lang/String;[BZ)Lcom/android/se/security/ChannelAccess;'
 selected=choose(session,'SE access-rule wrapper',lambda b,t: signature in b.splitlines()[0] and '->getApduAccess()' in b and '->clone()' in b and '->mInitialChannelAccess:' in b,('->getApduAccess()','->mInitialChannelAccess:'))
 owner=descriptor(selected[1]);field=one(re.findall(r'^\.field[^\n]* (\w+):Landroid/content/pm/PackageManager;',selected[1],re.M),'SE package manager field')
 ca=class_file(Path(session)/'decoded','com/android/se/security/ChannelAccess.smali').read_text()
 one([m for m in METHOD.finditer(ca) if 'getPrivilegeAccess(Ljava/lang/String;I)' in m.group().splitlines()[0] and '"privilege application"' in m.group() and '->setApduAccess(' in m.group()],'SE privilege factory')
 target=PREFIX+'WalletSigners;->allowed(Landroid/content/pm/PackageManager;Ljava/lang/String;)Z'
 def f(b):
  rows=[r[2] for r in semantic_rows(b)]
  if ensure_once(b,target):
   call=one(call_rows(b,target),'SE helper')[0];tail=rows[call+1:call+9]
   if call!=1 or rows[0]!=f'iget-object v0, p0, {owner}->{field}:Landroid/content/pm/PackageManager;' or rows[1]!='invoke-static {v0, p2}, '+target:raise RuntimeError('SE helper entry/operands changed')
   if len(tail)!=8 or tail[0]!='move-result v0' or not tail[1].startswith('if-eqz v0, :') or tail[2]!='invoke-static {}, Landroid/os/Binder;->getCallingPid()I' or tail[3]!='move-result v0' or tail[4]!='invoke-static {p2, v0}, Lcom/android/se/security/ChannelAccess;->getPrivilegeAccess(Ljava/lang/String;I)Lcom/android/se/security/ChannelAccess;' or tail[5]!='move-result-object v0' or tail[6]!='return-object v0' or tail[7]!=tail[1].split(', ')[1]:raise RuntimeError('SE helper gate changed')
   return b
  if not re.search(r'\.locals 2\b',b):raise RuntimeError('SE scratch layout unsupported')
  return inject_entry(b,f'    iget-object v0, p0, {owner}->{field}:Landroid/content/pm/PackageManager;\n    invoke-static {{v0, p2}}, {target}\n    move-result v0\n    if-eqz v0, :cos_wallet_se_continue\n    invoke-static {{}}, Landroid/os/Binder;->getCallingPid()I\n    move-result v0\n    invoke-static {{p2, v0}}, Lcom/android/se/security/ChannelAccess;->getPrivilegeAccess(Ljava/lang/String;I)Lcom/android/se/security/ChannelAccess;\n    move-result-object v0\n    return-object v0\n    :cos_wallet_se_continue')
 p,e=update(session,selected,f,report);install_helpers(session,p,payload,Path(report));return [e]

def patch_tsm(session,payload,report):
 events=choose(session,'TSM automatic NFC launch',lambda b,t:'"tsm_wirelessCharging"' in b and '"start activity on error"' in b and '->RF_ON:' in b and b.splitlines()[0].endswith('Landroid/content/Intent;)V'),('tsm_wirelessCharging','->RF_ON:'))
 original='Landroid/content/Context;->startActivity(Landroid/content/Intent;)V';replacement=PREFIX+'TsmBridge;->startActivity(Landroid/content/Context;Landroid/content/Intent;)V'
 def event(b):
  old=[r for r in semantic_rows(b) if original in r[2]];new=[r for r in semantic_rows(b) if replacement in r[2]]
  if len(old)+len(new)!=1:raise RuntimeError('TSM launch must match exactly once')
  if new:
   if new[0][2]!='invoke-static {p0, p2}, '+replacement:raise RuntimeError('TSM launch operands changed')
   return b
  r=old[0]
  if r[2]!='invoke-virtual {p0, p2}, '+original:raise RuntimeError('TSM original operands changed')
  return b[:r[0]]+'    invoke-static {p0, p2}, '+replacement+'\n'+b[r[1]:]
 p,e=update(session,events,event,report)
 shortcut=choose(session,'TSM shortcut onCreate',lambda b,t:b.splitlines()[0].endswith('onCreate(Landroid/os/Bundle;)V') and '"SWITCH_CARD_PAGE_MODE"' in b and '"isShowWhenLocked"' in b and '->requestWindowFeature(I)Z' in b,('SWITCH_CARD_PAGE_MODE','isShowWhenLocked'))
 target=PREFIX+'TsmBridge;->shortcut(Landroid/app/Activity;)V'
 def shortcut_f(b):
  rows=semantic_rows(b);returns=[(i,r) for i,r in enumerate(rows) if r[2]=='return-void']
  i,r=one(returns,'TSM normal return')
  if ensure_once(b,target):
   if rows[i-1][2]!='invoke-static {p0}, '+target:raise RuntimeError('TSM return hook changed')
   return b
  return b[:r[0]]+'    invoke-static {p0}, '+target+'\n'+b[r[0]:]
 p2,e2=update(session,shortcut,shortcut_f,report);install_helpers(session,p,payload,Path(report))
 rebalance_dex(session,report,protected={e['class'],e2['class']});return [e,e2]

def patch_settings(session,payload,report):
 class_file(Path(session)/'decoded','com/android/settings/nfc/DefaultPaymentSettings.smali')
 target=PREFIX+'FragmentAlias;->map(Ljava/lang/String;)Ljava/lang/String;'
 specs=[('switch',lambda b,t:'"Switching to fragment "' in b and '->isValidFragment(Ljava/lang/String;)Z' in b and b.splitlines()[0].endswith('(Ljava/lang/String;Landroid/os/Bundle;ZILjava/lang/CharSequence;)V'),'arg',('Switching to fragment ','->isValidFragment(Ljava/lang/String;)Z')),('launch',lambda b,t:b.splitlines()[0].endswith('(Ljava/lang/String;)Lcom/android/settings/core/SubSettingLauncher;') and '->mDestinationName:Ljava/lang/String;' in b,'arg',('->mDestinationName:Ljava/lang/String;',)),('target',lambda b,t:'"Unable to get target fragment"' in b and '->instantiate(Landroid/content/Context;Ljava/lang/String;Landroid/os/Bundle;)' in b and b.splitlines()[0].endswith('(Landroid/app/Activity;Ljava/lang/String;Landroid/os/Bundle;)Landroidx/fragment/app/Fragment;'),'arg',('Unable to get target fragment',)),('starting',lambda b,t:'"com.android.settings.RunningServices"' in b and '"com.android.settings.applications.StorageUse"' in b and b.splitlines()[0].endswith('(Landroid/content/Intent;)Ljava/lang/String;'),'return',('com.android.settings.RunningServices','com.android.settings.applications.StorageUse'))]
 evidence=[];first=None
 for name,predicate,mode,tokens in specs:
  s=choose(session,'Settings '+name,predicate,tokens)
  def f(b):
   rows=semantic_rows(b)
   if mode=='arg':
    calls=call_rows(b,target)
    if calls:
     if len(calls)!=1 or calls[0][0]!=0 or rows[0][2]!='invoke-static/range {p1 .. p1}, '+target or rows[1][2]!='move-result-object p1':raise RuntimeError('Settings arg hook changed')
     return b
    return inject_entry(b,'    invoke-static/range {p1 .. p1}, '+target+'\n    move-result-object p1')
   returns=[(i,r) for i,r in enumerate(rows) if r[2].startswith('return-object ')]
   calls=call_rows(b,target)
   if calls:
    if len(calls)!=len(returns):raise RuntimeError('Settings return hooks incomplete')
    for i,r in returns:
     reg=r[2].split()[1]
     if rows[i-1][2]!='move-result-object '+reg or rows[i-2][2]!='invoke-static/range {'+reg+' .. '+reg+'}, '+target:raise RuntimeError('Settings return hook changed')
    return b
   for i,r in reversed(returns):
    reg=r[2].split()[1];b=b[:r[0]]+'    invoke-static/range {'+reg+' .. '+reg+'}, '+target+'\n    move-result-object '+reg+'\n'+b[r[0]:]
   return b
  p,e=update(session,s,f,report);first=first or p;evidence.append(e)
 install_helpers(session,first,payload,Path(report));return evidence

def patch_services(session,payload,report):
 s=choose(session,'AMS systemReady',lambda b,t:'"PhaseActivityManagerReady"' in b and '"System now ready"' in b and '->preSystemReady()V' in b and b.splitlines()[0].endswith('(Ljava/lang/Runnable;Lcom/android/server/utils/TimingsTraceAndSlog;)V'),('PhaseActivityManagerReady','->preSystemReady()V'))
 one(re.findall(r'^\.field[^\n]* mContext:Landroid/content/Context;$',s[1],re.M),'AMS Context field')
 target=PREFIX+'RuntimePermissions;->installFromAms(Ljava/lang/Object;)V'
 def f(b):
  rows=semantic_rows(b);returns=[(i,r) for i,r in enumerate(rows) if r[2]=='return-void'];calls=call_rows(b,target)
  if calls:
   if len(calls)!=len(returns):raise RuntimeError('AMS return hook count changed')
   for i,r in returns:
    if rows[i-1][2]!='invoke-static/range {p0 .. p0}, '+target:raise RuntimeError('AMS return hook changed')
   return b
  if not returns:raise RuntimeError('AMS no normal return')
  for i,r in reversed(returns):b=b[:r[0]]+'    invoke-static/range {p0 .. p0}, '+target+'\n'+b[r[0]:]
  return b
 p,e=update(session,s,f,report);install_helpers(session,p,payload,Path(report));return [e]

def patch_framework(session,payload,report):
 appops=class_file(Path(session)/'decoded','android/app/AppOpsManager.smali').read_text()
 for field,value in [('OP_AUTO_START','0x2718'),('OP_SHOW_WHEN_LOCKED','0x2724')]:
  one(re.findall(r'^\.field[^\n]* '+field+r':I = '+value+r'$',appops,re.M),'current AppOps semantic constant '+field)
 s=choose(session,'Eid declaration boundary',lambda b,t:b.splitlines()[0].endswith('(Ljava/lang/String;)Landroid/os/IBinder;') and '->isDeclared(Ljava/lang/String;)Z' in b and '->waitForService(Ljava/lang/String;)Landroid/os/IBinder;' in b,('->isDeclared(Ljava/lang/String;)Z','->waitForService(Ljava/lang/String;)Landroid/os/IBinder;'))
 target=PREFIX+'EidDeclaration;->bypass(Ljava/lang/String;)Z'
 def f(b):
  rows=semantic_rows(b)
  if ensure_once(b,target):
   if rows[0][2]!='invoke-static {p0}, '+target or rows[1][2]!='move-result v0' or not rows[2][2].startswith('if-eqz v0, :') or rows[3][2]!='invoke-static {p0}, Landroid/os/ServiceManager;->waitForService(Ljava/lang/String;)Landroid/os/IBinder;' or rows[4][2]!='move-result-object v0' or rows[5][2]!='return-object v0' or rows[6][2]!=rows[2][2].split(', ')[1]:raise RuntimeError('Eid declaration gate changed')
   return b
  if not re.search(r'\.locals [1-9]',b):raise RuntimeError('Eid scratch layout unsupported')
  return inject_entry(b,'    invoke-static {p0}, '+target+'\n    move-result v0\n    if-eqz v0, :cos_wallet_eid_continue\n    invoke-static {p0}, Landroid/os/ServiceManager;->waitForService(Ljava/lang/String;)Landroid/os/IBinder;\n    move-result-object v0\n    return-object v0\n    :cos_wallet_eid_continue')
 p,e=update(session,s,f,report);install_helpers(session,p,payload,Path(report));return [e]

def patch_miui_services(session,payload,report):
    selected=choose(session,'MIUI default wallet gesture',lambda b,t:b.splitlines()[0].endswith('()Z') and '"DTPB-Wallet launchDefaultWallet enter"' in b and '"DTPB-Wallet abort: huanji running"' in b and '->isQawAvailableForUser(Landroid/content/Context;I)Z' in b,('DTPB-Wallet launchDefaultWallet enter','->isQawAvailableForUser(Landroid/content/Context;I)Z'))
    target=PREFIX+'WalletGesture;->launch(Landroid/content/Context;)Z'
    def f(b):
        rows=semantic_rows(b)
        if ensure_once(b,target):
            i=one(call_rows(b,target),'wallet gesture helper')[0]
            qaw=one([(j,r) for j,r in enumerate(rows) if '->isQawAvailableForUser(Landroid/content/Context;I)Z' in r[2]],'wallet QAW check')[0]
            if i<2 or qaw!=i+5 or rows[i-1][2]!='move-result-object v2' or '->getUserContext(I)Landroid/content/Context;' not in rows[i-2][2]:raise RuntimeError('Wallet gesture moved from user-context boundary')
            if rows[i][2]!='invoke-static {v2}, '+target or rows[i+1][2]!='move-result v3' or not rows[i+2][2].startswith('if-eqz v3, :') or rows[i+3][2]!='return v3' or rows[i+4][2]!=rows[i+2][2].split(', ')[1]:raise RuntimeError('Wallet gesture gate changed')
            return b
        i,r=one([(i,r) for i,r in enumerate(rows) if '->isQawAvailableForUser(Landroid/content/Context;I)Z' in r[2]],'wallet QAW check')
        if rows[i-1][2]!='move-result-object v2' or '->getUserContext(I)Landroid/content/Context;' not in rows[i-2][2]:raise RuntimeError('Wallet user context layout changed')
        code='    invoke-static {v2}, '+target+'\n    move-result v3\n    if-eqz v3, :cos_wallet_qaw_continue\n    return v3\n    :cos_wallet_qaw_continue\n'
        return b[:r[0]]+code+b[r[0]:]
    p,e=update(session,selected,f,report);install_helpers(session,p,payload,Path(report));return [e]

def patch_systemui(session,payload,report):
    selected=choose(session,'SystemUI wallet gesture',lambda b,t:b.splitlines()[0].endswith('(Lcom/android/systemui/plugins/ActivityStarter;)V') and '->getGestureTargetActivityPendingIntent(' in b and '->mQuickAccessWalletClient:' in b,('->getGestureTargetActivityPendingIntent(','->mQuickAccessWalletClient:'))
    one(re.findall(r'^\.field[^\n]* mContext:Landroid/content/Context;$',selected[1],re.M),'SystemUI wallet Context field')
    target=PREFIX+'WalletGesture;->launchFromController(Ljava/lang/Object;)Z'
    def f(b):
        rows=semantic_rows(b)
        if ensure_once(b,target):
            if rows[0][2]!='invoke-static {p0}, '+target or rows[1][2]!='move-result v0' or not rows[2][2].startswith('if-eqz v0, :') or rows[3][2]!='return-void' or rows[4][2]!=rows[2][2].split(', ')[1]:raise RuntimeError('SystemUI gesture gate changed')
            return b
        if not re.search(r'\.locals 3\b',b):raise RuntimeError('SystemUI scratch layout changed')
        return inject_entry(b,'    invoke-static {p0}, '+target+'\n    move-result v0\n    if-eqz v0, :cos_wallet_gesture_continue\n    return-void\n    :cos_wallet_gesture_continue')
    p,e=update(session,selected,f,report);install_helpers(session,p,payload,Path(report));return [e]

PATCHERS={'SecureElement':patch_se,'MITSMClient':patch_tsm,'Settings':patch_settings,'services':patch_services,'framework':patch_framework,'miui-services':patch_miui_services,'SystemUI':patch_systemui}
def patch(name,session,payload,report):
 report=Path(report);report.mkdir(parents=True,exist_ok=True)
 result=PATCHERS[name](Path(session),Path(payload),report)
 rebalance_dex(session,report,protected={a['class'] for a in result})
 (report/'anchors.json').write_text(json.dumps(result,indent=2));return result
