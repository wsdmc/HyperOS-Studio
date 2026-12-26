"""Validate the fixed account APK and its provider contract before ROM patching."""
from pathlib import Path
import json
import re
import subprocess
import zipfile

PERMISSION = "com.oplus.permission.safe.ACCOUNTS"
PACKAGE = "com.oplus.account"
PROVIDER = "com.platform.account.sign.ipc.provider.AcInnerAccountProvider"
AUTHORITY = PACKAGE + ".provider.account.service.support"


def declared_permissions(tree):
    result = {}
    for chunk in re.split(r"(?m)^\s*E: ", tree):
        if not chunk.startswith("permission ("):
            continue
        name = re.search(r':name\([^)]*\)="([^"]+)"', chunk)
        level = re.search(r":protectionLevel\([^)]*\)=(0x[0-9a-fA-F]+|\d+)", chunk)
        if name is None:
            raise ValueError("Invalid APK permission declaration")
        if name[1] in result:
            raise ValueError("Duplicate APK permission: " + name[1])
        result[name[1]] = int(level[1], 0) if level else 0
    return result


def validate(aapt, config, rows, record):
    spec = config["reusable_account"]
    if spec["package"] != PACKAGE or spec["permission"] != PERMISSION or spec["protection_level"] != 18:
        raise ValueError("Account input contract changed")
    selected = [row for row in rows if row["path"] == spec["target"] and not row["directory"]]
    if len(selected) != 1 or not spec["target"].startswith("system/system/priv-app/"):
        raise ValueError("Account APK must have exactly one system priv-app destination")
    source = Path(selected[0]["source"])
    def dump(*args):
        return subprocess.run([str(aapt), "dump", *map(str, args)],
                              check=True, capture_output=True, text=True,
                              encoding="utf-8", errors="replace").stdout
    badging = dump("badging", source)
    match = re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", badging, re.M)
    if not match or (match[1], int(match[2]), match[3]) != (PACKAGE, spec["version_code"], spec["version_name"]):
        raise ValueError("Account package/version differs from prepared C17 input")
    tree = dump("xmltree", source, "--file", "AndroidManifest.xml")
    if declared_permissions(tree).get(PERMISSION) != 18:
        raise ValueError("Account permission must remain signature|privileged")
    providers = [chunk for chunk in re.split(r"(?m)^\s*E: ", tree)
                 if chunk.startswith("provider (") and '="' + PROVIDER + '"' in chunk]
    if len(providers) != 1 or '="' + AUTHORITY + '"' not in providers[0] or '="' + PERMISSION + '"' not in providers[0]:
        raise ValueError("Account provider authority or access permission changed")
    if not re.search(r":extractNativeLibs\([^)]*\)=false\b", tree):
        raise ValueError("Account native-library extraction contract changed")
    with zipfile.ZipFile(source) as archive:
        libraries = [info for info in archive.infolist()
                     if info.filename.startswith("lib/arm64-v8a/") and info.filename.endswith(".so")]
        if not libraries or any(info.compress_type != zipfile.ZIP_STORED for info in libraries):
            raise ValueError("Account ARM64 libraries must stay stored in the APK")
    report = {"package": PACKAGE, "version": spec["version_name"], "target": spec["target"],
              "authority": AUTHORITY, "permission": PERMISSION, "protection_level": "0x12",
              "native_libraries_in_apk": len(libraries), "fresh_patch_each_rom_build": False,
              "runtime_verified": False}
    output = Path(record) / "account-input.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    return report
