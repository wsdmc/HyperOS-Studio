"""Current-ROM NFC semantic transformations; no archived framework/application DEX."""
from pathlib import Path
import argparse,json,re,sys,os
PORT=Path(os.environ.get('COS_WALLET_PORT',str(Path(__file__).resolve().parents[3])))
sys.path.insert(0,str(PORT/'tools'))
from native_smali import METHOD,one,record,reserve_locals,code_start,install_helpers,widen_strings,semantic_rows,register_layout
R='Llocal/mio/coloroswalletcompat/NfcRuntime;'
ROOT='com/android/nfc/'
from semantic_guards import inline_aid,parsed_apdu,offhost,CONSTRUCTORS,GETTERS,resolve_getters

def file(decoded,suffix):return one(decoded.glob('smali*/'+ROOT+suffix+'.smali'),suffix)
def method(text,signature,anchors):
    matches=[m for m in METHOD.finditer(text) if m.group().splitlines()[0].endswith(' '+signature) and all(a in '\n'.join(row[2] for row in semantic_rows(m.group())) for a in anchors)]
    return one(matches,signature+' semantic anchors '+repr(anchors))
def edit(text,signature,anchors,transform):
    m=method(text,signature,anchors);return text[:m.start()]+transform(m.group())+text[m.end():]
def invoke1(reg,target):return f'    invoke-static/range {{{reg} .. {reg}}}, {R}->{target}\n'
def exits(body,target,params=(),result=False):
    """Preserve original arguments in fresh words; callbacks survive baksmali."""
    rows=list(re.finditer(r'(?m)^    return(?:-void|-object|-wide)?(?: ([vp]\d+))?\s*$',body))
    if not rows:raise RuntimeError('No normal exit')
    semantic=semantic_rows(body)
    name=target.split('(',1)[0]
    owned=[(i,row) for i,row in enumerate(semantic) if row[2].startswith('invoke-') and R+'->'+name+'(' in row[2]]
    if owned:
        if len(owned)!=len(rows):raise RuntimeError('Partially patched callback '+target)
        if params:
            width=len(params)+(1 if result else 0)
            local_count=register_layout(body)['locals']
            scratch=['v'+str(i) for i in range(local_count-width,local_count)]
            if int(scratch[0][1:])<0:raise RuntimeError('Invalid callback register frame')
            for i,(reg,(word,kind)) in enumerate(zip(scratch,params)):
                expected=f'move{"-object" if kind=="L" else ""}/from16 {reg}, p{word}'
                if semantic[i][2]!=expected:raise RuntimeError('Callback argument capture changed '+target)
            expected=f'invoke-static/range {{{scratch[0]} .. {scratch[-1]}}}, {R}->{target}'
        else:
            expected=f'invoke-static {{}}, {R}->{target}'
        accepted=[]
        for i,row in enumerate(semantic):
            if not re.fullmatch(r'return(?:-void|-object|-wide)?(?: [vp]\d+)?',row[2]):continue
            callindex=i-2 if result else i-1
            if callindex<0 or semantic[callindex][2]!=expected:raise RuntimeError('Callback no longer guards exact return/registers '+target)
            if result:
                returnreg=row[2].split()[-1]
                if semantic[i-1][2]!='move-result '+returnreg or callindex==0 or semantic[callindex-1][2]!=f'move/from16 {scratch[-1]}, {returnreg}':raise RuntimeError('Callback result flow changed '+target)
            accepted.append(callindex)
        if accepted!=[i for i,row in owned]:raise RuntimeError('Unexpected callback placement '+target)
        return body
    if not params:
        return re.sub(r'(?m)^    return(?:-void|-object|-wide)?(?: [vp]\d+)?\s*$',lambda m:'    invoke-static {}, '+R+'->'+target+'\n\n'+m.group(),body)
    body,scratch=reserve_locals(body,len(params)+(1 if result else 0))
    setup=[]
    for reg,(word,kind) in zip(scratch,params):setup.append(f'    move{"-object" if kind=="L" else ""}/from16 {reg}, p{word}')
    at=code_start(body)
    body=body[:at]+'\n'.join(setup)+'\n'+body[at:]
    # Setup before the allocator shadow copies reads the incoming true pN.
    def replace(m):
        code=''
        if result:code+=f'    move/from16 {scratch[-1]}, {m[1]}\n'
        code+=f'    invoke-static/range {{{scratch[0]} .. {scratch[-1]}}}, {R}->{target}\n'
        if result:code+=f'    move-result {m[1]}\n'
        return code+'\n'+m.group()
    return re.sub(r'(?m)^    return(?:-void|-object|-wide)?(?: ([vp]\d+))?\s*$',replace,body)

def preflight(decoded):
    requirements={
    'NfcService':['sendMessage(ILjava/lang/Object;)V','setTechnologyABFRoute(II)V','commitRouting(Z)V','applyRouting(Z)V','sendRFConfig([B[B)I','isNfcEnabled()Z','getUserId()I'],
    'dhimpl/NativeNfcManager':['setIsoDepProtocolRoute(I)V','setTechnologyABFRoute(II)V','commitRouting()I','disableDiscovery()V','sendRawVendorCmd(III[B)Lcom/android/nfc/NfcVendorNciResponse;'],
    'cardemulation/RegisteredAidCache':['updateRoutingLocked(ZZ)I'],
    'rftools/RFConfigUtils':['getRegisterInfo([B)Lcom/android/nfc/NfcVendorNciResponse;'],
    'cardemulation/CardEmulationManager':['setDefaultServiceForCategoryChecked(ILandroid/content/ComponentName;Ljava/lang/String;)Z'],
    'cardemulation/RegisteredServicesCache':['getService(ILandroid/content/ComponentName;)Landroid/nfc/cardemulation/ApduServiceInfo;'],
    'cardemulation/CardEmulationManager$CardEmulationInterface':['setOffHostForService(ILandroid/content/ComponentName;Ljava/lang/String;)Z','getAidGroupForService(ILandroid/content/ComponentName;Ljava/lang/String;)Landroid/nfc/cardemulation/AidGroup;','registerAidGroupForService(ILandroid/content/ComponentName;Landroid/nfc/cardemulation/AidGroup;)Z'],
    'NfcService$NfcAdapterService':['getTagIntentAppPreferenceForUser(I)Ljava/util/Map;']}
    for owner,signatures in requirements.items():
        text=file(decoded,owner).read_text()
        for signature in signatures:method(text,signature,[])
    handlers=[]
    for p in decoded.glob('smali*/'+ROOT+'*.smali'):
        text=p.read_text()
        if 'Lcom/android/nfc/DeviceHost;->setIsoDepProtocolRoute(I)V' not in text:continue
        for m in METHOD.finditer(text):
            body=m.group()
            if 'Lcom/android/nfc/DeviceHost;->setIsoDepProtocolRoute(I)V' not in body:continue
            if not m.group().splitlines()[0].endswith('(Landroid/os/Message;)V'):continue
            label=re.findall(r'^    :(\w+)',body[:body.index('Lcom/android/nfc/DeviceHost;->setIsoDepProtocolRoute(I)V')],re.M)[-1]
            values=[]
            for switch in re.finditer(r'\.packed-switch (0x[\da-f]+)(.*?)\.end packed-switch',body,re.S):
                rows=re.findall(r':(\w+)',switch[2])
                if label in rows:values.append(int(switch[1],16)+rows.index(label))
            if values!=[22]:raise RuntimeError('ISO routing message layout drift '+repr(values))
            handlers.append(str(p))
    one(handlers,'ISO message 22 CFG')
    return {'java_api_preflight':requirements,'iso_message':22,'iso_handler':handlers[0]}

def patch(session,payload,report):
    session=Path(session);decoded=session/'decoded';report=Path(report);report.mkdir(parents=True,exist_ok=True)
    contract=preflight(decoded);pending={};counts={}
    def change(suffix,fn):
        p=file(decoded,suffix);old=pending.get(p,p.read_text());pending[p]=fn(old)
    # Stable native ABI is preserved. Every current call receives its postprocessor.
    native={'doGetDefaultRouteDestination()I':'route(I)I','doGetDefaultIsoDepRouteDestination()I':'isoRoute(I)I','doGetDefaultOffHostRouteDestination()I':'offHostRoute(I)I','doGetDefaultFelicaRouteDestination()I':'felicaRoute(I)I','doGetDefaultScRouteDestination()I':'route(I)I','doGetOffHostEseDestination()[B':'routes([B)[B'}
    routing=file(decoded,'cardemulation/RoutingOptionManager').read_text()
    for sig in native:method(routing,sig,[])
    for p in decoded.glob('smali*/'+ROOT+'**/*.smali'):
        text=p.read_text();after=text
        for sig,target in native.items():
            pattern=r'(    invoke-virtual(?:/range)? [^\n]+Lcom/android/nfc/cardemulation/RoutingOptionManager;->'+re.escape(sig)+r'\n\s*move-result(?:-object)? ([vp]\d+)\n)'
            def post(m):
                tail=after[m.end():];expected=R+'->'+target
                next_instructions=[x.strip() for x in tail.splitlines() if x.strip() and not x.lstrip().startswith(('#','.'))][:2]
                if next_instructions and expected in next_instructions[0]:
                    kind='-object' if target.endswith('[B') else ''
                    if next_instructions[0] != invoke1(m[2],target).strip() or len(next_instructions)!=2 or next_instructions[1]!=f'move-result{kind} {m[2]}':raise RuntimeError('Existing native result guard changed '+sig)
                    return m.group()
                reg=m[2];kind='-object' if target.endswith('[B') else ''
                return m.group()+'\n'+invoke1(reg,target)+f'    move-result{kind} {reg}\n'
            matches=list(re.finditer(pattern,after));counts[sig]=counts.get(sig,0)+len(matches)
            after=re.sub(pattern,post,after)
        if after!=text:pending[p]=after
    expected_native={'doGetDefaultRouteDestination()I':3,'doGetDefaultIsoDepRouteDestination()I':4,'doGetDefaultOffHostRouteDestination()I':5,'doGetDefaultFelicaRouteDestination()I':4,'doGetDefaultScRouteDestination()I':5,'doGetOffHostEseDestination()[B':1}
    if counts!=expected_native:raise RuntimeError('Native route callsite layout changed: '+repr(counts))
    expected_helpers={}
    for sig,target in native.items():expected_helpers[target]=expected_helpers.get(target,0)+counts[sig]
    found_helpers={target:0 for target in expected_helpers}
    for p in decoded.glob('smali*/'+ROOT+'**/*.smali'):
        for row in semantic_rows(pending.get(p,p.read_text())):
            for target in expected_helpers:
                if not row[2].startswith('invoke-') or R+'->'+target.split('(',1)[0]+'(' not in row[2]:continue
                if not row[2].endswith(', '+R+'->'+target):raise RuntimeError('Native wrapper prototype changed')
                found_helpers[target]+=1
    if found_helpers!=expected_helpers:raise RuntimeError('Duplicate/misplaced native wrapper call')
    change('cardemulation/RoutingOptionManager',lambda s:edit(s,'<init>()V',['"mDefaultRoute=0x"','"eSE"','->mRouteForSecureElement:'],lambda b:exits(b,'routingReady(Ljava/lang/Object;)V',[(0,'L')])))
    change('cardemulation/RoutingOptionManager',lambda s:edit(s,'overwriteRoutingTable()V',['"overwriteRoutingTable:','->mDefaultIsoDepRoute:I'],lambda b:exits(b,'routingChanged()V')))
    def card(s):
        for signature in [m.group().splitlines()[0].split()[-1] for m in METHOD.finditer(s) if '<init>(' in m.group().splitlines()[0]]:
            s=edit(s,signature,['->mRoutingOptionManager:','->mServiceCache:'],lambda b:exits(b,'cardReady(Ljava/lang/Object;)V',[(0,'L')]))
        for sig,anchors in [('onServicesUpdated(ILjava/util/List;)V',['->mAidCache:']),('onWalletRoleHolderChanged(ILjava/lang/String;)V',['->mPreferredServices:']),('onUserSwitched(I)V',['->mServiceCache:'])]:
            s=edit(s,sig,anchors,lambda b:exits(b,'policyEvent()V'))
        return s
    change('cardemulation/CardEmulationManager',card)
    def cache(s):
        sig='<init>(Landroid/content/Context;Lcom/android/nfc/cardemulation/WalletRoleObserver;Lcom/android/nfc/cardemulation/AidRoutingManager;)V'
        s=edit(s,sig,['->mRoutingManager:'],lambda b:exits(b,'aidReady(Ljava/lang/Object;)V',[(3,'L')]))
        # R8 inlines configureRouting in this release; locate the live manager read.
        return edit(s,'updateRoutingLocked(ZZ)I',['\"configureRouting(\"','\"configureRouting: Nb of AIDs in aidMap=\"'],inline_aid)
    change('cardemulation/RegisteredAidCache',cache)
    change('NfcApplication',lambda s:edit(s,'onCreate()V',['Lcom/android/nfc/NfcService;->sService:','Lcom/android/nfc/NfcService;->mHandler:'],lambda b:exits(b,'applicationReady(Landroid/content/Context;)V',[(0,'L')])))
    change('NfcService$NfcAdapterService',lambda s:edit(s,'setTagIntentAppPreferenceForUser(ILjava/lang/String;Z)I',['->mTagAppPrefList:'],lambda b:exits(b,'tagPreferenceEvent(ILjava/lang/String;I)I',[(1,'I'),(2,'L')],True)))
    change('NfcDispatcher$DispatchInfo',lambda s:edit(s,'tryStartActivity(Landroid/content/Intent;)Z',['->queryIntentActivitiesAsUser(','->packageManager:'],lambda b:exits(b,'chooser(Ljava/lang/Object;Landroid/content/Intent;Z)Z',[(0,'L'),(1,'L')],True)))
    # Every parsed service created inside NFC is normalized; getter use is local.
    getters=resolve_getters(decoded)
    apdu_count=getter_count=getter_existing=0
    seen_constructors=set();seen_getters=set()
    for p in decoded.glob('smali*/'+ROOT+'**/*.smali'):
        before=pending.get(p,p.read_text());after=before
        owner=p.relative_to(decoded).as_posix().split(ROOT,1)[1][:-6]
        for m in reversed(list(METHOD.finditer(after))):
            body=m.group();signature=body.splitlines()[0].split()[-1];key=(owner,signature)
            semantic='\n'.join(row[2] for row in semantic_rows(body))
            if 'Landroid/nfc/cardemulation/ApduServiceInfo;-><init>(' in semantic or R+'->parsedApdu(' in semantic:
                if key not in CONSTRUCTORS:raise RuntimeError('Unknown parsed service site '+repr(key))
                body=parsed_apdu(body,CONSTRUCTORS[key]);seen_constructors.add(key);apdu_count+=1
            if 'Landroid/nfc/cardemulation/ApduServiceInfo;->getOffHostSecureElement(' in semantic or R+'->offHost(' in semantic or key in getters:
                if key not in getters:raise RuntimeError('Unknown off-host getter site '+repr(key))
                body,n,existing=offhost(body,getters[key]);getter_count+=n;getter_existing+=existing;seen_getters.add(key)
            after=after[:m.start()]+body+after[m.end():]
        if after!=before:pending[p]=after
    if seen_constructors!=set(CONSTRUCTORS) or apdu_count!=2:raise RuntimeError('Supported ApduServiceInfo constructor sites missing/duplicated')
    if seen_getters!=set(getters) or getter_count+getter_existing!=9:raise RuntimeError('Supported off-host getter sites missing/duplicated')
    # Record only once all semantic searches and layout contracts passed.
    for p,after in pending.items():record(session,p,p.read_text(),after,report/'diffs')
    install_helpers(session,file(decoded,'NfcApplication'),Path(payload),report/'helpers')
    contract.update({'native_calls':counts,'apdu_constructors':apdu_count,'offhost_getters_patched':getter_count,'offhost_getters_existing':getter_existing,'offhost_getters_total':getter_count+getter_existing,'owner_files':len(pending),'source':'current ROM, scripts applied every run','runtime':'new source, no Xposed'})
    (report/'contract.json').write_text(json.dumps(contract,indent=2))
    return contract
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('session',type=Path);p.add_argument('payload',type=Path);p.add_argument('report',type=Path);a=p.parse_args();patch(a.session,a.payload,a.report)
