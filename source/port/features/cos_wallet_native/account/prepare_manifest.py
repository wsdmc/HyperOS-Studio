"""Restore the C17 account provider permission in a fully decoded build tree."""
from pathlib import Path
import difflib
import json
import re
import xml.etree.ElementTree as ET

PERMISSION = "com.oplus.permission.safe.ACCOUNTS"
PROVIDER = "com.platform.account.sign.ipc.provider.AcInnerAccountProvider"
ANDROID = "{http://schemas.android.com/apk/res/android}"

def patch_manifest(session, report):
    session, report = Path(session), Path(report)
    manifest = session / "decoded/AndroidManifest.xml"
    before = manifest.read_text()
    root = ET.fromstring(before)
    if root.get("package") != "com.oplus.account":
        raise ValueError("Account package changed")
    providers = [p for p in root.findall("application/provider")
                 if p.get(ANDROID + "name") == PROVIDER]
    if len(providers) != 1 or providers[0].get(ANDROID + "permission") != PERMISSION:
        raise ValueError("Account provider permission changed")
    declarations = [p for p in root.findall("permission")
                    if p.get(ANDROID + "name") == PERMISSION]
    if declarations:
        if len(declarations) != 1 or declarations[0].get(ANDROID + "protectionLevel") != "signature|privileged":
            raise ValueError("Account permission declaration conflicts")
        after = before
    else:
        start = re.search(r"<manifest\b[^>]*>", before)
        if start is None:
            raise ValueError("Manifest opening tag missing")
        declaration = ('\n    <permission android:name="' + PERMISSION +
                       '" android:protectionLevel="signature|privileged"/>\n')
        after = before[:start.end()] + declaration + before[start.end():]
    ET.fromstring(after)
    if after != before:
        manifest.write_text(after)
        entries = session / "changed.entries"
        changed = set(entries.read_text().splitlines()) if entries.exists() else set()
        changed.add("AndroidManifest.xml")
        entries.write_text("\n".join(sorted(changed)) + "\n")
    report.mkdir(parents=True, exist_ok=True)
    (report / "permission.patch").write_text("".join(difflib.unified_diff(
        before.splitlines(True), after.splitlines(True),
        fromfile="AndroidManifest.xml", tofile="AndroidManifest.xml")))
    result = {"permission": PERMISSION, "protection_level": "0x12",
              "protection": "signature|privileged",
              "provider_permission_retained": True,
              "source": "ColorOS17/system_ext/framework/oplus-framework-res.apk",
              "changed": before != after}
    (report / "permission.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
