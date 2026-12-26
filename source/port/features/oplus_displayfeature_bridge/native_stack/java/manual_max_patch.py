#!/usr/bin/env python3
"""Patch the current decoded Xiaomi JAR; never substitute archived ROM code."""
from pathlib import Path
import argparse
import difflib
import json
import re
import sys

sys.dont_write_bytecode = True
METHOD = re.compile(r"(?ms)^\.method[^\n]*\n.*?^\.end method[^\n]*")
DPC = "Lcom/android/server/display/DisplayPowerControllerImpl;"
DMS = "Lcom/android/server/display/DisplayManagerServiceImpl;"
ABC = "Lcom/android/server/display/AutomaticBrightnessControllerImpl;"
DDC = "Lcom/android/server/display/DisplayDeviceConfig;"
MAPPER = "Lcom/android/server/display/BrightnessMappingStrategy;"
DIRECTORY = "com/android/server/display/"
MARK = "manual-max-valid-conversion-v1"
SET_BRIGHTNESS = "Landroid/hardware/display/DisplayManager;->setBrightness(IF)V"


def one(values, what):
    values = list(values)
    if len(values) != 1:
        raise ValueError(f"{what}: expected one, found {len(values)}")
    return values[0]


def method(text, signature):
    return one((m for m in METHOD.finditer(text)
                if m[0].splitlines()[0].split()[-1] == signature), signature)


def executable_rows(body):
    rows = []
    handlers = []
    for row in body.splitlines():
        row = row.split("#", 1)[0].strip()
        if row.startswith((".catchall ", ".catch ")):
            handlers.append(row)
        elif row and not row.startswith(".") and row != "nop":
            rows.append(row.replace("const-string/jumbo ", "const-string "))
    aliases = {}
    collapsed = []
    for row in rows:
        if row.startswith(":") and collapsed and collapsed[-1].startswith(":"):
            aliases[row] = collapsed[-1]
        else:
            collapsed.append(row)
    collapsed.extend(handlers)
    for index, row in enumerate(collapsed):
        collapsed[index] = re.sub(r"(?<![\w;$]):[A-Za-z_][\w$]*", lambda m: aliases.get(m[0], m[0]), row)
    return collapsed


def executable(body):
    collapsed = executable_rows(body)
    labels = {}
    return re.sub(r"(?<![\w;$]):[A-Za-z_][\w$]*", lambda m: labels.setdefault(m[0], f":L{len(labels)}"),
                  "\n".join(collapsed))


def _is_stock_dpc(body):
    """Semantic check for stock getMaxManualBrightness(F)F regardless of locals/label/redundant iget."""
    rows = executable_rows(body)
    field_pat = re.compile(rf"^iget-object ([vp]\d+), p0, {re.escape(DPC)}->mAutomaticBrightnessControllerImpl:{re.escape(ABC)}$")
    call_pat = re.compile(rf"^invoke-virtual(?:/range)? \{{([vp]\d+)(?:, p1| \.\. p1)\}}, {re.escape(ABC)}->getRefactorBrightness2\(F\)F$")
    ctrl_regs = set()
    res_regs = set()
    neg_regs = set()
    saw_null_branch = False
    saw_call = False
    saw_return_res = False
    saw_return_neg = False
    for i, r in enumerate(rows):
        if r.startswith(":"):
            continue
        m = field_pat.match(r)
        if m:
            ctrl_regs.add(m.group(1))
            continue
        m = re.match(r"^if-(?:eqz|nez) ([vp]\d+), :[A-Za-z_][\w$]*$", r)
        if m and m.group(1) in ctrl_regs:
            saw_null_branch = True
            continue
        m = call_pat.match(r)
        if m and m.group(1) in ctrl_regs:
            saw_call = True
            if i + 1 < len(rows) and rows[i + 1].startswith("move-result "):
                r_res = rows[i + 1].split()[1]
                res_regs.add(r_res)
                neg_regs.discard(r_res)
            continue
        if r.startswith("move-result ") and i > 0 and call_pat.match(rows[i - 1]):
            continue
        m = re.match(r"^const/high16 ([vp]\d+), -0x40800000$", r)
        if m:
            neg_regs.add(m.group(1))
            res_regs.discard(m.group(1))
            continue
        m = re.match(r"^return ([vp]\d+)$", r)
        if m:
            reg = m.group(1)
            if reg in res_regs:
                saw_return_res = True
                continue
            if reg in neg_regs:
                saw_return_neg = True
                continue
        if r.startswith("goto "):
            continue
        return False
    return saw_null_branch and saw_call and saw_return_res and saw_return_neg


def dpc_body(header):
    return header + f"""
    .locals 3
    # {MARK}
    # This endpoint receives actual nits, never a slider fraction or logical nits.
    invoke-static {{p1}}, Ljava/lang/Float;->isInfinite(F)Z
    move-result v1
    if-nez v1, :manual_max_invalid
    const/4 v2, 0x0
    cmpg-float v1, p1, v2
    if-lez v1, :manual_max_invalid

    iget-object v0, p0, {DPC}->mAutomaticBrightnessControllerImpl:{ABC}
    if-eqz v0, :manual_max_ddc
    iget-object v0, p0, {DPC}->mAutomaticBrightnessControllerImpl:{ABC}
    invoke-virtual {{v0, p1}}, {ABC}->getRefactorBrightness2(F)F
    move-result v0
    cmpg-float v1, v0, v2
    if-lez v1, :manual_max_ddc
    const/high16 v2, 0x3f800000
    cmpl-float v1, v0, v2
    if-gtz v1, :manual_max_ddc
    return v0

    :manual_max_ddc
    # SimpleMappingStrategy does not implement nits conversion. Use this display's
    # already-loaded panel curve only if the ordinary mapper was unavailable.
    iget-object v0, p0, {DPC}->mDisplayDeviceConfig:{DDC}
    if-eqz v0, :manual_max_invalid
    invoke-virtual {{v0}}, {DDC}->getNits()[F
    move-result-object v1
    if-eqz v1, :manual_max_invalid
    array-length v1, v1
    const/4 v2, 0x2
    if-lt v1, v2, :manual_max_invalid
    invoke-virtual {{v0, p1}}, {DDC}->getBrightnessFromNit(F)F
    move-result v0
    const/4 v2, 0x0
    cmpg-float v1, v0, v2
    if-lez v1, :manual_max_invalid
    const/high16 v2, 0x3f800000
    cmpl-float v1, v0, v2
    if-gtz v1, :manual_max_invalid
    return v0

    :manual_max_invalid
    const/high16 v0, -0x40800000
    return v0
.end method"""


def transform_dpc(text):
    target = method(text, "getMaxManualBrightness(F)F")
    body = target[0]
    desired = dpc_body(body.splitlines()[0])
    if executable(body) == executable(desired):
        locals_m = re.search(r"(?m)^\s*\.locals\s+(\d+)\b", body)
        if not locals_m or int(locals_m.group(1)) < 3:
            raise ValueError("Existing manual maximum conversion register frame changed")
        return text
    if not _is_stock_dpc(body):
        raise ValueError("Unsupported or partially patched manual maximum conversion")
    if f".field private mDisplayDeviceConfig:{DDC}" not in text:
        raise ValueError("DisplayPowerControllerImpl no longer owns the expected display config")
    return text[:target.start()] + desired + text[target.end():]


def _render_guard(s1, s2, brt_reg):
    return (
        "    # manual-max-result-guard-v1\n"
        "    # Skip an unavailable conversion instead of passing the -1 sentinel to DMS.\n"
        f"    const/4 {s1}, 0x0\n"
        f"    cmpg-float {s2}, {brt_reg}, {s1}\n"
        f"    if-lez {s2}, :manual_max_skip_write\n"
        f"    const/high16 {s1}, 0x3f800000\n"
        f"    cmpl-float {s2}, {brt_reg}, {s1}\n"
        f"    if-gtz {s2}, :manual_max_skip_write\n"
    )


def _expand_invoke_regs(reg_spec):
    reg_spec = reg_spec.strip()
    if ".." in reg_spec:
        lo, hi = [x.strip() for x in reg_spec.split("..", 1)]
        if lo[0] != hi[0]:
            raise ValueError("Mixed invoke/range register kind: " + reg_spec)
        return [f"{lo[0]}{i}" for i in range(int(lo[1:]), int(hi[1:]) + 1)]
    return [x.strip() for x in reg_spec.split(",") if x.strip()]


def _regs_written_and_read(ins):
    """Conservative (written, read) register sets for straight-line post-call liveness."""
    if ins.startswith((":", ".catch", "nop", "return-void", "goto")):
        return set(), set()
    m = re.match(r"^invoke-\S+\s+\{([^}]*)\}", ins)
    if m:
        return set(), set(_expand_invoke_regs(m.group(1)))
    if ins.startswith("move-result-wide "):
        r = ins.split()[1]
        n = int(r[1:])
        return {f"{r[0]}{n}", f"{r[0]}{n + 1}"}, set()
    if ins.startswith(("move-result ", "move-result-object ", "move-exception ")):
        return {ins.split()[1]}, set()
    if ins.startswith(("return ", "return-object ", "throw ")):
        return set(), {ins.split()[1]}
    if ins.startswith("return-wide "):
        r = ins.split()[1]
        n = int(r[1:])
        return set(), {f"{r[0]}{n}", f"{r[0]}{n + 1}"}
    if ins.startswith("const-wide"):
        r = ins.split()[1].rstrip(",")
        n = int(r[1:])
        return {f"{r[0]}{n}", f"{r[0]}{n + 1}"}, set()
    if ins.startswith("const"):
        return {ins.split()[1].rstrip(",")}, set()
    if ins.startswith("if-"):
        regs = re.findall(r"\b[vp]\d+\b", ins.split(", :")[0])
        return set(), set(regs)
    regs = re.findall(r"\b[vp]\d+\b", ins.split(",", 1)[0] + "," + (ins.split(",", 1)[1] if "," in ins else ""))
    if ins.startswith(("iput", "sput", "aput", "check-cast")):
        return set(), set(regs)
    if regs:
        return {regs[0]}, set(regs[1:])
    return set(), set()


def _analyze_dms_method(body):
    locals_m = re.search(r"(?m)^(\s*\.locals\s+)(\d+)\b", body)
    if not locals_m:
        raise ValueError("Unsupported DMS manual maximum register frame")
    local_count = int(locals_m.group(2))
    rows = executable_rows(body)

    # 1. Verify Parcel.enforceInterface("android.view.android.hardware.display.IDisplayManager")
    has_iface = False
    str_regs = {}
    for r in rows:
        m = re.match(r'^const-string ([vp]\d+), "([^"]*)"$', r)
        if m:
            str_regs[m.group(1)] = m.group(2)
        elif "Landroid/os/Parcel;->enforceInterface(Ljava/lang/String;)V" in r:
            args = _expand_invoke_regs(re.search(r"\{([^}]*)\}", r).group(1))
            if len(args) == 2 and args[0] == "p1" and str_regs.get(args[1]) == "android.view.android.hardware.display.IDisplayManager":
                has_iface = True

    # 2. Verify Binder.clearCallingIdentity()J before try_start and restoreCallingIdentity(J)V on normal + catchall paths.
    clear_idxs = [i for i, r in enumerate(rows) if r == "invoke-static {}, Landroid/os/Binder;->clearCallingIdentity()J"]
    if not has_iface or len(clear_idxs) != 1 or clear_idxs[0] + 1 >= len(rows):
        raise ValueError("Unsupported DMS manual maximum value flow or identity restoration")
    tok_m = re.match(r"^move-result-wide ([vp])(\d+)$", rows[clear_idxs[0] + 1])
    if not tok_m:
        raise ValueError("Unsupported DMS calling identity token register")
    tok_lo = f"{tok_m.group(1)}{int(tok_m.group(2))}"
    tok_hi = f"{tok_m.group(1)}{int(tok_m.group(2)) + 1}"

    restore_calls = [
        i for i, r in enumerate(rows)
        if "Landroid/os/Binder;->restoreCallingIdentity(J)V" in r
        and _expand_invoke_regs(re.search(r"\{([^}]*)\}", r).group(1)) == [tok_lo, tok_hi]
    ]
    catchalls = [r for r in rows if r.startswith(".catchall ")]
    has_throw = any(r.startswith("throw ") for r in rows)
    if len(restore_calls) < 2 or len(catchalls) != 1 or not has_throw:
        raise ValueError("Unsupported DMS manual maximum value flow or identity restoration")

    # 3. Locate readInt -> displayId, readFloat -> nits, getMaxManualBrightness -> brt, and setBrightness(IF)V.
    disp_reg = nits_reg = brt_reg = None
    set_calls = []
    for i, r in enumerate(rows):
        if "Landroid/os/Parcel;->readInt()I" in r and i + 1 < len(rows) and rows[i + 1].startswith("move-result "):
            disp_reg = rows[i + 1].split()[1]
        elif "Landroid/os/Parcel;->readFloat()F" in r and i + 1 < len(rows) and rows[i + 1].startswith("move-result "):
            nits_reg = rows[i + 1].split()[1]
        elif f"{DPC}->getMaxManualBrightness(F)F" in r and i + 1 < len(rows) and rows[i + 1].startswith("move-result "):
            args = _expand_invoke_regs(re.search(r"\{([^}]*)\}", r).group(1))
            if len(args) == 2 and args[1] == nits_reg:
                brt_reg = rows[i + 1].split()[1]
        elif SET_BRIGHTNESS in r:
            args = _expand_invoke_regs(re.search(r"\{([^}]*)\}", r).group(1))
            set_calls.append((i, args))

    if not (disp_reg and nits_reg and brt_reg) or len(set_calls) != 1:
        raise ValueError("Unsupported DMS manual maximum value flow or identity restoration")
    call_idx, call_args = set_calls[0]
    if len(call_args) != 3 or call_args[1] != disp_reg or call_args[2] != brt_reg:
        raise ValueError("Unsupported DMS setBrightness operand flow")
    dm_reg = call_args[0]

    # Ensure token registers are never overwritten before restoreCallingIdentity.
    for r in rows[clear_idxs[0] + 2:]:
        written, _read = _regs_written_and_read(r)
        if tok_lo in written or tok_hi in written:
            raise ValueError("Calling identity token clobbered in setManualMaxBrightness")

    # Check if already guarded: 6 guard instructions precede setBrightness (or precede iget-object dm_reg + setBrightness)
    # and jump to the label immediately following setBrightness!
    after_label = rows[call_idx + 1] if call_idx + 1 < len(rows) and rows[call_idx + 1].startswith(":") else None
    already_patched = False
    for guard_end in (call_idx, call_idx - 1):
        if after_label and guard_end >= 6:
            g = rows[guard_end - 6:guard_end]
            m0 = re.match(r"^const/4 ([vp]\d+), 0x0$", g[0])
            m1 = re.match(rf"^cmpg-float ([vp]\d+), {re.escape(brt_reg)}, ([vp]\d+)$", g[1])
            m2 = re.match(rf"^if-lez ([vp]\d+), {re.escape(after_label)}$", g[2])
            m3 = re.match(r"^const/high16 ([vp]\d+), 0x3f800000$", g[3])
            m4 = re.match(rf"^cmpl-float ([vp]\d+), {re.escape(brt_reg)}, ([vp]\d+)$", g[4])
            m5 = re.match(rf"^if-gtz ([vp]\d+), {re.escape(after_label)}$", g[5])
            if m0 and m1 and m2 and m3 and m4 and m5:
                s1 = m0.group(1)
                s2 = m1.group(1)
                if m1.group(2) == s1 and m2.group(1) == s2 and m3.group(1) == s1 and m4.group(1) == s2 and m4.group(2) == s1 and m5.group(1) == s2:
                    already_patched = True
                    break
    if not already_patched and (":manual_max_skip_write" in body or MARK in body or "manual-max-result-guard" in body):
        raise ValueError("Partial or corrupted DMS manual maximum guard")

    # Compute registers live at/after setBrightness call to pick 2 dead 4-bit scratch locals.
    live_post = {dm_reg, disp_reg, brt_reg, tok_lo, tok_hi}
    written_before_read = set()
    for r in rows[call_idx + 1:]:
        if r.startswith(".catchall ") or r.startswith("move-exception "):
            written_before_read.clear()
        wset, rset = _regs_written_and_read(r)
        for reg in rset:
            if reg not in written_before_read:
                live_post.add(reg)
        written_before_read.update(wset)

    dead_low = [
        idx for idx in range(min(local_count, 16))
        if f"v{idx}" not in live_post
    ]
    return {
        "locals_match": locals_m,
        "local_count": local_count,
        "brt_reg": brt_reg,
        "already_patched": already_patched,
        "dead_low": dead_low,
    }


def transform_dms(text):
    target = method(text, "setManualMaxBrightness(Landroid/os/Parcel;)Z")
    body = target[0]
    info = _analyze_dms_method(body)
    if info["already_patched"]:
        return text

    call_matches = list(re.finditer(rf"(?m)^([ \t]*invoke-virtual(?:/range)? \{{[^}}]+\}}, {re.escape(SET_BRIGHTNESS)})[ \t]*$", body))
    call_match = one(call_matches, "DMS setBrightness call line")

    dead_low = info["dead_low"]
    if len(dead_low) >= 2:
        s1, s2 = f"v{dead_low[-2]}", f"v{dead_low[-1]}"
    else:
        need = 2 - len(dead_low)
        new_locals = info["local_count"] + need
        # `const/4` requires 4-bit register (< 16), and p0/p1 sit at v{locals}, v{locals+1}.
        if new_locals + 2 > 16:
            raise ValueError("Insufficient 4-bit scratch registers for DMS manual maximum guard")
        pool = dead_low + list(range(info["local_count"], new_locals))
        s1, s2 = f"v{pool[-2]}", f"v{pool[-1]}"
        lm = info["locals_match"]
        body = body[:lm.start()] + lm.group(1) + str(new_locals) + body[lm.end():]
        call_matches = list(re.finditer(rf"(?m)^([ \t]*invoke-virtual(?:/range)? \{{[^}}]+\}}, {re.escape(SET_BRIGHTNESS)})[ \t]*$", body))
        call_match = one(call_matches, "DMS setBrightness call line")

    guard = _render_guard(s1, s2, info["brt_reg"])
    call_line = call_match.group(1)
    patched_body = body[:call_match.start()] + guard + call_line + "\n    :manual_max_skip_write" + body[call_match.end():]
    if not _analyze_dms_method(patched_body)["already_patched"]:
        raise ValueError("Generated DMS manual maximum guard failed self-verification")
    return text[:target.start()] + patched_body + text[target.end():]


def plan(decoded):
    result = []
    for name, transform in (("DisplayPowerControllerImpl", transform_dpc),
                            ("DisplayManagerServiceImpl", transform_dms)):
        path = one(Path(decoded).glob("smali*/" + DIRECTORY + name + ".smali"), name)
        for item in (path, *path.parents):
            if item.is_symlink():
                raise ValueError("Linked smali path is not allowed: " + str(item))
            if item == Path(decoded):
                break
        before = path.read_text(encoding="utf-8")
        after = transform(before)
        # Changes remain limited to the two selected methods.
        signature = "getMaxManualBrightness(F)F" if name.startswith("DisplayPower") else "setManualMaxBrightness(Landroid/os/Parcel;)Z"
        a, b = method(before, signature), method(after, signature)
        if before[:a.start()] + before[a.end():] != after[:b.start()] + after[b.end():]:
            raise ValueError("Unexpected change outside selected method")
        result.append((path, before, after, signature))
    return result


def preflight(services_decoded):
    """Confirm the helper API from this build's actual services.jar."""
    path = one(Path(services_decoded).glob("smali*/" + DIRECTORY + "DisplayDeviceConfig.smali"), "DisplayDeviceConfig")
    text = path.read_text(encoding="utf-8")
    for signature in ("getNits()[F", "getBrightnessFromNit(F)F"):
        body = method(text, signature)[0]
        if not body.splitlines()[0].startswith(".method public ") or " static " in body.splitlines()[0]:
            raise ValueError("Unsupported display configuration API: " + signature)
    body = method(text, "getBrightnessFromNit(F)F")[0]
    for required in ("->mNitsToBacklightSpline:Landroid/util/Spline;",
                     "->mBacklightToBrightnessSpline:Landroid/util/Spline;",
                     "->mBacklightMinimum:F", "->mBacklightMaximum:F"):
        if required not in body:
            raise ValueError("Display nits conversion semantics changed: " + required)
    return {"path": str(path), "current_services_api_verified": True}


def apply(decoded, report, write=False):
    planned = plan(decoded)
    report = Path(report)
    report.mkdir(parents=True, exist_ok=True)
    rows = []
    for path, before, after, signature in planned:
        relative = path.relative_to(decoded).as_posix()
        entry_root = path.relative_to(decoded).parts[0]
        entry = "classes.dex" if entry_root == "smali" else entry_root[6:] + ".dex"
        changed = before != after
        if changed:
            diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                                 fromfile="a/" + relative, tofile="b/" + relative))
            (report / (path.stem + ".patch")).write_text(diff, encoding="utf-8")
            if write:
                path.write_text(after, encoding="utf-8")
        rows.append({"class": path.stem, "method": signature, "path": str(path), "entry": entry,
                     "status": "patched" if changed and write else "planned" if changed else "already-patched"})
    result = {"version": 1, "seams": rows, "current_input_only": True, "device_operations": False}
    (report / "patch-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--decoded", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    try:
        print(json.dumps(apply(args.decoded.resolve(strict=True), args.report, args.apply), ensure_ascii=False))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
