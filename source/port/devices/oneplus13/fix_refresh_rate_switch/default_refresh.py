#!/usr/bin/env python3
"""Seed native Xiaomi manual 120 Hz only for an untouched settings store."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from native_smali import code_start, rg_smali_files, smali_roots

METHOD = re.compile(r"^\.method[^\n]*\n.*?^\.end method[^\n]*", re.M | re.S)
HELPER = "op13InitializeRefreshDefaults(Landroid/content/Context;)V"
SYSTEM = "Landroid/provider/Settings$System;"
SECURE = "Landroid/provider/Settings$Secure;"
GET = "->getInt(Landroid/content/ContentResolver;Ljava/lang/String;I)I"
PUT = "->putInt(Landroid/content/ContentResolver;Ljava/lang/String;I)Z"


def one(items, label):
    items = list(items)
    if len(items) != 1:
        raise ValueError(f"{label}: expected one candidate, got {len(items)}")
    return items[0]


def atomic_write(path, text):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Not a regular input file: {path}")
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def patch_xml(text):
    root = ET.fromstring(text)
    if root.tag != "features":
        raise ValueError("Unknown device feature XML root")
    rates = one(root.findall("./integer-array[@name='fpsList']"), "fpsList")
    values = [int((node.text or "").strip()) for node in rates.findall("item")]
    if 120 not in values or any(value <= 0 or value > 120 for value in values):
        raise ValueError("fpsList must include 120 and stay within OnePlus13 hardware limits")
    if len(values) != len(set(values)):
        raise ValueError("Duplicate refresh rates")
    for tag, name, value in (("integer", "smart_fps_value", "120"),
                             ("integer", "defaultFps", "120"),
                             ("bool", "dc_backlight_fps_incompatible", "false")):
        nodes = root.findall(f"./*[@name='{name}']")
        if len(nodes) > 1 or (nodes and nodes[0].tag != tag):
            raise ValueError("Duplicate or invalid display feature: " + name)
        if nodes:
            pattern = re.compile(r"(<" + tag + r"\b(?=[^>]*\bname\s*=\s*['\"]" + name
                                 + r"['\"])[^>]*>)([^<]*)(</" + tag + r"\s*>)")
            masked = re.sub(r"<!--.*?-->", lambda match: " " * len(match[0]), text, flags=re.S)
            match = one(pattern.finditer(masked), name + " XML text")
            text = text[:match.start(2)] + value + text[match.end(2):]
        else:
            close = one(re.finditer(r"</" + re.escape(root.tag) + r"\s*>", text), "XML root close")
            text = text[:close.start()] + f'    <{tag} name="{name}">{value}</{tag}>\n' + text[close.start():]
    ET.fromstring(text)
    return text


def instructions(body):
    result = []
    annotation_depth = 0
    for line in body.splitlines():
        value = re.split(r"\s+#", line.strip(), maxsplit=1)[0]
        if value.startswith((".annotation", ".subannotation")):
            annotation_depth += 1
        if value.startswith((".end annotation", ".end subannotation")):
            annotation_depth -= 1
            continue
        if not annotation_depth and value and not value.startswith((".", "#", ":")):
            result.append(value)
    return result


def helper_contract(body):
    # Reassembling changes branch-label addresses and may promote string loads
    # to jumbo after other Settings patches add strings to the same current DEX.
    labels = {name: f":label_{index}" for index, name in enumerate(
        re.findall(r"(?m)^\s*(:\S+)[ \t]*$", body))}
    result = []
    for raw in body.splitlines():
        line = re.split(r"\s+#", raw.strip(), maxsplit=1)[0]
        if not line or line.startswith((".", "#")):
            continue
        line = line.replace("const-string/jumbo ", "const-string ")
        line = re.sub(r":[\w.$-]+", lambda match: labels.get(match[0], match[0]), line)
        result.append(line)
    return result


def invoke(line):
    match = re.fullmatch(r"invoke-\S+ \{([^}]+)\}, (\S+)", line)
    if not match:
        raise ValueError("Unsupported call: " + line)
    if " .. " in match[1]:
        first, last = match[1].split(" .. ")
        if first[0] != last[0] or int(first[1:]) > int(last[1:]):
            raise ValueError("Unsupported register range")
        registers = [first[0] + str(i) for i in range(int(first[1:]), int(last[1:]) + 1)]
    else:
        registers = [value.strip() for value in match[1].split(",")]
    return registers, match[2]


def validate_initializer(body):
    """Recognize the stock Secure <- System refresh migration by register flow."""
    header = body.splitlines()[0]
    if not header.endswith("(Landroid/content/Context;)V") or "PRE_BOOT_COMPLETED" not in body:
        raise ValueError("Unknown native PRE_BOOT initializer signature")
    code = instructions(body)
    secure_index = one((i for i, line in enumerate(code) if line.endswith(SECURE + GET)), "Secure refresh read")
    system_index = one((i for i, line in enumerate(code) if line.endswith(SYSTEM + GET)), "System refresh migration read")
    writes = [(i, invoke(line)[0]) for i, line in enumerate(code) if line.endswith(SECURE + PUT)]
    write_index, write_regs = one(writes, "Secure refresh migration write")
    if not secure_index < system_index < write_index:
        raise ValueError("Refresh migration ordering changed")
    if secure_index < 2 or secure_index + 2 >= len(code) or system_index + 1 >= len(code):
        raise ValueError("Incomplete refresh migration instruction flow")
    secure_regs, _ = invoke(code[secure_index])
    system_regs, _ = invoke(code[system_index])
    if len(secure_regs) != 3 or len(system_regs) != 3 or len(write_regs) != 3:
        raise ValueError("Refresh migration argument count changed")
    key = secure_regs[1]
    if key != system_regs[1] or key != write_regs[1]:
        raise ValueError("Refresh migration no longer uses one key")
    if not re.fullmatch(r"const-string(?:/jumbo)? " + key + r', "user_refresh_rate"', code[secure_index - 2]):
        raise ValueError("Refresh key data flow changed")
    if not re.fullmatch(r"const(?:/4|/16)? " + secure_regs[2] + r", (?:-0x1|-1)", code[secure_index - 1]):
        raise ValueError("Refresh missing-value sentinel changed")
    read_result = re.fullmatch(r"move-result ([vp]\d+)", code[secure_index + 1])
    if not read_result:
        raise ValueError("Refresh read result changed")
    guard = re.fullmatch(r"if-ne " + read_result[1] + ", " + secure_regs[2] + r", (:\S+)", code[secure_index + 2])
    if not guard:
        raise ValueError("Existing user choice is no longer guarded")
    destination = one(re.finditer(r"(?m)^\s*" + re.escape(guard[1]) + r"[ \t]*$", body), "refresh migration merge")
    if destination.start() < body.index(code[write_index]):
        raise ValueError("Existing choice guard does not skip migration")
    system_result = re.fullmatch(r"move-result ([vp]\d+)", code[system_index + 1])
    if not system_result or system_result[1] != write_regs[2]:
        raise ValueError("System refresh value is not preserved by Secure write")
    if not re.fullmatch(r"sget " + system_regs[2] + r", L[^;]+;->[^:]+:I", code[system_index - 1]):
        raise ValueError("Native refresh fallback source changed")
    return "p0" if " static " in header else "p1"


def helper_body():
    return f""".method private static {HELPER}
    .locals 3

    invoke-virtual {{p0}}, Landroid/content/Context;->getContentResolver()Landroid/content/ContentResolver;
    move-result-object v0
    const-string v1, "is_smart_fps"
    invoke-static {{v0, v1}}, {SYSTEM}->getString(Landroid/content/ContentResolver;Ljava/lang/String;)Ljava/lang/String;
    move-result-object v2
    if-nez v2, :op13_refresh_done
    const-string v1, "user_refresh_rate"
    invoke-static {{v0, v1}}, {SYSTEM}->getString(Landroid/content/ContentResolver;Ljava/lang/String;)Ljava/lang/String;
    move-result-object v2
    if-nez v2, :op13_refresh_done
    invoke-static {{v0, v1}}, {SECURE}->getString(Landroid/content/ContentResolver;Ljava/lang/String;)Ljava/lang/String;
    move-result-object v2
    if-nez v2, :op13_refresh_done

    const/16 v2, 0x78
    invoke-static {{v0, v1, v2}}, {SYSTEM}{PUT}
    move-result v2
    if-eqz v2, :op13_refresh_done
    const/16 v2, 0x78
    invoke-static {{v0, v1, v2}}, {SECURE}{PUT}
    move-result v2
    if-eqz v2, :op13_refresh_done
    const-string v1, "is_smart_fps"
    const/4 v2, 0x0
    invoke-static {{v0, v1, v2}}, {SYSTEM}{PUT}

    :op13_refresh_done
    return-void
.end method"""


def patch_text(text):
    owner = one(re.findall(r"(?m)^\.class[^\n]* (L\S+;)$", text), "receiver class")
    if not re.search(r"(?m)^\.super Landroid/content/BroadcastReceiver;$", text):
        raise ValueError("Refresh initializer is not a BroadcastReceiver")
    if '"android.intent.action.PRE_BOOT_COMPLETED"' not in text:
        raise ValueError("Receiver does not handle PRE_BOOT_COMPLETED")
    candidates = [m for m in METHOD.finditer(text) if '"user_refresh_rate"' in m.group()
                  and "PRE_BOOT_COMPLETED" in m.group()]
    method = one(candidates, "native refresh initializer")
    context = validate_initializer(method.group())
    call = f"    invoke-static/range {{{context} .. {context}}}, {owner}->{HELPER}\n"
    helper_matches = [m for m in METHOD.finditer(text) if m.group().splitlines()[0].endswith(" " + HELPER)]
    if helper_matches:
        existing = one(helper_matches, "owned refresh helper")
        if existing.group().splitlines()[0] != ".method private static " + HELPER:
            raise ValueError("Owned refresh helper access/signature changed")
        if helper_contract(existing.group()) != helper_contract(helper_body()) or not re.search(
                r"(?m)^\s*\.(?:locals 3|registers 4)\s*$", existing.group()):
            raise ValueError("Owned refresh helper conflicts with expected implementation")
        if instructions(method.group())[0] != call.strip() or text.count("->" + HELPER) != 1:
            raise ValueError("Owned refresh helper is missing or has extra callers")
        return text
    if HELPER in text:
        raise ValueError("Partial default refresh patch")
    body = method.group()
    start = code_start(body)
    updated = body[:start] + call + "\n" + body[start:]
    return text[:method.start()] + updated + text[method.end():] + "\n\n" + helper_body() + "\n"


def patch_decoded(decoded):
    if decoded.is_symlink() or not decoded.is_dir():
        raise ValueError("Decoded directory must be a regular directory")
    roots = smali_roots(decoded)
    for root in roots:
        if root.is_symlink():
            raise ValueError("Symlink in decoded APK: " + str(root))
    candidates = []
    for path in rg_smali_files(roots, ['"android.intent.action.PRE_BOOT_COMPLETED"'], fixed=True):
        if path.is_symlink():
            raise ValueError("Symlink in decoded APK: " + str(path))
        text = path.read_text(encoding="utf-8")
        if '"user_refresh_rate"' in text and '"android.intent.action.PRE_BOOT_COMPLETED"' in text:
            candidates.append((path, text))
    path, original = one(candidates, "Settings native refresh receiver")
    dex_root = path.relative_to(decoded).parts[0]
    if dex_root == "smali":
        dex = "classes.dex"
    elif re.fullmatch(r"smali_classes(?:[2-9]|[1-9][0-9]+)", dex_root):
        dex = dex_root.removeprefix("smali_") + ".dex"
    else:
        raise ValueError("Unknown DEX directory: " + dex_root)
    updated = patch_text(original)
    if updated == original:
        return ""
    atomic_write(path, updated)
    return dex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--decoded", type=Path)
    action.add_argument("--xml", type=Path)
    args = parser.parse_args()
    try:
        if args.decoded:
            print(patch_decoded(args.decoded))
        else:
            original = args.xml.read_text(encoding="utf-8")
            updated = patch_xml(original)
            if updated != original:
                atomic_write(args.xml, updated)
    except (OSError, UnicodeError, ValueError, RuntimeError, ET.ParseError) as error:
        print("Default refresh patch: " + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
