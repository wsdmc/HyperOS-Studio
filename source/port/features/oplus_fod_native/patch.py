from pathlib import Path
import sys,re
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"tools"))
from native_smali import *

FOD_GATE_MARKER = "# romcompat-fod-gate-v2"
_METADATA = r"(?:[ \t]*\n|[ \t]*\.line[^\n]*\n|[ \t]*#[^\n]*\n)*"


def patch_quick_body(body):
    call = "Lcom/android/romcompat/FodEvents;->allowQuickOpen(Ljava/lang/Object;)Z"
    if re.search(r"invoke-static/range \{[^}]+\}, " + re.escape(call), body):
        gate, result = guarded_helper(body, call, "if-nez")
        rows = semantic_rows(body)
        index = next(i for i, row in enumerate(rows) if row == gate)
        args = one(re.findall(r"invoke-static/range \{([vp]\d+) \.\. \1\}, ", gate[2]), "FOD gate argument")
        if index == 0 or not re.fullmatch(
                r"iget-object " + re.escape(args) + r", [vp]\d+, L[^;]+;->\S+:Lcom/miui/keyguard/biometrics/fod/MiuiGxzwQuickOpenView;", rows[index - 1][2]):
            raise RuntimeError("FOD gate is no longer immediately after its view load")
        uses = sum(len(re.findall(r"(?<![\w/;])" + re.escape(result) + r"(?!\w)", row[2])) for row in rows)
        if uses != 2:
            raise RuntimeError("FOD gate scratch is shared with existing code")
        return body
    if call in body:
        pattern = (
            r"(?m)^[ \t]*invoke-static \{(?P<view>[vp]\d+)\}, " + re.escape(call) + r"\n" + _METADATA +
            r"[ \t]*move-result (?P<scratch>[vp]\d+)\n" + _METADATA +
            r"[ \t]*if-nez (?P=scratch), (?P<label>:[\w$]+)\n" + _METADATA +
            r"[ \t]*return-void\n" + _METADATA +
            r"[ \t]*(?P=label)[ \t]*\n"
        )
        old = one(re.finditer(pattern, body), "legacy FOD gate")
        if len(re.findall(re.escape(old["label"]) + r"(?![\w$])", body)) != 2:
            raise RuntimeError("Legacy FOD gate label has external callers")
        body = body[:old.start()] + body[old.end():]
    body, scratch = reserve_locals(body, 1)
    if int(scratch[0][1:]) > 255:
        raise RuntimeError("FOD gate result exceeds 8-bit register encoding")
    key = one(re.finditer(r'"mShowRunnable"', body), "FOD show log").end()
    end = body.index("->addViewToWindow()V", key)
    anchor = one(re.finditer(
        r"(?m)^[ \t]*iget-object (?P<view>[vp]\d+), [vp]\d+, L[^;]+;->\S+:Lcom/miui/keyguard/biometrics/fod/MiuiGxzwQuickOpenView;[ \t]*\n",
        body[key:end]), "quick-open view")
    offset = key + anchor.end()
    view = anchor["view"]
    live = unique_label(body, "rom_fod_live")
    code = f"""
    {FOD_GATE_MARKER}
    invoke-static/range {{{view} .. {view}}}, {call}
    move-result {scratch[0]}
    if-nez {scratch[0]}, {live}
    return-void
    {live}
"""
    return body[:offset] + code + body[offset:]


def patch(session,payload,report):
    session=Path(session);d=session/"decoded";report=Path(report)
    manager=class_file(d,"com/miui/keyguard/biometrics/fod/MiuiGxzwManager.smali")
    t=manager.read_text()
    def before_returns(b,method):
        target="Lcom/android/romcompat/FodEvents;->"+method+"(Ljava/lang/Object;)V"
        rows=semantic_rows(b)
        returns=[i for i,row in enumerate(rows) if row[2]=="return-void"]
        calls=[i for i,row in enumerate(rows) if row[2].startswith("invoke-") and "FodEvents;->"+method in row[2]]
        if not returns:raise RuntimeError("FOD lifecycle has no normal return")
        if "FodEvents;->"+method in b:
            expected="invoke-static/range {p0 .. p0}, "+target
            if calls!=[i-1 for i in returns] or any(rows[i][2]!=expected for i in calls):
                raise RuntimeError("FOD lifecycle hooks incomplete or moved: "+method)
            return b
        return b.replace("    return-void","    invoke-static/range {p0 .. p0}, "+target+"\n\n    return-void")
    a=edit_method(t,"<init>(Landroid/content/Context;)V",lambda b:before_returns(b,"attach"))
    a=edit_method(a,"dismissGxzwView()V",lambda b:before_returns(b,"reschedule"));record(session,manager,t,a,report)
    # Locate pointer callback by owning icon field, not its synthetic class number.
    pointers=[]
    for f in d.glob("smali*/com/miui/keyguard/biometrics/fod/*.smali"):
        text=f.read_text()
        if methods(text,"onPointerEvent(Landroid/view/MotionEvent;)V") and "Lcom/miui/keyguard/biometrics/fod/MiuiGxzwIconView;" in text:pointers.append(f)
    listener=one(pointers,"FOD pointer listener");t=listener.read_text()
    def pointer(b):
        anchor=one(re.finditer(r"(?m)^    iget-object (v\d+), p0, (L[^;]+;)->(\S+):Lcom/miui/keyguard/biometrics/fod/MiuiGxzwIconView;\n",b[:b.index("getAction()I")]),"icon pointer field")
        code="\n    invoke-static {"+anchor.group(1)+", p1}, Lcom/android/romcompat/FodEvents;->pointer(Ljava/lang/Object;Landroid/view/MotionEvent;)V\n"
        target="Lcom/android/romcompat/FodEvents;->pointer(Ljava/lang/Object;Landroid/view/MotionEvent;)V"
        if "FodEvents;->pointer" in b:
            rows=semantic_rows(b)
            calls=[row for row in rows if row[2].startswith("invoke-") and "FodEvents;->pointer" in row[2]]
            existing=one(calls,"FOD pointer hook")
            if existing[2]!=code.strip() or any(row[2] for row in semantic_rows(b[anchor.end():existing[0]])):
                raise RuntimeError("FOD pointer operands or placement changed")
            return b
        layout=register_layout(b)
        if layout["locals"]+1>15 or int(anchor.group(1)[1:])>15:
            raise RuntimeError("FOD pointer call exceeds register encoding")
        return b[:anchor.end()]+code+b[anchor.end():]
    record(session,listener,t,edit_method(t,"onPointerEvent(Landroid/view/MotionEvent;)V",pointer),report)
    # Only gate the runnable branch identified by the stock mShowRunnable log string.
    hits=[]
    for f in d.glob("smali*/com/miui/keyguard/biometrics/fod/*.smali"):
        if '"mShowRunnable"' in f.read_text() and methods(f.read_text(),"run()V"):hits.append(f)
    f=one(hits,"quick-open show runnable");t=f.read_text()
    record(session,f,t,edit_method(t,"run()V",patch_quick_body),report)
    install_helpers(session,manager,payload,report)
if __name__=="__main__":patch(*sys.argv[1:])
