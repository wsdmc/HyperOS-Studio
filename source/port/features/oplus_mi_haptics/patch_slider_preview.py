"""Strength sliders: preserve the video gate and throttle the calibrated preview."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_smali import (class_file, edit_method, methods, one, record,
                          register_layout, reserve_locals, unique_label, canonical_code, guarded_helper)

METHOD_NAME = "oplusAllowHapticPreview"
FIELD = "mOplusLastPreview"
REGISTER = r"[vp]\d+"
META = r"(?:[ \t]*\n|[ \t]*\.line[^\n]*\n|[ \t]*#[^\n]*\n)*"


def _remove_legacy(body, owner):
    if "Landroid/os/SystemClock;->uptimeMillis()J" not in body:
        raise RuntimeError("Slider field exists without a recognized preview implementation")
    # All instructions are ours; recover the original branch without depending
    # on Apktool line metadata, register numbers or the generated label spelling.
    pattern = (
        r"(?m)^[ \t]*invoke-static \{\}, Landroid/os/SystemClock;->uptimeMillis\(\)J\n" + META +
        r"[ \t]*move-result-wide (?P<now>" + REGISTER + r")\n" + META +
        r"[ \t]*iget-wide (?P<last>" + REGISTER + r"), (?P<self>" + REGISTER + r"), " + re.escape(owner) + r"->" + FIELD + r":J\n" + META +
        r"[ \t]*sub-long (?P<diff>" + REGISTER + r"), (?P=now), (?P=last)\n" + META +
        r"[ \t]*const-wide/16 (?P=last), 0x20\n" + META +
        r"[ \t]*cmp-long (?P<result>" + REGISTER + r"), (?P=diff), (?P=last)\n" + META +
        r"[ \t]*if-gez (?P=result), (?P<label>:[\w$]+)\n" + META +
        r"[ \t]*return-void\n" + META +
        r"[ \t]*(?P=label)\n" + META +
        r"[ \t]*iput-wide (?P=now), (?P=self), " + re.escape(owner) + r"->" + FIELD + r":J[ \t]*\n"
    )
    match = one(re.finditer(pattern, body), "legacy slider throttle block")
    if len(re.findall(re.escape(match["label"]) + r"(?![\w$])", body)) != 2:
        raise RuntimeError("Legacy slider throttle label has external callers")
    return body[:match.start()] + body[match.end():]


def _helper(owner):
    return f"""
.method private {METHOD_NAME}()Z
    .locals 7
    invoke-static {{}}, Landroid/os/SystemClock;->uptimeMillis()J
    move-result-wide v0
    iget-wide v2, p0, {owner}->{FIELD}:J
    sub-long v4, v0, v2
    const-wide/16 v2, 0x20
    cmp-long v6, v4, v2
    if-gez v6, :oplus_preview_due
    const/4 v0, 0x0
    return v0
    :oplus_preview_due
    iput-wide v0, p0, {owner}->{FIELD}:J
    const/4 v0, 0x1
    return v0
.end method
"""


def patch_class(text):
    owner = one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$", text), "slider owner")
    body = one(methods(text, "performHaptic()V"), "slider preview method").group()
    helper = _helper(owner)
    if METHOD_NAME + "()Z" in text:
        found = one(methods(text, METHOD_NAME + "()Z"), "owned slider throttle").group()
        if canonical_code(found) != canonical_code(helper):
            raise RuntimeError("Owned slider throttle implementation changed")
        if body.count("->" + METHOD_NAME + "()Z") != 1 or body.count('"boundary_time"') != 2:
            raise RuntimeError("Incomplete owned slider preview")
        if len(re.findall(r"(?m)^\.field\b[^\n]* " + FIELD + r":J$", text)) != 1:
            raise RuntimeError("Owned slider throttle field missing")
        guarded_helper(body, owner + "->" + METHOD_NAME + "()Z", "if-nez")
        return text
    field = re.findall(r"(?m)^\.field\b[^\n]* " + FIELD + r":J$", text)
    if len(field) > 1:
        raise RuntimeError("Duplicate slider throttle field")
    if field:
        body = _remove_legacy(body, owner)
        if body.count('"boundary_time"') != 2:
            raise RuntimeError("Legacy slider scenes changed")
    else:
        if body.count('"mesh_normal"') != 1 or body.count('"mesh_light"') != 1:
            raise RuntimeError("Slider scene contract changed")
        body = body.replace('"mesh_normal"', '"boundary_time"').replace('"mesh_light"', '"boundary_time"')

    guard_pattern = (
        r"(?m)^[ \t]*iget-boolean (?P<flag>" + REGISTER + r"), (?P<self>" + REGISTER + r"), " + re.escape(owner) +
        r"->mIsHapticVideoPlaying:Z\n" + META +
        r"[ \t]*if-eqz (?P=flag), (?P<label>:[\w$]+)\n" + META +
        r"[ \t]*return-void\n" + META + r"[ \t]*(?P=label)[ \t]*\n"
    )
    one(re.finditer(guard_pattern, body), "slider video guard and continuation")
    layout = register_layout(body)
    body, registers = reserve_locals(body, 1)
    result = registers[0]
    if int(result[1:]) > 255:
        raise RuntimeError("Slider preview result exceeds 8-bit DEX register encoding")
    guard = one(re.finditer(guard_pattern, body), "allocated slider video guard")
    # The guard receiver is the original physical self slot after allocation.
    receiver = guard["self"]
    if receiver != "v" + str(layout["locals"]):
        # Newer compilers may copy a high this parameter into a low register for
        # iget's 4-bit encoding. Accept only a direct dominating self copy.
        prefix = body[:guard.start()]
        alias = one(re.finditer(
            r"(?m)^[ \t]*move-object(?:/from16|/16)? " + re.escape(receiver) +
            r", v" + str(layout["locals"]) + r"[ \t]*$", prefix),
            "slider low-register self alias")
        between = prefix[alias.end():]
        if re.search(r"(?m)^\s*(?:[a-z][\w/-]*\s+" + re.escape(receiver) +
                     r"(?:,|\s*$)|goto|if-|:[\w$]+)", between):
            raise RuntimeError("Slider self alias is not a direct dominating copy")
    proceed = unique_label(body, "oplus_preview_continue")
    code = f"""    invoke-direct/range {{{receiver} .. {receiver}}}, {owner}->{METHOD_NAME}()Z
    move-result {result}
    if-nez {result}, {proceed}
    return-void
    {proceed}
"""
    body = body[:guard.end()] + code + body[guard.end():]
    after = edit_method(text, "performHaptic()V", lambda unused: body)
    if not field:
        pos = one(re.finditer(r"(?m)^\.super[^\n]*\n", after), "slider superclass").end()
        after = after[:pos] + "\n.field private " + FIELD + ":J\n" + after[pos:]
    return after + helper


def patch(session, report):
    session, report = Path(session), Path(report)
    changes = []
    for name in ["HapticSeekBarPreference", "HapticMiddleEnabledSeekBarPreference"]:
        path = class_file(session / "decoded", "com/android/settings/sound/" + name + ".smali")
        before = path.read_text()
        changes.append((path, before, patch_class(before)))
    for path, before, after in changes:
        record(session, path, before, after, report)
