from pathlib import Path
import re,sys,xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"tools"))
from native_smali import *

NULL_FID_MESSAGES = (
    "getSecurityDeviceId exception: java.lang.IllegalStateException: null fid returned",
    "Unknown Error: null fid returned",
)
NULL_FID_PREFIX = ":rom_cloud_null_fid"


def _signature(body):
    return body.splitlines()[0].rsplit(" ", 1)[1]


def _semantic_method(text, strings, description):
    return one(
        (m.group() for m in METHOD.finditer(text)
         if all('"' + value + '"' in m.group() for value in strings)),
        description,
    )



def _flow(body):
    """Instruction indices make debug lines and assembler label names irrelevant."""
    code, labels, catches = [], {}, []
    for line in body.splitlines():
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        if value.startswith(":"):
            if value in labels:
                raise RuntimeError("Duplicate selector label")
            labels[value] = len(code)
        elif value.startswith(".catch"):
            catches.append(value)
        elif not value.startswith("."):
            code.append(value)
    return code, labels, catches


def _invoke(value, opcode, target):
    match = re.fullmatch(re.escape(opcode) + r"(?:/range)? \{([^}]*)\}, " + re.escape(target), value)
    if not match:
        raise RuntimeError("Unexpected FID handler invocation: " + value)
    registers = match[1].strip()
    if " .. " in registers:
        left, right = registers.split(" .. ")
        if left[0] != right[0] or int(right[1:]) < int(left[1:]) or int(right[1:])-int(left[1:]) > 5:
            raise RuntimeError("Invalid FID handler register range")
        return [left[0] + str(x) for x in range(int(left[1:]), int(right[1:])+1)]
    return [x.strip() for x in registers.split(",")] if registers else []


def _already_null_fid(body, fid_ref, mac_ref, capability_ref, error_type):
    if not any('"' + value + '"' in body for value in NULL_FID_MESSAGES):
        return False
    code, labels, catches = _flow(body)
    fid = one([i for i, row in enumerate(code) if row.endswith(", " + fid_ref)], "protected FID invocation")
    _invoke(code[fid], "invoke-static", fid_ref)
    result = re.fullmatch(r"move-result-object ([vp]\d+)", code[fid+1])
    if not result:
        raise RuntimeError("Protected FID result missing")
    cap = one([row for row in code if row.endswith(", " + capability_ref)], "FID capability invocation")
    if _invoke(cap, "invoke-static", capability_ref):
        raise RuntimeError("Unexpected FID capability arguments")
    protected = []
    for row in catches:
        match = re.fullmatch(r"\.catch (\S+) \{(:\S+) \.\. (:\S+)\} (:\S+)", row)
        if not match:
            raise RuntimeError("Unsupported selector catch")
        if any(label not in labels for label in match.group(2, 3, 4)):
            raise RuntimeError("Unresolved selector catch label")
        if labels[match[2]] <= fid < labels[match[3]]:
            protected.append(match)
    caught = one(protected, "null-FID exception range")
    if caught[1] != error_type or labels[caught[2]] != fid or labels[caught[3]] != fid + 2:
        raise RuntimeError("Null-FID handler must protect only the original getter/result")
    offset = labels[caught[4]]
    def take():
        nonlocal offset
        if offset >= len(code):
            raise RuntimeError("Truncated null-FID handler")
        row = code[offset]
        offset += 1
        return row
    def match_row(pattern):
        found = re.fullmatch(pattern, take())
        if not found:
            raise RuntimeError("Changed null-FID handler instruction")
        return found
    exception = match_row(r"move-exception ([vp]\d+)")[1]
    if _invoke(take(), "invoke-virtual", "Ljava/lang/Throwable;->getMessage()Ljava/lang/String;") != [exception]:
        raise RuntimeError("Null-FID message must come from the original exception")
    message = match_row(r"move-result-object ([vp]\d+)")[1]
    if message == exception:
        raise RuntimeError("Null-FID handler overwrites its exception")
    destinations = []
    for value in NULL_FID_MESSAGES:
        constant = match_row(r'const-string(?:/jumbo)? ([vp]\d+), "' + re.escape(value) + '"')[1]
        if constant in (message, exception):
            raise RuntimeError("Null-FID comparison overwrites live values")
        if _invoke(take(), "invoke-virtual", "Ljava/lang/String;->equals(Ljava/lang/Object;)Z") != [constant, message]:
            raise RuntimeError("Null-FID whitelist comparison changed")
        flag = match_row(r"move-result ([vp]\d+)")[1]
        if flag != constant:
            raise RuntimeError("Unexpected null-FID comparison result")
        destinations.append(match_row(r"if-nez " + re.escape(flag) + r", (:\S+)")[1])
    if take() != "throw " + exception:
        raise RuntimeError("Other FID exceptions must be rethrown unchanged")
    if destinations[0] != destinations[1] or labels.get(destinations[0]) != offset:
        raise RuntimeError("Null-FID fallback branch changed")
    if code[offset].startswith("const-string"):
        # Previously accepted handler logs and jumps to the existing direct MAC return.
        tag = match_row(r'const-string(?:/jumbo)? ([vp]\d+), "CloudBackupCompat"')[1]
        log = match_row(r'const-string(?:/jumbo)? ([vp]\d+), "Empty FID; using stock WLAN device-token fallback"')[1]
        if _invoke(take(), "invoke-static", "Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I") != [tag, log]:
            raise RuntimeError("Legacy FID fallback log changed")
        target = match_row(r"goto(?:/16|/32)? (:\S+)")[1]
        if target not in labels:
            raise RuntimeError("Legacy MAC fallback destination missing")
        mac_at = labels[target]
        if _invoke(code[mac_at], "invoke-static", mac_ref):
            raise RuntimeError("MAC fallback arguments changed")
        returned = re.fullmatch(r"move-result-object ([vp]\d+)", code[mac_at+1])
        if not returned or code[mac_at+2] != "return-object " + returned[1]:
            raise RuntimeError("Legacy MAC fallback no longer returns directly")
    else:
        if _invoke(take(), "invoke-static", mac_ref):
            raise RuntimeError("MAC fallback arguments changed")
        if take() != "move-result-object " + result[1]:
            raise RuntimeError("MAC fallback does not restore the FID result register")
        target = match_row(r"goto(?:/16|/32)? (:\S+)")[1]
        if labels.get(target) != fid + 2:
            raise RuntimeError("MAC fallback does not resume the original continuation")
    if offset != len(code):
        raise RuntimeError("Unexpected code after owned null-FID handler")
    return True

def add_null_fid_fallback(body, fid_ref, mac_ref, capability_ref, error_type):
    """Retain the stock selector, catch only the FID lookup, and rethrow other errors."""
    if _already_null_fid(body, fid_ref, mac_ref, capability_ref, error_type):
        return body
    if NULL_FID_PREFIX in body:
        raise RuntimeError("incomplete null-FID fallback patch")

    header = body.splitlines()[0]
    if " static " not in header or not header.endswith("()Ljava/lang/String;"):
        raise RuntimeError("device-token selector must be static and have no arguments")
    # Preserve all SDK/capability decisions and the caller continuation. Only the
    # failing FID invocation is wrapped; no fixed instruction count or label IDs.
    for ref in (fid_ref, mac_ref, capability_ref):
        one(re.finditer(r"(?m)^\s*invoke-static(?:/range)? \{\s*\}, " +
                        re.escape(ref) + r"\s*$", body), "device-token call " + ref)
    call = one(re.finditer(
        r"(?m)^[ \t]*invoke-static(?:/range)? \{\s*\}, " + re.escape(fid_ref)
        + r"[^\S\n]*\n(?:[ \t]*(?:\.(?:line|prologue|epilogue|local|end local|restart local)[^\n]*|#[^\n]*)?\n)*"
        + r"[ \t]*move-result-object (?P<result>v[0-9]+)[ \t]*$", body),
        "FID invocation/result pair")
    # DEX try ranges cannot be blindly overlapped with a new nested range.
    labels = {m[1]:m.start() for m in re.finditer(r"(?m)^\s*(:[\w$]+)\s*$", body)}
    for catch in re.finditer(r"\.catch(?:all)?[^\n]*\{(:[\w$]+) \.\. (:[\w$]+)\}", body):
        if catch[1] not in labels or catch[2] not in labels:
            raise RuntimeError("Unresolved existing exception range")
        if labels[catch[1]] <= call.start() < labels[catch[2]]:
            raise RuntimeError("FID getter already belongs to an exception range; explicit adaptation required")
    result = call["result"]
    body, scratch = reserve_locals(body, 3)
    constant, message, exception = scratch
    if any(int(reg[1:]) > 255 for reg in scratch):
        raise RuntimeError("FID handler requires byte-addressable result registers")
    # Static zero-argument selector has no parameter aliases; offsets changed
    # only at the declaration, so rediscover the actual current invocation.
    call = one(re.finditer(
        r"(?m)^[ \t]*invoke-static(?:/range)? \{\s*\}, " + re.escape(fid_ref)
        + r"[^\S\n]*\n(?:[ \t]*(?:\.(?:line|prologue|epilogue|local|end local|restart local)[^\n]*|#[^\n]*)?\n)*"
        + r"[ \t]*move-result-object " + re.escape(result) + r"[ \t]*$", body), "FID pair after allocation")
    resume = unique_label(body, "rom_cloud_fid_resume")
    start, end, handler, fallback = (NULL_FID_PREFIX + suffix for suffix in ("_start","_end","_catch","_mac"))
    wrapped = ("    " + start + "\n" + call.group() + "\n    " + end
        + "\n    .catch " + error_type + " {" + start + " .. " + end + "} " + handler
        + "\n    " + resume)
    body = body[:call.start()] + wrapped + body[call.end():]
    lines = ["", "    " + handler, "    move-exception " + exception,
             "    invoke-virtual/range {" + exception + " .. " + exception +
             "}, Ljava/lang/Throwable;->getMessage()Ljava/lang/String;",
             "    move-result-object " + message]
    for value in NULL_FID_MESSAGES:
        lines += ['    const-string/jumbo ' + constant + ', "' + value + '"',
                  "    invoke-virtual/range {" + constant + " .. " + message +
                  "}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
                  "    move-result " + constant, "    if-nez " + constant + ", " + fallback]
    lines += ["    throw " + exception, "    " + fallback,
              "    invoke-static {}, " + mac_ref, "    move-result-object " + result,
              "    goto/32 " + resume, ""]
    return body.replace(".end method", "\n".join(lines) + ".end method", 1)


def plan_null_fid_fallback(decoded, info_file, info_text):
    info_class = one(
        re.findall(r"(?m)^\.class .+ (L[^;]+;)$", info_text),
        "device information class",
    )
    fid = _semantic_method(
        info_text,
        ("getSecurityDeviceId exception: ", "Unknown Error: null fid returned"),
        "FID getter",
    )
    mac = _semantic_method(info_text, ("MAC is unknown.",), "validated MAC getter")
    capability = _semantic_method(
        info_text, ("isThisDeviceSupported exception: ",), "FID capability getter"
    )
    for method, result in ((fid, "Ljava/lang/String;"), (mac, "Ljava/lang/String;"), (capability, "Z")):
        if " static " not in method.splitlines()[0] or not _signature(method).endswith("()" + result):
            raise RuntimeError("unexpected device information getter signature")
    fid_ref, mac_ref, capability_ref = (
        info_class + "->" + _signature(method)
        for method in (fid, mac, capability)
    )
    error_type = one(
        sorted(set(re.findall(
            r"invoke-direct \{[^}]+\}, (L[^;]+;)-><init>\(Ljava/lang/String;\)V", fid
        ))),
        "FID getter's message-only exception type",
    )
    candidates = []
    for path in rg_smali_files(smali_roots(decoded), ['"device_token_v2"'], fixed=True):
        text = path.read_text()
        if '"device_token_v2"' not in text:
            continue
        for match in METHOD.finditer(text):
            method = match.group()
            if all(ref in method for ref in (fid_ref, mac_ref, capability_ref)):
                candidates.append((path, text, _signature(method)))
    path, before, signature = one(candidates, "cached device-token source selector")
    if path == info_file:
        raise RuntimeError("unexpected device-token selector in the WLAN getter class")
    after = edit_method(
        before, signature,
        lambda body: add_null_fid_fallback(body, fid_ref, mac_ref, capability_ref, error_type),
    )
    return path, before, after

def patch(session,payload,report):
    session=Path(session);d=session/"decoded";report=Path(report)
    matches=[]
    for f in rg_smali_files(smali_roots(d), ['"get wlan0 interface info failed"'], fixed=True):
        t=f.read_text()
        for m in METHOD.finditer(t):
            if m.group().splitlines()[0].endswith("()Ljava/lang/String;") and '"get wlan0 interface info failed"' in m.group() and '"02:00:00:00:00:00"' in m.group():
                matches.append((f,m.group().splitlines()[0].rsplit(" ",1)[1]))
    f,sig=one(matches,"WLAN MAC getter semantic strings");t=f.read_text()
    fid_path,fid_before,fid_after=plan_null_fid_fallback(d,f,t)
    def body(b):
        if "CloudBackupMac;->factoryAddress" in b:return b
        return prepend(b,"    invoke-static {}, Lcom/android/romcompat/CloudBackupMac;->factoryAddress()Ljava/lang/String;\n\n    move-result-object v0\n\n    if-eqz v0, :rom_mac_original\n\n    return-object v0\n\n    :rom_mac_original")
    a=edit_method(t,sig,body);record(session,f,t,a,report)
    record(session,fid_path,fid_before,fid_after,report)
    install_helpers(session,f,payload,report)
    manifest=d/"AndroidManifest.xml";before=manifest.read_text()
    root=ET.fromstring(before);ns="{http://schemas.android.com/apk/res/android}"
    required=["android.permission.LOCAL_MAC_ADDRESS","android.permission.NETWORK_SETTINGS"]
    existing={e.get(ns+"name") for e in root.findall("uses-permission")}
    additions="".join('    <uses-permission android:name="'+name+'" />\n' for name in required if name not in existing)
    if additions:
        after=before.replace("<application",additions+"    <application",1);manifest.write_text(after)
        entries=session/"changed.entries";current=set(entries.read_text().splitlines());current.add("AndroidManifest.xml");entries.write_text("\n".join(sorted(current))+"\n")
        report.mkdir(parents=True,exist_ok=True)
        (report/"AndroidManifest.patch").write_text("".join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile="AndroidManifest.xml",tofile="AndroidManifest.xml")))
    set_version_code(session,2147483647,report/"version")
if __name__=="__main__":patch(*sys.argv[1:])
