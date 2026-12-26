#!/usr/bin/env python3
"""Add ROM-owned Oplus input/sensor adapters to existing Apktool sessions."""
from pathlib import Path
import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
HERE=Path(__file__).resolve().parent
PORT=HERE.parents[2]
sys.path.insert(0,str(PORT/"tools"))
import native_smali as n
HELP="Lcom/android/internal/oplus/OplusSensorCompat;"
POLICY="Lcom/android/server/policy/oplus/OplusWakePolicy;"
AOD="Lcom/android/internal/oplus/OplusAodPanelBridge;"
STEP="Lcom/android/internal/oplus/OplusStepSensor;"
GESTURE="Lcom/android/internal/oplus/OplusAodGesture;"

def helpers(session,owner,payload,names,report):
    root=Path(session)/"decoded"/owner.relative_to(Path(session)/"decoded").parts[0]
    for src in sorted(Path(payload).glob("smali*/**/*.smali")):
        if not any(src.stem==x or src.stem.startswith(x+"$") for x in names):continue
        rel=src.relative_to(Path(payload)/src.relative_to(payload).parts[0])
        dst=root/rel;dst.parent.mkdir(parents=True,exist_ok=True)
        n.record(session,dst,dst.read_text() if dst.exists() else "",src.read_text(),report)

def edit(session,path,transform,report):
    old=path.read_text();new=transform(old);n.record(session,path,old,new,report)

def each_method(text,selector,transform):
    spans=[m for m in n.METHOD.finditer(text) if selector(m.group())]
    if not spans:raise RuntimeError("No semantic method anchor")
    for m in reversed(spans):text=text[:m.start()]+transform(m.group())+text[m.end():]
    return text

def route_sensor(body,anchor,target):
    marker=HELP+"->"+target+"(Landroid/hardware/SensorManager;IZ)Landroid/hardware/Sensor;"
    start=body.find(anchor)
    if start<0:raise RuntimeError("Missing sensor anchor "+anchor)
    if marker in body[start:]:return body
    pattern=r"invoke-virtual(\/range)? (\{[^}]+\}), Landroid/hardware/SensorManager;->getDefaultSensor\(IZ\)Landroid/hardware/Sensor;"
    m=re.search(pattern,body[start:])
    if m is None:
        if marker in body[start:]:return body
        raise RuntimeError("Sensor lookup not found after "+anchor)
    a=start+m.start();b=start+m.end()
    return body[:a]+"invoke-static"+(m[1] or "")+" "+m[2]+", "+marker+body[b:]

def apply_services(session,payload,report):
    session=Path(session);report=Path(report);d=session/"decoded"
    p=n.class_file(d,"com/android/server/policy/PhoneWindowManager.smali")
    def transform(t):
        def ready(b):
            if POLICY+"->initialize" in b:return b
            return n.prepend(b,"    invoke-static/range {p0 .. p0}, "+POLICY+"->initialize(Ljava/lang/Object;)V")
        t=n.edit_method(t,"systemReady()V",ready)
        def intercept(b):
            if POLICY+"->intercept" in b:return b
            decl=re.search(r"\.locals (\d+)",b)
            if decl is None or int(decl[1])<1:raise RuntimeError("Input method needs one local")
            return n.prepend(b,"    invoke-static/range {p0 .. p1}, "+POLICY+"->intercept(Ljava/lang/Object;Landroid/view/KeyEvent;)Z\n    move-result v0\n    if-eqz v0, :oplus_native_input_continue\n    const/4 v0, 0x0\n    return v0\n    :oplus_native_input_continue")
        return n.edit_method(t,"interceptKeyBeforeQueueing(Landroid/view/KeyEvent;I)I",intercept)
    edit(session,p,transform,report);helpers(session,p,payload,["OplusWakePolicy","OplusWakeHardware"],report)

def apply_miui_services(session,payload,report):
    session=Path(session);report=Path(report);d=session/"decoded"
    p=n.class_file(d,"com/miui/server/stepcounter/StepCounterManagerService.smali")
    def transform(t):
        def ctor(b):
            marker=STEP+"->select(Landroid/hardware/SensorManager;IZ)Landroid/hardware/Sensor;"
            if marker in b:return b
            pat=r"invoke-virtual(\/range)? (\{[^}]+\}), Landroid/hardware/SensorManager;->getDefaultSensor\(IZ\)Landroid/hardware/Sensor;(?=\s+move-result-object [pv]\d+\s+iput-object [^\n]+->mSensor:Landroid/hardware/Sensor;)"
            m=n.one(re.finditer(pat,b),"step detector selection")
            return b[:m.start()]+"invoke-static"+(m[1] or "")+" "+m[2]+", "+marker+b[m.end():]
        return each_method(t,lambda b:" constructor <init>(" in b.splitlines()[0] and "mSensorManager:" in b,ctor)
    edit(session,p,transform,report);helpers(session,p,payload,["OplusStepSensor"],report)

def apply_systemui(session,payload,report):
    session=Path(session);report=Path(report);d=session/"decoded"
    injector=n.class_file(d,"com/android/keyguard/injector/KeyguardSensorInjector.smali")
    def initialize(t):
        marker=HELP+"->initialize(Landroid/content/Context;)V"
        if marker in t:return t
        pat=r"(?m)^    iput-object (p\d+), p0, Lcom/android/keyguard/injector/KeyguardSensorInjector;->mContext:Landroid/content/Context;$"
        m=n.one(re.finditer(pat,t),"pickup context")
        return t[:m.end()]+"\n\n    invoke-static/range {"+m[1]+" .. "+m[1]+"}, "+marker+t[m.end():]
    edit(session,injector,initialize,report)
    def lifecycle(t):
        for signature,target in (("onStartedGoingToSleep()V","sleeping"),("onStartedWakingUp()V","waking")):
            marker=HELP+"->"+target+"()V"
            t=n.edit_method(t,signature,lambda b:n.prepend(b,"    invoke-static {}, "+marker) if marker not in b else b)
        return t
    edit(session,injector,lifecycle,report)
    doze=n.class_file(d,"com/android/keyguard/injector/DozeServiceHostInjector.smali")
    def bind(t):
        def ctor(b):
            marker=GESTURE+"->bindDoze(Ljava/lang/Object;)V"
            if marker in b:return b
            return re.sub(r"(?m)^    return-void$",lambda m:"    invoke-static/range {p0 .. p0}, "+marker+"\n"+m[0],b)
        return each_method(t,lambda b:" constructor <init>(" in b.splitlines()[0],ctor)
    edit(session,doze,bind,report)
    icon=n.class_file(d,"com/miui/keyguard/biometrics/fod/MiuiGxzwIconView.smali")
    def note(t):
        marker=HELP+"->noteNonUi(I)V"
        return n.edit_method(t,"setNonUIMode(I)V",lambda b:n.prepend(b,"    invoke-static/range {p1 .. p1}, "+marker) if marker not in b else b)
    edit(session,icon,note,report)
    candidates=[p for p in d.glob("smali*/com/android/keyguard/injector/*.smali")
        if "#registerPickupSensor" in p.read_text() and ("getDefaultSensor" in p.read_text() or HELP+"->pickup" in p.read_text())]
    p=n.one(candidates,"pickup worker")
    def pickup(t):
        t=route_sensor(t,"#registerPickupSensor","pickup")
        pat=r"invoke-static (\{[^}]+\}), Lkotlin/text/StringsKt__StringsJVMKt;->equals\(Ljava/lang/String;Ljava/lang/String;Z\)Z"
        t,count=re.subn(pat,r"invoke-static \1, "+HELP+"->pickupName(Ljava/lang/String;Ljava/lang/String;Z)Z",t)
        if not count and HELP+"->pickupName" not in t:raise RuntimeError("Pickup name predicate not located")
        return t
    edit(session,p,pickup,report)
    fod=n.class_file(d,"com/miui/keyguard/biometrics/fod/MiuiGxzwSensor.smali")
    def prepare(t):
        def body(b):
            if HELP+"->prepareFod" in b:return b
            return n.prepend(b,"    invoke-static/range {p0 .. p0}, "+HELP+"->prepareFod(Ljava/lang/Object;)V")
        return each_method(t,lambda b:" registerDozeSensor(" in b.splitlines()[0],body)
    edit(session,fod,prepare,report)
    candidates=[p for p in d.glob("smali*/com/miui/keyguard/biometrics/fod/*.smali")
        if "#doRegisterDozeSensor#putUp" in p.read_text()]
    p=n.one(candidates,"FOD sensor worker")
    edit(session,p,lambda t:route_sensor(route_sensor(t,"#doRegisterDozeSensor#putUp","movement"),"#doRegisterDozeSensor#nonui","pocket"),report)
    # Convert an array copy at the owning callbacks, never mutate pooled SensorEvent.
    event_classes=[]
    for folder,owner in [("com/android/keyguard/injector","KeyguardSensorInjector"),("com/miui/keyguard/biometrics/fod","MiuiGxzwSensor")]:
        for p in d.glob("smali*/"+folder+"/*.smali"):
            t=p.read_text()
            if " onSensorChanged(Landroid/hardware/SensorEvent;)V" in t and "L"+folder+"/"+owner+";" in t and (
                "->mWakeupByPickUp:" in t or "->mDeviceMoving:" in t or "->setNonUIMode(" in t):
                event_classes.append(p)
    if len(event_classes)<2:raise RuntimeError("Pickup/FOD event callbacks missing")
    for p in event_classes:
        def convert(t):
            pat=r"(?m)^(    )iget-object ([pv]\d+), (p\d+), Landroid/hardware/SensorEvent;->values:\[F$"
            def value(m):return m[1]+"invoke-static/range {"+m[3]+" .. "+m[3]+"}, "+HELP+"->values(Landroid/hardware/SensorEvent;)[F\n"+m[1]+"move-result-object "+m[2]
            return each_method(t,lambda b:" onSensorChanged(Landroid/hardware/SensorEvent;)V" in b.splitlines()[0],lambda b:re.sub(pat,value,b))
        edit(session,p,convert,report)
    pulsing=n.class_file(d,"com/android/systemui/shade/PulsingGestureListener.smali")
    def guard(t):
        def body(b):
            if HELP+"->allowAodTap" in b:return b
            m=re.search(r"\.locals (\d+)",b)
            if m is None:raise RuntimeError("Pulsing gesture registers unknown")
            if int(m[1])==0:b=b[:m.start(1)]+"1"+b[m.end(1):]
            return n.prepend(b,"    invoke-static {}, "+HELP+"->allowAodTap()Z\n    move-result v0\n    if-nez v0, :oplus_aod_tap_allowed\n    const/4 v0, 0x0\n    return v0\n    :oplus_aod_tap_allowed")
        return each_method(t,lambda b:(" onDoubleTapEvent(" in b.splitlines()[0] or " onSingleTapUp(" in b.splitlines()[0]) and b.splitlines()[0].endswith(")Z"),body)
    edit(session,pulsing,guard,report)
    def gestures(t):
        def double(b):
            marker=GESTURE+"->doubleTapEnabled()Z"
            b=re.sub(r"(?m)^    iget-boolean ([pv]\d+), [pv]\d+, Lcom/android/systemui/shade/PulsingGestureListener;->(?:doubleTapEnabled|singleTapEnabled):Z$",
                lambda m:"    invoke-static {}, "+marker+"\n    move-result "+m[1],b)
            cancel=GESTURE+"->cancelSingle()V"
            return n.prepend(b,"    invoke-static {}, "+cancel) if cancel not in b else b
        t=n.edit_method(t,"onDoubleTapEvent()Z",double)
        def single(b):
            b=re.sub(r"(?m)^    iget-boolean ([pv]\d+), [pv]\d+, Lcom/android/systemui/shade/PulsingGestureListener;->singleTapEnabled:Z$",
                lambda m:"    invoke-static {}, "+GESTURE+"->singleTapEnabled()Z\n    move-result "+m[1],b)
            marker=GESTURE+"->onSingleTap(Ljava/lang/Object;)V"
            if marker in b:return b
            pattern=r"invoke-virtual \{([pv]\d+), [pv]\d+, [pv]\d+\}, Lcom/android/systemui/power/domain/interactor/PowerInteractor;->wakeUpIfDozing\(ILjava/lang/String;\)V"
            hit=n.one(re.finditer(pattern,b),"single tap final action")
            return b[:hit.start()]+"invoke-static/range {"+hit[1]+" .. "+hit[1]+"}, "+marker+b[hit.end():]
        return n.edit_method(t,"onSingleTapUp(FF)Z",single)
    edit(session,pulsing,gestures,report)
    container=n.class_file(d,"com/android/keyguard/widget/AodView.smali")
    def container_gate(t):
        marker=GESTURE+"->blockContainerTouch()Z"
        if marker in t:return t
        if n.methods(t,"dispatchTouchEvent(Landroid/view/MotionEvent;)Z"):
            raise RuntimeError("AodView now has its own dispatchTouchEvent; inspect before patching")
        field=".field private mOplusBlockedTouch:Z\n"
        at=t.index("# instance fields")+len("# instance fields")
        t=t[:at]+"\n"+field+t[at:]
        return t+"""
.method public dispatchTouchEvent(Landroid/view/MotionEvent;)Z
    .locals 3

    invoke-virtual {p1}, Landroid/view/MotionEvent;->getActionMasked()I
    move-result v0
    if-nez v0, :oplus_aod_check_gate
    const/4 v0, 0x0
    iput-boolean v0, p0, Lcom/android/keyguard/widget/AodView;->mOplusBlockedTouch:Z

    :oplus_aod_check_gate
    invoke-static {}, """+marker+"""
    move-result v0
    if-eqz v0, :oplus_aod_check_stream
    const/4 v0, 0x1
    iput-boolean v0, p0, Lcom/android/keyguard/widget/AodView;->mOplusBlockedTouch:Z

    :oplus_aod_check_stream
    iget-boolean v0, p0, Lcom/android/keyguard/widget/AodView;->mOplusBlockedTouch:Z
    if-eqz v0, :oplus_aod_dispatch_normal
    invoke-static {p1}, Landroid/view/MotionEvent;->obtain(Landroid/view/MotionEvent;)Landroid/view/MotionEvent;
    move-result-object v1
    const/4 v2, 0x3
    invoke-virtual {v1, v2}, Landroid/view/MotionEvent;->setAction(I)V
    invoke-super {p0, v1}, Landroid/widget/FrameLayout;->dispatchTouchEvent(Landroid/view/MotionEvent;)Z
    invoke-virtual {v1}, Landroid/view/MotionEvent;->recycle()V
    const/4 v0, 0x1
    return v0

    :oplus_aod_dispatch_normal
    invoke-super {p0, p1}, Landroid/widget/FrameLayout;->dispatchTouchEvent(Landroid/view/MotionEvent;)Z
    move-result v0
    return v0
.end method
"""
    edit(session,container,container_gate,report)
    aod=n.class_file(d,"com/android/keyguard/fullaod/MiuiFullAodManager.smali")
    def panel(t):
        def full(b):
            if AOD+"->setEnabled" in b:return b
            return re.sub(r"(?m)^    return ([pv]\d+)$",lambda m:"    invoke-static/range {"+m[1]+" .. "+m[1]+"}, "+AOD+"->setEnabled(Z)V\n"+m[0],b)
        t=n.edit_method(t,"fullAodEnable()Z",full)
        def constructed(b):
            call="Lcom/android/keyguard/fullaod/MiuiFullAodManager;->fullAodEnable()Z"
            returns=list(re.finditer(r"(?m)^    return-void$",b))
            if not returns:raise RuntimeError("AOD constructor has no return")
            for target in reversed(returns):
                prefix=b[:target.start()]
                instructions=[line.strip() for line in prefix.splitlines()
                              if line.strip() and not line.strip().startswith((".", "#", ":"))]
                if instructions and re.fullmatch(r"invoke-virtual(?:/range)? \{p0(?: \.\. p0)?\}, "+re.escape(call), instructions[-1]):
                    continue
                code="    invoke-virtual/range {p0 .. p0}, "+call+"\n"
                b=b[:target.start()]+code+b[target.start():]
            return b
        return each_method(t,lambda b:" constructor <init>(" in b.splitlines()[0],constructed)
    edit(session,aod,panel,report)
    # Reference syncs both entry and exit callbacks. Stock calls fullAodEnable only
    # in the entering-doze branch, so make the panel sync unconditional here.
    callbacks=[p for p in d.glob("smali*/com/android/keyguard/fullaod/*.smali")
        if " onDozingChanged(Z)V" in p.read_text() and "->isDozing:Z" in p.read_text()]
    callback=n.one(callbacks,"full AOD dozing callback")
    def dozing(t):
        def sync(b):
            pattern=r"(?m)^    iget-object ([pv]\d+), [pv]\d+, Lcom/android/keyguard/fullaod/MiuiFullAodManager[^;]+;->[^:]+:Lcom/android/keyguard/fullaod/MiuiFullAodManager;$"
            anchor=n.one(re.finditer(pattern,b),"dozing manager owner")
            reg=anchor[1]
            call="Lcom/android/keyguard/fullaod/MiuiFullAodManager;->fullAodEnable()Z"
            tail=b[anchor.end():]
            immediate=re.match(r'(?:\s*\n|[ \t]*(?:#[^\n]*|\.line[^\n]*)\n)*[ \t]*invoke-virtual(?:/range)? \{'
                               +re.escape(reg)+r'(?: \.\. '+re.escape(reg)+r')?\}, '+re.escape(call),tail)
            if immediate:return b
            code="\n    invoke-virtual/range {"+reg+" .. "+reg+"}, "+call
            return b[:anchor.end()]+code+b[anchor.end():]
        return n.edit_method(t,"onDozingChanged(Z)V",sync)
    edit(session,callback,dozing,report)
    helpers(session,injector,payload,["OplusSensorCompat","OplusAodPanelBridge","OplusAodGesture"],report)

def apply_settings(session,payload,report):
    """Expose pickup wherever this Settings build queries its capability."""
    session=Path(session);report=Path(report);d=session/"decoded"
    helper="Lcom/android/internal/oplus/OplusPickupCapability;"
    owners=[]
    for suffix in ("com/android/settings/AodAndLockScreenSettings.smali",
                   "com/android/settings/appfunctions/utils/MiuiAppFunctionUtils.smali"):
        path=n.class_file(d,suffix);owners.append(path)
        def transform(t):
            def body(b):
                return b.splitlines()[0]+"\n    .locals 1\n\n    invoke-static/range {p0 .. p0}, "+helper+"->supported(Landroid/content/Context;)Z\n    move-result v0\n    return v0\n.end method"
            return n.edit_method(t,"isSupportPickupWakeup(Landroid/content/Context;)Z",body)
        edit(session,path,transform,report)
    helpers(session,owners[0],payload,["OplusPickupCapability"],report)

def apply_device_features(directory,report=None):
    """Use current MIUIAod feature consumers; preserve display/FOD resources."""
    values={"aod_support_keycode_goto_dismiss":True,"is_only_support_keycode_goto":True,
            "is_default_temporary_style":True,"support_aod_aon":False,
            "support_aod_outer_screen_aon":False}
    directory=Path(directory)
    if not directory.is_dir():raise RuntimeError("Device feature directory is missing: "+str(directory))
    planned=[]
    for path in sorted(directory.glob("*.xml")):
        if path.is_symlink() or not path.is_file():raise RuntimeError("Unsafe device feature file: "+str(path))
        before=path.read_text();after=before
        root=ET.fromstring(before)
        if root.tag!="features":raise RuntimeError("Unexpected device feature root: "+str(path))
        for key,value in values.items():
            existing=[node for node in root if node.get("name")==key]
            if len(existing)>1 or any(node.tag!="bool" or (node.text or "").strip() not in ("true","false") for node in existing):
                raise RuntimeError("Invalid or duplicate feature "+key+" in "+str(path))
            replacement='<bool name="'+key+'">'+str(value).lower()+'</bool>'
            pattern=r"""<bool\s+name=["']"""+re.escape(key)+r"""["']\s*>\s*(?:true|false)\s*</bool>"""
            after,count=re.subn(pattern,lambda m:replacement,after)
            if existing and not count:raise RuntimeError("Unsupported feature syntax for "+key+" in "+str(path))
            if not count:
                match=n.one(re.finditer(r"</features\s*>",after),"device feature closing element")
                after=after[:match.start()]+"    "+replacement+"\n"+after[match.start():]
        ET.fromstring(after)
        if after!=before:planned.append((path,after))
    changed=[]
    for path,after in planned:path.write_text(after);changed.append(str(path))
    result={"policy":"tap_screen_10_seconds","features":values,"changed":changed}
    if report:
        Path(report).parent.mkdir(parents=True,exist_ok=True)
        Path(report).write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind",choices=("services","miui-services","systemui","settings"))
    parser.add_argument("--session",type=Path,required=True)
    parser.add_argument("--payload",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    args=parser.parse_args()
    {"services":apply_services,"miui-services":apply_miui_services,"systemui":apply_systemui,"settings":apply_settings}[args.kind](args.session,args.payload,args.report)
    print(json.dumps({"kind":args.kind,"status":"smali_applied","new_signature":False}))
if __name__=="__main__":main()
