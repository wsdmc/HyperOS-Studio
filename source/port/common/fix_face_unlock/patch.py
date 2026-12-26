"""Patch enrollment callbacks by ownership and calls, independent of synthetic numbers."""
from pathlib import Path
import json
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_smali import (class_file, edit_method, methods, one, prepend, record,
                          reserve_locals, unique_label, semantic_rows, canonical_code, guarded_helper)
OUTER = "Lcom/android/settings/faceunlock/MiuiNormalCameraMultiFaceInput$NewMultiFaceEnrollFragment;"
METHOD = re.compile(r"(?ms)^\.method[^\n]*\n.*?^\.end method")


def signature(body):
    return body.splitlines()[0].rsplit(" ", 1)[1]


def accessor(text, field, op, result):
    found = []
    for match in METHOD.finditer(text):
        body = match.group()
        if " static " in body.splitlines()[0] and re.search(
                r"(?m)^\s+" + op + r"\s+.*" + re.escape(OUTER + "->" + field), body):
            if signature(body).endswith(result):
                found.append(OUTER + "->" + signature(body))
    return one(found, "face accessor " + field + " " + op)


def locate(decoded):
    outer = class_file(decoded, OUTER[1:-1] + ".smali")
    candidates = []
    for path in decoded.glob("smali*/com/android/settings/faceunlock/*.smali"):
        text = path.read_text()
        if (".super Landroid/hardware/face/FaceManager$EnrollmentCallback;" in text
                and '"enrollCallback, onEnrollmentProgress :"' in text
                and methods(text, "onEnrollmentProgress(I)V")
                and re.search(r"(?m)^\.field[^\n]+:" + re.escape(OUTER) + r"$", text)):
            candidates.append(path)
    return outer, one(candidates, "face progress callback ownership")


def instructions(body):
    return list(re.finditer(r"(?m)^[ \t]+(?![.#:])(?P<op>[a-z][\w/-]*)[^\n]*", body))


def speed(body):
    call = one(re.finditer(r"(?m)^\s+invoke-virtual \{([vp]\d+), ([vp]\d+)\}, "
                          r"Lcom/airbnb/lottie/LottieAnimationView;->setSpeed\(F\)V", body),
               "enrollment animation speed call")
    reg = call[2]
    definitions = list(re.finditer(r"(?m)^[ \t]+const(?:/high16)? " + re.escape(reg) +
                                  r", (0x[0-9a-f]+)(?:[ \t]+#[^\n]*)?$", body[:call.start()]))
    definition = one(definitions[-1:], "animation speed definition")
    if int(definition[1], 16) not in (0x40000000, 0x40400000):
        raise RuntimeError("Unexpected original animation speed")
    between = body[definition.end():call.start()]
    if any(reg in m.group().split(",", 1)[0].split() for m in instructions(between)):
        raise RuntimeError("Animation speed register redefined")
    return body[:definition.start()] + "    const/high16 " + reg + ", 0x40400000    # 3.0f" + body[definition.end():], int(definition[1],16)


def transform(outer_text, callback_text):
    callback = one(re.findall(r"(?m)^\.class[^\n]* (L[^;]+;)$", callback_text), "face callback")
    captured = one(re.findall(r"(?m)^\.field[^\n]* ([^\s:]+):" + re.escape(OUTER) + r"$",
                              callback_text), "captured face fragment")
    progress = one(methods(callback_text, "onEnrollmentProgress(I)V"), "face progress").group()
    start = one(methods(outer_text, "startEnrollFace()V"), "face start").group()
    view = one(methods(outer_text, "initProgressView()V"), "face view").group()
    get_step = accessor(outer_text, "mCurrentEnrollAnimationStep:I", "iget", ")I")
    set_step = accessor(outer_text, "mCurrentEnrollAnimationStep:I", "iput", ")V")
    help_access = one([OUTER + "->" + signature(m.group()) for m in METHOD.finditer(outer_text)
                       if " static " in m.group().splitlines()[0] and
                       OUTER + "->updateFaceHelpInfo(I)V" in m.group()], "face help accessor")
    accessor(outer_text, "mFaceEnrollSucceed:Z", "iput-boolean", ")V")
    rewritten_view, old_speed = speed(view)
    progress_helper = callback + "->op13Progress(I)Z"
    init_helper = callback + "->op13InitializeStep(" + OUTER + ")V"
    start_helper = OUTER + "->op13StartProgress()V"
    if progress_helper in progress:
        if progress.count(progress_helper) != 1 or progress.count(init_helper) != 1 or start.count(start_helper) != 1 or old_speed != 0x40400000:
            raise RuntimeError("Incomplete semantic face patch")
        for text, sig in ((callback_text, "op13Progress(I)Z"),
                          (callback_text, "op13InitializeStep(" + OUTER + ")V"),
                          (outer_text, "op13StartProgress()V")):
            one(methods(text,sig), "face patch helper " + sig)
        expected = (
            (callback_text, "op13Progress(I)Z", f"""
    if-eqz p1, :done
    iget-object v0, p0, {callback}->{captured}:{OUTER}
    const/16 v1, 0x13
    invoke-static {{v0, v1}}, {help_access}
    const/4 v0, 0x1
    return v0
    :done
    const/4 v0, 0x0
    return v0
"""),
            (callback_text, "op13InitializeStep(" + OUTER + ")V", f"""
    invoke-static {{p0}}, {get_step}
    move-result v0
    if-nez v0, :ready
    const/4 v0, 0x1
    invoke-static {{p0, v0}}, {set_step}
    :ready
    return-void
"""),
            (outer_text, "op13StartProgress()V", f"""
    const/16 v0, 0x13
    invoke-direct {{p0, v0}}, {OUTER}->updateFaceHelpInfo(I)V
    return-void
"""))
        for text, sig, code in expected:
            if canonical_code(one(methods(text, sig), sig).group()) != canonical_code(code):
                raise RuntimeError("Face owned helper implementation changed: " + sig)
        guarded_helper(progress, progress_helper, "if-eqz")
        return outer_text, callback_text, "already_patched"
    if get_step in progress or set_step in progress:
        # Verify the previously installed inline patch by data flow. Assembler
        # labels and comments are deliberately not part of its identity.
        rows = [row[2] for row in semantic_rows(progress)]
        joined = "\n".join(rows)
        prefix = (
            r"if-eqz p1, (?P<complete>:[\w.$-]+)\n"
            r"iget-object (?P<outer>[vp]\d+), p0, " + re.escape(callback + "->" + captured + ":" + OUTER) + r"\n"
            r"const/16 (?P<help>[vp]\d+), 0x13\n"
            r"invoke-static \{(?P=outer), (?P=help)\}, " + re.escape(help_access) + r"\n"
            r"return-void\n(?P=complete)\n")
        if not re.match(prefix, joined):
            raise RuntimeError("Incomplete earlier face progress gate")
        initialize = (
            r"iget-object (?P<activity>[vp]\d+), (?P<outer>[vp]\d+), " + re.escape(OUTER) + r"->[^:]+:Landroid/app/Activity;\n"
            r"if-eqz (?P=activity), :[\w.$-]+\n"
            r"invoke-static \{(?P=outer)\}, " + re.escape(get_step) + r"\n"
            r"move-result (?P<step>[vp]\d+)\n"
            r"if-nez (?P=step), (?P<ready>:[\w.$-]+)\n"
            r"const/4 (?P=step), 0x1\n"
            r"invoke-static \{(?P=outer), (?P=step)\}, " + re.escape(set_step) + r"\n"
            r"(?P=ready)\n")
        one(re.finditer(initialize, joined), "earlier face initialization gate")
        start_rows = "\n".join(row[2] for row in semantic_rows(start))
        initial = (r"const/16 (?P<help>[vp]\d+), 0x13\n"
                   r"invoke-direct \{(?P<self>[vp]\d+), (?P=help)\}, " +
                   re.escape(OUTER + "->updateFaceHelpInfo(I)V") +
                   r"\niget-object [vp]\d+, (?P=self), " + re.escape(OUTER) +
                   r"->[^:]+:Lcom/android/settings/faceunlock/KeyguardSettingsFaceUnlockManager;")
        one(re.finditer(initial, start_rows), "earlier face start gate")
        if (progress.count(get_step) != 1 or progress.count(set_step) != 1 or
                progress.count(help_access) != 1 or
                start.count(OUTER + "->updateFaceHelpInfo(I)V") != 1 or old_speed != 0x40400000):
            raise RuntimeError("Incomplete earlier face patch")
        return outer_text, callback_text, "already_patched"
    if any(k in callback_text + outer_text for k in ("op13Progress(", "op13InitializeStep(", "op13StartProgress(")):
        raise RuntimeError("Face helper collision")
    if get_step in progress or set_step in progress or old_speed != 0x40000000:
        raise RuntimeError("Unrecognized partial face progress changes")
    progress, scratch = reserve_locals(progress, 1)
    if int(scratch[0][1:]) > 255:
        raise RuntimeError("Face result requires an 8-bit register")
    label = unique_label(progress, "op13_face_original")
    progress = prepend(progress, "    invoke-direct/range {p0 .. p1}, " + progress_helper +
                       "\n    move-result " + scratch[0] + "\n    if-eqz " + scratch[0] +
                       ", " + label + "\n    return-void\n    " + label)
    code = instructions(progress)
    guards = []
    for index, item in enumerate(code[:-1]):
        match = re.fullmatch(r"\s*iget-object ([vp]\d+), ([vp]\d+), " +
                             re.escape(OUTER) + r"->[^:]+:Landroid/app/Activity;", item.group())
        if match:
            branch = re.fullmatch(r"\s*if-eqz " + re.escape(match[1]) + r", (:[\w.$-]+)",
                                  code[index + 1].group())
            if branch:
                guards.append((code[index + 1].end(), match[2]))
    guard_end, outer_reg = one(guards, "face Activity null guard")
    progress = progress[:guard_end] + "\n    invoke-static/range {" + outer_reg + " .. " + outer_reg + "}, " + init_helper + progress[guard_end:]
    worker = one(re.finditer(r"(?m)^[ \t]+invoke-virtual \{([vp]\d+), ([vp]\d+)\}, "
                            r"Lcom/android/settings/faceunlock/KeyguardSettingsFaceUnlockManager;"
                            r"->runOnFaceUnlockWorkerThread\(Ljava/lang/Runnable;\)V", start),
                 "face worker launch")
    manager_loads = list(re.finditer(r"(?m)^[ \t]+iget-object " + re.escape(worker[1]) +
                                    r", ([vp]\d+), " + re.escape(OUTER) +
                                    r"->[^:]+:Lcom/android/settings/faceunlock/KeyguardSettingsFaceUnlockManager;", start[:worker.start()]))
    load = one(manager_loads[-1:], "face worker manager source")
    start = start[:load.start()] + "    invoke-direct/range {" + load[1] + " .. " + load[1] + "}, " + start_helper + "\n\n" + start[load.start():]
    callback_text = edit_method(callback_text, "onEnrollmentProgress(I)V", lambda _: progress)
    outer_text = edit_method(outer_text, "startEnrollFace()V", lambda _: start)
    outer_text = edit_method(outer_text, "initProgressView()V", lambda _: rewritten_view)
    callback_text += f"""
.method private op13Progress(I)Z
    .locals 2
    if-eqz p1, :op13_done
    iget-object v0, p0, {callback}->{captured}:{OUTER}
    const/16 v1, 0x13
    invoke-static {{v0, v1}}, {help_access}
    const/4 v0, 0x1
    return v0
    :op13_done
    const/4 v0, 0x0
    return v0
.end method

.method private static op13InitializeStep({OUTER})V
    .locals 1
    invoke-static {{p0}}, {get_step}
    move-result v0
    if-nez v0, :op13_initialized
    const/4 v0, 0x1
    invoke-static {{p0, v0}}, {set_step}
    :op13_initialized
    return-void
.end method
"""
    outer_text += f"""
.method private op13StartProgress()V
    .locals 1
    const/16 v0, 0x13
    invoke-direct {{p0, v0}}, {OUTER}->updateFaceHelpInfo(I)V
    return-void
.end method
"""
    return outer_text, callback_text, "patched"


def patch(session, report):
    session, report = Path(session), Path(report)
    outer, callback = locate(session / "decoded")
    old_outer, old_callback = outer.read_text(), callback.read_text()
    new_outer, new_callback, state = transform(old_outer, old_callback)
    if transform(new_outer, new_callback)[:2] != (new_outer, new_callback):
        raise RuntimeError("Face patch is not idempotent")
    record(session, outer, old_outer, new_outer, report)
    record(session, callback, old_callback, new_callback, report)
    report.mkdir(parents=True, exist_ok=True)
    result = {"state": state, "callback": str(callback.relative_to(session / "decoded")),
              "synthetic_class_number_fixed": False, "fixed_dex_number": False}
    (report / "face-contract.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(patch(*sys.argv[1:])))
    except (ValueError, RuntimeError, OSError) as exc:
        print("Face patch: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
