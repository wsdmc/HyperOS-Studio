"""Semantic, fail-closed candidate for the legacy USB cached-function fast path.

Only the trySetEnabledFunctions(JZ)Z method is changed. No DEX index,
instruction label or register allocation is an input to the transform.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

OWNER = "Lcom/android/server/usb/UsbDeviceManager$UsbHandlerLegacy;"
BEGIN = "# OP13_USB_CACHE_STATE_GUARD_V1_BEGIN"
END = "# OP13_USB_CACHE_STATE_GUARD_V1_END"
METHOD = "trySetEnabledFunctions(JZ)Z"
REG = r"[vp]\d+"
LABEL = r":[A-Za-z0-9_$.-]+"


class Unsupported(ValueError):
    pass


def require(value: bool, message: str) -> None:
    if not value:
        raise Unsupported(message)


@dataclass(frozen=True)
class Instruction:
    text: str
    start: int
    end: int


def instructions(text: str) -> list[Instruction]:
    result = []
    offset = 0
    for line in text.splitlines(keepends=True):
        value = line.strip()
        if value and not value.startswith((".", "#")):
            result.append(Instruction(value, offset, offset + len(line)))
        offset += len(line)
    return result


def unique(items: list, description: str):
    require(len(items) == 1, f"Expected one {description}, found {len(items)}")
    return items[0]


def match(pattern: str, text: str) -> re.Match:
    value = re.fullmatch(pattern, text)
    require(value is not None, f"Unsupported instruction: {text}")
    return value


def call_args(text: str, method: str, opcode: str | None = None) -> list[str]:
    value = match(r"(invoke-(?:virtual|direct|static)) \{([^}]*)\}, (.+)", text)
    require(value[3] == method, f"Unexpected call target: {text}")
    if opcode:
        require(value[1] == opcode, f"Unexpected invocation kind: {text}")
    args = [x.strip() for x in value[2].split(",") if x.strip()]
    require(all(re.fullmatch(REG, x) for x in args), "Unsupported invoke registers")
    return args


def method_range(source: str) -> tuple[int, int]:
    require(re.search(r"^\.class\s+.*" + re.escape(OWNER) + r"\s*$", source, re.M),
            "Target class declaration is missing")
    start = unique(list(re.finditer(r"^\.method\s+[^\r\n]*\b" + re.escape(METHOD) +
                                  r"\s*\r?$", source, re.M)), "target method")
    require(start[0].strip() == ".method private " + METHOD,
            "Target access/static calling convention differs")
    end = re.search(r"^\.end method\s*\r?$", source[start.end():], re.M)
    require(end is not None, "Target method is incomplete")
    return start.start(), start.end() + end.end()


def discover(body: str) -> dict:
    code = instructions(body)
    texts = [x.text for x in code]
    charging = unique([i for i, x in enumerate(texts)
                       if "->getChargingFunctions()J" in x], "charging fallback")
    require(charging >= 2 and charging + 5 < len(code), "Charging fallback truncated")
    charging_args = call_args(texts[charging], "Lcom/android/server/usb/UsbDeviceManager$UsbHandler;"
              "->getChargingFunctions()J" if "Lcom/android/server/usb/UsbDeviceManager$UsbHandler;"
              in texts[charging] else OWNER + "->getChargingFunctions()J", "invoke-virtual")
    require(charging_args == ["p0"], "Charging fallback receiver changed")
    require(re.search(r"if-eqz " + REG + r", " + LABEL, texts[charging-2]) is not None
            or re.fullmatch(LABEL, texts[charging-1]) is not None,
            "Charging fallback control-flow is unknown")
    wide = match(r"move-result-wide (" + REG + r")", texts[charging+1])[1]
    conversion = call_args(texts[charging+2],
                          "Landroid/hardware/usb/UsbManager;->usbFunctionsToString(J)Ljava/lang/String;",
                          "invoke-static")
    require(len(conversion) == 2 and conversion[0] == wide
            and conversion[1] == wide[0] + str(int(wide[1:]) + 1),
            "Charging function result is not converted directly")
    functions = match(r"move-result-object (" + REG + r")", texts[charging+3])[1]
    adb_index = charging + 4
    while re.fullmatch(LABEL, texts[adb_index]):
        adb_index += 1
    adb_args = call_args(texts[adb_index], OWNER +
                        "->applyAdbFunction(Ljava/lang/String;)Ljava/lang/String;", "invoke-virtual")
    require(adb_args == ["p0", functions], "ADB function input differs from selected functions")
    require(texts[adb_index+1] == "move-result-object " + functions,
            "ADB function result is reassigned unexpectedly")
    oem_index = unique([i for i, x in enumerate(texts)
                        if "->applyOemOverrideFunction(Ljava/lang/String;)Ljava/lang/String;" in x],
                       "OEM override call")
    require(oem_index == adb_index+2, "OEM override does not directly follow ADB selection")
    require(call_args(texts[oem_index], OWNER +
                      "->applyOemOverrideFunction(Ljava/lang/String;)Ljava/lang/String;",
                      "invoke-direct") == ["p0", functions], "OEM input mismatch")
    oem = match(r"move-result-object (" + REG + r")", texts[oem_index+1])[1]

    applied = unique([i for i, x in enumerate(texts) if re.fullmatch(
        r"iget-boolean " + REG + r", p0, " + re.escape(OWNER) + r"->mCurrentFunctionsApplied:Z", x)],
        "cached applied read")
    require(applied >= 4 and applied+3 < len(code), "Cache block truncated")
    current = match(r"iget-object (" + REG + r"), p0, " + re.escape(OWNER) +
                    r"->mCurrentFunctionsStr:Ljava/lang/String;", texts[applied-4])[1]
    require(call_args(texts[applied-3], "Ljava/lang/Object;->equals(Ljava/lang/Object;)Z",
                      "invoke-virtual") == [current, functions], "Cache comparison mismatch")
    compare = match(r"move-result (" + REG + r")", texts[applied-2])[1]
    restart = match(r"if-eqz " + re.escape(compare) + r", (" + LABEL + r")",
                    texts[applied-1])[1]
    scratch = match(r"iget-boolean (" + REG + r"), p0, " + re.escape(OWNER) +
                    r"->mCurrentFunctionsApplied:Z", texts[applied])[1]
    # The selected values must still be live at the cache decision. A future
    # version that reassigns either value requires a new semantic review.
    for text in texts[oem_index+2:applied]:
        definition = re.match(r"(?:move(?:-result)?(?:-object|-wide)?|const(?:/[a-z0-9]+)?|"
                              r"const-string(?:/jumbo)?|iget(?:-object|-boolean|-wide)?|"
                              r"sget(?:-object|-boolean|-wide)?) (" + REG + r")(?:,|$)", text)
        require(not definition or definition[1] not in {functions, oem},
                "Selected functions/OEM values are reassigned before cache check")
    require(texts[applied+1] == f"if-eqz {scratch}, {restart}", "Applied branch mismatch")
    force = match(r"if-eqz p3, (" + LABEL + r")", texts[applied+2])
    success = force[1]
    require(texts[applied+3] == restart, "Force branch does not fall through to restart")
    require(sum(x == restart for x in texts) == 1 and sum(x == success for x in texts) == 1,
            "Restart/success label is not unique")
    truth = match(r"iput-boolean (" + REG + r"), p0, " + re.escape(OWNER) +
                  r"->mSwitchFunction:Z", texts[applied+4])[1]
    require(texts[applied+5] == f"iput-object {functions}, p0, {OWNER}->mCurrentFunctionsStr:Ljava/lang/String;",
            "Restart no longer saves selected functions")
    require(texts[applied+6] == f"iput-object {oem}, p0, {OWNER}->mCurrentOemFunctions:Ljava/lang/String;",
            "Restart no longer saves selected OEM functions")
    require(texts[applied+7] == f"const/4 {scratch}, 0x0" and
            texts[applied+8] == f"iput-boolean {scratch}, p0, {OWNER}->mCurrentFunctionsApplied:Z",
            "Scratch is not overwritten before restart uses it")
    require(texts[texts.index(success)+1] == f"return {truth}", "Fast path success shape changed")
    require(len({functions, oem, scratch, truth, "p0", "p3"}) == 6,
            "Scratch aliases a live function, receiver, force or success value")
    require(re.fullmatch(r"v(?:[0-9]|1[0-5])", scratch) and
            re.fullmatch(r"v(?:[0-9]|1[0-5])", oem), "Scratch/OEM not encodable in ordinary invoke")
    locals_count = unique(list(re.finditer(r"^\s*\.locals ([0-9]+)\s*$", body, re.M)),
                          "local register declaration")
    local_total = int(locals_count[1])
    require(local_total <= 13, "Parameter registers exceed ordinary invoke encoding")
    for text in texts:
        for register in re.findall(r"\b" + REG + r"\b", text):
            require((register.startswith("v") and int(register[1:]) < local_total)
                    or register in {"p0", "p1", "p2", "p3"},
                    "Register lies outside reviewed locals/parameters")
    require(max(int(scratch[1:]), int(oem[1:])) < int(locals_count[1]),
            "Scratch/OEM registers are outside declared locals")
    require(f"const/4 {truth}, 0x1" in texts[:applied], "Success value is not true")
    # Validate all executable selection/persistence/cache instructions, including
    # their branch targets. Looking only for nearby anchor calls would accept a
    # branch into the cache with a clobbered selected value or false success.
    # Labels/registers are inferred from the input; executable shape is not.
    normal = match(r"move-result (" + REG + r")", texts[oem_index+3])[1]
    persist_merge = match(r"if-nez " + re.escape(normal) + r", (" + LABEL + r")",
                          texts[oem_index+5])[1]
    oem_merge = match(r"if-nez " + re.escape(scratch) + r", (" + LABEL + r")",
                      texts[applied-10])[1]
    expected = [
        f"invoke-direct {{p0}}, {OWNER}->isNormalBoot()Z",
        f"move-result {normal}", f"const/4 {truth}, 0x1",
        f"if-nez {normal}, {persist_merge}",
        f"iget-object {scratch}, p0, {OWNER}->mCurrentFunctionsStr:Ljava/lang/String;",
        f"invoke-virtual {{{scratch}, {functions}}}, Ljava/lang/Object;->equals(Ljava/lang/Object;)Z",
        f"move-result {scratch}", f"if-nez {scratch}, {persist_merge}",
        f"invoke-direct {{p0, {truth}}}, {OWNER}->getPersistProp(Z)Ljava/lang/String;",
        f"move-result-object {scratch}",
        f"invoke-virtual {{p0, {scratch}, {functions}}}, {OWNER}->setSystemProperty(Ljava/lang/String;Ljava/lang/String;)V",
        persist_merge,
        f"invoke-virtual {{{functions}, {oem}}}, Ljava/lang/Object;->equals(Ljava/lang/Object;)Z",
        f"move-result {scratch}", f"if-nez {scratch}, {oem_merge}",
        f"iget-object {scratch}, p0, {OWNER}->mCurrentOemFunctions:Ljava/lang/String;",
        f"invoke-virtual {{{scratch}, {oem}}}, Ljava/lang/Object;->equals(Ljava/lang/Object;)Z",
        f"move-result {scratch}", f"if-eqz {scratch}, {restart}", oem_merge,
        f"iget-object {scratch}, p0, {OWNER}->mCurrentFunctionsStr:Ljava/lang/String;",
        f"invoke-virtual {{{scratch}, {functions}}}, Ljava/lang/Object;->equals(Ljava/lang/Object;)Z",
        f"move-result {scratch}", f"if-eqz {scratch}, {restart}",
        f"iget-boolean {scratch}, p0, {OWNER}->mCurrentFunctionsApplied:Z",
        f"if-eqz {scratch}, {restart}", f"if-eqz p3, {success}", restart,
        f"iput-boolean {truth}, p0, {OWNER}->mSwitchFunction:Z",
        f"iput-object {functions}, p0, {OWNER}->mCurrentFunctionsStr:Ljava/lang/String;",
        f"iput-object {oem}, p0, {OWNER}->mCurrentOemFunctions:Ljava/lang/String;",
        f"const/4 {scratch}, 0x0",
        f"iput-boolean {scratch}, p0, {OWNER}->mCurrentFunctionsApplied:Z",
    ]
    require(texts[oem_index+2:applied+9] == expected,
            "Selection/persistence/cache CFG differs from reviewed MIUI structure")
    configs = [i for i, x in enumerate(texts) if "->setUsbConfig(Ljava/lang/String;)V" in x]
    waits = [i for i, x in enumerate(texts) if "->waitForState(Ljava/lang/String;)Z" in x]
    require(len(configs) == len(waits) == 2 and
            configs[0] > applied and configs[0] < waits[0] < configs[1] < waits[1],
            "Expected kick/apply/wait sequence is absent")
    kick = call_args(texts[configs[0]], OWNER + "->setUsbConfig(Ljava/lang/String;)V", "invoke-direct")
    require(len(kick) == 2 and kick[0] == "p0" and
            f'const-string/jumbo {kick[1]}, "none"' in texts[:applied], "Kick target is not none")
    require(configs[0] == applied+9 and waits[0] == configs[0]+1,
            "Restart contains extra operations before its kick/wait")
    none = kick[1]
    # Selection prefix proves every path defines functions and preserves the
    # literal none used by the restart. No input parameter is overwritten.
    initial_wide = match(r"const-wide/16 (" + REG + r"), 0x0", texts[1])[1]
    initial_cmp = match(r"cmp-long (" + REG + r"), p1, " + re.escape(initial_wide), texts[2])[1]
    selected_merge = match(r"if-eqz " + re.escape(initial_cmp) + r", (" + LABEL + r")", texts[3])[1]
    fallback = match(r"if-eqz " + re.escape(functions) + r", (" + LABEL + r")", texts[9])[1]
    adb_merge = match(r"if-eqz " + REG + r", (" + LABEL + r")", texts[14])[1]
    first_adb_result = match(r"move-result-object (" + REG + r")", texts[11])[1]
    expected_prefix = [
        f"const/4 {functions}, 0x0", f"const-wide/16 {initial_wide}, 0x0",
        f"cmp-long {initial_cmp}, p1, {initial_wide}", f"if-eqz {initial_cmp}, {selected_merge}",
        "invoke-static {p1, p2}, Landroid/hardware/usb/UsbManager;->usbFunctionsToString(J)Ljava/lang/String;",
        f"move-result-object {functions}", selected_merge,
        f"iput-wide p1, p0, {OWNER}->mCurrentFunctions:J",
        f'const-string/jumbo {none}, "none"', f"if-eqz {functions}, {fallback}",
        f"invoke-virtual {{p0, {functions}}}, {OWNER}->applyAdbFunction(Ljava/lang/String;)Ljava/lang/String;",
        f"move-result-object {first_adb_result}",
        f"invoke-virtual {{{first_adb_result}, {none}}}, Ljava/lang/Object;->equals(Ljava/lang/Object;)Z",
        f"move-result {first_adb_result}", f"if-eqz {first_adb_result}, {adb_merge}", fallback,
        texts[charging], f"move-result-wide {wide}", texts[charging+2],
        f"move-result-object {functions}", adb_merge,
        texts[adb_index], f"move-result-object {functions}",
        texts[oem_index], f"move-result-object {oem}",
    ]
    require(texts[:oem_index+2] == expected_prefix,
            "Function selection CFG differs from reviewed MIUI structure")
    require(len({functions, oem, scratch, truth, none, "p0", "p3"}) == 7,
            "Guard scratch aliases a value live on the restart path")
    require(not re.search(r"^\s*\.catch", body, re.M),
            "Target method has unreviewed exception edges")
    require(call_args(texts[waits[0]], OWNER + "->waitForState(Ljava/lang/String;)Z", "invoke-direct") == kick,
            "Kick wait mismatch")
    for index, method in ((configs[1], "setUsbConfig(Ljava/lang/String;)V"),
                          (waits[1], "waitForState(Ljava/lang/String;)Z")):
        require(call_args(texts[index], OWNER + "->" + method, "invoke-direct") == ["p0", oem],
                "Restart target is not selected OEM functions")
    # Complete restart CFG establishes scratch liveness until failure returns,
    # selected OEM preservation through apply/wait, and true on fast success.
    # Padding nops after successful apply are allowed for long-jump fixtures.
    kick_ok = match(r"if-nez " + re.escape(none) + r", (" + LABEL + r")",
                    texts[waits[0]+2])[1]
    broadcast_skip = match(r"if-eqz " + re.escape(none) + r", (" + LABEL + r")",
                           texts[configs[1]+2])[1]
    applied_ok = match(r"if-nez " + re.escape(none) + r", (" + LABEL + r")",
                       texts[waits[1]+2])[1]
    wide_tmp = match(r"move-result-wide (" + REG + r")", texts[configs[1]+4])[1]
    wide_hi = wide_tmp[0] + str(int(wide_tmp[1:])+1)
    transfer_call = texts[configs[1]+5]
    require(call_args(transfer_call, OWNER + "->isUsbDataTransferActive(J)Z", "invoke-virtual")
            == ["p0", wide_tmp, wide_hi], "Data transfer predicate changed")
    tail = [
        f"invoke-direct {{p0, {none}}}, {OWNER}->setUsbConfig(Ljava/lang/String;)V",
        f"invoke-direct {{p0, {none}}}, {OWNER}->waitForState(Ljava/lang/String;)Z",
        f"move-result {none}", f"if-nez {none}, {kick_ok}",
        "invoke-static {}, Lcom/android/server/usb/UsbDeviceManager;->-$$Nest$sfgetTAG()Ljava/lang/String;",
        f"move-result-object {none}", f'const-string/jumbo {truth}, "Failed to kick USB config"',
        f"invoke-static {{{none}, {truth}}}, Landroid/util/Slog;->e(Ljava/lang/String;Ljava/lang/String;)I",
        f"return {scratch}", kick_ok,
        f"invoke-direct {{p0, {oem}}}, {OWNER}->setUsbConfig(Ljava/lang/String;)V",
        f"iget-boolean {none}, p0, {OWNER}->mBootCompleted:Z", f"if-eqz {none}, {broadcast_skip}",
        f"invoke-static {{{functions}}}, Landroid/hardware/usb/UsbManager;->usbFunctionsFromString(Ljava/lang/String;)J",
        f"move-result-wide {wide_tmp}", transfer_call, f"move-result {none}",
        f"if-eqz {none}, {broadcast_skip}", f"iget-wide {wide_tmp}, p0, {OWNER}->mCurrentFunctions:J",
        f"invoke-virtual {{p0, {wide_tmp}, {wide_hi}}}, {OWNER}->getAppliedFunctions(J)J",
        f"move-result-wide {wide_tmp}",
        f"invoke-virtual {{p0, {wide_tmp}, {wide_hi}}}, {OWNER}->updateUsbStateBroadcastIfNeeded(J)V",
        broadcast_skip,
        f"invoke-direct {{p0, {oem}}}, {OWNER}->waitForState(Ljava/lang/String;)Z",
        f"move-result {none}", f"if-nez {none}, {applied_ok}",
        "invoke-static {}, Lcom/android/server/usb/UsbDeviceManager;->-$$Nest$sfgetTAG()Ljava/lang/String;",
        f"move-result-object {none}", f"new-instance {truth}, Ljava/lang/StringBuilder;",
        f"invoke-direct {{{truth}}}, Ljava/lang/StringBuilder;-><init>()V",
        f'const-string/jumbo {wide_tmp}, "Failed to switch USB config to "',
        f"invoke-virtual {{{truth}, {wide_tmp}}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;",
        f"move-result-object {truth}",
        f"invoke-virtual {{{truth}, {functions}}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;",
        f"move-result-object {truth}",
        f"invoke-virtual {{{truth}}}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;",
        f"move-result-object {truth}",
        f"invoke-static {{{none}, {truth}}}, Landroid/util/Slog;->e(Ljava/lang/String;Ljava/lang/String;)I",
        f"return {scratch}", applied_ok,
        f"iput-boolean {truth}, p0, {OWNER}->mCurrentFunctionsApplied:Z",
        success, f"return {truth}",
    ]
    actual_tail = texts[configs[0]:]
    success_index = actual_tail.index(success)
    padding_start = success_index
    while padding_start and actual_tail[padding_start-1] == "nop":
        padding_start -= 1
    actual_tail = actual_tail[:padding_start] + actual_tail[success_index:]
    require(actual_tail == tail, "Restart/apply/wait/return CFG differs from reviewed MIUI structure")
    require(len({functions, oem, scratch, truth, none, wide_tmp, wide_hi, "p0", "p3"}) == 9,
            "Temporary wide result aliases a value live through restart")
    return dict(functions=functions, oem=oem, scratch=scratch, restart=restart,
                success=success, force_start=code[applied+2].start, force_end=code[applied+2].end)


def guard(layout: dict, newline: str, indent: str) -> str:
    scratch, oem = layout["scratch"], layout["oem"]
    restart, success = layout["restart"], layout["success"]
    code = [BEGIN, f"if-nez p3, {restart}"]
    for property_name in ("sys.usb.config", "sys.usb.state"):
        code += [f'const-string/jumbo {scratch}, "{property_name}"',
                 f"invoke-static {{{scratch}}}, Landroid/os/SystemProperties;->get(Ljava/lang/String;)Ljava/lang/String;",
                 f"move-result-object {scratch}",
                 f"invoke-virtual {{{oem}, {scratch}}}, Ljava/lang/Object;->equals(Ljava/lang/Object;)Z",
                 f"move-result {scratch}", f"if-eqz {scratch}, {restart}"]
    code += [f"goto/32 {success}", END]
    return "".join(indent + line + newline for line in code)


def transform(source: str) -> tuple[str, dict]:
    first, last = method_range(source)
    body = source[first:last]
    require(source.count(BEGIN) == body.count(BEGIN) and source.count(END) == body.count(END),
            "Marker occurs outside the target method")
    newline = "\r\n" if "\r\n" in body else "\n"
    already = bool(body.count(BEGIN) or body.count(END))
    if already:
        require(body.count(BEGIN) == body.count(END) == 1, "Guard markers incomplete or duplicated")
        region = unique(list(re.finditer(r"^[ \t]*" + re.escape(BEGIN) + r"\r?\n(.*?)^[ \t]*" +
                                       re.escape(END) + r"\r?\n", body, re.M | re.S)), "guard region")
        active = instructions(region[0])
        require(len(active) == 14, "Guard instruction count mismatch")
        success = match(r"goto/32 (" + LABEL + r")", active[-1].text)[1]
        indent = re.match(r"[ \t]*", region[0])[0]
        original = f"{indent}if-eqz p3, {success}{newline}"
        unpatched = body[:region.start()] + original + body[region.end():]
        layout = discover(unpatched)
        require(region[0] == guard(layout, newline, indent), "Guard marker body is modified or stale")
        return source, {"changed": False, "method": METHOD, **layout}
    # Comments do not survive DEX assembly. Recognize the complete emitted
    # instruction sequence, reconstruct the original cache branch, then apply
    # the same semantic validation. Never accept a property-name anchor alone.
    code = instructions(body)
    candidates = [i for i, item in enumerate(code)
                  if re.fullmatch(r"if-nez p3, " + LABEL, item.text)]
    if candidates:
        index = unique(candidates, "unmarked guard force branch")
        require(index+13 < len(code), "Unmarked guard is truncated")
        region = code[index:index+14]
        success = match(r"goto/32 (" + LABEL + r")", region[-1].text)[1]
        original = f"    if-eqz p3, {success}{newline}"
        unpatched = body[:region[0].start] + original + body[region[-1].end:]
        layout = discover(unpatched)
        require([x.text for x in region] == [x.text for x in instructions(guard(layout, newline, ""))],
                "Unmarked guard is partial, modified or has unknown instructions")
        return source, {"changed": False, "method": METHOD, "unmarked_guard": True, **layout}
    layout = discover(body)
    original = body[layout["force_start"]:layout["force_end"]]
    indent = re.match(r"[ \t]*", original)[0]
    patched = body[:layout["force_start"]] + guard(layout, newline, indent) + body[layout["force_end"]:]
    result = source[:first] + patched + source[last:]
    # Validate the marker and semantic reconstruction before returning any bytes.
    checked, report = transform(result)
    require(checked == result and not report["changed"], "Candidate failed its own integrity check")
    return result, {"changed": True, "method": METHOD, **layout}


def find_target(root: Path) -> Path:
    matches = []
    for path in root.rglob("UsbDeviceManager$UsbHandlerLegacy.smali"):
        text = path.read_bytes().decode("utf-8")
        if re.search(r"^\.class\s+.*" + re.escape(OWNER) + r"\s*$", text, re.M):
            matches.append(path)
    return unique(matches, "class across DEX directories")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Explicit decoded root or class file")
    parser.add_argument("output", type=Path, help="Candidate class destination; input is never changed")
    args = parser.parse_args()
    path = find_target(args.source) if args.source.is_dir() else args.source
    output, report = transform(path.read_bytes().decode("utf-8"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(output.encode("utf-8"))
    print(json.dumps({"source": str(path), "output": str(args.output), **report}, indent=2))


if __name__ == "__main__":
    main()
