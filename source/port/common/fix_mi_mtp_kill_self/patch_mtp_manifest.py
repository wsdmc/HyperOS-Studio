#!/usr/bin/env python3
"""Validate current MTP identity and isolate every component in one process."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
ANDROID = "{http://schemas.android.com/apk/res/android}"
ORIGINAL = "android.process.media"
ISOLATED = "android.process.mtp"
MAX_VERSION = 2147483647
COMPONENTS = {"activity", "activity-alias", "provider", "receiver", "service"}


def one(values, description):
    values = list(values)
    if len(values) != 1:
        raise ValueError(f"Expected exactly one {description}, got {len(values)}")
    return values[0]


def analyze(decoded):
    decoded = Path(decoded)
    manifest, metadata = decoded / "AndroidManifest.xml", decoded / "apktool.yml"
    if any(p.is_symlink() for p in (manifest, metadata)):
        raise ValueError("MTP decode inputs must not be symlinks")
    xml, yaml = manifest.read_text(encoding="utf-8"), metadata.read_text(encoding="utf-8")
    root = ET.fromstring(xml)
    if root.tag != "manifest" or root.get("package") != "com.android.mtp":
        raise ValueError("Expected current com.android.mtp APK")
    if root.get(ANDROID + "sharedUserId") != "android.media":
        raise ValueError("MTP shared UID changed; inspect current ROM")
    if root.get(ANDROID + "versionCodeMajor") not in (None, "0", "0x0"):
        raise ValueError("MTP uses a long version code; inspect current ROM")
    app = one(root.findall("application"), "MTP application")
    if app.get(ANDROID + "process") not in (ORIGINAL, ISOLATED):
        raise ValueError("Unsupported MTP application process")
    components = [element for element in app if element.tag in COMPONENTS]
    def full_name(name):
        if not name:
            return None
        return "com.android.mtp" + name if name.startswith(".") else (
            "com.android.mtp." + name if "." not in name else name)

    names = [full_name(element.get(ANDROID + "name")) for element in components]
    if not components or any(not name for name in names) or len(names) != len(set(names)):
        raise ValueError("MTP component names are missing or ambiguous")
    # Locate by Android lifecycle/permission contracts rather than DEX names.
    one((element for element in components if element.tag == "receiver" and any(
        action.get(ANDROID + "name") == "android.hardware.usb.action.USB_STATE"
        for action in element.findall("intent-filter/action"))), "USB_STATE receiver")
    one((element for element in components if element.tag == "service" and
         element.get(ANDROID + "permission") == "android.permission.MANAGE_USB"),
        "MANAGE_USB MTP service")
    changed = app.get(ANDROID + "process") != ISOLATED
    for element in components:
        process = element.get(ANDROID + "process")
        if element.tag == "activity-alias":
            # Android aliases inherit their target activity's process; a process
            # attribute on the alias cannot establish an effective process.
            if process is not None:
                raise ValueError("MTP activity alias has an ineffective process attribute")
            target = full_name(element.get(ANDROID + "targetActivity"))
            one((activity for activity in components if activity.tag == "activity"
                 and full_name(activity.get(ANDROID + "name")) == target),
                "MTP activity alias target")
        if process not in (None, ORIGINAL, ISOLATED):
            raise ValueError("Unsupported component process: " + str(element.get(ANDROID + "name")))
        if element.get(ANDROID + "multiprocess") not in (None, "false"):
            raise ValueError("MTP multiprocess component cannot share its provider singleton")
        if element.get(ANDROID + "isolatedProcess") not in (None, "false"):
            raise ValueError("MTP UID isolation is not this patch's process isolation")
        changed |= process == ORIGINAL
    match = one(re.finditer(r"(?m)^([ \t]+versionCode:[ \t]*)([^\r\n]+)$", yaml),
                "Apktool versionCode")
    value = match[2].strip().strip("'\"")
    if not value.isdigit() or not 1 <= int(value) <= MAX_VERSION:
        raise ValueError("Invalid MTP versionCode")
    explicit = root.get(ANDROID + "versionCode")
    if explicit is not None and int(explicit, 0) != int(value):
        raise ValueError("MTP manifest/Apktool versionCode conflict")
    changed |= int(value) != MAX_VERSION
    if not changed:
        return {}, {"status": "patched", "versionCode": MAX_VERSION,
                    "process": ISOLATED, "components": len(components)}
    app.set(ANDROID + "process", ISOLATED)
    for element in components:
        if element.get(ANDROID + "process") == ORIGINAL:
            element.set(ANDROID + "process", ISOLATED)
    if explicit is not None:
        root.set(ANDROID + "versionCode", str(MAX_VERSION))
    ET.register_namespace("android", ANDROID[1:-1])
    updated_xml = ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"
    updated_yaml = yaml[:match.start(2)] + str(MAX_VERSION) + yaml[match.end(2):]
    return {manifest: updated_xml, metadata: updated_yaml}, {
        "status": "original", "versionCode": MAX_VERSION,
        "process": ISOLATED, "components": len(components)}


def patch(decoded, mode):
    edits, result = analyze(decoded)
    if mode == "patch":
        for path, text in edits.items():
            if path.read_text(encoding="utf-8") != text:
                path.write_text(text, encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decoded", required=True, type=Path)
    parser.add_argument("--mode", required=True, choices=("check", "patch"))
    args = parser.parse_args()
    try:
        result = patch(args.decoded, args.mode)
    except (OSError, ValueError, ET.ParseError) as error:
        print("MTP manifest: " + str(error), file=sys.stderr)
        return 1
    print(result["status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
