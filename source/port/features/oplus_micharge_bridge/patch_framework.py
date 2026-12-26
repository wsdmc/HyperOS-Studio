#!/usr/bin/env python3
"""MiCharge event refresh on named BatteryHandler contracts."""
import argparse,json,re
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"tools"))
from native_smali import canonical_code, code_prefix, register_layout
BH='Lcom/android/server/MiuiBatteryServiceImpl$BatteryHandler;'
OUTER='Lcom/android/server/MiuiBatteryServiceImpl;'
RUN='Lcom/android/server/MiuiBatteryServiceImpl$OplusChargeRefresh;'
def only(items,description):
    items=list(items)
    if len(items)!=1:raise RuntimeError(description+': expected one, got '+str(len(items)))
    return items[0]
def method(text,signature):
    return only([m for m in re.finditer(r'(?ms)^\.method .*?^\.end method',text) if signature in m.group().splitlines()[0]],signature)
def prepend(text,signature,body):
    m=method(text,signature);b=m.group()
    if code_prefix(b,body):return text
    if '->oplusRequestChargeRefresh()V' in b:
        raise RuntimeError('Charge callback entry is incomplete or moved')
    if '# romcompat-register-shadow-start' in b:
        raise RuntimeError('Charge callback scratch overlaps existing allocation')
    if register_layout(b)['total']>16:
        raise RuntimeError('Charge callback parameter registers exceed encoding')
    count=only(re.finditer(r'(?m)^    \.locals (\d+)$',b),'locals')
    if int(count[1])<2:raise RuntimeError('Insufficient scratch locals')
    offset=0;depth=0
    for line in b.splitlines(keepends=True):
        s=line.strip()
        if s.startswith('.annotation'):depth+=1
        elif s=='.end annotation':depth-=1
        if not depth and s and not s.startswith(('.','#')) and not s.startswith(('accessFlags','names','null','0x','}','{')):
            return text[:m.start()+offset]+body+'\n'+text[m.start()+offset:]
        offset+=len(line)
    raise RuntimeError('Cannot locate method code')
def patch(root):
    path=only(root.glob('**/com/android/server/MiuiBatteryServiceImpl$BatteryHandler.smali'),'BatteryHandler')
    text=path.read_text()
    installed=bool(re.search(r'(?m)^\.method public oplusRequestChargeRefresh\(\)V$',text))
    if not installed and any(key in text for key in ['oplusRequestChargeRefresh()V','oplusRefreshChargeState()V','mOplusRefresh:','mOplusDecimalSent:','mOplusPower:']):
        raise RuntimeError('Partial charge helper family')
    for sig in ['sendMessage(II)V','sendMessage(III)V','parseInt(Ljava/lang/String;)I','getChargingPowerMax()I']:method(text,sig)
    for field in ['mLastQuickChargeType:I','this$0:'+OUTER]:
        if field not in text:raise RuntimeError('Missing handler field '+field)
    outer=only(root.glob('**/com/android/server/MiuiBatteryServiceImpl.smali'),'outer').read_text()
    accessor=only(re.findall(r'(?m)^\.method .* (-\$\$Nest\$[^\s(]+)\('+re.escape(OUTER)+r'\)Lmiui/util/IMiCharge;',outer),'MiCharge getter')
    candidates=list(root.glob('**/MiuiBatteryServiceImpl*.smali'))
    observer=only([x for x in candidates if 'POWER_SUPPLY_QUICK_CHARGE_TYPE' in x.read_text() and 'onUEvent(' in x.read_text()],'power observer')
    receiver=only([x for x in candidates if 'android.intent.action.BATTERY_CHANGED' in x.read_text() and '->getQuickChargeType()' in x.read_text() and 'onReceive(' in x.read_text()],'battery receiver')
    os=observer.read_text();rs=receiver.read_text()
    oc=only(re.findall(r'(?m)^\.class (?:.* )?(L[^\s]+;)$',os),'observer class')
    rc=only(re.findall(r'(?m)^\.class (?:.* )?(L[^\s]+;)$',rs),'receiver class')
    of=only(re.findall(r'(?m)^\.field .* ([^\s:]+):'+re.escape(BH)+r'$',os),'observer handler')
    rf=only(re.findall(r'(?m)^\.field .* ([^\s:]+):'+re.escape(OUTER)+r'$',rs),'receiver outer')
    hgetter=only(re.findall(r'(?m)^\.method .* (-\$\$Nest\$[^\s(]+)\('+re.escape(OUTER)+r'\)'+re.escape(BH),outer),'handler getter')
    os=prepend(os,'onUEvent(',f'    iget-object v0, p0, {oc}->{of}:{BH}\n    invoke-virtual {{v0}}, {BH}->oplusRequestChargeRefresh()V')
    rs=prepend(rs,'onReceive(',f'''    invoke-virtual {{p2}}, Landroid/content/Intent;->getAction()Ljava/lang/String;
    move-result-object v0
    const-string v1, "android.intent.action.BATTERY_CHANGED"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :oplus_charge_receive_done
    iget-object v0, p0, {rc}->{rf}:{OUTER}
    invoke-static {{v0}}, {OUTER}->{hgetter}({OUTER}){BH}
    move-result-object v0
    if-eqz v0, :oplus_charge_receive_done
    invoke-virtual {{v0}}, {BH}->oplusRequestChargeRefresh()V
    :oplus_charge_receive_done''')
    ctor=method(text,'<init>(');cb=ctor.group()
    subscription='"SUBSYSTEM=power_supply"' if installed else '"POWER_SUPPLY_QUICK_CHARGE_TYPE"'
    if cb.count(subscription)!=1:raise RuntimeError('Observer subscription missing/ambiguous')
    cb=cb.replace('"POWER_SUPPLY_QUICK_CHARGE_TYPE"','"SUBSYSTEM=power_supply"')
    text=text[:ctor.start()]+cb+text[ctor.end():]
    fieldpos=text.index('\n# direct methods') if '\n# direct methods' in text else text.index('\n.method')
    fields=[f'.field private mOplusRefresh:{RUN}', '.field private mOplusDecimalSent:Z', '.field private mOplusPower:I']
    if not installed:text=text[:fieldpos]+'\n'+'\n'.join(fields)+'\n'+text[fieldpos:]
    added_helpers=f'''
.method public oplusRequestChargeRefresh()V
    .locals 4
    iget-object v0, p0, {BH}->mOplusRefresh:{RUN}
    if-nez v0, :oplus_have_refresh
    new-instance v0, {RUN}
    invoke-direct {{v0, p0}}, {RUN}-><init>({BH})V
    iput-object v0, p0, {BH}->mOplusRefresh:{RUN}
    :oplus_have_refresh
    invoke-virtual {{p0, v0}}, Landroid/os/Handler;->hasCallbacks(Ljava/lang/Runnable;)Z
    move-result v1
    if-nez v1, :oplus_refresh_queued
    const/4 v1, 0x0
    iput v1, v0, {RUN}->attempt:I
    const-wide/16 v2, 0xfa
    invoke-virtual {{p0, v0, v2, v3}}, Landroid/os/Handler;->postDelayed(Ljava/lang/Runnable;J)Z
    :oplus_refresh_queued
    return-void
.end method
.method public oplusRefreshChargeState()V
    .locals 6
    iget-object v0, p0, {BH}->this$0:{OUTER}
    invoke-static {{v0}}, {OUTER}->{accessor}({OUTER})Lmiui/util/IMiCharge;
    move-result-object v0
    if-eqz v0, :oplus_charge_end
    invoke-virtual {{v0}}, Lmiui/util/IMiCharge;->getQuickChargeType()Ljava/lang/String;
    move-result-object v1
    invoke-static {{v1}}, Landroid/text/TextUtils;->isEmpty(Ljava/lang/CharSequence;)Z
    move-result v2
    if-nez v2, :oplus_charge_end
    invoke-virtual {{p0, v1}}, {BH}->parseInt(Ljava/lang/String;)I
    move-result v1
    iget v2, p0, {BH}->mLastQuickChargeType:I
    if-eq v1, v2, :oplus_charge_power
    iput v1, p0, {BH}->mLastQuickChargeType:I
    const/4 v2, 0x0
    iput-boolean v2, p0, {BH}->mOplusDecimalSent:Z
    invoke-direct {{p0}}, {BH}->getChargingPowerMax()I
    move-result v2
    iput v2, p0, {BH}->mOplusPower:I
    goto :oplus_charge_broadcast
    :oplus_charge_power
    invoke-direct {{p0}}, {BH}->getChargingPowerMax()I
    move-result v2
    iget v3, p0, {BH}->mOplusPower:I
    if-eq v2, v3, :oplus_charge_decimal
    iput v2, p0, {BH}->mOplusPower:I
    :oplus_charge_broadcast
    const/4 v2, 0x3
    invoke-virtual {{p0, v2, v1}}, {BH}->sendMessage(II)V
    :oplus_charge_decimal
    const/4 v2, 0x1
    if-ge v1, v2, :oplus_charge_try_decimal
    const/4 v2, 0x0
    iput-boolean v2, p0, {BH}->mOplusDecimalSent:Z
    goto :oplus_charge_end
    :oplus_charge_try_decimal
    iget-boolean v1, p0, {BH}->mOplusDecimalSent:Z
    if-nez v1, :oplus_charge_end
    invoke-virtual {{v0}}, Lmiui/util/IMiCharge;->getSocDecimal()Ljava/lang/String;
    move-result-object v1
    invoke-virtual {{v0}}, Lmiui/util/IMiCharge;->getSocDecimalRate()Ljava/lang/String;
    move-result-object v2
    invoke-static {{v1}}, Landroid/text/TextUtils;->isEmpty(Ljava/lang/CharSequence;)Z
    move-result v3
    if-nez v3, :oplus_charge_end
    invoke-static {{v2}}, Landroid/text/TextUtils;->isEmpty(Ljava/lang/CharSequence;)Z
    move-result v3
    if-nez v3, :oplus_charge_end
    invoke-virtual {{p0, v1}}, {BH}->parseInt(Ljava/lang/String;)I
    move-result v1
    invoke-virtual {{p0, v2}}, {BH}->parseInt(Ljava/lang/String;)I
    move-result v2
    if-ltz v1, :oplus_charge_end
    const/16 v3, 0x63
    if-gt v1, v3, :oplus_charge_end
    if-lez v2, :oplus_charge_end
    const/4 v3, 0x4
    invoke-virtual {{p0, v3, v1, v2}}, {BH}->sendMessage(III)V
    const/4 v3, 0x1
    iput-boolean v3, p0, {BH}->mOplusDecimalSent:Z
    :oplus_charge_end
    return-void
.end method
'''
    runnable=f'''.class public final {RUN}
.super Ljava/lang/Object;
.implements Ljava/lang/Runnable;
.field private final handler:{BH}
.field public attempt:I
.method public constructor <init>({BH})V
    .locals 0
    invoke-direct {{p0}}, Ljava/lang/Object;-><init>()V
    iput-object p1, p0, {RUN}->handler:{BH}
    return-void
.end method
.method public run()V
    .locals 5
    iget-object v0, p0, {RUN}->handler:{BH}
    invoke-virtual {{v0}}, {BH}->oplusRefreshChargeState()V
    iget v1, p0, {RUN}->attempt:I
    add-int/lit8 v1, v1, 0x1
    iput v1, p0, {RUN}->attempt:I
    const/16 v2, 0x1e
    if-ge v1, v2, :oplus_refresh_end
    const-wide/16 v3, 0x1f4
    invoke-virtual {{v0, p0, v3, v4}}, Landroid/os/Handler;->postDelayed(Ljava/lang/Runnable;J)Z
    :oplus_refresh_end
    return-void
.end method
'''
    runpaths=list(root.glob('**/com/android/server/MiuiBatteryServiceImpl$OplusChargeRefresh.smali'))
    if installed:
        if os!=observer.read_text() or rs!=receiver.read_text():
            raise RuntimeError('Charge callback family incomplete')
        for field in fields:
            found=re.findall(r'(?m)^\.field[^\n]* '+re.escape(field.split()[-1])+r'(?: = [^\n]+)?$',text)
            if len(found)!=1 or found[0].removesuffix(' = false').removesuffix(' = 0x0')!=field:
                raise RuntimeError('Charge helper field changed: '+field)
        for expected in re.finditer(r'(?ms)^\.method .*?^\.end method',added_helpers):
            signature=expected.group().splitlines()[0].split()[-1]
            actual=method(text,signature).group()
            if canonical_code(actual)!=canonical_code(expected.group()) or register_layout(actual)!=register_layout(expected.group()):
                raise RuntimeError('Charge helper method changed: '+signature)
        runpath=only(runpaths,'Charge refresh Runnable')
        actual=runpath.read_text()
        for expected in re.finditer(r'(?ms)^\.method .*?^\.end method',runnable):
            signature=expected.group().splitlines()[0].split()[-1]
            body=method(actual,signature).group()
            if canonical_code(body)!=canonical_code(expected.group()) or register_layout(body)!=register_layout(expected.group()):
                raise RuntimeError('Charge Runnable changed: '+signature)
        for declaration in [line for line in runnable.splitlines() if line.startswith(('.class ','.super ','.implements ','.field '))]:
            if declaration not in actual.splitlines():raise RuntimeError('Charge Runnable declaration changed')
        return {'status':'already_patched','entries':[],'semantic_validation':'handler helpers, fields, subscription and both callbacks'}
    if runpaths:raise RuntimeError('Orphan charge refresh Runnable')
    text+=added_helpers
    path.write_text(text);observer.write_text(os);receiver.write_text(rs)
    runpath=path.parent/'MiuiBatteryServiceImpl$OplusChargeRefresh.smali';runpath.write_text(runnable)
    paths=[path,observer,receiver,runpath]
    entries=sorted({('classes.dex' if x.relative_to(root).parts[0]=='smali' else x.relative_to(root).parts[0].replace('smali_','')+'.dex') for x in paths})
    return {'status':'patched','entries':entries,'files':[str(x.relative_to(root)) for x in paths],'refresh':'thirty event-triggered 500ms probes (15s negotiation window); no endless polling','security_center_modified':False}
def main():
    p=argparse.ArgumentParser();p.add_argument('--decoded',type=Path,required=True);p.add_argument('--record',type=Path,required=True);a=p.parse_args()
    result=patch(a.decoded);a.record.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
if __name__=='__main__':main()
