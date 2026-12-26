#!/usr/bin/env python3
"""Disable only the current DownloadProvider boot-idle termination chain."""
from __future__ import annotations

import argparse
import difflib
import json
import os
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(os.environ.get("PORT_SMALI_TOOLS", "")) if
                      os.environ.get("PORT_SMALI_TOOLS") else
                      Path(__file__).resolve().parents[2] / "tools"))
from native_smali import (METHOD, canonical_code, code_start, entry_for, one,
                          register_layout, semantic_rows)

KEY = '"boot_kill_timeout"'
CLOCK = "Landroid/os/SystemClock;->elapsedRealtime()J"
PREF_GET = "Landroid/content/SharedPreferences;->getLong(Ljava/lang/String;J)J"
PREF_PUT = ("Landroid/content/SharedPreferences$Editor;->putLong"
            "(Ljava/lang/String;J)Landroid/content/SharedPreferences$Editor;")
MAX_VERSION = 2147483647
PREFIXES = {
    "timeout_getter": "    const-wide/16 v0, -0x1\n    return-wide v0\n",
    "kill_period": "    const/4 v0, 0x0\n    return v0\n",
    "boot_idle_check": "    return-void\n",
}


def descriptor(text):
    return one(re.findall(r"(?m)^\.class[^\n]* (L[^;\s]+;)\s*$", text),
               "class descriptor")


def signature(body):
    return body.splitlines()[0].split()[-1]


def has_literal(body, literal):
    return any(re.fullmatch(r'const-string(?:/jumbo)? [vp]\d+, ' +
                            re.escape(literal), row)
               for _, _, row in semantic_rows(body))


def calls(body):
    return re.findall(r"(?m)^\s*invoke-\S+\s+\{[^}]*\},\s+(L[^;\s]+;->[^\s]+)",
                      body)


def method_id(text, body):
    return descriptor(text) + "->" + signature(body)


def original_body(body, prefix):
    """Recognize the exact executable prefix after a fresh DEX disassembly."""
    expected = canonical_code(prefix)
    if canonical_code(body)[:len(expected)] != expected:
        return body, False
    rows = [r for r in semantic_rows(body)
            if not r[2].startswith((":", ".catch")) and r[2] != "nop"]
    if len(rows) <= len(expected):
        raise ValueError("Guard lost its original semantic body")
    end = rows[len(expected) - 1][1]
    return body[:code_start(body)] + body[end:], True


def add_prefix(body, prefix, locals_needed=0):
    layout = register_layout(body)
    if layout["locals"] < locals_needed:
        raise ValueError("Insufficient scratch locals in " + signature(body))
    _, installed = original_body(body, prefix)
    if installed:
        return body
    offset = code_start(body)
    return body[:offset] + prefix + "\n" + body[offset:]


def enforce_timeout_sink(body, owner, methods_by_id):
    """Prove Editor/key operands, then set the actual putLong wide operand.

    The old parameter-prefix guard could be overwritten by source instructions.
    A sink-adjacent write cannot be overwritten on this verified straight path.
    Unknown control flow and operand aliases fail before any decoded file writes.
    """
    layout = register_layout(body)
    parameter = 0 if " static " in body.splitlines()[0] else 1
    original, legacy = original_body(body, f"    const-wide/16 p{parameter}, -0x1\n")
    rows = [r for r in semantic_rows(original) if r[2] != "nop"]
    if not rows or not rows[0][2].startswith("invoke-"):
        raise ValueError("Timeout setter editor entry changed")
    if any(r[2].startswith((":", ".", "if-", "goto", "packed-switch",
                           "sparse-switch", "throw", "monitor-")) for r in rows):
        raise ValueError("Timeout setter control flow is unsupported")

    def physical(register):
        match = re.fullmatch(r"([vp])(\d+)", register)
        if not match:
            raise ValueError("Invalid setter register operand")
        number = int(match[2]) + (layout["locals"] if match[1] == "p" else 0)
        if number >= layout["total"]:
            raise ValueError("Setter register exceeds its declared layout")
        return number

    def invocation(row):
        match = re.fullmatch(r"(invoke-\S+) \{([^}]*)\}, (L[^;]+;->\S+)", row)
        if not match:
            raise ValueError("Unknown setter invocation encoding")
        if match[1].endswith("/range"):
            ends = re.fullmatch(r"([vp]\d+) \.\. ([vp]\d+)", match[2])
            if not ends:
                raise ValueError("Invalid setter invoke/range")
            start, end = physical(ends[1]), physical(ends[2])
            if end < start or end - start > 255:
                raise ValueError("Invalid setter invoke/range width")
            operands = list(range(start, end + 1))
            registers = [f"v{register}" for register in operands]
        else:
            registers = [reg.strip() for reg in match[2].split(",") if reg.strip()]
            operands = [physical(reg) for reg in registers]
            if len(operands) > 5 or any(reg > 15 for reg in operands):
                raise ValueError("Setter non-range invoke exceeds DEX encoding")
        return match[1], operands, registers, match[3]

    sink_index = one((n for n, r in enumerate(rows) if
                      r[2].startswith("invoke-") and r[2].endswith(", " + PREF_PUT)),
                     "timeout putLong sink")
    opcode, operands, registers, _ = invocation(rows[sink_index][2])
    if opcode not in ("invoke-interface", "invoke-interface/range") or len(operands) != 4:
        raise ValueError("Timeout putLong prototype/dispatch changed")
    editor, key, low, high = operands
    if high != low + 1 or len(set(operands)) != 4 or low > 254:
        raise ValueError("Timeout putLong wide operands alias Editor/key or overflow")

    facts, pending, editor_calls = {}, None, 0
    for index, (_, _, row) in enumerate(rows[:sink_index]):
        if row.startswith("invoke-"):
            op, args, _, target = invocation(row)
            if not target.startswith(owner + "->") or not target.endswith(
                    "()Landroid/content/SharedPreferences$Editor;"):
                raise ValueError("Timeout setter editor producer is unsupported")
            producer = methods_by_id.get(target)
            if producer is None:
                raise ValueError("Timeout setter Editor producer definition is missing")
            declaration = producer[2].splitlines()[0].split()
            dispatch = ("invoke-static" if "static" in declaration else
                        "invoke-direct" if "private" in declaration else "invoke-virtual")
            if op not in (dispatch, dispatch + "/range"):
                raise ValueError("Timeout setter Editor producer dispatch changed")
            expected = [] if dispatch == "invoke-static" else [physical("p0")]
            if args != expected or (dispatch != "invoke-static" and
                                    " static " in body.splitlines()[0]):
                raise ValueError("Timeout setter editor producer operands changed")
            editor_calls += 1
            pending = "editor"
        elif match := re.fullmatch(r"move-result-object ([vp]\d+)", row):
            if pending != "editor" or index == 0 or not rows[index - 1][2].startswith("invoke-"):
                raise ValueError("Timeout setter Editor result is not paired")
            facts[physical(match[1])] = pending
            pending = None
        elif match := re.fullmatch(r'const-string(?:/jumbo)? ([vp]\d+), ("[^"\n]*")', row):
            if match[2] != KEY:
                raise ValueError("Timeout setter key changed")
            facts[physical(match[1])] = "key"
        elif match := re.fullmatch(r"move-object(?:/from16|/16)? ([vp]\d+), ([vp]\d+)", row):
            facts[physical(match[1])] = facts.get(physical(match[2]))
        elif match := re.fullmatch(r"(?:const-wide(?:/16|/32|/high16)?|move-wide(?:/from16|/16)?) ([vp]\d+), (.+)", row):
            destination = physical(match[1])
            if destination + 1 >= layout["total"]:
                raise ValueError("Timeout setter wide assignment overflows")
            if row.startswith("move-wide") and physical(match[2]) + 1 >= layout["total"]:
                raise ValueError("Timeout setter wide source overflows")
            facts.pop(destination, None)
            facts.pop(destination + 1, None)
        else:
            raise ValueError("Unsupported timeout setter instruction: " + row)
    if editor_calls != 1 or pending is not None or facts.get(editor) != "editor" or facts.get(key) != "key":
        raise ValueError("Timeout setter actual Editor/key arguments are unproven")

    tail = rows[sink_index + 1:]
    if len(tail) != 3 or not re.fullmatch(r"move-result-object [vp]\d+", tail[0][2]) or tail[2][2] != "return-void":
        raise ValueError("Timeout setter apply/commit continuation changed")
    result_register = physical(tail[0][2].split()[1])
    op, args, _, target = invocation(tail[1][2])
    if op not in ("invoke-interface", "invoke-interface/range") or args != [result_register] or target not in (
            "Landroid/content/SharedPreferences$Editor;->apply()V",
            "Landroid/content/SharedPreferences$Editor;->commit()Z"):
        raise ValueError("Timeout setter commit target is unproven")

    previous = rows[sink_index - 1][2]
    guard = re.fullmatch(r"const-wide(?:/16|/32)? ([vp]\d+), (-0x1|-1|0xffffffffffffffff)", previous)
    installed = bool(guard and physical(guard[1]) == low)
    if installed:
        return original, installed and not legacy
    offset = rows[sink_index][0]
    enforced = f"    const-wide/16 {registers[2]}, -0x1\n\n"
    return original[:offset] + enforced + original[offset:], False


def version_edits(decoded):
    manifest = decoded / "AndroidManifest.xml"
    metadata = decoded / "apktool.yml"
    xml, yaml = manifest.read_text(), metadata.read_text()
    root = ET.fromstring(xml)
    if root.tag != "manifest" or root.get("package") != "com.android.providers.downloads":
        raise ValueError("Expected com.android.providers.downloads")
    android = "{http://schemas.android.com/apk/res/android}"
    if root.get(android + "sharedUserId") != "android.media":
        raise ValueError("DownloadProvider shared UID changed; inspect current ROM")
    if root.get(android + "versionCodeMajor") not in (None, "0", "0x0"):
        raise ValueError("DownloadProvider uses a long version code; inspect current ROM")
    application = one(root.findall("application"), "application")
    if application.get(android + "process") != "android.process.media":
        raise ValueError("DownloadProvider process changed; inspect current ROM")
    match = one(re.finditer(r"(?m)^([ \t]+versionCode:[ \t]*)([^\r\n]+)$", yaml),
                "apktool versionCode")
    current = match[2].strip().strip("'\"")
    if not current.isdigit() or not 1 <= int(current) <= MAX_VERSION:
        raise ValueError("Invalid APK versionCode")
    opening = one(re.finditer(r"<manifest\b[^>]*>", xml), "manifest tag")
    attr = root.get(android + "versionCode")
    if attr is not None and int(attr, 0) != int(current):
        raise ValueError("Manifest/Apktool versionCode conflict")
    if int(current) == MAX_VERSION:
        return {}, int(current)
    updated_yaml = yaml[:match.start(2)] + str(MAX_VERSION) + yaml[match.end(2):]
    if attr is not None:
        tag = re.sub(r'android:versionCode=(["\']).*?\1',
                     'android:versionCode="2147483647"', opening[0])
        xml = xml[:opening.start()] + tag + xml[opening.end():]
    # Apktool normally removes the attribute into versionInfo; changing that
    # input is sufficient. No resource table or versionName change is selected.
    ET.fromstring(xml)
    return {manifest: xml, metadata: updated_yaml}, int(current)


def analyze(decoded):
    decoded = Path(decoded)
    records = []
    methods_by_id = {}
    owners = {}
    for path in sorted(decoded.glob("smali*/**/*.smali")):
        if path.is_symlink():
            raise ValueError("Symlink in decoded input")
        text = path.read_text()
        owner = descriptor(text)
        if owner in owners:
            raise ValueError("Duplicate class definition: " + owner)
        owners[owner] = (path, text)
        for match in METHOD.finditer(text):
            body = match.group()
            target = owner + "->" + signature(body)
            if target in methods_by_id:
                raise ValueError("Duplicate method: " + target)
            row = (path, text, body)
            records.append(row)
            methods_by_id[target] = row
    getters = [r for r in records if signature(r[2]).endswith("()J")
               and has_literal(r[2], KEY) and PREF_GET in calls(r[2])]
    getter = one(getters, "boot timeout key/getLong getter")
    setters = [r for r in records if r[0] == getter[0]
               and signature(r[2]).endswith("(J)V")
               and has_literal(r[2], KEY) and PREF_PUT in calls(r[2])]
    setter = one(setters, "boot timeout key/putLong setter")
    getter_id = method_id(getter[1], getter[2])
    boot = one([(p, t) for p, t in owners.values()
                if '"DMS_BootEvent-KillThread"' in t and getter_id in calls(t)
                and "Landroid/os/HandlerThread;-><init>(Ljava/lang/String;)V" in calls(t)],
               "boot idle HandlerThread and cloud-timeout owner")
    boot_records = [r for r in records if r[0] == boot[0]]
    check = one([r for r in boot_records if signature(r[2]).endswith("()V")
                 and has_literal(r[2], '"boot event kill self"')
                 and CLOCK in calls(r[2])],
                "boot idle clock/log/termination check")
    period = one([r for r in boot_records if signature(r[2]).endswith("()Z")
                  and getter_id in calls(r[2]) and CLOCK in calls(r[2])],
                 "boot kill-period predicate")
    # Confirm the predicate still serves the actual Android Service lifecycle.
    period_id = method_id(period[1], period[2])
    service_callers = [r for r in records if period_id in calls(r[2])
                       and signature(r[2]) == "onStartCommand(Landroid/content/Intent;II)I"
                       and ".super Landroid/app/Service;" in r[1]]
    one(service_callers, "DownloadService lifecycle caller")
    # The boot path shares a self-termination helper with genuine crash handling.
    # Leave that helper and all its non-boot callers unchanged.
    terminal = []
    direct_termination = ("Landroid/os/Process;->killProcess(I)V",
                          "Ljava/lang/System;->exit(I)V")
    for target in calls(check[2]):
        if target in direct_termination:
            terminal.append(target)
            continue
        row = methods_by_id.get(target)
        if row:
            target_calls = calls(row[2])
            if (direct_termination[0] in target_calls and
                    "Landroid/os/Process;->myPid()I" in target_calls):
                terminal.append(target)
    if not terminal:
        raise ValueError("Boot idle termination target not verified")
    getter_original, _ = original_body(getter[2], PREFIXES["timeout_getter"])
    # Reject a method that handles more than this key, rather than suppressing
    # a future multi-key cloud configuration implementation.
    for role, row, api in (("getter", getter, PREF_GET), ("setter", setter, PREF_PUT)):
        if calls(row[2]).count(api) != 1:
            raise ValueError("Ambiguous preference access in timeout " + role)
        keys = re.findall(r'const-string(?:/jumbo)? [vp]\d+, ("[^"\n]*")', row[2])
        if keys != [KEY]:
            raise ValueError("Timeout accessor now touches other preference keys")
    if not any(row.startswith("return-wide ") for _, _, row in
               semantic_rows(getter_original)):
        raise ValueError("Missing original timeout getter return")
    setter_after, setter_installed = enforce_timeout_sink(
        setter[2], descriptor(setter[1]), methods_by_id)
    entries = [
        ("timeout_getter", getter, PREFIXES["timeout_getter"], 2),
        ("kill_period", period, PREFIXES["kill_period"], 1),
        ("boot_idle_check", check, PREFIXES["boot_idle_check"], 0),
    ]
    edits, targets = {}, []
    for role, (path, text, body), prefix, locals_needed in entries:
        original, installed = original_body(body, prefix)
        if role == "boot_idle_check" and '"boot event kill self"' not in original:
            raise ValueError("Boot check source anchor lost")
        rows = [r[2] for r in semantic_rows(original) if not r[2].startswith(":")]
        if role in ("timeout_getter", "timeout_setter"):
            if not rows or not rows[0].startswith("invoke-"):
                raise ValueError("Unexpected entry or altered guard in " + role)
        elif not rows or rows[0] != "monitor-enter p0":
            raise ValueError("Unexpected monitor entry or altered guard in " + role)
        after = add_prefix(body, prefix, locals_needed)
        current = edits.get(path, text)
        if current.count(body) != 1:
            raise ValueError("Non-unique method body")
        edits[path] = current.replace(body, after, 1)
        targets.append({"role": role, "method": method_id(text, body),
                        "path": path.relative_to(decoded).as_posix(),
                        "already_patched": installed})
    path, text, body = setter
    current = edits.get(path, text)
    if current.count(body) != 1:
        raise ValueError("Non-unique timeout setter body")
    edits[path] = current.replace(body, setter_after, 1)
    targets.append({"role": "timeout_setter", "method": method_id(text, body),
                    "path": path.relative_to(decoded).as_posix(),
                    "already_patched": setter_installed,
                    "enforcement": "verified-putLong-sink"})
    version, previous = version_edits(decoded)
    edits.update(version)
    return edits, {"targets": targets, "termination_targets_preserved": terminal,
                   "versionCode_before": previous, "versionCode": MAX_VERSION,
                   "versionName": "preserved", "global_termination_hook": False,
                   "other_cloud_keys_changed": False, "runtime_verified": False}


def patch(session, report, check_only=False):
    session, report = Path(session), Path(report)
    decoded = session / "decoded"
    edits, result = analyze(decoded)
    changed = {p: text for p, text in edits.items() if p.read_text() != text}
    entries = set()
    diffs = []
    for path, text in changed.items():
        relative = path.relative_to(decoded).as_posix()
        if path.suffix == ".smali":
            entries.add(entry_for(path, decoded))
        else:
            entries.add("AndroidManifest.xml")
        diffs.append("".join(difflib.unified_diff(
            path.read_text().splitlines(True), text.splitlines(True),
            fromfile="a/" + relative, tofile="b/" + relative)))
    result.update(status="patched" if changed else "already-patched",
                  changed_files=[p.relative_to(decoded).as_posix() for p in changed],
                  changed_entries=sorted(entries), check_only=check_only)
    report.mkdir(parents=True, exist_ok=True)
    (report / "patch.json").write_text(json.dumps(result, indent=2) + "\n")
    (report / "changes.patch").write_text("".join(diffs))
    if not check_only:
        for path, text in changed.items():
            path.write_text(text)
        selected = session / "changed.entries"
        previous = set(selected.read_text().splitlines()) if selected.exists() else set()
        selected.write_text("\n".join(sorted(previous | entries)) +
                            ("\n" if previous | entries else ""))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        result = patch(args.session, args.report, args.check)
        print("DownloadProvider boot guard: " + result["status"])
    except (OSError, ValueError, RuntimeError, ET.ParseError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
