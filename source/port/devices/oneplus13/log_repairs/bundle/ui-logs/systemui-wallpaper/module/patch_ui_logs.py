#!/usr/bin/env python3
"""Current-input, call-site-only UI logging patches; never replay an old DEX."""
from pathlib import Path
import argparse
import difflib
import json
import re
import sys
sys.dont_write_bytecode = True
from smali_contracts import normalized_code, validate_view_site, validate_clock_site, outline_contract
METHOD = re.compile(r"^\.method[^\n]*\n.*?^\.end method", re.M | re.S)
LOG = "Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
VIEW_HELPER = "op13UiUnchangedLog(Ljava/lang/String;Ljava/lang/String;)I"
VIEW_SITES = [
    ("setMiCustomSurfaceColorType(I)V", "setMiCustomSurfaceColorType not update, type:"),
    ("setMiGlass([F)V", "setMiGlass params not updated"),
    ("setMiGlassBlurRadius(II)V", "setMiGlassBlurRadius not update, small:"),
    ("setMiGlassClip(FFFF)V", "setMiGlassClip not update:"),
    ("setMiGlassSdfMaxSize(FF)V", "setMiGlassSdfMaxSize not update, width:"),
    ("setMiViewMaterialType(I)V", "setMiViewMaterialType not update,"),
]


def one(values, what):
    values = list(values)
    if len(values) != 1:
        raise ValueError(f"{what}: expected one, got {len(values)}")
    return values[0]


def method(text, signature):
    return one((m for m in METHOD.finditer(text)
                if m.group().splitlines()[0].endswith(" " + signature)), signature)


def rows(text):
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith((".", "#"))]


def canonical(text):
    code = rows(text)
    labels = {line: "@" + str(i) for i, line in enumerate(code) if line.startswith(":")}
    return [re.sub(r":[\w.$]+", lambda m: labels.get(m[0], m[0]), line)
            .replace("const-string/jumbo ", "const-string ") for line in code if line != "nop"]


def method_layout(body):
    """Physical frame contract, including the receiver and wide parameter slots."""
    header = body.splitlines()[0].split()
    if not header or header[0] != ".method":
        raise ValueError("Missing method header")
    if len(header[1:-1]) != len(set(header[1:-1])):
        raise ValueError("Duplicate method flags")
    flags, signature = frozenset(header[1:-1]), header[-1]
    parameters = one(re.findall(r"\(([^)]*)\)", signature), "parameter descriptor")
    types = re.findall(r"\[*L[^;]+;|\[*[ZBSCIFJD]", parameters)
    if "".join(types) != parameters:
        raise ValueError("Invalid parameter descriptor")
    words = sum(2 if value in ("J", "D") else 1 for value in types)
    if "static" not in flags:
        words += 1
    declaration = one(re.finditer(r"(?m)^\s*\.(locals|registers)\s+(\d+)\s*(?:#[^\n]*)?$", body), "register frame")
    count = int(declaration[2])
    local_count = count if declaration[1] == "locals" else count - words
    total = local_count + words
    if local_count < 0 or total > 65535:
        raise ValueError("Invalid physical register frame")
    for row in rows(body):
        # Only operands before the member descriptor are relevant; strings and
        # comments cannot create register references.
        operands = row.split(", L", 1)[0].split('"', 1)[0].split("#", 1)[0]
        for prefix, number in re.findall(r"\b([vp])(\d+)\b", operands):
            if int(number) >= (total if prefix == "v" else words):
                raise ValueError("Register operand outside physical frame")
    return flags, signature, local_count, total


def owned_helper_contract(body, signature):
    flags, actual_signature, local_count, _ = method_layout(body)
    # apktool emits this known hidden-API marker when reopening framework DEX.
    # It does not change the private static invocation convention.
    flags = flags - {"whitelist"}
    minimum = 0 if signature == VIEW_HELPER else 1
    if flags != frozenset(("private", "static")) or actual_signature != signature or local_count < minimum:
        raise ValueError("Owned helper access/static/register contract changed: " + signature)
    normalized_code(body, method_layout)


def validate_debug(text, owner, caller):
    field = one(re.finditer(r"(?m)^\.field\s+([^\n]*\bDEBUG_LOG:[^\n]*)$", text), "DEBUG_LOG declaration")
    declaration = field[1].split()
    if declaration[-1] != "DEBUG_LOG:Z":
        raise ValueError("DEBUG_LOG must be an uninitialized boolean field")
    flags = set(declaration[:-1])
    same_package = owner.rsplit("/", 1)[0] == caller.rsplit("/", 1)[0]
    if len(flags) != len(declaration[:-1]) or not flags <= {"public", "static", "final", "whitelist"} or "static" not in flags or ("public" not in flags and not same_package):
        raise ValueError("DEBUG_LOG must be static and accessible to clock helper")
    clinit = method(text, "<clinit>()V").group()
    init_flags, _, _, _ = method_layout(clinit)
    if init_flags != frozenset(("static", "constructor")):
        raise ValueError("DEBUG_LOG class initializer flags changed")
    code = normalized_code(clinit, method_layout)
    if len(code) != 6:
        raise ValueError("Unknown DEBUG_LOG initializer control/data flow")
    prop = re.fullmatch(r'const-string (r\d+), "persist.sysui.allinone_debug"', code[0])
    default = re.fullmatch(r"const (r\d+), (?:0x0|0)", code[1])
    call = re.fullmatch(r"invoke-static \{(r\d+), (r\d+)\}, Lmiuix/core/util/SystemProperties;->getBoolean\(Ljava/lang/String;Z\)Z", code[2])
    result = re.fullmatch(r"move-result (r\d+)", code[3])
    store = re.fullmatch(r"sput-boolean (r\d+), " + re.escape(owner + "->DEBUG_LOG:Z"), code[4])
    if not (prop and default and call and result and store and prop[1] != default[1]
            and (call[1], call[2]) == (prop[1], default[1]) and result[1] == store[1]
            and code[5] == "return-void"):
        raise ValueError("DEBUG_LOG must receive this property's getBoolean result with default false")
    stores = [row for row in rows(text) if re.match(r"sput(?:-[\w]+)?\s+[vp]\d+,\s*" +
              re.escape(owner + "->DEBUG_LOG:Z") + r"(?:\s*(?:#.*)?)?$", row)]
    if len(stores) != 1:
        raise ValueError("Additional DEBUG_LOG assignments are unsupported")


def add_helper(text, signature, helper):
    owned_helper_contract(helper, signature)
    found = [m for m in METHOD.finditer(text) if m.group().splitlines()[0].endswith(" " + signature)]
    if found:
        body = one(found, signature).group()
        owned_helper_contract(body, signature)
        if canonical(body) != canonical(helper):
            raise ValueError("Owned helper changed: " + signature)
        return text
    return text.rstrip() + "\n\n" + helper + "\n"


def transform_view(text):
    owner = "Landroid/view/View;"
    helper = ".method private static " + VIEW_HELPER + "\n    .locals 1\n\n    const/4 v0, 0x0\n    return v0\n.end method"
    result = add_helper(text, VIEW_HELPER, helper)
    states = []
    for signature, anchor in VIEW_SITES:
        m = method(result, signature)
        body = m.group()
        validate_view_site(body, signature, anchor, LOG, owner + "->" + VIEW_HELPER, method_layout)
        a = one(re.finditer(re.escape('"' + anchor + '"'), body), anchor)
        code = rows(body)
        if sum("->getSupportedBionicMaterial()Z" in x for x in code) != 1 or sum("->invalidateViewProperty(ZZ)V" in x for x in code) != 1:
            raise ValueError("Capability or invalidation contract changed: " + signature)
        if sum('fail, not support bionic material"' in x for x in code) != 1:
            raise ValueError("Failure path missing: " + signature)
        tail = body[a.end():]
        call = one(re.finditer(r"(?m)^\s*invoke-static(?:/range)? [^\n]+, (?:" + re.escape(LOG) + "|" + re.escape(owner + "->" + VIEW_HELPER) + r")\s*$", tail), anchor + " output")
        after_call = rows(tail[call.end():])
        if not after_call or after_call[0] != "return-void":
            raise ValueError("Unchanged branch must return without consuming log result")
        before_anchor = body[:a.start()]
        branch = one(re.finditer(r"(?m)^\s*if-nez ([vp]\d+), (:[\w.$]+)\s*$", before_anchor[before_anchor.rfind("->setMi"):]), "RenderNode unchanged branch")
        if branch[2] not in after_call or not any("Landroid/graphics/RenderNode;->setMi" in x for x in code):
            raise ValueError("RenderNode return branch changed")
        original = call.group()
        updated = original.replace(LOG, owner + "->" + VIEW_HELPER)
        pos = a.end() + call.start()
        newbody = body[:pos] + updated + body[pos + len(original):]
        result = result[:m.start()] + newbody + result[m.end():]
        states.append({"method": signature, "prefix": anchor, "calls": 1,
                       "state": "already_patched" if original == updated else "patched"})
    return result, states


def locate_class(decoded, descriptor):
    return one(Path(decoded).glob("smali*/" + descriptor.removeprefix("L").removesuffix(";") + ".smali"), descriptor)


def validate_outline(decoded, target):
    descriptor, signature = target.split("->")
    text = locate_class(decoded, descriptor).read_text(encoding="utf-8")
    body = method(text, signature).group()
    return outline_contract(body, target[target.index("("):], method_layout)


def clock_helper(name, descriptor, target, debug_field, decoded):
    types, ret = descriptor.split(")")
    args = re.findall(r"L[^;]+;|\[[A-Z]|[ZIF]", types[1:])
    if "".join(args) != types[1:] or ret not in ("V", "I") or len(args) > 4:
        raise ValueError("Unsupported diagnostic call descriptor: " + descriptor)
    registers = ", ".join("p" + str(i) for i in range(len(args)))
    signature = name + descriptor
    if ret == "V":
        owner, original_signature = target.split("->")
        original = method(locate_class(decoded, owner).read_text(encoding="utf-8"), original_signature).group()
        code = rows(original)
        if any(re.search(r"\bv\d+\b", row) for row in code):
            raise ValueError("Formatter locals require an unsupported clone layout")
        generated = [f".method private static {signature}", "    .locals 1", ""]
        for row in code:
            if ", " + LOG in row:
                generated.extend([f"    sget-boolean v0, {debug_field}", "    if-eqz v0, :quiet"])
            if row == "return-void":
                generated.append("    :quiet")
            generated.append("    " + row)
        generated.append(".end method")
        return signature, "\n".join(generated)
    body = (f".method private static {signature}\n    .locals 1\n\n"
            f"    sget-boolean v0, {debug_field}\n    if-eqz v0, :quiet\n"
            f"    invoke-static {{{registers}}}, {target}\n")
    if ret == "I":
        body += "    move-result v0\n    return v0\n\n    :quiet\n    const/4 v0, 0x0\n    return v0\n.end method"
    else:
        body += "    :quiet\n    return-void\n.end method"
    return signature, body


def transform_clock(text, decoded):
    owner = one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$", text), "clock owner")
    debug_owner = "Lcom/miui/clock/allInOne/AllInOneDebug;"
    debug_text = locate_class(decoded, debug_owner).read_text(encoding="utf-8")
    validate_debug(debug_text, debug_owner, owner)
    debug_field = debug_owner + "->DEBUG_LOG:Z"
    m = method(text, "setClockViewRect(Landroid/graphics/Rect;)V")
    body = m.group()
    sites = [("clockRectState", '"setClockViewRect: rect="', 0),
             ("clockRectRatio", '"setClockViewRect: rect="', 1),
             ("clockFrame", '"[FrameDebug] AAR dateTop="', 0)]
    helpers = []
    states = []
    for name, anchor, occurrence in sites:
        anchors = list(re.finditer(re.escape(anchor), body))
        if len(anchors) != (2 if "rect=" in anchor else 1):
            raise ValueError("Clock message count changed: " + anchor)
        a = anchors[occurrence]
        # The terminal logger is the first static void call or direct Log call
        # after the message. Any outline is checked against the current DEX body.
        calls = list(re.finditer(r"(?m)^\s*invoke-static(?:/range)? ([^\n]+), (L[^;]+;->[\w$<>]+(\([^\n]*\)[VI]))\s*$", body[a.end():]))
        helper_name = "op13UiLog_" + name
        candidates = [(c, c[2]) for c in calls if c[3].endswith("V") or c[2].startswith(("Landroid/util/Log;->", owner + "->" + helper_name + "("))]
        chosen = []
        for candidate, called in candidates:
            if called.startswith(("Landroid/util/Log;->", owner + "->" + helper_name + "(")) or validate_outline(decoded, called):
                chosen.append((candidate, called))
                break
        c, target = one(chosen, "clock terminal output")
        validate_clock_site(body, name, anchor, occurrence, target, decoded,
                            locate_class, method, method_layout)
        after_call = rows(body[a.end() + c.end():])
        if after_call and after_call[0].startswith("move-result"):
            raise ValueError("Clock logger result is consumed")
        if target.startswith(owner + "->" + helper_name + "("):
            signature = target.split("->")[1]
            existing = method(text, signature).group()
            owned_helper_contract(existing, signature)
            descriptor = signature[signature.index("("):]
            if descriptor.endswith("I"):
                target = "Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I"
            else:
                ec = rows(existing)
                gate = one((i for i, r in enumerate(ec) if r == "sget-boolean v0, " + debug_field), "clock helper gate")
                if not (ec[gate + 1].startswith("if-eqz v0, :") and ", " + LOG in ec[gate + 2]
                        and ec[-2] == ec[gate + 1].split(", ")[1] and ec[-1] == "return-void"):
                    raise ValueError("Clock helper log-only guard changed")
                formatting = ec[:gate] + [ec[gate + 2], ec[-1]]
                if len(formatting) != 5 or not formatting[0].startswith("invoke-virtual {p") or "Ljava/lang/StringBuilder;->append(" not in formatting[0] or "Ljava/lang/StringBuilder;->toString()" not in formatting[1] or not formatting[2].startswith("move-result-object p"):
                    raise ValueError("Owned formatter behavior changed")
                # Validate register flow with the descriptor-specific known pure
                # formatter, independent of the original obfuscated owner.
                append_type = "Z" if descriptor.startswith("(Ljava/lang/StringBuilder;") else "F"
                builder, value, tag = ("p0", "p2", "p1") if append_type == "Z" else ("p2", "p0", "p1")
                expected = [f"invoke-virtual {{{builder}, {value}}}, Ljava/lang/StringBuilder;->append({append_type})Ljava/lang/StringBuilder;",
                            f"invoke-virtual {{{builder}}}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;",
                            "move-result-object p0", f"invoke-static {{{tag}, p0}}, " + LOG, "return-void"]
                if formatting != expected:
                    raise ValueError("Owned formatter arguments changed")
                states.append({"prefix": anchor.strip('"'), "site": name, "calls": 1, "state": "already_patched", "original_target": "current pure formatter inlined; Log.d only guarded"})
                continue
            state = "already_patched"
        else:
            state = "patched"
        if not target.startswith("Landroid/util/Log;->"):
            if not validate_outline(decoded, target):
                raise ValueError("Clock target no longer logs")
        elif target != "Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I":
            raise ValueError("Unexpected clock logger: " + target)
        descriptor = target[target.index("("):]
        signature, helper = clock_helper(helper_name, descriptor, target, debug_field, decoded)
        helpers.append((signature, helper))
        newcall = c.group().replace(c[2], owner + "->" + signature)
        pos = a.end() + c.start()
        body = body[:pos] + newcall + body[pos + len(c.group()):]
        states.append({"prefix": anchor.strip('"'), "site": name, "calls": 1, "state": state, "original_target": target})
    result = text[:m.start()] + body + text[m.end():]
    for signature, helper in helpers:
        result = add_helper(result, signature, helper)
    return result, states


def patch(decoded, kind, report):
    decoded, report = Path(decoded), Path(report)
    from build_archive import safe_path, independent_regular, within
    decoded, report = safe_path(decoded.absolute()), safe_path(report.absolute())
    if report.exists() or within(decoded, report) or within(report, decoded):
        raise ValueError("Patch report must be new and outside decoded input")
    descriptor = "Landroid/view/View;" if kind == "framework" else "Lcom/miui/clock/allInOne/AllInOneBase;"
    target = locate_class(decoded, descriptor)
    independent_regular(target)
    before = target.read_text(encoding="utf-8")
    after, states = transform_view(before) if kind == "framework" else transform_clock(before, decoded)
    root = target.relative_to(decoded).parts[0]
    entry = "classes.dex" if root == "smali" else root.removeprefix("smali_") + ".dex"
    report.mkdir(parents=False, exist_ok=False)
    result = {"kind": kind, "class": descriptor, "changed_entries": [entry] if before != after else [], "sites": states}
    with (report / (kind + ".json")).open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    with (report / (kind + ".patch")).open("x", encoding="utf-8") as stream:
        stream.write("".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), fromfile=target.relative_to(decoded).as_posix(), tofile=target.relative_to(decoded).as_posix())))
    if before != after:
        target.write_text(after, encoding="utf-8")
    with (report / "changed.entries").open("x", encoding="utf-8") as stream:
        stream.write("\n".join(result["changed_entries"]) + ("\n" if before != after else ""))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("framework", "systemui"))
    parser.add_argument("decoded", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(patch(args.decoded, args.kind, args.report), ensure_ascii=False))
    except (OSError, ValueError, IndexError) as error:
        print("UI log patch: " + str(error), file=sys.stderr)
        raise SystemExit(1)
