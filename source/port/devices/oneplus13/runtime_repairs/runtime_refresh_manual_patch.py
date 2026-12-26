#!/usr/bin/env python3
"""Current-input refresh-rate transformation; owned helpers retain stock decisions."""
from __future__ import annotations

import difflib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from native_smali import reserve_locals

CLASS = "com/android/server/display/mode/DisplayModeDirectorImpl"
DESC = f"L{CLASS};"
RANGE = "Landroid/view/SurfaceControl$RefreshRateRange;"
VOTE = "Lcom/android/server/display/mode/Vote;"
STORAGE = "Lcom/android/server/display/mode/VotesStorage;"
HELPER_NAME = "getOnePlus13ManualRefreshRate()F"
METHODS = [
    "updateMiuiRefreshRateSettingLocked(F)Z",
    "registerMiuiContentObserver(Landroid/content/ContentResolver;Landroid/database/ContentObserver;)V",
    "updateMiuiRefreshRateEnhance(Landroid/net/Uri;)Z",
    "shouldUseCoreScenarioPolicy()Z",
]
SELECT = f"op13SelectRefreshRange({RANGE}F){RANGE}"
COMBINE = f"op13CombineRefreshVote({VOTE}F){VOTE}"
COMMIT = f"op13CommitRefreshVote(I{VOTE}F)V"
CLEAR = "op13ClearUserRefreshVote()V"
OBSERVE = "op13ObserveUserRefresh(Landroid/content/ContentResolver;Landroid/database/ContentObserver;)V"
URI = "op13IsUserRefreshUri(Landroid/net/Uri;)Z"
METHOD = re.compile(r"^\.method[^\n]*\n.*?^\.end method[^\n]*(?:\n|$)", re.M | re.S)

def one(items, label):
    items = list(items)
    if len(items) != 1:
        raise ValueError(f"{label}: expected one, got {len(items)}")
    return items[0]

def get_method(text, signature):
    return one((m.group() for m in METHOD.finditer(text)
                if m.group().splitlines()[0].rsplit(" ", 1)[-1] == signature), signature)

def replace_method(text, signature, body):
    before = get_method(text, signature)
    return text.replace(before, body, 1)

def rows(body):
    """Instruction offsets; debug metadata and existing label spelling are immaterial."""
    result = []
    pos = 0
    depth = 0
    for raw in body.splitlines(True):
        line = raw.strip()
        if line.startswith(".annotation"):
            depth += 1
        if line == ".end annotation":
            depth -= 1
            pos += len(raw)
            continue
        if not depth and line and not line.startswith((".", "#", ":")):
            code = re.split(r"\s+#", line, maxsplit=1)[0]
            result.append((pos, pos + len(raw), code))
        pos += len(raw)
    return result

def apply_edits(body, edits):
    ordered = sorted(edits, key=lambda row: (row[0], row[1]))
    for previous, current in zip(ordered, ordered[1:]):
        if previous[1] > current[0]:
            raise ValueError("Overlapping semantic edit plan")
    for left, right, replacement in reversed(ordered):
        body = body[:left] + replacement + body[right:]
    return body

def invoke(row):
    m = re.fullmatch(r"invoke-[\w/-]+ \{([^}]+)\}, (.+)", row)
    if not m:
        raise ValueError("Unsupported invocation: " + row)
    if " .. " in m[1]:
        first, last = m[1].split(" .. ")
        if first[0] != last[0]:
            raise ValueError("Mixed register range")
        regs = [first[0] + str(i) for i in range(int(first[1:]), int(last[1:]) + 1)]
    else:
        regs = [r.strip() for r in m[1].split(",")]
    return regs, m[2]

def call_row(code, target):
    return one((row for row in code if row[2].startswith("invoke-") and invoke(row[2])[1] == target), target)

def following(code, row):
    return code[code.index(row) + 1]

def result_register(code, row, kind):
    next_row = following(code, row)
    m = re.fullmatch(kind + r" ([vp]\d+)", next_row[2])
    if not m:
        raise ValueError("Expected invocation result: " + row[2])
    return next_row, m[1]

def new_label(body, stem):
    name = ":" + stem
    if re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", body):
        raise ValueError("Owned label already present: " + name)
    return name

def scratch(body, count):
    body, regs = reserve_locals(body, count)
    if any(int(r[1:]) > 255 for r in regs):
        raise ValueError("Scratch registers exceed move-result/branch encoding")
    return body, regs

def entry(body, code):
    first = rows(body)[0][0]
    return body[:first] + code + "\n" + body[first:]

def parameter_alias(body, number):
    # reserve_locals preserves old physical parameter registers using entry copies.
    for _, _, code in rows(body):
        m = re.fullmatch(r"move(?:-object|-wide)?(?:/\d+|/from16)? (v\d+), p" + str(number), code)
        if m:
            return m[1]
    return "p" + str(number)

def stage(regs, values):
    return "".join(f"    move{'-object' if kind == 'object' else ''}/16 {dst}, {src}\n"
                   for dst, (kind, src) in zip(regs, values))

def declared_contract(text):
    fields = {
        "mMiuiRefreshRateEnable:Z", "mMultiDisplaysLimit:Z",
        "mExternalDisplayActuallyEnabled:Z", "mLockedMaxRefreshRate:F",
        "mContext:Landroid/content/Context;", "mVotesStorage:" + STORAGE,
    }
    declared = {line.split()[-1] for line in text.splitlines() if line.startswith(".field ")}
    missing = fields - declared
    if missing:
        raise ValueError("Refresh helper field contract changed: " + ", ".join(sorted(missing)))
    for sig in [
        "getMiuiRefreshRateRange()" + RANGE, "setFpsSwitchReason(I)V",
        "clearAospSettingVote()V", "clearMiuiSettingVote()V",
    ]:
        get_method(text, sig)

def patch_update(original):
    body, regs = scratch(original, 4)
    s0, s1, s2, manual = regs
    code = rows(body)
    read_range = call_row(code, DESC + "->getMiuiRefreshRateRange()" + RANGE)
    self_reg = one(invoke(read_range[2])[0], "range receiver")
    range_result, range_reg = result_register(code, read_range, "move-result-object")
    edits = []
    choice = stage([s0], [("object", self_reg)])
    choice += f"    invoke-direct/range {{{s0} .. {s0}}}, {DESC}->{HELPER_NAME}\n    move-result {manual}\n"
    choice += stage([s1, s2], [("object", range_reg), ("scalar", manual)])
    choice += f"    invoke-direct/range {{{s0} .. {s2}}}, {DESC}->{SELECT}\n    move-result-object {range_reg}\n"
    edits.append((range_result[1], range_result[1], choice))

    # Recognize the optional MIUI conversion region by its array guard and the
    # existing skip-90 call. The branch destination is discovered from this input.
    limits = one((row for row in code if row[0] > range_result[1]
                  and re.fullmatch(r"iget-object ([vp]\d+), " + re.escape(self_reg) + ", "
                                   + re.escape(DESC + "->mRefreshRateLimits:[I"), row[2])
                  and row[0] < call_row(code, DESC + "->isForceSkip90hzScenario()Z")[0]),
                 "first refresh-limit array")
    limit_reg = limits[2].split()[1].rstrip(",")
    guard = one((row for row in code if limits[0] < row[0] < call_row(code, DESC + "->isForceSkip90hzScenario()Z")[0]
                 and re.fullmatch(r"if-eqz " + re.escape(limit_reg) + r", (:\w+)", row[2])),
                "refresh-limit null guard")
    destination = guard[2].split(", ")[1]
    label = one(re.finditer(r"(?m)^\s*" + re.escape(destination) + r"\s*$", body), "conversion merge label")
    render = call_row(code, VOTE + "->forRenderFrameRates(FF)" + VOTE)
    if not call_row(code, DESC + "->isForceSkip90hzScenario()Z")[0] < label.start() < render[0]:
        raise ValueError("Conversion guard no longer merges before render vote")
    edits.append((guard[0], guard[0], f"    const/16 {s0}, 0x0\n    cmpl-float {s0}, {manual}, {s0}\n"
                  f"    if-gtz {s0}, {destination}\n"))
    _, vote_reg = result_register(code, render, "move-result-object")
    thermal = call_row(code, DESC + "->updateThermalVote()" + RANGE)
    if not render[0] < thermal[0]:
        raise ValueError("Render vote/thermal order changed")
    combine = stage([s0, s1, s2], [("object", self_reg), ("object", vote_reg), ("scalar", manual)])
    combine += f"    invoke-direct/range {{{s0} .. {s2}}}, {DESC}->{COMBINE}\n    move-result-object {vote_reg}\n"
    edits.append((thermal[0], thermal[0], combine))

    commit = call_row(code, STORAGE + "->updateGlobalVote(I" + VOTE + ")V")
    storage_reg, priority_reg, committed_vote = invoke(commit[2])[0]
    if committed_vote != vote_reg:
        raise ValueError("Unexpected committed render-vote register")
    before_commit = [row for row in code if thermal[0] < row[0] < commit[0]]
    one((row for row in before_commit if row[2] == f"iget-object {storage_reg}, {self_reg}, {DESC}->mVotesStorage:{STORAGE}"),
        "vote storage owner")
    one((row for row in before_commit if re.fullmatch(r"const(?:/4|/16)? " + re.escape(priority_reg) + r", (?:0x18|24)", row[2])),
        "MIUI vote priority")
    clear = call_row(code, DESC + "->clearAospSettingVote()V")
    if not commit[0] < clear[0] or any(row[2].startswith(("if-", "goto", "invoke-"))
                                     for row in code if commit[1] <= row[0] < clear[0]):
        raise ValueError("AOSP cleanup is not directly after vote commit")
    commit_code = stage([s0, s1, s2], [("object", self_reg), ("scalar", priority_reg), ("object", vote_reg)])
    commit_code += f"    invoke-direct/range {{{s0} .. {manual}}}, {DESC}->{COMMIT}\n"
    edits.extend([(commit[0], commit[1], commit_code), (clear[0], clear[1], "")])
    disabled = call_row(code, DESC + "->clearMiuiSettingVote()V")
    disabled_self = one(invoke(disabled[2])[0], "disabled cleanup receiver")
    edits.append((disabled[0], disabled[0], f"    invoke-direct/range {{{disabled_self} .. {disabled_self}}}, {DESC}->{CLEAR}\n"))
    return apply_edits(body, edits)

def patch_observer(body):
    code = rows(body)
    if not any(row[2].endswith("->registerContentObserver(Landroid/net/Uri;ZLandroid/database/ContentObserver;I)V") for row in code):
        raise ValueError("Content observer API changed")
    if " static " in body.splitlines()[0]:
        raise ValueError("Refresh observer unexpectedly static")
    return entry(body, f"    invoke-direct/range {{p0 .. p2}}, {DESC}->{OBSERVE}\n")

def patch_uri(original):
    body, regs = scratch(original, 2)
    a, b = regs
    self_reg, uri_reg = parameter_alias(body, 0), parameter_alias(body, 1)
    label = new_label(body, "op13_uri_original")
    code = stage(regs, [("object", self_reg), ("object", uri_reg)])
    code += f"    invoke-direct/range {{{a} .. {b}}}, {DESC}->{URI}\n    move-result {a}\n"
    code += f"    if-eqz {a}, {label}\n    return {a}\n    {label}\n"
    # Insert after the allocator's parameter-copy prologue, immediately before
    # the first original instruction.
    start = next(row[0] for row in rows(body) if not re.fullmatch(r"move(?:-object|-wide)?(?:/\d+|/from16)? v\d+, p\d+", row[2]))
    return body[:start] + code + body[start:]

def patch_core(original):
    body, regs = scratch(original, 2)
    a, zero = regs
    receiver = parameter_alias(body, 0)
    label = new_label(body, "op13_core_original")
    code = stage([a], [("object", receiver)])
    code += f"    invoke-direct/range {{{a} .. {a}}}, {DESC}->{HELPER_NAME}\n    move-result {a}\n"
    code += f"    const/16 {zero}, 0x0\n    cmpl-float {a}, {a}, {zero}\n    if-lez {a}, {label}\n"
    code += f"    return {zero}\n    {label}\n"
    start = next(row[0] for row in rows(body) if not re.fullmatch(r"move(?:-object|-wide)?(?:/\d+|/from16)? v\d+, p\d+", row[2]))
    return body[:start] + code + body[start:]

def validate_patched(text):
    declared_contract(text)
    helper = get_method(text, HELPER_NAME)
    for key in ['"is_smart_fps"', '"user_refresh_rate"', "getCurrentScreenState()I",
                "mLockedMaxRefreshRate:F", "0x42700000", "0x42b40000", "0x42f00000"]:
        if key not in helper:
            raise ValueError("Incomplete manual helper: " + key)
    bodies = {sig: get_method(text, sig) for sig in METHODS}
    if SELECT in text:
        for sig in [SELECT, COMBINE, COMMIT, CLEAR, OBSERVE, URI]:
            get_method(text, sig)
        for signature, required in [
            (METHODS[0], [HELPER_NAME, SELECT, COMBINE, COMMIT, CLEAR]),
            (METHODS[1], [OBSERVE]), (METHODS[2], [URI]), (METHODS[3], [HELPER_NAME]),
        ]:
            for item in required:
                if sum(row[2].endswith("->" + item) for row in rows(bodies[signature])) != 1:
                    raise ValueError("Incomplete semantic refresh call site: " + item)
        return "semantic_helpers"
    # The already accepted patch is safe to retain, but a marker alone is not
    # considered proof. The caller also executes its actual branch behavior.
    update = bodies[METHODS[0]]
    for token in [HELPER_NAME, "->forPhysicalRefreshRates(FF)", "CombinedVote;-><init>",
                  "->clearAospSettingVote()V", "->clearMiuiSettingVote()V",
                  "->updateGlobalVote(", "0xb", "0x18"]:
        if token not in update:
            raise ValueError("Partial legacy refresh patch: " + token)
    for signature in METHODS[1:3]:
        for key in ['"is_smart_fps"', '"user_refresh_rate"']:
            if key not in bodies[signature]:
                raise ValueError("Partial legacy observer patch")
    if HELPER_NAME not in bodies[METHODS[3]]:
        raise ValueError("Partial legacy core gate")
    return "legacy_verified"

def transform(text):
    declared_contract(text)
    if HELPER_NAME in text:
        return text, {"state": validate_patched(text), "changed": False}
    if any(name in text for name in [SELECT, COMBINE, COMMIT, CLEAR, OBSERVE, URI]):
        raise ValueError("Partial owned refresh helper set")
    before_methods = {sig: get_method(text, sig) for sig in METHODS}
    transformed = [
        patch_update(before_methods[METHODS[0]]),
        patch_observer(before_methods[METHODS[1]]),
        patch_uri(before_methods[METHODS[2]]),
        patch_core(before_methods[METHODS[3]]),
    ]
    after = text
    for sig, body in zip(METHODS, transformed):
        after = replace_method(after, sig, body)
    after += "\n" + HELPER + HELPERS
    validate_patched(after)
    return after, {"state": "semantic_helpers", "changed": True,
                   "methods": METHODS, "manual_sample": "once per update",
                   "vote_priority": 11, "stock_miui_priority": 24}

HELPER = '.method private getOnePlus13ManualRefreshRate()F\n    .locals 4\n\n    # OnePlus 13: zero means preserve the existing MIUI path.\n    const/4 v0, 0x0\n\n    iget-boolean v1, p0, Lcom/android/server/display/mode/DisplayModeDirectorImpl;->mMiuiRefreshRateEnable:Z\n    if-eqz v1, :op13_manual_unavailable\n\n    iget-boolean v1, p0, Lcom/android/server/display/mode/DisplayModeDirectorImpl;->mMultiDisplaysLimit:Z\n    if-nez v1, :op13_manual_unavailable\n\n    iget-boolean v1, p0, Lcom/android/server/display/mode/DisplayModeDirectorImpl;->mExternalDisplayActuallyEnabled:Z\n    if-nez v1, :op13_manual_unavailable\n\n    iget v1, p0, Lcom/android/server/display/mode/DisplayModeDirectorImpl;->mLockedMaxRefreshRate:F\n    cmpl-float v1, v1, v0\n    if-gtz v1, :op13_manual_unavailable\n\n    invoke-static {}, Lcom/android/server/display/DisplayManagerServiceImpl;->getInstance()Lcom/android/server/display/DisplayManagerServiceImpl;\n    move-result-object v1\n    if-eqz v1, :op13_manual_unavailable\n\n    invoke-virtual {v1}, Lcom/android/server/display/DisplayManagerServiceImpl;->getCurrentScreenState()I\n    move-result v1\n    const/4 v2, 0x2\n    if-ne v1, v2, :op13_manual_unavailable\n\n    iget-object v1, p0, Lcom/android/server/display/mode/DisplayModeDirectorImpl;->mContext:Landroid/content/Context;\n    if-eqz v1, :op13_manual_unavailable\n\n    invoke-virtual {v1}, Landroid/content/Context;->getContentResolver()Landroid/content/ContentResolver;\n    move-result-object v1\n    const-string v2, "is_smart_fps"\n    const/4 v3, 0x1\n    invoke-static {v1, v2, v3}, Landroid/provider/Settings$System;->getInt(Landroid/content/ContentResolver;Ljava/lang/String;I)I\n    move-result v2\n    if-nez v2, :op13_manual_unavailable\n\n    const-string v2, "user_refresh_rate"\n    const/high16 v3, -0x40800000    # -1.0f\n    invoke-static {v1, v2, v3}, Landroid/provider/Settings$Secure;->getFloat(Landroid/content/ContentResolver;Ljava/lang/String;F)F\n    move-result v1\n\n    const/high16 v2, 0x42700000    # 60.0f\n    cmpl-float v3, v1, v2\n    if-eqz v3, :op13_manual_valid\n    const/high16 v2, 0x42b40000    # 90.0f\n    cmpl-float v3, v1, v2\n    if-eqz v3, :op13_manual_valid\n    const/high16 v2, 0x42f00000    # 120.0f\n    cmpl-float v3, v1, v2\n    if-nez v3, :op13_manual_unavailable\n\n    :op13_manual_valid\n    return v1\n\n    :op13_manual_unavailable\n    return v0\n.end method\n\n'

HELPERS = f"""
.method private {SELECT}
    .locals 2
    const/4 v0, 0x0
    cmpl-float v0, p2, v0
    if-lez v0, :op13_keep_range
    new-instance v0, {RANGE}
    invoke-direct {{v0, p2, p2}}, {RANGE}-><init>(FF)V
    const/4 v1, 0x2
    invoke-direct {{p0, v1}}, {DESC}->setFpsSwitchReason(I)V
    return-object v0
    :op13_keep_range
    return-object p1
.end method

.method private {COMBINE}
    .locals 3
    const/4 v0, 0x0
    cmpl-float v0, p2, v0
    if-lez v0, :op13_keep_vote
    invoke-static {{p2, p2}}, {VOTE}->forPhysicalRefreshRates(FF){VOTE}
    move-result-object v0
    invoke-static {{p1, v0}}, Ljava/util/List;->of(Ljava/lang/Object;Ljava/lang/Object;)Ljava/util/List;
    move-result-object v1
    new-instance v2, Lcom/android/server/display/mode/CombinedVote;
    invoke-direct {{v2, v1}}, Lcom/android/server/display/mode/CombinedVote;-><init>(Ljava/util/List;)V
    return-object v2
    :op13_keep_vote
    return-object p1
.end method

.method private {COMMIT}
    .locals 2
    invoke-direct {{p0}}, {DESC}->clearAospSettingVote()V
    iget-object v0, p0, {DESC}->mVotesStorage:{STORAGE}
    const/4 v1, 0x0
    cmpl-float v1, p3, v1
    if-lez v1, :op13_commit_vote
    const/4 v1, 0x0
    invoke-virtual {{v0, p1, v1}}, {STORAGE}->updateGlobalVote(I{VOTE})V
    const/16 p1, 0xb
    :op13_commit_vote
    invoke-virtual {{v0, p1, p2}}, {STORAGE}->updateGlobalVote(I{VOTE})V
    return-void
.end method

.method private {CLEAR}
    .locals 3
    iget-object v0, p0, {DESC}->mVotesStorage:{STORAGE}
    const/16 v1, 0xb
    const/4 v2, 0x0
    invoke-virtual {{v0, v1, v2}}, {STORAGE}->updateGlobalVote(I{VOTE})V
    return-void
.end method

.method private {OBSERVE}
    .locals 2
    const/4 v1, 0x0
    const-string v0, "user_refresh_rate"
    invoke-static {{v0}}, Landroid/provider/Settings$Secure;->getUriFor(Ljava/lang/String;)Landroid/net/Uri;
    move-result-object v0
    invoke-virtual {{p1, v0, v1, p2, v1}}, Landroid/content/ContentResolver;->registerContentObserver(Landroid/net/Uri;ZLandroid/database/ContentObserver;I)V
    const-string v0, "is_smart_fps"
    invoke-static {{v0}}, Landroid/provider/Settings$System;->getUriFor(Ljava/lang/String;)Landroid/net/Uri;
    move-result-object v0
    invoke-virtual {{p1, v0, v1, p2, v1}}, Landroid/content/ContentResolver;->registerContentObserver(Landroid/net/Uri;ZLandroid/database/ContentObserver;I)V
    return-void
.end method

.method private {URI}
    .locals 1
    const-string v0, "is_smart_fps"
    invoke-static {{v0}}, Landroid/provider/Settings$System;->getUriFor(Ljava/lang/String;)Landroid/net/Uri;
    move-result-object v0
    invoke-virtual {{v0, p1}}, Landroid/net/Uri;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-nez v0, :op13_user_uri
    const-string v0, "user_refresh_rate"
    invoke-static {{v0}}, Landroid/provider/Settings$Secure;->getUriFor(Ljava/lang/String;)Landroid/net/Uri;
    move-result-object v0
    invoke-virtual {{v0, p1}}, Landroid/net/Uri;->equals(Ljava/lang/Object;)Z
    move-result v0
    :op13_user_uri
    return v0
.end method
"""

def main():
    session, records, input_jar = map(Path, sys.argv[1:])
    records.mkdir(parents=True, exist_ok=True)
    target = one((session / "decoded").glob("smali*/" + CLASS + ".smali"), CLASS)
    before = target.read_text()
    after, state = transform(before)
    # Probe before touching the session; all unchanged legacy branches are checked.
    from check_runtime_refresh_manual import check_source
    checks = check_source(after)
    prefix = target.relative_to(session / "decoded").parts[0]
    dex = "classes.dex" if prefix == "smali" else prefix.removeprefix("smali_") + ".dex"
    target.write_text(after)
    (session / "manual-target-entry").write_text(dex + "\n" if before != after else "")
    (records / "manual-refresh.patch").write_text("".join(difflib.unified_diff(
        before.splitlines(True), after.splitlines(True), fromfile=CLASS, tofile=CLASS)))
    (records / "candidate-manifest.json").write_text(json.dumps(
        dict(state, source=str(input_jar), changed_dex=[dex] if before != after else [],
             branch_checks=checks, new_signature=False), ensure_ascii=False, indent=2) + "\n")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print("manual refresh patch: " + str(error), file=sys.stderr)
        raise SystemExit(1)
