from pathlib import Path
import re,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"tools"))
from native_smali import *
def patch(session,payload,report):
    session=Path(session);d=session/"decoded";report=Path(report)
    service=class_file(d,"org/ifaa/aidl/manager/IfaaService.smali")
    t=service.read_text()
    def attach(b):
        target="Lcom/android/romcompat/IfaaBridge;->attach(Landroid/content/Context;)V"
        if "IfaaBridge;->attach" in b:
            calls=[row for row in semantic_rows(b) if row[2].startswith("invoke-") and "IfaaBridge;->attach" in row[2]]
            row=one(calls,"IFAA attach hook")
            if row[0]!=after_register_shadow(b) or row[2] not in ("invoke-static {p0}, "+target,"invoke-static/range {p0 .. p0}, "+target):
                raise RuntimeError("IFAA attach hook changed")
            return b
        return prepend(b,"    invoke-static/range {p0 .. p0}, "+target)
    a=edit_method(t,"onBind(Landroid/content/Intent;)Landroid/os/IBinder;",attach)
    record(session,service,t,a,report)
    candidates=[]
    for f in d.glob("smali*/**/*.smali"):
        txt=f.read_text()
        if '"org.ifaa.aidl.manager.IfaaManagerService"' in txt and methods(txt,"onTransact(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z"):
            candidates.append(f)
    binder=one(candidates,"IFAA descriptor Binder")
    t=binder.read_text()
    def apply(b):
        target="Lcom/android/romcompat/IfaaBridge;->transact(ILandroid/os/Parcel;Landroid/os/Parcel;)Z"
        if "IfaaBridge;->transact" in b:
            rows=semantic_rows(b)
            calls=[(i,row) for i,row in enumerate(rows) if row[2].startswith("invoke-") and "IfaaBridge;->transact" in row[2]]
            index,row=one(calls,"IFAA transact hook")
            tail=rows[index+1:index+5]
            if row[0]!=after_register_shadow(b) or row[2]!="invoke-static/range {p1 .. p3}, "+target or len(tail)!=4:
                raise RuntimeError("IFAA transact hook operands or placement changed")
            branch=re.fullmatch(r"if-eqz v0, (:[\w.$-]+)",tail[1][2])
            if tail[0][2]!="move-result v0" or not branch or tail[2][2]!="return v0" or tail[3][2]!=branch[1]:
                raise RuntimeError("IFAA transact result/continuation changed")
            if sum(row[2].count(branch[1]) for row in rows)!=2:
                raise RuntimeError("IFAA continuation has external callers")
            return b
        if 'createByteArray()[B' not in b or 'writeIntArray([I)V' not in b:raise RuntimeError("IFAA command/ID protocol changed")
        layout=register_layout(b)
        if layout["locals"]<1 or "# romcompat-register-shadow-start" in b:
            raise RuntimeError("IFAA transact scratch layout unsupported")
        if ":rom_ifaa_original" in b:raise RuntimeError("IFAA continuation label conflict")
        # Existing high parameter registers require a range invoke. v0 is dead at entry.
        return prepend(b,"    invoke-static/range {p1 .. p3}, Lcom/android/romcompat/IfaaBridge;->transact(ILandroid/os/Parcel;Landroid/os/Parcel;)Z\n\n    move-result v0\n\n    if-eqz v0, :rom_ifaa_original\n\n    return v0\n\n    :rom_ifaa_original")
    a=edit_method(t,"onTransact(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z",apply)
    record(session,binder,t,a,report);install_helpers(session,service,payload,report)
    manifest=d/"AndroidManifest.xml";before=manifest.read_text()
    if 'android.permission.USE_BIOMETRIC' not in before:
        after=before.replace("<application",'<uses-permission android:name="android.permission.USE_BIOMETRIC" />\n    <application',1)
        if after==before:raise RuntimeError("IFAA manifest has no application")
        manifest.write_text(after)
        entries=session/"changed.entries";values=set(entries.read_text().splitlines());values.add("AndroidManifest.xml");entries.write_text("\n".join(sorted(values))+"\n")
        (report/"manifest.patch").write_text("".join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile="AndroidManifest.xml",tofile="AndroidManifest.xml")))
    set_version_code(session,2147483647,report/"version")
if __name__=="__main__":patch(*sys.argv[1:])
