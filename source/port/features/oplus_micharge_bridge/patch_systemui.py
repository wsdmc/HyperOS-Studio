#!/usr/bin/env python3
"""Enable Xiaomi's W MAX presentation for HAL-confirmed high-power charging."""
import argparse,json,re
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"tools"))
from native_smali import canonical_code
def one(items,label):
    items=list(items)
    if len(items)!=1:raise RuntimeError(label+': expected one match, got '+str(len(items)))
    return items[0]
def _instructions(body):
    return canonical_code(body)

def _register_independent(body):
    """Compare the reviewed stock flow while allowing consistent register renumbering."""
    aliases={}
    return [re.sub(r'(?<![\w$/>:;])([vp]\d+)(?![\w$/:;])',
                   lambda m:aliases.setdefault(m[1],'r'+str(len(aliases))),row)
            for row in canonical_code(body)]

# This is a precondition contract, never copied into a ROM method. Unknown logic
# must be reviewed before the owned high-power presentation replaces it.
STOCK_CLOSED_UI = """
.method public static shouldShowDoubleChargeClosedUI()Z
    .registers 6

    const-class v0, Lcom/miui/charge/MiuiChargeController;

    invoke-static {v0}, Lcom/miui/systemui/interfacesmanager/InterfacesImplManager;->getImpl(Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object v1

    check-cast v1, Lcom/miui/charge/MiuiChargeController;

    iget-boolean v1, v1, Lcom/miui/charge/MiuiChargeController;->mIsFastCharge:Z

    invoke-static {v0}, Lcom/miui/systemui/interfacesmanager/InterfacesImplManager;->getImpl(Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object v2

    check-cast v2, Lcom/miui/charge/MiuiChargeController;

    iget-boolean v2, v2, Lcom/miui/charge/MiuiChargeController;->mWirelessCharging:Z

    invoke-static {v0}, Lcom/miui/systemui/interfacesmanager/InterfacesImplManager;->getImpl(Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object v0

    check-cast v0, Lcom/miui/charge/MiuiChargeController;

    iget-object v0, v0, Lcom/miui/charge/MiuiChargeController;->mBatteryStatus:Lcom/miui/systemui/charge/BatteryStatus;

    iget v0, v0, Lcom/miui/systemui/charge/BatteryStatus;->miuiChargerVerified:I

    const/4 v3, 0x0

    const/4 v4, 0x1

    if-nez v0, :cond_22

    move v0, v4

    goto :goto_23

    :cond_22
    move v0, v3

    :goto_23
    sget-boolean v5, Lcom/miui/charge/ChargeUtils;->SUPPORT_DOUBLE_CHARGE:Z

    if-eqz v5, :cond_2e

    if-eqz v1, :cond_2b

    if-eqz v0, :cond_2e

    :cond_2b
    if-nez v2, :cond_2e

    return v4

    :cond_2e
    return v3
.end method
"""

def patch(root):
    path=one(root.glob('**/com/miui/charge/ChargeUtils.smali'),'ChargeUtils')
    text=path.read_text()
    original=text
    fields=['SUPPORT_DOUBLE_CHARGE:Z']
    for f in fields:
        if f not in text:raise RuntimeError('Missing '+f)
    cls=one(re.findall(r'(?m)^\.class .* (L[^\s]+;)$',text),'class')
    clinit=one([m for m in re.finditer(r'(?ms)^\.method .*?^\.end method',text) if '<clinit>()V' in m.group().splitlines()[0]],'clinit')
    body=clinit.group()
    pattern=r'(?m)^(\s*)sput-boolean ([vp]\d+), '+re.escape(cls)+r'->SUPPORT_DOUBLE_CHARGE:Z$'
    m=one(re.finditer(pattern,body),'double-charge store')
    previous = [line.strip() for line in body[:m.start()].splitlines()
                if line.strip() and not line.strip().startswith((".", "#"))]
    if not previous or not re.fullmatch(r"const(?:/4|/16)? " + re.escape(m[2]) + r", 0x1", previous[-1]):
        opcode='const/4' if int(m[2][1:])<=15 else 'const/16'
        body=body[:m.start()]+f'\n    {opcode} {m[2]}, 0x1\n'+body[m.start():]
    text=text[:clinit.start()]+body+text[clinit.end():]
    method=one([m for m in re.finditer(r'(?ms)^\.method .*?^\.end method',text) if 'shouldShowDoubleChargeClosedUI()Z' in m.group().splitlines()[0]],'closed UI')
    controller='Lcom/miui/charge/MiuiChargeController;'
    cp=one(root.glob('**/com/miui/charge/MiuiChargeController.smali'),'controller').read_text()
    if 'mChargeSpeed:I' not in cp or 'mWirelessCharging:Z' not in cp:raise RuntimeError('Missing charge state fields')
    body=f'''.method public static shouldShowDoubleChargeClosedUI()Z
    .locals 3
    const-class v0, {controller}
    invoke-static {{v0}}, Lcom/miui/systemui/interfacesmanager/InterfacesImplManager;->getImpl(Ljava/lang/Class;)Ljava/lang/Object;
    move-result-object v0
    check-cast v0, {controller}
    const/4 v1, 0x0
    if-eqz v0, :oplus_real_fast_charge
    iget-boolean v2, v0, {controller}->mWirelessCharging:Z
    if-nez v2, :oplus_real_fast_charge
    iget v0, v0, {controller}->mChargeSpeed:I
    const/4 v2, 0x3
    if-ge v0, v2, :oplus_real_fast_charge
    const/4 v1, 0x1
    :oplus_real_fast_charge
    return v1
.end method'''
    if _instructions(method.group()) != _instructions(body):
        if _register_independent(method.group()) != _register_independent(STOCK_CLOSED_UI):
            raise RuntimeError('Unknown double-charge UI decision flow; refusing method replacement')
        text=text[:method.start()]+body+text[method.end():]
    if text == original:
        return {'status':'already_patched','entries':[]}
    path.write_text(text)
    dex=path.relative_to(root).parts[0]
    return {'status':'patched','entries':['classes.dex' if dex=='smali' else dex.replace('smali_','')+'.dex'],'files':[str(path.relative_to(root))],'scope':'presentation only; native high-power tier 3, no setting getter hooks or control enabling'}
def main():
    p=argparse.ArgumentParser();p.add_argument('--decoded',type=Path,required=True);p.add_argument('--record',type=Path,required=True);a=p.parse_args()
    r=patch(a.decoded);a.record.write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
if __name__=='__main__':main()
