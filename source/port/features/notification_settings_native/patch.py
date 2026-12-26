"""Enable notification controls after validating every injected runtime contract."""
from pathlib import Path
import json
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_smali import (class_file, edit_method, install_helpers, methods, one, prepend, record,
                          semantic_rows, after_register_shadow, register_layout)
HELPER = "Lcom/android/romcompat/NotificationSettings;"


def hierarchy(decoded, path):
    seen = set()
    while path is not None:
        text = path.read_text()
        owner = one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$", text), "notification owner")
        if owner in seen:
            raise RuntimeError("Notification class hierarchy cycle")
        seen.add(owner)
        yield path, text
        parent = one(re.findall(r"(?m)^\.super (L[^;]+;)$", text), "notification superclass")
        candidates = list(decoded.glob("smali*/" + parent[1:-1] + ".smali"))
        if len(candidates) > 1:
            raise RuntimeError("Ambiguous notification superclass " + parent)
        path = candidates[0] if candidates else None


def field_type(decoded, owner, name, required=None, optional=False):
    for _, text in hierarchy(decoded, owner):
        matches = re.findall(r"(?m)^\.field[^\n]* " + re.escape(name) + r":([^\s=]+)", text)
        if matches:
            value = one(matches, "notification field " + name)
            if required is not None and value != required:
                raise RuntimeError("Notification field type changed: " + name)
            return value
    if optional:
        return None
    raise RuntimeError("Required notification field missing: " + name)


def require_method(decoded, owner, signature):
    for _, text in hierarchy(decoded, owner):
        found = methods(text, signature)
        if found:
            one(found, "notification method " + signature)
            return
    raise RuntimeError("Required notification method missing: " + signature)


def discover_channel_classes(decoded):
    channels = sorted(decoded.glob("smali*/com/android/settings/notification/**/ChannelNotificationSettings.smali"))
    if channels:
        return channels
    # DexKit-style semantic fallback if an OTA renames ChannelNotificationSettings:
    semantic = []
    for path in sorted(decoded.glob("smali*/com/android/settings/notification/**/*.smali")):
        txt = path.read_text()
        if methods(txt, "setupChannelDefaultPrefs()V"):
            semantic.append(path)
    return semantic


def preflight(decoded):
    icon = class_file(decoded, "com/android/settings/IconDisplayCustomizationSettings.smali")
    base = class_file(decoded, "com/android/settings/notification/BaseNotificationSettings.smali")
    channels = discover_channel_classes(decoded)
    if not channels:
        raise RuntimeError("Required channel notification settings missing")
    owners = [one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$", path.read_text()), "channel owner")
              for path in channels]
    if len(set(owners)) != len(owners):
        raise RuntimeError("Duplicate channel notification class definition")
    for name, expected in (("mShowNotificationEntries", "[Ljava/lang/String;"),
                           ("mShowNotificationIconCount", "Lmiuix/preference/DropDownPreference;")):
        field_type(decoded, icon, name, expected)
    for signature in ("setupShowNotificationIconCount()V", "updateShowNotificationIconCount()V"):
        require_method(decoded, icon, signature)
    for channel in channels:
        for name, expected in (("mChannel", "Landroid/app/NotificationChannel;"),
                               ("mPkg", "Ljava/lang/String;"), ("mUid", "I"),
                               ("mImportance", "Lmiuix/preference/DropDownPreference;"),
                               ("mBadge", "Landroidx/preference/CheckBoxPreference;"),
                               ("mAllowKeyguard", "Landroidx/preference/CheckBoxPreference;")):
            field_type(decoded, channel, name, expected)
        # Validate optional backup/block fields when present without breaking future OTAs if omitted
        field_type(decoded, channel, "mBackupImportance", "I", optional=True)
        backend_type = field_type(decoded, channel, "mBackend")
        backend = class_file(decoded, backend_type[1:-1] + ".smali")
        require_method(decoded, backend, "updateChannel(Ljava/lang/String;ILandroid/app/NotificationChannel;)V")
        for signature in ("isChannelConfigurable(Landroid/app/NotificationChannel;)Z",
                          "isChannelBlockable(Landroid/app/NotificationChannel;)Z"):
            require_method(decoded, channel, signature)
        require_method(decoded, channel, "setupChannelDefaultPrefs()V")
    require_method(decoded, base, "setPrefVisible(Landroidx/preference/Preference;Z)V")
    return icon, base, channels


def at_last_return(body, method):
    call = HELPER + "->" + method + "(Ljava/lang/Object;)V"
    rows=semantic_rows(body)
    returns=[(i,row) for i,row in enumerate(rows) if row[2]=="return-void"]
    if not returns:raise RuntimeError("Notification method has no final return")
    index,last=returns[-1]
    if call in body:
        calls=[i for i,row in enumerate(rows) if row[2].startswith("invoke-") and call in row[2]]
        if calls!=[index-1] or rows[index-1][2] not in ("invoke-static/range {p0 .. p0}, "+call,"invoke-static {p0}, "+call):
            raise RuntimeError("Notification helper operands or final return changed: "+method)
        return body
    return body[:last[0]] + "    invoke-static/range {p0 .. p0}, " + call + "\n\n" + body[last[0]:]


def visible(body):
    target=HELPER+"->visible(Ljava/lang/Object;Ljava/lang/Object;Z)Z"
    code="    invoke-static/range {p0 .. p2}, "+target+"\n\n    move-result p2"
    if HELPER+"->visible" in body:
        rows=semantic_rows(body)
        calls=[(i,row) for i,row in enumerate(rows) if row[2].startswith("invoke-") and HELPER+"->visible" in row[2]]
        index,row=one(calls,"Notification visible hook")
        if row[0]!=after_register_shadow(body) or row[2]!=code.splitlines()[0].strip() or rows[index+1][2]!="move-result p2":
            raise RuntimeError("Notification visible argument/result flow changed")
        return body
    if register_layout(body)["locals"]+2>255:
        raise RuntimeError("Notification visible result exceeds register encoding")
    return prepend(body,code)


def patch(session, payload, report):
    session, payload, report = Path(session), Path(payload), Path(report)
    decoded = session / "decoded"
    icon, base, channels = preflight(decoded)
    if not list(payload.glob("smali*/com/android/romcompat/NotificationSettings.smali")):
        raise RuntimeError("Notification helper payload missing")
    changes = []
    transforms = [
        (icon, "setupShowNotificationIconCount()V", lambda b: at_last_return(b, "iconCount")),
        (base, "setPrefVisible(Landroidx/preference/Preference;Z)V",
         visible),
    ]
    transforms.extend((channel, "setupChannelDefaultPrefs()V", lambda b: at_last_return(b, "channel"))
                      for channel in channels)
    for path, signature, transform in transforms:
        before = path.read_text()
        after = edit_method(before, signature, transform)
        changes.append((path, before, after))
    for path, before, after in changes:
        record(session, path, before, after, report)
    install_helpers(session, icon, payload, report)
    report.mkdir(parents=True, exist_ok=True)
    result = {"required_branches": len(transforms), "reflection_contract_validated": True,
              "classes": [str(p.relative_to(decoded)) for p in (icon, base, *channels)],
              "changed": sum(before != after for _, before, after in changes)}
    (report / "notification-contract.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    patch(*sys.argv[1:])
