"""Semantic display seams in the framework's already-open APK/JAR sessions.

No ROM class or method is replaced from a archived payload. Only the generated
research.* helpers are owned by this feature. All edits are planned before any
decoded file is written; unsupported/ambiguous bodies raise an error.
"""
from pathlib import Path
import importlib.util
import json
import re
import sys

H = "Lresearch/color/UnifiedColorAndroidHost;"
POLICY = "Lresearch/color/ColorPolicyState;"
CDS = "Lcom/android/server/display/color/ColorDisplayService;"
DPC = "Lcom/android/server/display/DisplayPowerController;"
PULSE = "Lresearch/flicker/v3/PulseAndroidHost;"
DFMS = "Lcom/android/server/display/DisplayFeatureManagerService;"
CWB = "Lresearch/cwb/CwbSystemObserver;"
FUSION = "Lresearch/fusion/FusionSystemObserver;"
HERE = Path(__file__).resolve().parent
n = None


def load_native(port):
    global n
    filename = Path(port) / "tools/native_smali.py"
    spec = importlib.util.spec_from_file_location("display_native_smali", filename)
    n = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(n)


def method(text, signature):
    return n.one(n.methods(text, signature), signature)


def executable(body):
    return n.semantic_rows(body)


def physical(body, register):
    return int(register[1:]) + (n.register_layout(body)["locals"] if register[0] == "p" else 0)


def call(body, target, registers=()):
    registers = list(registers)
    if len(registers) == 1:
        return "    invoke-static/range {" + registers[0] + " .. " + registers[0] + "}, " + target
    if len(registers) > 5 or any(physical(body, r) > 15 for r in registers):
        raise RuntimeError("Unsupported register encoding for " + target)
    return "    invoke-static {" + ", ".join(registers) + "}, " + target


def normalized_row(row):
    # One-word invoke/range is equivalent to invoke with a single register.
    row = re.sub(r"invoke-static/range \{([vp]\d+) \.\. \1\}", r"invoke-static {\1}", row)
    return row


def calls(body, target):
    return [(i, row) for i, row in enumerate(executable(body))
            if row[2].startswith("invoke-") and row[2].endswith(", " + target)]


def ensure_plain_call(body, target, regs, offset):
    code = call(body, target, regs)
    existing = calls(body, target)
    if existing:
        _, row = n.one(existing, target)
        if normalized_row(row[2]) != normalized_row(code.strip()):
            raise RuntimeError("Changed existing display call: " + target)
        # The caller supplies the insertion anchor before or after an owned call.
        lo, hi = sorted((row[0], offset))
        between = body[lo:hi]
        real = [r for r in executable(between) if not r[2].startswith(":")]
        if any(not r[2].endswith(", " + target) for r in real):
            raise RuntimeError("Moved existing display call: " + target)
        return body
    return body[:offset] + code + "\n" + body[offset:]


def final_return(body, target, regs=("p0",), count=1):
    returns = [r for r in executable(body) if r[2] == "return-void"]
    if len(returns) != count:
        raise RuntimeError("Unexpected return flow: " + body.splitlines()[0])
    return ensure_plain_call(body, target, regs, returns[-1][0])


def entry_call(body, target, regs):
    return ensure_plain_call(body, target, regs, n.after_register_shadow(body))


def require_local(body, count, limit=16):
    layout = n.register_layout(body)
    if layout["locals"] < count or (limit and layout["total"] > limit):
        raise RuntimeError("Unsupported scratch registers: " + body.splitlines()[0])


def gate(body, target, stem):
    require_local(body, 1)
    if calls(body, target):
        owned, reg = n.guarded_helper(body, target, "if-eqz")
        if reg != "v0" or owned[0] != n.after_register_shadow(body):
            raise RuntimeError("Changed display ownership gate")
        return body
    label = n.unique_label(body, stem)
    code = call(body, target) + "\n    move-result v0\n    if-eqz v0, " + label + "\n    return-void\n    " + label + "\n"
    offset = n.after_register_shadow(body)
    return body[:offset] + code + body[offset:]


def add_field(text, declaration):
    name = declaration.split()[-1]
    existing = re.findall(r"(?m)^\.field[^\n]* " + re.escape(name) + r"(?: = [^\n]+)?$", text)
    if existing:
        if existing != [declaration] and existing != [declaration + " = false"]:
            raise RuntimeError("Conflicting field: " + name)
        return text
    offset = method_start = n.one(list(n.METHOD.finditer(text))[:1], "first method").start()
    return text[:offset] + declaration + "\n\n" + text[method_start:]


def add_method(text, body):
    signature = body.strip().splitlines()[0].split()[-1]
    matches = n.methods(text, signature)
    if matches:
        old = n.one(matches, signature).group()
        if n.canonical_code(old) != n.canonical_code(body) or n.register_layout(old) != n.register_layout(body):
            raise RuntimeError("Conflicting owned wrapper: " + signature)
        return text
    return text.rstrip() + "\n\n" + body.strip() + "\n"


def normalized_helper(text):
    text=re.sub(r"(?m)^(    const-string)/jumbo ",r"\1 ",text)
    # DEX payloads must be aligned; a rebuild may add a padding nop that is not
    # part of execution. Only remove it immediately before a data payload.
    return re.sub(r"(?m)^    nop\n\n(?=    :[\w$.-]+\n    \.(?:packed-switch|sparse-switch|array-data))","",text)


def transform_cds(text):
    for field in ("mCurrentUser:I", "mContentObserver:Landroid/database/ContentObserver;", "mHandler:Landroid/os/Handler;"):
        n.one(re.findall(r"(?m)^\.field[^\n]* " + re.escape(field) + "$", text), "CDS field " + field)
    method(text,"getColorModeInternal()I");method(text,"isAccessibilityEnabled()Z")
    for signature, target in [("onStart()V", "bind"), ("setUp()V", "setupComplete"),
                              ("tearDown()V", "observerDetached"),
                              ("onAccessibilityActivated()V", "accessibilityChanged")]:
        text = n.edit_method(text, signature, lambda b, t=target: final_return(b, H + "->" + t + "(Ljava/lang/Object;)V"))
    for signature in ["onUserSwitching(Lcom/android/server/SystemService$TargetUser;Lcom/android/server/SystemService$TargetUser;)V",
                      "onUserStarting(Lcom/android/server/SystemService$TargetUser;)V",
                      "onUserStopping(Lcom/android/server/SystemService$TargetUser;)V"]:
        def switching(body):
            hit = n.one(re.finditer(r"(?m)^    iput ([vp]\d+), [vp]\d+, Landroid/os/Message;->arg1:I$", body), "user message arg1")
            return ensure_plain_call(body, H + "->userChanging(Ljava/lang/Object;I)V", ("p0", hit[1]), hit.start())
        text = n.edit_method(text, signature, switching)
    def composition(body):
        target = H + "->composition(Ljava/lang/Object;II)I"
        hit = n.one(re.finditer(r"(?m)^    invoke-virtual \{([vp]\d+), (p1), ([vp]\d+), ([vp]\d+), ([vp]\d+)\}, Lcom/android/server/display/color/DisplayTransformManager;->setColorMode\(I\[F\[FI\)Z$", body), "display transform setColorMode")
        code = call(body, target, ("p0", "p1", hit[5])) + "\n    move-result " + hit[5] + "\n"
        old = calls(body, target)
        if old:
            _, row = n.one(old, target)
            actual = [normalized_row(r[2]) for r in executable(body[row[0]:hit.start()])]
            expected = [normalized_row(r[2]) for r in executable(code)]
            if actual != expected: raise RuntimeError("Changed composition seam")
        else:
            body = body[:hit.start()] + code + body[hit.start():]
        return final_return(body, H + "->accessibilityChanged(Ljava/lang/Object;)V", count=2)
    return n.edit_method(text, "onDisplayColorModeChanged(I)V", composition)


def transform_observer(text):
    owner = n.one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$", text), "observer descriptor")
    text = add_field(text, ".field private final mUnifiedRegistration:Ljava/lang/Object;")
    def construct(body):
        target = H + "->captureObserver(Ljava/lang/Object;)Ljava/lang/Object;"
        if n.register_layout(body)["locals"] == 0:
            # A zero-local constructor with pN-only operands can grow without
            # changing any pre-existing physical-register alias.
            if re.search(r"\bv\d+\b", "\n".join(r[2] for r in executable(body))):
                raise RuntimeError("Observer constructor uses physical argument aliases")
            body = re.sub(r"(?m)^    \.locals 0$", "    .locals 1", body)
        require_local(body, 1)
        ret = n.one([r for r in executable(body) if r[2] == "return-void"], "observer constructor return")
        code = call(body, target, ("p1",)) + "\n    move-result-object v0\n    iput-object v0, p0, " + owner + "->mUnifiedRegistration:Ljava/lang/Object;\n"
        old = calls(body, target)
        if old:
            _, row = n.one(old, target)
            if [normalized_row(r[2]) for r in executable(body[row[0]:ret[0]])] != [normalized_row(r[2]) for r in executable(code)]:
                raise RuntimeError("Changed observer capture")
            return body
        return body[:ret[0]] + code + body[ret[0]:]
    text = n.edit_method(text, "<init>(Lcom/android/server/display/color/ColorDisplayService;Landroid/os/Handler;)V", construct)
    def changed(body):
        require_local(body, 4)
        target = H + "->settingsChanged(Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/String;)Z"
        rows = executable(body)
        # The setting-name null guard is followed by its hashCode switch. Its
        # merge label is shared by null URI and non-null getLastPathSegment.
        hits = [(i, r) for i, r in enumerate(rows) if re.fullmatch(r"if-eqz v0, :[\w$.-]+", r[2])
                and i + 1 < len(rows) and "->hashCode()I" in rows[i+1][2]]
        _, anchor = n.one(hits, "setting-name null guard before hash switch")
        if "Landroid/net/Uri;->getLastPathSegment()Ljava/lang/String;" not in body[:anchor[0]]:
            raise RuntimeError("Unknown setting-name origin")
        if calls(body, target):
            owned, reg = n.guarded_helper(body, target, "if-eqz")
            if reg != "v3": raise RuntimeError("Changed settings observer result")
            prior = [r[2] for r in executable(body[:owned[0]])][-2:]
            expected = ["iget-object v1, p0, " + owner + "->this$0:" + CDS,
                        "iget-object v2, p0, " + owner + "->mUnifiedRegistration:Ljava/lang/Object;"]
            if prior != expected or normalized_row(owned[2]) != normalized_row(call(body,target,("v1","v2","v0")).strip()):
                raise RuntimeError("Changed settings observer identity")
            if len(executable(body[owned[0]:anchor[0]]))!=5:
                raise RuntimeError("Moved settings observer gate")
            return body
        label = n.unique_label(body, "display_stack_stock_observer")
        code = "    iget-object v1, p0, " + owner + "->this$0:" + CDS + "\n"
        code += "    iget-object v2, p0, " + owner + "->mUnifiedRegistration:Ljava/lang/Object;\n"
        code += call(body, target, ("v1", "v2", "v0")) + "\n    move-result v3\n    if-eqz v3, " + label + "\n    return-void\n    " + label + "\n"
        return body[:anchor[0]] + code + body[anchor[0]:]
    return n.edit_method(text, "onChange(ZLandroid/net/Uri;)V", changed)


def transform_hdr(text):
    def constructor(body):
        anchor = n.one(re.finditer(r"(?m)^    invoke-direct \{p0\}, Landroid/view/SurfaceControlHdrLayerInfoListener;-><init>\(\)V\n", body), "HDR listener superclass constructor")
        return ensure_plain_call(body, POLICY + "->beginHdrSource(Ljava/lang/Object;)V", ("p0",), anchor.end())
    text = n.edit_method(text, "<init>(Lcom/android/server/display/DisplayManagerService;)V", constructor)
    return n.edit_method(text, "onHdrInfoChanged(Landroid/os/IBinder;IIIIF)V", lambda b: entry_call(b, POLICY + "->publishHdr(Ljava/lang/Object;Ljava/lang/Object;II)V", ("p0","p1","p2","p5")))


def physical_code(body):
    """Compare executable register operands, including explicit parameter aliases."""
    base = n.register_layout(body)["locals"]
    lines = []
    for line in body.splitlines(keepends=True):
        pieces = n._code_segments(line)
        for index in range(0, len(pieces), 2):
            pieces[index] = n._REGISTER.sub(
                lambda m: "v" + str(base + int(m[2])) if m[1] == "p" else m.group(), pieces[index])
        lines.append("".join(pieces))
    return [normalized_row(row) for row in n.canonical_code("".join(lines))]


def feature_internal_contract():
    return f""".method private setScreenEffectInternal(III)V
    .locals 3
    invoke-direct {{p0}}, {DFMS}->getEffectedDisplayIndex()[I
    move-result-object v0
    const/4 v1, 0x0
    :display_loop
    array-length v2, v0
    if-ge v1, v2, :display_done
    invoke-direct {{p0, v1, p1, p2, p3}}, {DFMS}->setDisplayFeature(IIII)V
    add-int/lit8 v1, v1, 0x1
    goto :display_loop
    :display_done
    return-void
.end method"""


def insert_feature_completion(body):
    body, scratch = n.reserve_locals(body, 1)
    token = scratch[0]
    if physical(body, token) > 255:
        raise RuntimeError("Feature completion token exceeds move-result-object encoding")
    offset = n.after_register_shadow(body)
    code = call(body, H + "->captureFeatureRequest(I)Ljava/lang/Object;", ("p1",))
    code += "\n    move-result-object " + token + "\n"
    body = body[:offset] + code + body[offset:]
    return final_return(body, H + "->featureCompleted(Ljava/lang/Object;)V", (token,))


def transform_feature_internal(body):
    stock = feature_internal_contract()
    expected = insert_feature_completion(stock)
    layout = n.register_layout(body)
    capture = H + "->captureFeatureRequest(I)Ljava/lang/Object;"
    complete = H + "->featureCompleted(Ljava/lang/Object;)V"
    if calls(body, capture) or calls(body, complete):
        if layout["locals"] != n.register_layout(expected)["locals"] or physical_code(body) != physical_code(expected):
            raise RuntimeError("Changed or moved feature completion capture/return seam")
        return body
    if layout["locals"] != 3 or physical_code(body) != physical_code(stock):
        raise RuntimeError("Unsupported synchronous setScreenEffectInternal body")
    patched = insert_feature_completion(body)
    if physical_code(patched) != physical_code(expected):
        raise RuntimeError("Feature completion changed stock dispatch flow")
    return patched


def remove_feature_requested(body):
    """Migrate only the exact former entry hook, retaining the stock method."""
    target = H + "->featureRequested(I)V"
    existing = calls(body, target)
    if not existing:
        return body
    _, row = n.one(existing, target)
    expected = call(body, target, ("p1",))
    if row[0] != n.after_register_shadow(body) or normalized_row(row[2]) != normalized_row(expected.strip()):
        raise RuntimeError("Changed or moved legacy feature request entry hook")
    return body[:row[0]] + body[row[1]:]


def transform_dfms(text):
    text = n.edit_method(text, "setExpertScreenMode()V", lambda b: gate(b,H+"->ownsExpertRestore()Z","display_stack_stock_expert"))
    text = n.edit_method(text, "handleScreenSchemeChange(Z)V", lambda b: gate(b,H+"->ownsSchemeChange()Z","display_stack_stock_scheme"))
    text = n.edit_method(text, "setScreenEffect(II)V", remove_feature_requested)
    text = n.edit_method(text, "setScreenEffectInternal(III)V", transform_feature_internal)
    return n.edit_method(text, "onStart()V", lambda b: final_return(b,H+"->bindFeatureService(Ljava/lang/Object;)V"))


def transform_binder(text):
    def binder(body):
        require_local(body, 3)
        target=H+"->binderRequest(IIII)Z"
        rows=executable(body)
        hit=n.one([(i,r) for i,r in enumerate(rows) if r[2].endswith("->-$$Nest$msetScreenEffectInternal("+DFMS+"III)V")],"stock binder dispatch")
        index,_=hit
        owner=rows[index-1]
        if not re.fullmatch(r"iget-object v0, p0, Lcom/android/server/display/DisplayFeatureManagerService\$BinderService;->this\$0:"+re.escape(DFMS),owner[2]):
            raise RuntimeError("Changed binder service receiver")
        # Its existing optional token death registration must run first.
        if "->-$$Nest$msetDeathCallbackLocked("+DFMS+"Landroid/os/IBinder;IZ)V" not in body[:owner[0]]:
            raise RuntimeError("Binder token death registration not found")
        if calls(body,target):
            owned,reg=n.guarded_helper(body,target,"if-eqz")
            if reg!="v2" or normalized_row(owned[2])!=normalized_row(call(body,target,("p1","p2","p3","v1")).strip()):
                raise RuntimeError("Changed binder request gate")
            prior=[r[2] for r in executable(body[:owned[0]])][-2:]
            if prior != ["invoke-static {}, Landroid/os/UserHandle;->getCallingUserId()I","move-result v1"]:
                raise RuntimeError("Binder calling user lost")
            if len(executable(body[owned[0]:owner[0]]))!=5:
                raise RuntimeError("Moved binder request gate")
            return body
        label=n.unique_label(body,"display_stack_stock_binder")
        code="    invoke-static {}, Landroid/os/UserHandle;->getCallingUserId()I\n    move-result v1\n"
        code+=call(body,target,("p1","p2","p3","v1"))+"\n    move-result v2\n    if-eqz v2, "+label+"\n    return-void\n    "+label+"\n"
        return body[:owner[0]]+code+body[owner[0]:]
    return n.edit_method(text,"setScreenEffect(IIILandroid/os/IBinder;)V",binder)


def pulse_wrappers():
    for suffix,target in [("Attach","attach"),("Detach","detach"),("UserChanging","userChanging"),("UserChanged","userChanged"),("Cycle","cycle")]:
        user=suffix.startswith("User");signature="Ljava/lang/Object;I" if user else "Ljava/lang/Object;"
        if suffix=="Cycle":
            body=f"""    check-cast p0, {DPC}
    iget-object v0, p0, {DPC}->mPowerState:Lcom/android/server/display/DisplayPowerState;
    if-eqz v0, :pulse_done
    invoke-virtual {{v0}}, Lcom/android/server/display/DisplayPowerState;->getScreenState()I
    move-result v0
    invoke-static {{p0, v0}}, {PULSE}->cycle(Ljava/lang/Object;I)V"""
        else: body=f'    invoke-static {{{"p0, p1" if user else "p0"}}}, {PULSE}->{target}({signature})V'
        yield f""".method private static pulseV3{suffix}({signature})V
    .locals 1
    sget-boolean v0, {DPC}->pulseV3Disabled:Z
    if-nez v0, :pulse_done
    :pulse_try_start
{body}
    :pulse_try_end
    .catch Ljava/lang/LinkageError; {{:pulse_try_start .. :pulse_try_end}} :pulse_failed
    .catch Ljava/lang/RuntimeException; {{:pulse_try_start .. :pulse_try_end}} :pulse_failed
    goto :pulse_done
    :pulse_failed
    move-exception v0
    const/4 v0, 0x1
    sput-boolean v0, {DPC}->pulseV3Disabled:Z
    :pulse_done
    return-void
.end method"""


def transform_dpc(text):
    for signature in ("getDisplayId()I","updateBrightness()V"):method(text,signature)
    for field in ("mContext:Landroid/content/Context;", "mPowerState:Lcom/android/server/display/DisplayPowerState;"):
        n.one(re.findall(r"(?m)^\.field[^\n]* " + re.escape(field) + "$", text), "DPC field " + field)
    text=add_field(text,".field private static volatile pulseV3Disabled:Z")
    for wrapper in pulse_wrappers():text=add_method(text,wrapper)
    ctor=n.one([m.group().splitlines()[0].split()[-1] for m in n.METHOD.finditer(text)
                if " constructor <init>(Landroid/content/Context;" in m.group().splitlines()[0]
                and "->mBootCompleted:Z" in m.group()],"DPC active constructor")
    text=n.edit_method(text,ctor,lambda b:final_return(b,DPC+"->pulseV3Attach(Ljava/lang/Object;)V"))
    text=n.edit_method(text,"stop()V",lambda b:entry_call(b,DPC+"->pulseV3Detach(Ljava/lang/Object;)V",("p0",)))
    text=n.edit_method(text,"onSwitchUser(IIF)V",lambda b:entry_call(b,DPC+"->pulseV3UserChanging(Ljava/lang/Object;I)V",("p0","p1")))
    text=n.edit_method(text,"handleOnSwitchUser(IIF)V",lambda b:final_return(b,DPC+"->pulseV3UserChanged(Ljava/lang/Object;I)V",("p0","p1")))
    def cycle(body):
        # Early returns deliberately preserve the prior request; the completed
        # power-state cycle alone publishes its real screen state.
        returns=[r for r in executable(body) if r[2]=="return-void"]
        if not returns:raise RuntimeError("DPC update has no return")
        last=returns[-1];previous=[r[2] for r in executable(body[:last[0]]) if not r[2].startswith(":")][-1]
        target=DPC+"->pulseV3Cycle(Ljava/lang/Object;)V"
        if not previous.endswith(", "+target) and "Landroid/os/Trace;->traceEnd(J)V" not in previous:
            raise RuntimeError("DPC final trace completion changed")
        return ensure_plain_call(body,target,("p0",),last[0])
    return n.edit_method(text,"updatePowerState()V",cycle)


def transform_sensor(text, observer=CWB, return_type="Z"):
    def boot(body):
        require_local(body,1)
        target=observer+"->attach(Landroid/content/Context;)"+return_type
        anchor=n.one(re.finditer(r"(?m)^    invoke-virtual \{v0\}, Lcom/android/server/sensors/SensorServiceStub;->registerDeviceStateCallback\(\)V\n",body),"sensor boot lifecycle")
        code="    invoke-virtual {p0}, Lcom/android/server/SystemService;->getContext()Landroid/content/Context;\n    move-result-object v0\n"+call(body,target,("v0",))+"\n"
        old=calls(body,target)
        if old:
            _,row=n.one(old,target)
            if [normalized_row(r[2]) for r in executable(body[anchor.end():row[1]])] != [normalized_row(r[2]) for r in executable(code)]:
                raise RuntimeError("Changed CWB lifecycle seam")
            return body
        return body[:anchor.end()]+code+body[anchor.end():]
    return n.edit_method(text,"onBootPhase(I)V",boot)


def patch_sessions(sessions, payloads, report, port, cwb_backend="custom"):
    """Stage semantic changes into open sessions; caller owns finalization.

    Missing carriers are reported as skipped; color needs both service carriers,
    and flicker UI needs services plus Settings. Incomplete groups aren't patched.
    """
    if cwb_backend not in ("custom", "coloros-native"):
        raise ValueError("Unknown CWB backend")
    load_native(port)
    migration = None
    if cwb_backend == "coloros-native":
        spec = importlib.util.spec_from_file_location("display_cwb_migration", HERE.parent / "native_fusion/cwb_migration.py")
        migration = importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    report=Path(report);report.mkdir(parents=True,exist_ok=True)
    sessions={key:Path(value) for key,value in sessions.items() if value is not None}
    for key,session in sessions.items():
        if session.is_symlink() or not (session/"ready").is_file() or not (session/"decoded").is_dir():
            raise RuntimeError("Not an open patch session: "+key)
        if (session/"finalized").exists():raise RuntimeError("Already finalized session: "+key)
    groups={"color":all(k in sessions for k in ("services","miui-services")),
            "flicker":all(k in sessions for k in ("services","Settings")),"cwb":"services" in sessions}
    plans={};owners={};seams=[]
    def plan(key,suffix,transform):
        path=n.class_file(sessions[key]/"decoded",suffix)
        if path.is_symlink():raise RuntimeError("Symlink smali target")
        before=plans.get(path,(key,path.read_text(encoding="utf-8"),path.read_text(encoding="utf-8")))[2]
        after=transform(before)
        if transform(after)!=after:raise RuntimeError("Transform not idempotent: "+suffix)
        if path in plans:plans[path]=(key,plans[path][1],after)
        else:plans[path]=(key,before,after)
        seams.append({"carrier":key,"class":suffix,"entry":n.entry_for(path,sessions[key]/"decoded"),
                      "modified_methods":[m.group().splitlines()[0].split()[-1] for m in n.METHOD.finditer(before)
                          if n.one(n.methods(after,m.group().splitlines()[0].split()[-1]),"retained original method").group()!=m.group()],
                      "changed":before!=after})
        return path
    if groups["color"]:
        expert=n.class_file(sessions["miui-services"]/"decoded","com/android/server/display/expertmode/ExpertData.smali").read_text()
        for signature in ("getDefaultValue()Lcom/android/server/display/expertmode/ExpertData;","getByCookie(I)I",
                          "createFromJson(Lorg/json/JSONObject;)Lcom/android/server/display/expertmode/ExpertData;"):
            method(expert,signature)
        owners["color"]=plan("services","com/android/server/display/color/ColorDisplayService.smali",transform_cds)
        decoded=sessions["services"]/"decoded"
        observer=n.one([p for p in decoded.glob("smali*/com/android/server/display/color/ColorDisplayService$*.smali")
            if ".super Landroid/database/ContentObserver;" in p.read_text() and "->createContentObserver()V" in p.read_text()
            and " onChange(ZLandroid/net/Uri;)V" in p.read_text()],"CDS registered observer")
        suffix=observer.relative_to(decoded/observer.relative_to(decoded).parts[0]).as_posix()
        plan("services",suffix,transform_observer)
        plan("services","com/android/server/display/DisplayManagerService$HdrListener.smali",transform_hdr)
        plan("miui-services","com/android/server/display/DisplayFeatureManagerService.smali",transform_dfms)
        plan("miui-services","com/android/server/display/DisplayFeatureManagerService$BinderService.smali",transform_binder)
    if groups["color"]:
        spec=importlib.util.spec_from_file_location("display_manual_max",HERE/"manual_max_patch.py")
        manual=importlib.util.module_from_spec(spec);spec.loader.exec_module(manual)
        manual.preflight(sessions["services"]/"decoded")
        plan("miui-services","com/android/server/display/DisplayPowerControllerImpl.smali",manual.transform_dpc)
        plan("miui-services","com/android/server/display/DisplayManagerServiceImpl.smali",manual.transform_dms)
    if groups["flicker"]:
        owners["pulse"]=plan("services","com/android/server/display/DisplayPowerController.smali",transform_dpc)
        spec=importlib.util.spec_from_file_location("display_settings_page",HERE/"settings_page.py")
        settings=importlib.util.module_from_spec(spec);spec.loader.exec_module(settings)
        settings.preflight(sessions["Settings"]/"decoded")
        owners["settings"]=plan("Settings","com/android/settings/MiuiDisplaySettings.smali",lambda t:settings.transform(t,n))
    retired_cwb = []
    if groups["cwb"]:
        if cwb_backend == "custom":
            owners["cwb"]=plan("services","com/android/server/sensors/SensorService.smali",transform_sensor)
        else:
            sensor = plan("services","com/android/server/sensors/SensorService.smali",lambda text:migration.transform_sensor_disabled(text,n))
            retired_cwb = migration.plan_retire_helpers(sessions["services"], plans[sensor][2], n)
            owners["fusion"] = plan("services", "com/android/server/sensors/SensorService.smali",
                                    lambda text:transform_sensor(text,FUSION,"V"))
    # Validate helper namespaces before any decoded target mutations. A compiler
    # annotation already owned by another feature is retained byte-for-byte.
    helper_plans=[];helper_removals=[];scheduled_annotations=set()
    helper_manifest={key:{"prefixes":[],"classes":[],"sources":[],"removed":[]} for key in sessions}
    prefixes={"color":"research/color/","pulse":"research/flicker/v3/","cwb":"research/cwb/","fusion":"research/fusion/","settings":"research/flicker/settings/"}
    if cwb_backend == "coloros-native" and groups["cwb"]:
        helper_manifest["services"]["prefixes"].append("Lresearch/cwb/")
        for path,descriptor in retired_cwb:
            helper_removals.append(("services",path))
            helper_manifest["services"]["removed"].append(descriptor)
    for group,owner in owners.items():
        key="Settings" if group=="settings" else "services";session=sessions[key];root=n.helper_root(session,owner)
        files=sorted(Path(payloads[group]).glob("smali*/**/*.smali"))
        if not files:raise RuntimeError("Missing compiled helpers: "+group)
        manifest=helper_manifest[key];prefix="L"+prefixes[group]
        manifest["prefixes"].append(prefix);expected=set()
        for src in files:
            rel=src.relative_to(Path(payloads[group])/src.relative_to(payloads[group]).parts[0]).as_posix()
            annotation=rel=="com/android/tools/r8/annotations/LambdaMethod.smali"
            if not annotation and not rel.startswith(prefixes[group]):raise RuntimeError("Unexpected compiled class: "+rel)
            descriptor="L"+rel[:-6]+";"
            actual=n.one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$",src.read_text(encoding="utf-8")),"compiled helper descriptor")
            if actual!=descriptor:raise RuntimeError("Helper descriptor/path conflict: "+rel)
            if not annotation:
                if descriptor in expected:raise RuntimeError("Duplicate compiled helper: "+descriptor)
                expected.add(descriptor);manifest["classes"].append(descriptor);manifest["sources"].append(str(src))
            existing=list((session/"decoded").glob("smali*/"+rel))
            if len(existing)>1:raise RuntimeError("Duplicate owned helper: "+rel)
            if annotation and (existing or key in scheduled_annotations):continue
            if annotation:scheduled_annotations.add(key)
            dst=existing[0] if existing else root/rel
            helper_plans.append((key,dst,src.read_text(encoding="utf-8")))
        seen=set()
        for path in sorted((session/"decoded").glob("smali*/"+prefixes[group]+"**/*.smali")):
            if path.is_symlink():raise RuntimeError("Symlink owned helper")
            rel=path.relative_to(session/"decoded"/path.relative_to(session/"decoded").parts[0]).as_posix()
            descriptor="L"+rel[:-6]+";"
            actual=n.one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$",path.read_text(encoding="utf-8")),"existing helper descriptor")
            if actual!=descriptor or descriptor in seen:raise RuntimeError("Ambiguous existing helper: "+descriptor)
            seen.add(descriptor)
            if descriptor not in expected:
                helper_removals.append((key,path));manifest["removed"].append(descriptor)
    for path,(key,before,after) in plans.items():n.record(sessions[key],path,before,after,report/key)
    for key,path in helper_removals:
        n.record(sessions[key],path,path.read_text(encoding="utf-8"),"",report/key);path.unlink()
    helper_counts={key:0 for key in sessions}
    for key,dst,after in helper_plans:
        dst.parent.mkdir(parents=True,exist_ok=True)
        before=dst.read_text(encoding="utf-8") if dst.exists() else ""
        # Assembly widens const-string in changed DEX files. Do not rebuild a
        # carrier again solely to narrow the freshly decoded helper back.
        if normalized_helper(before)==normalized_helper(after):
            continue
        n.record(sessions[key],dst,before,after,report/key);helper_counts[key]+=before!=after
    result={"groups":{key:"applied" if value else "skipped_missing_dependency" for key,value in groups.items()},
            "seams":seams,"helper_classes_changed":helper_counts,"helper_manifest":helper_manifest,"complete":all(groups.values()),
            "current_rom_methods_retained":True,"archived_rom_code_used":False,"finalized":False}
    result["cwb_migration"]={"backend":cwb_backend,"retired_helpers_checked":cwb_backend=="coloros-native" and groups["cwb"],
                             "retired_helpers":sorted(descriptor for path,descriptor in retired_cwb)}
    if cwb_backend=="coloros-native" and groups["cwb"]:result["groups"]["cwb"]="retired-for-coloros-native"
    (report/"patch-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return result
