"""Native FinShell compatibility resolved from semantic evidence in the input APK."""
from pathlib import Path
import argparse
import json
import os
import re
import sys

PORT=Path(os.environ.get('WALLET_PORT',str(Path(__file__).resolve().parents[3])))
sys.path.insert(0,str(PORT/'tools'))
from native_smali import METHOD, one, record, install_helpers, canonical_code, code_prefix, code_start, register_layout
H='Llocal/mio/walletnative/WalletCompat;'

def descriptor(text): return one(re.findall(r'^\.class[^\n]*? (L[^ \n]+;)$',text,re.M),'class declaration')
def signature(body): return body.splitlines()[0].split()[-1]
def select_method(text,predicate,label): return one((m for m in METHOD.finditer(text) if predicate(m.group())),label)
def replace(text,m,body): return text[:m.start()]+body+text[m.end():]
def constant(body,value):
    snippet=f'    const/4 v0, 0x{value}\n    return v0\n'
    if code_prefix(body,snippet):return body
    if register_layout(body)['locals']<1:raise RuntimeError('gate has no scratch register')
    pos=code_start(body)
    return body[:pos]+snippet+body[pos:]

def build_identity(donor,output):
    donor=Path(donor);values={};origins={}
    for rel in ['odm/build.prop','my_product/build.prop']:
        for line in (donor/rel).read_text().splitlines():
            if line and not line.startswith('#') and '=' in line:
                key,val=line.split('=',1); values[key.strip()]=val.strip();origins[key.strip()]=rel
    required=['ro.build.product','ro.vendor.product.device.oem','ro.product.brand','ro.product.manufacturer','ro.build.version.ota','ro.build.version.oplusrom','ro.build.version.oplusrom.display','ro.product.cuptsm','ro.separate.soft']
    if any(not values.get(k) for k in required):raise RuntimeError('Donor identity incomplete')
    model=values['ro.build.product'];device=values['ro.vendor.product.device.oem'];brand=values['ro.product.brand']
    props={k:values[k] for k in required if k!='ro.separate.soft'}
    props.update({'ro.product.model':model,'ro.product.device':device,'ro.product.name':model,'ro.product.brand.sub':brand,'ro.boot.prjname':values['ro.separate.soft'],'persist.sys.pkwallet.support':'true','persist.sys.oplus.region':'CN','persist.sys.oppo.region':'CN','ro.vendor.oplus.regionmark':'CN'})
    for key in ['ro.vendor.oplus.market.name','ro.vendor.oplus.market.enname']:
        if values.get(key):props[key]=values[key]
    java='package local.mio.walletnative;\nimport java.util.Map;\nimport java.util.HashMap;\npublic final class WalletIdentity {\n'
    java+='public static final String MODEL='+json.dumps(model)+';\npublic static final String OTA='+json.dumps(values['ro.build.version.ota'])+';\n'
    java+='public static final Map<String,String> PROPERTIES=new HashMap<>();\nstatic {\n'
    for k,v in sorted(props.items()):java+='PROPERTIES.put('+json.dumps(k)+','+json.dumps(v)+');\n'
    java+='}\n}\n';output=Path(output);output.mkdir(parents=True,exist_ok=True);(output/'WalletIdentity.java').write_text(java)
    info={'donor':str(donor),'properties':props,'origins':{k:origins.get(k,'derived scoped compatibility') for k in props},'build_fields':{'BRAND':brand,'MANUFACTURER':values['ro.product.manufacturer'],'MODEL':model,'PRODUCT':model,'DEVICE':device},'global_properties_changed':False}
    (output/'identity.json').write_text(json.dumps(info,indent=2));return info

def patch(session,payload,report,identity):
    session=Path(session);decoded=session/'decoded';report=Path(report);report.mkdir(parents=True,exist_ok=True)
    source={p:p.read_text() for p in sorted(decoded.glob('smali*/**/*.smali')) if 'local/mio/walletnative/' not in p.as_posix()}
    ids=[descriptor(t) for t in source.values()]
    if len(ids)!=len(set(ids)):raise RuntimeError('Ambiguous duplicate class definitions')
    changed=dict(source);proof=[]
    def owner(predicate,label):return one((p for p,t in changed.items() if predicate(t)),label)
    def method(p,pred,label,transform):
        text=changed[p];m=select_method(text,pred,label);before=m.group();after=transform(before)
        proof.append({'rule':label,'class':descriptor(text),'method':signature(before),'changed':before!=after})
        changed[p]=replace(text,m,after)
    def has_strings(*s):return lambda t:all(('"'+v+'"') in t for v in s)
    # Family gates are tied to the decoded OnePlus constant and caller CFG, not obfuscated names.
    brand=owner(has_strings('T25lUGx1cw==','T1BQTw==','cmVhbG1l','Y29tLm9uZXBsdXMubW9iaWxlcGhvbmU=','ro.build.version.oplusrom'),'base64 manufacturer constants')
    bm=select_method(changed[brand],has_strings('T25lUGx1cw=='),'OnePlus constant getter')
    ref=descriptor(changed[brand])+'->'+signature(bm.group())
    family=owner(lambda t:has_strings('ro.product.brand.sub')(t) and ref in t and ('->hasSystemFeature(Ljava/lang/String;)Z' in t or H+'->feature(Landroid/content/pm/PackageManager;Ljava/lang/String;)Z' in t),'vendor family owner')
    method(family,lambda s:'(Landroid/content/Context;)Z' in s.splitlines()[0] and ref in s and ('->hasSystemFeature' in s or H+'->feature(' in s),'OnePlus vendor gate',lambda s:constant(s,1))
    # Constructor family test is enough to disable the unsupported-vendor dialog; keep its body untouched.
    lifecycle=owner(lambda t:'.implements Landroid/app/Application$ActivityLifecycleCallbacks;' in t and '"qualcomm"' in t and 'isNeedShowDialog' in t,'wallet lifecycle')
    def dialog_ctor(s):
        rows=list(re.finditer(r'(?m)^    iput-boolean (v\d+), p0, ([^\n]+->isNeedShowDialog:Z)$',s));m=one(rows,'dialog field assignment');snippet='    const/4 '+m[1]+', 0x0\n'
        if canonical_code(s[:m.start()])[-1:]==canonical_code(snippet):return s
        return s[:m.start()]+snippet+s[m.start():]
    method(lifecycle,lambda s:'constructor <init>' in s.splitlines()[0] and '"qualcomm"' in s,'vendor dialog constructor',dialog_ctor)
    # App attaches before superclass code can inspect the model. Build field reads are app scoped below.
    app=owner(lambda t:descriptor(t)=='Lcom/nearme/wallet/WalletApplication;' and 'attachBaseContext(Landroid/content/Context;)V' in t,'manifest wallet application')
    def prefix_call(s,code):
        if code_prefix(s,code):return s
        pos=code_start(s);return s[:pos]+code+'\n'+s[pos:]
    method(app,lambda s:signature(s)=='attachBaseContext(Landroid/content/Context;)V','wallet context',lambda s:prefix_call(s,'    invoke-static {p1}, '+H+'->attach(Landroid/content/Context;)V'))
    for name,proto in [('onActivityCreated','(Landroid/app/Activity;Landroid/os/Bundle;)V'),('onActivityResumed','(Landroid/app/Activity;)V')]:
        method(lifecycle,lambda s,n=name+proto:signature(s)==n,'keyguard '+name,lambda s:prefix_call(s,'    invoke-static {p1}, '+H+'->activity(Landroid/app/Activity;)V'))
    # BaseActivity's intent callback preserves the 60 second session when Android reuses a page.
    base=owner(lambda t:descriptor(t)=='Lcom/nearme/common/lib/BaseActivity;' and 'onNewIntent(Landroid/content/Intent;)V' in t,'base activity callback')
    method(base,lambda s:signature(s)=='onNewIntent(Landroid/content/Intent;)V','keyguard onNewIntent',lambda s:prefix_call(s,'    invoke-static {p0, p1}, '+H+'->activityIntent(Landroid/app/Activity;Landroid/content/Intent;)V'))
    # NFC feature gate is the caller of real hardware feature method, whose family participates in default-pay checks.
    nfc=owner(has_strings('VO_DEVICES_SUPPORT_NFC','android.hardware.nfc'),'NFC capability owner')
    cap=select_method(changed[nfc],has_strings('VO_DEVICES_SUPPORT_NFC'),'cached NFC getter');capref=descriptor(changed[nfc])+'->'+signature(cap.group())
    method(nfc,lambda s:signature(s).endswith('()Z') and capref in s and 'Ljava/lang/Boolean;->parseBoolean' in s,'Oplus NFC capability',lambda s:constant(s,1))
    tune=owner(lambda t:has_strings('isSupportCardTunning','invokeHasSetConfigFeature')(t),'NFC tuning adapter')
    method(tune,lambda s:has_strings('isSupportCardTunning')(s) and signature(s).endswith('()Z'),'card parameter gate',lambda s:constant(s,1))
    method(tune,lambda s:has_strings('invokeHasSetConfigFeature')(s) and signature(s).endswith('(Landroid/content/Context;)Z'),'explicit broadcast transport',lambda s:constant(s,0))
    # Keep only the app's existing empty unfreeze implementation reachable; no vendor framework binary needed.
    lazy=owner(lambda t:'mManager lazy get exception, ' in t or ('BgUnfreezeManager$mManager$2;' in t and 'EmptyLongUnfreezeManager;->INSTANCE' in t),'unfreeze lazy selector')
    empty='Lcom/finshell/freeze/sysquota/EmptyLongUnfreezeManager;'
    def unfreeze(s):
        target=s.splitlines()[0]+'\n    .locals 1\n    sget-object v0, '+empty+'->INSTANCE:'+empty+'\n    return-object v0\n.end method'
        if canonical_code(s)==canonical_code(target):return s
        if 'mManager lazy get exception, ' not in s or 'LongTimeUnfreezeManager;->INSTANCE' not in s:raise RuntimeError('Unknown unfreeze selector')
        return target
    method(lazy,lambda s:signature(s)=='invoke()Lcom/finshell/unfreeze/c;','OSense empty fallback',unfreeze)
    # Local feature utility: only the semantic capability allowlist returns early, all other feature checks stay stock.
    feature=owner(lambda t:'"OPlusFeatureUtil"' in t and 'Lcom/oplus/content/OplusFeatureConfigManager;->hasFeature' in t,'Oplus feature helper')
    def feature_gate(s):
        call=H+'->supports(Ljava/lang/String;)Z';code='    invoke-static {p0}, '+call+'\n    move-result v0\n    if-eqz v0, :wallet_feature_stock\n    return v0\n    :wallet_feature_stock\n'
        if call in s:
            rows=canonical_code(s)
            if rows[:4]!=canonical_code(code)[:4]:raise RuntimeError('Changed capability branch')
            return s
        return prefix_call(s,code)
    method(feature,lambda s:signature(s).endswith('(Ljava/lang/String;)Z') and '->hasFeature' in s,'Oplus feature aliases',feature_gate)
    # Property wrapper discovered through stable SystemPropertyUtils bridge.
    prop=owner(lambda t:descriptor(t)=='Lcom/nearme/common/lib/utils/SystemPropertyUtils;','wallet property API')
    bridge=select_method(changed[prop],lambda s:signature(s)=='get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;','wallet get wrapper')
    propref=one(re.findall(r'invoke-static \{p0, p1\}, (L[^ ]+;)->([^\n]+)',bridge.group()),'get implementation')
    impl=owner(lambda t:descriptor(t)==propref[0],'get implementation owner')
    def property_gate(s):
        code='    invoke-static {p0}, '+H+'->propertyOverride(Ljava/lang/String;)Ljava/lang/String;\n    move-result-object v0\n    if-eqz v0, :wallet_property_stock\n    return-object v0\n    :wallet_property_stock\n'
        if H in s and H+'->propertyOverride(Ljava/lang/String;)Ljava/lang/String;' not in s:raise RuntimeError('Unknown owned property helper')
        if H+'->propertyOverride' in s:
            if canonical_code(s)[:4]!=canonical_code(code)[:4]:raise RuntimeError('Changed property branch')
            return s
        return prefix_call(s,code)
    method(impl,lambda s:signature(s)==propref[1],'scoped property values',property_gate)
    # eID only aliases local package-info flags; original resolution, permission, bind and HAL remain.
    eid=owner(lambda t:'"no or more than one platform service"' in t and '->queryIntentServices' in t,'eID resolver')
    # Transit values only after the full map is assembled; wrapper preserves input request through p0 reuse.
    header=owner(lambda t:has_strings('--p-c-model--','X-NfcSupport','otav')(t),'transit header map owner')
    def wrap_headers(s):
        sig=signature(s);renamed='walletNativeOriginalHeaders'+sig[sig.index('('):]
        if H+'->headers(' in s:
            original=one((m for m in METHOD.finditer(changed[header]) if signature(m.group())==renamed),'header retained implementation')
            if '--p-c-model--' not in original.group():raise RuntimeError('Header body absent')
            return s
        if not s.splitlines()[0].startswith('.method public static '):raise RuntimeError('Unsupported header visibility')
        arg=one(re.findall(r'\((L[^;]+;)\)Ljava/util/HashMap;',sig),'header request prototype')
        original=s.replace(sig,renamed,1);ownerdesc=descriptor(changed[header])
        wrapper=s.splitlines()[0]+'\n    .locals 1\n    invoke-static {p0}, '+ownerdesc+'->'+renamed+'\n    move-result-object v0\n    invoke-static {p0, v0}, '+H+'->headers(Ljava/lang/Object;Ljava/util/Map;)V\n    return-object v0\n.end method'
        return wrapper+'\n\n'+original
    method(header,lambda s:(has_strings('--p-c-model--','X-NfcSupport','otav')(s) and not signature(s).startswith('walletNativeOriginalHeaders')) or H+'->headers(' in s,'transit headers',wrap_headers)
    # Every API callsite below has a fixed Android descriptor; each owning class/method is unique.
    mappings={
      'Landroid/content/pm/PackageManager;->hasSystemFeature(Ljava/lang/String;)Z':('virtual','feature(Landroid/content/pm/PackageManager;Ljava/lang/String;)Z'),
      'Landroid/content/pm/PackageManager;->hasSystemFeature(Ljava/lang/String;I)Z':('virtual','feature(Landroid/content/pm/PackageManager;Ljava/lang/String;I)Z'),
      'Landroid/content/pm/PackageManager;->checkPermission(Ljava/lang/String;Ljava/lang/String;)I':('virtual','permission(Landroid/content/pm/PackageManager;Ljava/lang/String;Ljava/lang/String;)I'),
      'Landroid/provider/Settings$Global;->getString(Landroid/content/ContentResolver;Ljava/lang/String;)Ljava/lang/String;':('static','settingGlobal(Landroid/content/ContentResolver;Ljava/lang/String;)Ljava/lang/String;'),
      'Landroid/provider/Settings$System;->getString(Landroid/content/ContentResolver;Ljava/lang/String;)Ljava/lang/String;':('static','settingSystem(Landroid/content/ContentResolver;Ljava/lang/String;)Ljava/lang/String;'),
      'Landroid/nfc/cardemulation/CardEmulation;->isDefaultServiceForCategory(Landroid/content/ComponentName;Ljava/lang/String;)Z':('virtual','defaultPayment(Landroid/nfc/cardemulation/CardEmulation;Landroid/content/ComponentName;Ljava/lang/String;)Z'),
    }
    for ownerdesc in ['Landroid/os/SystemProperties;','Lcom/oplus/wrapper/os/SystemProperties;']:
        for sig,helper in [('get(Ljava/lang/String;)Ljava/lang/String;','property(Ljava/lang/String;)Ljava/lang/String;'),('get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;','property(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;'),('getBoolean(Ljava/lang/String;Z)Z','propertyBoolean(Ljava/lang/String;Z)Z')]:mappings[ownerdesc+'->'+sig]=('static',helper)
    callproof=[]
    for p,text in list(changed.items()):
        before=text
        localmaps=dict(mappings)
        if p==eid:localmaps['Landroid/content/pm/PackageManager;->getPackageInfo(Ljava/lang/String;I)Landroid/content/pm/PackageInfo;']=('virtual','packageInfo(Landroid/content/pm/PackageManager;Ljava/lang/String;I)Landroid/content/pm/PackageInfo;')
        for old,(kind,new) in localmaps.items():
            pattern=r'(?m)^(    )invoke-'+kind+r'(/range)? (\{[^\n]+\}), '+re.escape(old)+r'$'
            text,count=re.subn(pattern,lambda m:m[1]+'invoke-static'+(m[2] or '')+' '+m[3]+', '+H+'->'+new,text)
            if count:callproof.append({'class':descriptor(text),'API':old,'count':count})
        for field,value in identity['build_fields'].items():
            pattern=r'(?m)^    sget-object ([vp]\d+), Landroid/os/Build;->'+field+r':Ljava/lang/String;$'
            text,count=re.subn(pattern,lambda m:'    invoke-static {}, '+H+'->build'+field+'()Ljava/lang/String;\n    move-result-object '+m[1],text)
            if count:callproof.append({'class':descriptor(text),'Build':field,'count':count})
        changed[p]=text
    # Validate whole transaction before any edits.
    for p,text in changed.items():
        signatures=[signature(m.group()) for m in METHOD.finditer(text)]
        if len(signatures)!=len(set(signatures)):raise RuntimeError('Duplicate method in '+str(p))
    for p,text in changed.items():record(session,p,source[p],text,report/'diff')
    from semantics import class_code
    helper_files=list(Path(payload).glob('smali*/**/*.smali'));same=True
    for src in helper_files:
        rel=src.relative_to(Path(payload)/src.relative_to(payload).parts[0]);existing=list(decoded.glob('smali*/'+rel.as_posix()))
        if len(existing)>1:raise RuntimeError('Duplicate owned helper')
        if not existing or class_code(existing[0].read_text())!=class_code(src.read_text()):same=False
    if not same:install_helpers(session,app,payload,report/'helpers')
    result={'semantic_rules':proof,'API_callsite_rules':callproof,'changed_files':sum(source[p]!=t for p,t in changed.items()),'old_dex_used':False,'signature_pipeline':'tools/apk_patcher.sh unchanged'}
    (report/'patch.json').write_text(json.dumps(result,indent=2));return result

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--session',type=Path,required=True);ap.add_argument('--payload',type=Path,required=True);ap.add_argument('--report',type=Path,required=True);ap.add_argument('--identity',type=Path,required=True)
    args=ap.parse_args()
    try:print(json.dumps(patch(args.session,args.payload,args.report,json.loads(args.identity.read_text()))))
    except (RuntimeError,ValueError,OSError) as error:ap.exit(1,str(error)+'\n')
