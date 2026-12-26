"""Patch native framework/app sessions; no LSPosed service or extra APK."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_smali import (class_file, edit_method, install_helpers, one, prepend, record,
                          register_layout, reserve_locals, unique_label, semantic_rows,
                          canonical_code, code_prefix, guarded_helper, methods)

HELPER = "Lcom/android/romcompat/HapticRuntime;"


def inject(body, marker, code):
    if code_prefix(body, code):
        return body
    evidence = {
        ":oplus_scale_original": "->oplusFeedbackScale()F",
        ":oplus_feedback_original": "const v0, 0x10000000",
        ":oplus_grid_original": "const/16 p1, 0xab",
    }
    if marker in body or evidence.get(marker, marker) in body:
        raise RuntimeError("Incomplete owned haptic entry: " + marker)
    used = [int(value) for value in re.findall(r"\bv(\d+)\b", code)]
    require_entry_encoding(body, max(used, default=-1) + 1)
    return prepend(body, code)


def feedback_scale_method(text):
    """Validate the owned scalar wrapper even when its name already exists."""
    owner="Lcom/android/server/vibrator/VibrationSettings;"
    fields=re.findall(r"(?m)^\.field[^\n]* mContext:Landroid/content/Context;(?: = [^\n]+)?$",text)
    one(fields,"VibrationSettings context field")
    expected=f""".method public oplusFeedbackScale()F
    .locals 1
    iget-object v0, p0, {owner}->mContext:Landroid/content/Context;
    invoke-static {{v0}}, {HELPER}->feedbackScale(Landroid/content/Context;)F
    move-result v0
    return v0
.end method"""
    found=methods(text,"oplusFeedbackScale()F")
    if found:
        body=one(found,"feedback scale wrapper").group()
        if body.splitlines()[0]!=expected.splitlines()[0] or canonical_code(body)!=canonical_code(expected) or register_layout(body)["total"]!=register_layout(expected)["total"]:
            raise RuntimeError("Owned feedback scale method changed")
        return text
    if "oplusFeedbackScale" in text:raise RuntimeError("Partial feedback scale wrapper")
    return text+"\n"+expected+"\n"


def patch_services(session, payload, report):
    session, report = Path(session), Path(report)
    decoded = session / "decoded"
    settings = class_file(decoded, "com/android/server/vibrator/VibrationSettings.smali")
    before = settings.read_text()
    owner = "Lcom/android/server/vibrator/VibrationSettings;"
    after=feedback_scale_method(before)
    planned=[(settings,before,after)]
    scaler = class_file(decoded, "com/android/server/vibrator/VibrationScaler.smali")
    before = scaler.read_text()
    code = f"""    and-int/lit8 v0, p1, 0xf
    const/4 v1, 0x2
    if-ne v0, v1, :oplus_scale_original
    iget-object v0, p0, Lcom/android/server/vibrator/VibrationScaler;->mVibrationSettings:{owner}
    invoke-virtual {{v0}}, {owner}->oplusFeedbackScale()F
    move-result v0
    return v0
    :oplus_scale_original"""
    after = edit_method(before, "getScaleFactor(IZ)F",
                        lambda body: inject(body, ":oplus_scale_original", code))
    planned.append((scaler,before,after))

    # View.performHapticFeedback may reach system_server directly instead of
    # Xiaomi's client helper. These IDs come from this ROM's ID_TO_KEY table,
    # then config/haptics.props; the upstream demo's constants differ by one.
    provider = class_file(decoded, "com/android/server/vibrator/HapticFeedbackVibrationProvider.smali")
    before = provider.read_text()
    pairs = [(3,2),(5,2),(5,2),(9,2),(8,2),(5,2),(5,1),(0,1),
             (6,2),(6,1),(2,2),(7,0),(2,0),(7,2),(4,0),(0,2),
             (1,2),(2,2),(3,2),(4,2),(5,2),(6,2),(7,2),(8,2),(9,2)]
    code = """    const v0, 0x10000000
    sub-int v0, p1, v0
    if-ltz v0, :oplus_feedback_original
    const/16 v1, 0x19
    if-ge v0, v1, :oplus_feedback_original
    packed-switch v0, :oplus_feedback_table
    goto :oplus_feedback_original
"""
    for i, (effect, strength) in enumerate(pairs):
        code += f"""    :oplus_feedback_{i}
    const/16 v0, {hex(effect)}
    const/4 v1, {hex(strength)}
    goto :oplus_feedback_build
"""
    code += """    :oplus_feedback_build
    const/4 v2, 0x1
    invoke-static {v0, v2}, Landroid/os/VibrationEffect;->get(IZ)Landroid/os/VibrationEffect;
    move-result-object v0
    invoke-virtual {v0, v1}, Landroid/os/VibrationEffect;->applyEffectStrength(I)Landroid/os/VibrationEffect;
    move-result-object v0
    return-object v0
    nop
    :oplus_feedback_table
    .packed-switch 0x0
""" + "".join(f"        :oplus_feedback_{i}"+chr(10) for i in range(len(pairs))) + """    .end packed-switch
    :oplus_feedback_original"""
    after = edit_method(before, "getVibrationForHapticFeedback(I)Landroid/os/VibrationEffect;",
                        lambda body: inject(body, ":oplus_feedback_original", code))
    planned.append((provider,before,after))
    for path,before,after in planned:record(session,path,before,after,report)
    install_helpers(session, scaler, payload, report)



AUTH_MARKER = "# romcompat-auth-haptic-v2"
META = r"(?:[ \t]*\n|[ \t]*\.line[^\n]*\n|[ \t]*#[^\n]*\n)*"


def authenticated(body):
    call = HELPER + "->fingerprintAuthenticated(Ljava/lang/Object;I)V"
    range_call = re.search(r"invoke-static/range \{[^}]+\}, " + re.escape(call), body)
    if range_call:
        rows = [row for row in semantic_rows(body) if not row[2].startswith((':', '.'))]
        index, current = one(((i, row) for i, row in enumerate(rows) if row[2].endswith(", " + call)),
                             "owned authentication haptic")
        arguments = re.fullmatch(r"invoke-static/range \{([vp]\d+) \.\. ([vp]\d+)\}, " + re.escape(call), current[2])
        if not arguments or index < 3:
            raise RuntimeError("Incomplete owned authentication haptic")
        load = re.fullmatch(r"move-object/16 ([vp]\d+), ([vp]\d+)", rows[index-2][2])
        if (not load or load[1] != arguments[1] or
                rows[index-1][2] != "const/16 " + arguments[2] + ", 0x67" or
                int(arguments[2][1:]) != int(arguments[1][1:]) + 1 or
                rows[index-3][2] != "monitor-exit " + load[2]):
            raise RuntimeError("Authentication arguments or monitor exit changed")
        for register, expected in ((arguments[1], 2), (arguments[2], 2)):
            uses = sum(len(re.findall(r"(?<![\w/;])" + re.escape(register) + r"(?!\w)", row[2])) for row in rows)
            if uses != expected:
                raise RuntimeError("Authentication scratch overlaps existing code")
        return body
    if call in body:
        pattern = (
            r"(?m)^[ \t]*const/16 (?P<event>[vp]\d+), 0x67\n" + META +
            r"[ \t]*invoke-static \{(?P<self>[vp]\d+), (?P=event)\}, " +
            re.escape(call) + r"[ \t]*\n"
        )
        old = one(re.finditer(pattern, body), "legacy authentication haptic")
        body = body[:old.start()] + body[old.end():]
    body, registers = reserve_locals(body, 2)
    if int(registers[-1][1:]) > 255:
        raise RuntimeError("Authentication haptic exceeds 8-bit scratch encoding")
    store = one(re.finditer(
        r"(?m)^[ \t]*iput [vp]\d+, (?P<self>[vp]\d+), Lcom/miui/keyguard/biometrics/fod/MiuiGxzwManager;->mGxzwUnlockMode:I[ \t]*$",
        body), "successful unlock mode")
    exits = list(re.finditer(r"(?m)^[ \t]*monitor-exit " + re.escape(store["self"]) + r"[ \t]*$", body[store.end():]))
    if not exits:
        raise RuntimeError("Authentication store has no matching monitor exit")
    exit_match = exits[0]
    middle = body[store.end():store.end() + exit_match.start()]
    if re.search(r"(?m)^\s*(?:goto|if-|return|throw|monitor-enter)\b", middle):
        raise RuntimeError("Authentication monitor control flow changed")
    enter = body.rfind("monitor-enter " + store["self"], 0, store.start())
    if enter < 0:
        raise RuntimeError("Authentication store is not inside its instance monitor")
    pos = store.end() + exit_match.end()
    code = f"""
    {AUTH_MARKER}
    move-object/16 {registers[0]}, {store["self"]}
    const/16 {registers[1]}, 0x67
    invoke-static/range {{{registers[0]} .. {registers[1]}}}, {call}
"""
    return body[:pos] + code + body[pos:]



def require_entry_encoding(body, local_words):
    """Legacy low-register snippets must fit this method before they are emitted."""
    layout = register_layout(body)
    if layout["locals"] < local_words or layout["total"] > 16:
        raise RuntimeError("Haptic entry requires low scratch and encodable parameter registers")
    # v0.. are dead at entry only when there is no earlier shadow prologue.
    if "# romcompat-register-shadow-start" in body:
        raise RuntimeError("Haptic low-register entry overlaps an existing allocation")
    return body


def patch_scene_body(body):
    call = HELPER + "->scene(Ljava/lang/Object;IILjava/lang/String;Landroid/os/Handler;)Z"
    marker = "# romcompat-haptic-scene-v2"
    range_call = re.search(r"invoke-static/range \{[^}]+\}, " + re.escape(call), body)
    if range_call:
        gate, result = guarded_helper(body, call, "if-eqz")
        arguments = one(re.findall(r"invoke-static/range \{(v\d+) \.\. (v\d+)\}, " + re.escape(call), gate[2]),
                        "scene range arguments")
        begin, end = (int(value[1:]) for value in arguments)
        if end - begin != 4 or result != arguments[0]:
            raise RuntimeError("Scene argument range changed")
        # Follow only dominating moves from actual parameters through the
        # allocator's shadow and contiguous helper argument staging.
        origins = {"p" + str(i): i for i in range(6)}
        for _, _, row in semantic_rows(body[:gate[0]]):
            move = re.fullmatch(r"move(?:-object)?(?:/from16|/16)? ([vp]\d+), ([vp]\d+)", row)
            if not move or move[2] not in origins:
                raise RuntimeError("Scene entry no longer contains only parameter copies")
            origins[move[1]] = origins[move[2]]
        if [origins.get("v" + str(i)) for i in range(begin, end + 1)] != [0, 1, 2, 3, 5]:
            raise RuntimeError("Scene argument data flow changed")
        return body
    if call in body:
        legacy = (
            r"(?m)^[ \t]*invoke-static \{p0, p1, p2, p3, p5\}, " + re.escape(call) + r"\n" + META +
            r"[ \t]*move-result (?P<result>[vp]\d+)\n" + META +
            r"[ \t]*if-eqz (?P=result), (?P<label>:[\w$]+)\n" + META +
            r"[ \t]*return-void\n" + META + r"[ \t]*(?P=label)[ \t]*\n"
        )
        found = one(re.finditer(legacy, body), "legacy haptic scene entry")
        if len(re.findall(re.escape(found["label"]) + r"(?![\w$])", body)) != 2:
            raise RuntimeError("Legacy haptic scene continuation has external callers")
        body = body[:found.start()] + body[found.end():]
    layout = register_layout(body)
    if layout["parameter_types"] != ["L", "I", "I", "L", "I", "L"]:
        raise RuntimeError("Haptic scene signature changed")
    body, regs = reserve_locals(body, 5)
    if int(regs[-1][1:]) > 255:
        raise RuntimeError("Haptic scene scratch exceeds 8-bit result encoding")
    original = ["v" + str(layout["locals"] + value) for value in (0, 1, 2, 3, 5)]
    continuation = unique_label(body, "oplus_scene_original")
    lines = [marker]
    for dest, src, kind in zip(regs, original, ("object", "int", "int", "object", "object")):
        lines.append(("move-object/16" if kind == "object" else "move/16") + " " + dest + ", " + src)
    lines.extend([
        f"invoke-static/range {{{regs[0]} .. {regs[-1]}}}, {call}",
        "move-result " + regs[0],
        "if-eqz " + regs[0] + ", " + continuation,
        "return-void", continuation,
    ])
    return prepend(body, "\n".join("    " + line for line in lines))


def patch_systemui(session, payload, report):
    session, report = Path(session), Path(report)
    decoded = session / "decoded"
    controller = class_file(decoded, "com/miui/systemui/functions/HapticFeedBackImpl.smali")
    before = controller.read_text()
    after = edit_method(before, "extExtHapticFeedback(IILjava/lang/String;ILandroid/os/Handler;)V",
                        patch_scene_body)
    record(session, controller, before, after, report)
    manager = class_file(decoded, "com/miui/keyguard/biometrics/fod/MiuiGxzwManager.smali")
    before = manager.read_text()
    after = edit_method(before, "dealCallback(I)V", authenticated)
    record(session, manager, before, after, report)
    install_helpers(session, controller, payload, report)


def register_independent(body):
    """Normalize local spelling; incoming pN and absolute parameter aliases agree."""
    layout=register_layout(body);aliases={}
    def remap(match):
        token=match[1];number=int(token[1:])
        if token[0]=='p':return token
        if number>=layout['locals']:return 'p'+str(number-layout['locals'])
        return aliases.setdefault(token,'r'+str(len(aliases)))
    result=[]
    for row in canonical_code(body):
        pieces=re.split(r'("(?:\\.|[^"\\])*")',row)
        for i in range(0,len(pieces),2):
            pieces[i]=re.sub(r'(?<![\w$/>:;])([vp]\d+)(?![\w$/:;])',remap,pieces[i])
        result.append(''.join(pieces))
    return result

# Reviewed source semantics are a precondition only, never a replacement payload.
STOCK_MAIN_VIDEO = """.method public playExtPatternById(I)V
    .registers 7

    .line 395
    const-string v0, "HapticDemoVideoPreferen"

    const-string v1, "Not support linearMotor! id:"

    const-string v2, "Not support this rtp:$rtpEffectId! id:"

    const-string v3, "performExtHapticFeedback id:"

    :try_start_8
    invoke-static {}, Lmiui/util/HapticFeedbackUtil;->isSupportLinearMotorVibrate()Z

    move-result v4

    if-eqz v4, :cond_61

    .line 397
    iget-object v1, p0, Lcom/android/settings/haptic/HapticDemoVideoPreference;->mHapticCompat:Lmiui/util/HapticFeedbackUtil;

    invoke-virtual {v1, p1}, Lmiui/util/HapticFeedbackUtil;->isSupportExtHapticFeedback(I)Z

    move-result v1

    if-eqz v1, :cond_51

    .line 398
    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1, v3}, Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V

    invoke-virtual {v1, p1}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    invoke-static {v0, v1}, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I

    .line 399
    iget-object v1, p0, Lcom/android/settings/haptic/HapticDemoVideoPreference;->mHapticCompat:Lmiui/util/HapticFeedbackUtil;

    const/4 v2, 0x4

    const/4 v3, 0x1

    invoke-virtual {v1, v2, p1, v3}, Lmiui/util/HapticFeedbackUtil;->performExtHapticFeedback(IIZ)Z

    .line 400
    invoke-static {}, Lcom/android/settings/utils/SettingsFeatures;->isNoveltyHaptic()Z

    move-result v1

    if-eqz v1, :cond_3d

    .line 401
    invoke-virtual {p0}, Landroidx/preference/Preference;->getContext()Landroid/content/Context;

    move-result-object v1

    invoke-static {v1}, Lcom/android/settings/sound/HapticMiddleEnabledSeekBarPreference;->getHapticLevel(Landroid/content/Context;)F

    move-result v1

    goto :goto_45

    :catch_3b
    move-exception p0

    goto :goto_71

    .line 402
    :cond_3d
    invoke-virtual {p0}, Landroidx/preference/Preference;->getContext()Landroid/content/Context;

    move-result-object v1

    invoke-static {v1}, Lcom/android/settings/sound/HapticSeekBarPreference;->getHapticLevel(Landroid/content/Context;)F

    move-result v1

    .line 403
    :goto_45
    invoke-virtual {p0}, Landroidx/preference/Preference;->getContext()Landroid/content/Context;

    move-result-object p0

    invoke-static {p0}, Lcom/android/settings/sound/VibratorFeatureUtil;->getInstance(Landroid/content/Context;)Lcom/android/settings/sound/VibratorFeatureUtil;

    move-result-object p0

    invoke-virtual {p0, v1}, Lcom/android/settings/sound/VibratorFeatureUtil;->setAmplitude(F)V

    return-void

    .line 406
    :cond_51
    new-instance p0, Ljava/lang/StringBuilder;

    invoke-direct {p0, v2}, Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V

    invoke-virtual {p0, p1}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;

    invoke-virtual {p0}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object p0

    invoke-static {v0, p0}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;)I

    return-void

    .line 409
    :cond_61
    new-instance p0, Ljava/lang/StringBuilder;

    invoke-direct {p0, v1}, Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V

    invoke-virtual {p0, p1}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;

    invoke-virtual {p0}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object p0

    invoke-static {v0, p0}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;)I
    :try_end_70
    .catch Ljava/lang/Exception; {:try_start_8 .. :try_end_70} :catch_3b

    return-void

    .line 412
    :goto_71
    invoke-virtual {p0}, Ljava/lang/Exception;->printStackTrace()V

    .line 413
    new-instance v1, Ljava/lang/StringBuilder;

    const-string v2, "Not support this id:"

    invoke-direct {v1, v2}, Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V

    invoke-virtual {v1, p1}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;

    const-string p1, " exception:"

    invoke-virtual {v1, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    invoke-virtual {p0}, Ljava/lang/Exception;->getMessage()Ljava/lang/String;

    move-result-object p0

    invoke-virtual {v1, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object p0

    invoke-static {v0, p0}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I

    return-void
.end method
"""

def main_video(body):
    expected=f""".method public playExtPatternById(I)V
    .locals 2
    invoke-virtual {{p0}}, Landroidx/preference/Preference;->getContext()Landroid/content/Context;
    move-result-object v0
    const/4 v1, 0x1
    invoke-static {{v0, p1, v1}}, {HELPER}->play(Landroid/content/Context;II)V
    return-void
.end method"""
    if body.splitlines()[0]!=expected.splitlines()[0]:
        raise RuntimeError("Haptic demo method access/signature changed")
    if canonical_code(body)==canonical_code(expected):
        if register_layout(body)["total"]!=register_layout(expected)["total"]:raise RuntimeError("Owned demo register frame changed")
        return body
    if "HapticRuntime;->play" in body:raise RuntimeError("Owned haptic demo is incomplete or changed")
    if register_independent(body)!=register_independent(STOCK_MAIN_VIDEO):
        raise RuntimeError("Unknown haptic demo decision flow; refusing method replacement")
    return expected


def patch_settings(session, payload, report):
    session, report = Path(session), Path(report)
    decoded = session / "decoded"
    grid = class_file(decoded, "com/android/settings/haptic/widget/HapticGridView.smali")
    before = grid.read_text()
    code = """    const/4 v0, 0x1
    if-ne p1, v0, :oplus_grid_original
    const/16 p1, 0xab
    :oplus_grid_original"""
    after = edit_method(before, "playExtPatternById(I)V",
                        lambda body: inject(body, ":oplus_grid_original", code))
    grid_plan=(grid,before,after)
    demo = class_file(decoded, "com/android/settings/haptic/HapticDemoVideoPreference.smali")
    before = demo.read_text()
    after = edit_method(before, "playExtPatternById(I)V", main_video)
    record(session,*grid_plan,report)
    record(session, demo, before, after, report)
    install_helpers(session, demo, payload, report)


def service_instance(body):
    """Resolve the two live service choices and their actual Binder lookup."""
    legacy='"android.hardware.vibrator.IVibrator/vibratorfeature"'
    actual='"android.hardware.vibrator.IVibrator/default"'
    rows=semantic_rows(body)
    wait="Landroid/os/ServiceManager;->waitForService(Ljava/lang/String;)Landroid/os/IBinder;"
    i,lookup=one([(i,row) for i,row in enumerate(rows) if row[2].startswith('invoke-') and row[2].endswith(', '+wait)],'Vibrator HAL lookup')
    match=re.fullmatch(r'invoke-static(?:/range)? \{([vp]\d+)(?: \.\. \1)?\}, '+re.escape(wait),lookup[2])
    if not match:raise RuntimeError('Vibrator HAL lookup operands changed')
    service=match[1]
    choices=[(j,row) for j,row in enumerate(rows[:i]) if re.fullmatch(r'const-string(?:/jumbo)? '+re.escape(service)+r', '+r'"android\.hardware\.vibrator\.IVibrator/(?:default|vibratorfeature)"',row[2])]
    first,second=one([choices] if len(choices)==2 else [],'Vibrator HAL service choice pair')
    j=first[0];k=second[0]
    if j<3 or k!=j+3 or not re.fullmatch(r'if-lt [vp]\d+, [vp]\d+, (:[\w.$-]+)',rows[j-1][2]):
        raise RuntimeError('Vibrator HAL API selection branch changed')
    jump=re.fullmatch(r'goto(?:/16|/32)? (:[\w.$-]+)',rows[j+1][2])
    branch=rows[j-1][2].split(', ')[-1]
    if not jump or rows[j+2][2]!=branch or rows[k+1][2]!=jump[1]:raise RuntimeError('Vibrator HAL choice merge changed')
    load=re.fullmatch(r'iget ([vp]\d+), p0, Lcom/android/server/vibrator/VibratorManagerServiceImpl;->mVendorApiLevel:I',rows[j-3][2])
    threshold=re.fullmatch(r'const(?:/4|/16|/high16)? ([vp]\d+), (?:-?0x[0-9a-f]+|\d+)',rows[j-2][2])
    if not load or not threshold or rows[j-1][2].split(', ')[:2]!=['if-lt '+load[1],threshold[1]]:
        raise RuntimeError('Vibrator HAL API branch inputs changed')
    for _,_,row in rows[k+2:i]:
        if re.match(r'(?:move(?:-object|-result-object)?(?:/\w+)?|const(?:-string)?(?:/\w+)?|iget(?:-object|-boolean)?|sget(?:-object|-boolean)?|new-instance|check-cast) '+re.escape(service)+r'(?:,|$)',row):
            raise RuntimeError('Selected vibrator HAL name overwritten before lookup')
    service_literals=[row for row in rows if legacy in row[2] or actual in row[2]]
    if len(service_literals)!=2:raise RuntimeError('Additional vibrator HAL name source requires review')
    values=[row[2].split(', ',1)[1] for _,row in choices]
    if values not in ([legacy,actual],[actual,legacy],[actual,actual]):raise RuntimeError('Unexpected vibrator HAL instance choices')
    following=[row[2] for row in rows[i+1:i+5]]
    if len(following)!=4 or not following[0].startswith('move-result-object '):raise RuntimeError('Vibrator Binder lookup result missing')
    binder=following[0].split()[-1]
    convert='invoke-static {'+binder+'}, Landroid/hardware/vibrator/IVibrator$Stub;->asInterface(Landroid/os/IBinder;)Landroid/hardware/vibrator/IVibrator;'
    if following[1]!=convert or not following[2].startswith('move-result-object ') or not following[3].startswith('iput-object '+following[2].split()[-1]+', p0, Lcom/android/server/vibrator/VibratorManagerServiceImpl;->mHal:'):
        raise RuntimeError('Vibrator HAL Binder-to-interface result flow changed')
    return body.replace(legacy,actual).replace('waiting for vibratorfeature hal','waiting for default vibrator hal')


def patch_miui_services(session, payload, report):
    """Use the real Oplus VINTF default instance, independent of vendor API age."""
    session, report = Path(session), Path(report)
    owner = class_file(session / "decoded", "com/android/server/vibrator/VibratorManagerServiceImpl.smali")
    before = owner.read_text()
    after = edit_method(before, "getHal()Landroid/hardware/vibrator/IVibrator;", service_instance)
    record(session, owner, before, after, report)


def patch_miui_framework(session, report):
    """Restore Notes all-done semantics before Binder loses caller thread data."""
    session, report = Path(session), Path(report)
    decoded = session / "decoded"
    path = class_file(decoded, "miui/util/HapticFeedbackUtil.smali")
    before = path.read_text()
    owner = "Lmiui/util/HapticFeedbackUtil;"
    if not re.search(r"(?m)^\.class[^\n]* " + re.escape(owner) + r"$", before):
        raise RuntimeError("HapticFeedbackUtil owner contract changed")
    context_field = one(re.findall(
        r"(?m)^\.field[^\n]* ([^ :]+):Landroid/content/Context;$", before),
        "HapticFeedbackUtil context field")
    context = owner + "->" + context_field + ":Landroid/content/Context;"
    if not re.search(r"iput-object [vp]\d+, p0, " + re.escape(context), before):
        raise RuntimeError("HapticFeedbackUtil context initialization missing")
    marker = ":oplus_notes_completion_original"
    code = f"""    const/16 v0, 0xce
    if-ne p1, v0, {marker}
    iget-object v0, p0, {context}
    if-eqz v0, {marker}
    invoke-virtual {{v0}}, Landroid/content/Context;->getPackageName()Ljava/lang/String;
    move-result-object v0
    const-string v1, "com.miui.notes"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, {marker}
    invoke-static {{}}, Ljava/lang/Thread;->currentThread()Ljava/lang/Thread;
    move-result-object v0
    invoke-virtual {{v0}}, Ljava/lang/Thread;->getName()Ljava/lang/String;
    move-result-object v0
    const-string v1, "todoAniWorker"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, {marker}
    const/16 p1, 0xcd
    {marker}"""

    def notes_completion(body):
        # The one-argument client entry retains its enable switch and delegates
        # to the original (effect, enabled) overload after the narrow remap.
        for call in [
            f"invoke-direct {{p0}}, {owner}->isHapticsDisable()Z",
            f"invoke-virtual {{p0, p1, v0}}, {owner}->performExtHapticFeedback(IZ)Z",
        ]:
            if body.count(call) != 1:
                raise RuntimeError("HapticFeedbackUtil delegation contract changed")
        if code_prefix(body, code):
            return body
        if marker in body or '"todoAniWorker"' in body:
            raise RuntimeError("Notes completion patch is incomplete or changed")
        declaration = one(re.finditer(
            r"(?m)^    \.(locals|registers) (\d+)[^\n]*$", body),
            "HapticFeedbackUtil register declaration")
        old_count = int(declaration[2])
        locals_count = old_count if declaration[1] == "locals" else old_count - 2
        if locals_count < 0:
            raise RuntimeError("Invalid HapticFeedbackUtil register count")
        # Growing locals is safe only when parameters use p-register names.
        if any(int(x) >= locals_count for x in re.findall(r"\bv(\d+)\b", body)):
            raise RuntimeError("HapticFeedbackUtil uses absolute parameter registers")
        if locals_count < 2:
            new_count = old_count + 2 - locals_count
            body = body[:declaration.start(2)] + str(new_count) + body[declaration.end(2):]
        return prepend(body, code)

    after = edit_method(before, "performExtHapticFeedback(I)Z", notes_completion)
    record(session, path, before, after, report)
