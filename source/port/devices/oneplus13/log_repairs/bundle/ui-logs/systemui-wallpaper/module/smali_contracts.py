"""Narrow current-input proofs for the UI diagnostic argument and branch flows.

Register numbers, DEX owners, labels and debug line numbers are discovered at
runtime. Unknown executable layouts fail before any target class is written.
"""
import re


BUILDER = "Ljava/lang/StringBuilder;"
LOG_D = "Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
LOG_W = "Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I"


def normalized_code(body, layout, allow_switches=False):
    _, _, locals_count, total = layout(body)
    words = total - locals_count

    def register(match):
        prefix, number = match[1], int(match[2])
        if number >= (total if prefix == "v" else words):
            raise ValueError("Register outside current physical frame")
        return "r" + str(number if prefix == "v" else locals_count + number)

    result = []
    payload = False
    for raw in body.splitlines()[1:]:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if allow_switches and line.startswith((".packed-switch", ".sparse-switch")):
            payload = True
            result.append("switch-payload")
            continue
        if payload:
            if line.startswith(".end "):
                payload = False
            else:
                result.append("switch-target " + line)
            continue
        if line.startswith("."):
            if allow_switches and line.startswith(".catch"):
                result.append("exception-flow " + line)
                continue
            if line.startswith((".catch", ".packed-switch", ".sparse-switch", ".array-data")):
                raise ValueError("Unsupported exception or payload flow")
            continue
        # Substitute only instruction operands, never quoted strings or member
        # descriptors (which may legitimately contain v0/p0 in their names).
        end = min([len(line)] + [i for token in ('"', ", L")
                                 if (i := line.find(token)) >= 0])
        line = re.sub(r"\b([vp])(\d+)\b", register, line[:end]) + line[end:]
        range_call = re.match(r"^(invoke-[\w-]+)/range \{r(\d+) \.\. r(\d+)\}(.*)$", line)
        if range_call:
            first, last = int(range_call[2]), int(range_call[3])
            if first > last or last - first > 254:
                raise ValueError("Invalid invoke range")
            line = range_call[1] + " {" + ", ".join("r" + str(i) for i in range(first, last + 1)) + "}" + range_call[4]
        line = re.sub(r"^(const-string)/jumbo ", r"\1 ", line)
        line = re.sub(r"^(const|move(?:-object)?)/(?:4|16|from16) ", r"\1 ", line)
        line = re.sub(r"\s+#.*$", "", line)
        if line != "nop":
            result.append(line)
    return result


def capture(pattern, line, context):
    match = re.fullmatch(pattern, line)
    if not match:
        raise ValueError("Unsupported " + context + ": " + line)
    return match.groups()


def same(actual, expected, context):
    if actual != expected:
        difference = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b), min(len(actual), len(expected)))
        raise ValueError(context + " instruction/data-flow contract differs at " + str(difference))


def invoke(kind, registers, member):
    return kind + " {" + ", ".join(registers) + "}, " + member


def validate_view_changed_tail(tail, receiver):
    if len(tail) < 3 or tail[-1] != "return-void":
        raise ValueError("View changed path must end with return-void")
    ones = set()
    invalidated = False
    field_store = re.compile(
        r"^iput(?:-[\w]+)? r\d+, " + re.escape(receiver)
        + r", Landroid/view/View;->[\w$]+:\[*[ZBSCIFJDL][^ ]*$"
    )
    const_load = re.compile(r"^const(?:-[\w]+)? (r\d+), (-?(?:0x[0-9a-fA-F]+|\d+))$")
    reg_move = re.compile(r"^move(?:-object)? (r\d+), (r\d+)$")
    invalidation_prefix = "invoke-virtual {" + receiver + ", "
    invalidation_suffix = "}, Landroid/view/View;->invalidateViewProperty(ZZ)V"
    for line in tail[:-1]:
        if line.startswith((":", "if-", "goto", "return", "throw")):
            raise ValueError("Unexpected control flow in View changed tail: " + line)
        m_const = const_load.fullmatch(line)
        if m_const:
            reg, imm = m_const.groups()
            if reg == receiver:
                raise ValueError("View changed tail overwrites receiver")
            if int(imm, 0) == 1:
                ones.add(reg)
            else:
                ones.discard(reg)
            continue
        m_move = reg_move.fullmatch(line)
        if m_move:
            dst, src = m_move.groups()
            if dst == receiver:
                raise ValueError("View changed tail overwrites receiver")
            if src in ones:
                ones.add(dst)
            else:
                ones.discard(dst)
            continue
        if field_store.fullmatch(line):
            continue
        if line.startswith(invalidation_prefix) and line.endswith(invalidation_suffix):
            args = line[len(invalidation_prefix):-len(invalidation_suffix)].split(", ")
            if len(args) != 2 or any(arg not in ones for arg in args):
                raise ValueError("invalidateViewProperty requires (true, true) arguments")
            invalidated = True
            continue
        raise ValueError("Unsupported instruction in View changed tail: " + line)
    if not invalidated:
        raise ValueError("View changed tail does not reach invalidateViewProperty(ZZ)V")


def validate_view_unchanged_block(block, anchor, tag, params, log, helper):
    if len(block) < 3 or block[-1] != "return-void":
        raise ValueError("View unchanged block must terminate with return-void")
    cursor = 0
    end = len(block) - 1
    after_log = None
    debug_get = "iget-boolean "
    debug_field = ", " + params[0] + ", Landroid/view/View;->mDebugViewAttributes:Z"
    if block[0].startswith(debug_get) and block[0].endswith(debug_field):
        dbg_reg = block[0][len(debug_get):-len(debug_field)]
        if dbg_reg == tag or dbg_reg in params or cursor + 1 >= end:
            raise ValueError("Invalid View debug-attribute guard register")
        tested_dbg, after_log = capture(r"if-eqz (r\d+), (:[\w.$]+)", block[1], "View debug guard")
        if tested_dbg != dbg_reg or block[end - 1] != after_log:
            raise ValueError("View debug guard does not jump to unchanged return")
        cursor = 2
        end -= 1
    if cursor >= end:
        raise ValueError("Missing View unchanged logger call")
    call_line = block[end - 1]
    formatter = block[cursor:end - 1]
    call_match = re.fullmatch(
        r"invoke-static \{(r\d+), (r\d+)\}, (" + re.escape(log) + "|" + re.escape(helper) + r")",
        call_line,
    )
    if not call_match or call_match.group(1) != tag:
        raise ValueError("View output does not use the proven tag/message")
    msg_reg = call_match.group(2)
    protected = {tag, *params}
    anchor_line = ', "' + anchor + '"'
    has_anchor = False
    string_regs = set()
    builder_regs = set()
    pending_result = None
    for line in formatter:
        if line.startswith(":"):
            raise ValueError("Unexpected label inside View unchanged formatter: " + line)
        if pending_result is not None:
            dst, = capture(r"move-result-object (r\d+)", line, "View formatter result")
            if dst in protected:
                raise ValueError("View formatter overwrites a live register")
            if pending_result == "builder":
                builder_regs.add(dst)
                string_regs.discard(dst)
            else:
                string_regs.add(dst)
                builder_regs.discard(dst)
            pending_result = None
            continue
        m_str = re.fullmatch(r'const-string (r\d+), "([^"]*)"', line)
        if m_str:
            dst = m_str.group(1)
            if dst in protected:
                raise ValueError("View formatter overwrites a live register")
            if line.endswith(anchor_line):
                has_anchor = True
            string_regs.add(dst)
            builder_regs.discard(dst)
            continue
        m_new = re.fullmatch(r"new-instance (r\d+), " + re.escape(BUILDER), line)
        if m_new:
            dst = m_new.group(1)
            if dst in protected:
                raise ValueError("View formatter overwrites a live register")
            builder_regs.add(dst)
            string_regs.discard(dst)
            continue
        m_init = re.fullmatch(
            r"invoke-direct \{(r\d+)(?:, (r\d+))?\}, "
            + re.escape(BUILDER) + r"-><init>\((Ljava/lang/String;)?\)V",
            line,
        )
        if m_init:
            b_reg, arg_reg, desc = m_init.groups()
            if b_reg not in builder_regs or bool(arg_reg) != bool(desc):
                raise ValueError("Invalid StringBuilder.<init> in View formatter")
            if arg_reg and arg_reg not in string_regs:
                raise ValueError("Unproven StringBuilder.<init> string in View formatter")
            continue
        m_append = re.fullmatch(
            r"invoke-virtual \{(r\d+), (r\d+)\}, "
            + re.escape(BUILDER) + r"->append\((?:Ljava/lang/String;|[ZBSCIFJD]|Ljava/lang/Object;)\)"
            + re.escape(BUILDER),
            line,
        )
        if m_append:
            b_reg, _ = m_append.groups()
            if b_reg not in builder_regs:
                raise ValueError("Append receiver is not a proven StringBuilder")
            pending_result = "builder"
            continue
        m_tostr = re.fullmatch(
            r"invoke-virtual \{(r\d+)\}, " + re.escape(BUILDER) + r"->toString\(\)Ljava/lang/String;",
            line,
        )
        if m_tostr:
            if m_tostr.group(1) not in builder_regs:
                raise ValueError("toString receiver is not a proven StringBuilder")
            pending_result = "string"
            continue
        raise ValueError("Unsupported instruction in View unchanged formatter: " + line)
    if pending_result is not None or not has_anchor or msg_reg not in string_regs:
        raise ValueError("View unchanged formatter does not materialize anchored message")


def validate_view_site(body, signature, anchor, log, helper, layout):
    flags, _, local_count, total = layout(body)
    if flags - {"whitelist"} != {"public"}:
        raise ValueError("Unexpected View entry flags")
    code = normalized_code(body, layout)
    if len(code) < 19:
        raise ValueError("Incomplete View setter")
    temporary, = capture(r"move-result (r\d+)", code[1], "capability result")
    tag, = capture(r'const-string (r\d+), "backgroundBlur"', code[2], "View tag")
    tested, supported = capture(r"if-nez (r\d+), (:[\w.$]+)", code[3], "capability branch")
    render_test, changed = capture(r"if-nez (r\d+), (:[\w.$]+)", code[11], "RenderNode branch")
    params = ["r" + str(i) for i in range(local_count, total)]
    if tested != temporary or render_test != temporary or temporary == tag or supported == changed or any(x in params for x in (temporary, tag)):
        raise ValueError("View capability/render/parameter registers alias")
    name = signature.split("(")[0]
    render = signature[:-1] + "Z"
    if name == "setMiGlassSdfMaxSize":
        render = render.replace("setMiGlassSdfMaxSize", "setMiGlassSDFMaxSize")
    expected_prefix = [
        invoke("invoke-static", [], "Landroid/view/ViewRootImpl;->getSupportedBionicMaterial()Z"),
        "move-result " + temporary,
        'const-string ' + tag + ', "backgroundBlur"',
        "if-nez " + temporary + ", " + supported,
        'const-string ' + temporary + ', "' + name + ' fail, not support bionic material"',
        invoke("invoke-static", [tag, temporary], log),
        "return-void",
        supported,
        "iget-object " + temporary + ", " + params[0] + ", Landroid/view/View;->mRenderNode:Landroid/graphics/RenderNode;",
        invoke("invoke-virtual", [temporary] + params[1:], "Landroid/graphics/RenderNode;->" + render),
        "move-result " + temporary,
        "if-nez " + temporary + ", " + changed,
    ]
    same(code[:len(expected_prefix)], expected_prefix, "View " + signature + " prefix")
    changed_positions = [i for i in range(len(expected_prefix), len(code)) if code[i] == changed]
    if len(changed_positions) != 1:
        raise ValueError("View changed label missing or ambiguous: " + signature)
    changed_index = changed_positions[0]
    unchanged_block = code[len(expected_prefix):changed_index]
    validate_view_unchanged_block(unchanged_block, anchor, tag, params, log, helper)
    reject_incoming(code, len(expected_prefix), changed_index - 1, unchanged_block)
    validate_view_changed_tail(code[changed_index + 1:], params[0])


def outline_contract(body, descriptor, layout):
    flags, _, local_count, total = layout(body)
    if flags != {"public", "static"}:
        raise ValueError("Unexpected formatter invocation flags")
    args = ["r" + str(i) for i in range(local_count, total)]
    if descriptor == "(Ljava/lang/StringBuilder;Ljava/lang/String;Z)V":
        builder, value, tag, kind = args[0], args[2], args[1], "Z"
    elif descriptor == "(FLjava/lang/String;Ljava/lang/StringBuilder;)V":
        builder, value, tag, kind = args[2], args[0], args[1], "F"
    elif descriptor == "(Ljava/lang/StringBuilder;ILjava/lang/String;ILjava/lang/String;)V":
        expected = [invoke("invoke-virtual", [args[0], args[i]], BUILDER + "->append(" +
                           ("I" if i in (1, 3) else "Ljava/lang/String;") + ")Ljava/lang/StringBuilder;")
                    for i in range(1, 5)] + ["return-void"]
        same(normalized_code(body, layout), expected, "Clock append-only formatter")
        return False
    else:
        raise ValueError("Unsupported terminal formatter descriptor")
    expected = [invoke("invoke-virtual", [builder, value], BUILDER + "->append(" + kind + ")Ljava/lang/StringBuilder;"),
                invoke("invoke-virtual", [builder], BUILDER + "->toString()Ljava/lang/String;"),
                "move-result-object " + args[0], invoke("invoke-static", [tag, args[0]], LOG_D), "return-void"]
    same(normalized_code(body, layout), expected, "Clock terminal formatter")
    return True


def validate_clock_site(body, name, anchor, occurrence, target, decoded, locate, method, layout):
    code = normalized_code(body, layout, allow_switches=True)
    positions = [i for i, row in enumerate(code) if row.startswith("const-string ") and row.endswith(", " + anchor)]
    start = positions[occurrence]
    # Candidate target was discovered semantically by the caller. Its first use
    # after this actual string is required to fit the complete argument slice.
    ends = [i for i in range(start + 1, len(code)) if code[i].startswith("invoke-static ") and code[i].endswith(", " + target)]
    if not ends:
        raise ValueError("Clock target absent from argument slice")
    end = ends[0]
    if name == "clockFrame":
        validate_frame_slice(code, start, end, decoded, locate, method, layout)
        return
    if start < 2:
        raise ValueError("Clock formatter has no tag/builder definitions")
    tag, receiver = capture(r"iget-object (r\d+), (r\d+), Lcom/miui/clock/allInOne/AllInOneBase;->TAG:Ljava/lang/String;", code[start - 2], "Clock tag")
    builder, = capture(r"new-instance (r\d+), Ljava/lang/StringBuilder;", code[start - 1], "Clock builder")
    string, = capture(r'const-string (r\d+), "setClockViewRect: rect="', code[start], "Clock prefix")
    if len({tag, receiver, builder, string}) != 4:
        raise ValueError("Clock diagnostic registers alias")
    # The local slice follows both successors of its nullable style lookup;
    # only the final displayType value varies. Builder and tag stay live.
    rect, = capture(r"invoke-virtual \{" + builder + r", (r\d+)\}, Ljava/lang/StringBuilder;->append\(Ljava/lang/Object;\)Ljava/lang/StringBuilder;", code[start + 2], "Clock rect")
    expected = [code[start - 2], code[start - 1], code[start],
                invoke("invoke-direct", [builder, string], BUILDER + "-><init>(Ljava/lang/String;)V"),
                invoke("invoke-virtual", [builder, rect], BUILDER + "->append(Ljava/lang/Object;)Ljava/lang/StringBuilder;")]
    if name == "clockRectState":
        nullable = code[start + 6]
        tested, label_null = capture(r"if-eqz (r\d+), (:[\w.$]+)", nullable, "Clock nullable style")
        label_join, = capture(r"goto (:[\w.$]+)", code[start + 10], "Clock style join")
        if tested != string or label_null == label_join:
            raise ValueError("Clock style branch differs")
        expected += ['const-string ' + string + ', ", type="',
                     invoke("invoke-virtual", [builder, string], BUILDER + "->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"),
                     "iget-object " + string + ", " + receiver + ", Lcom/miui/clock/allInOne/AllInOneBase;->mClockStyleInfo:Lcom/miui/clock/allInOne/AllInOneBaseInfo;",
                     "if-eqz " + string + ", " + label_null,
                     "iget " + string + ", " + string + ", Lcom/miui/clock/module/MiuiClassicClockInfoBase;->displayType:I",
                     invoke("invoke-static", [string], "Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;"), "move-result-object " + string,
                     "goto " + label_join, label_null, "const " + string + ", 0x0", label_join,
                     invoke("invoke-virtual", [builder, string], BUILDER + "->append(Ljava/lang/Object;)Ljava/lang/StringBuilder;"),
                     'const-string ' + string + ', ", notif="',
                     invoke("invoke-virtual", [builder, string], BUILDER + "->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"),
                     "iget-boolean " + string + ", " + receiver + ", Lcom/miui/clock/allInOne/AllInOneBase;->mInNotificationState:Z",
                     invoke("invoke-static", [builder, tag, string], target)]
    else:
        ratio, = capture(r"invoke-virtual \{" + builder + r", (r\d+)\}, Ljava/lang/StringBuilder;->append\(F\)Ljava/lang/StringBuilder;", code[start + 5], "Clock ratio")
        if ratio in (builder, tag, receiver, rect, string):
            raise ValueError("Clock ratio register aliases formatter inputs")
        expected += ['const-string ' + string + ', ", ratio="',
                     invoke("invoke-virtual", [builder, string], BUILDER + "->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"),
                     invoke("invoke-virtual", [builder, ratio], BUILDER + "->append(F)Ljava/lang/StringBuilder;"),
                     'const-string ' + ratio + ', ", mDoubleRow="',
                     invoke("invoke-virtual", [builder, ratio], BUILDER + "->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"),
                     "iget-boolean " + ratio + ", " + receiver + ", Lcom/miui/clock/allInOne/AllInOneBase;->mDoubleRow:Z",
                     invoke("invoke-virtual", [builder, ratio], BUILDER + "->append(Z)Ljava/lang/StringBuilder;"),
                     'const-string ' + ratio + ', " mAllInOneWeight "',
                     invoke("invoke-virtual", [builder, ratio], BUILDER + "->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"),
                     "iget " + ratio + ", " + receiver + ", Lcom/miui/clock/allInOne/AllInOneBase;->mAllInOneWeight:F",
                     invoke("invoke-static", [ratio, tag, builder], target)]
    same(code[start - 2:end + 1], expected, name + " argument provenance")
    reject_incoming(code, start - 1, end, expected)


def reject_incoming(code, start, end, expected):
    labels = {line for line in expected if line.startswith(":")}
    for index, line in enumerate(code):
        if line.startswith("exception-flow "):
            boundaries = re.findall(r":[\w.$]+", line)
            if len(boundaries) != 3 or any(label not in code for label in boundaries):
                raise ValueError("Unknown diagnostic exception boundary")
            first, last, handler = [code.index(label) for label in boundaries]
            if first <= end and last > start or start <= handler <= end:
                raise ValueError("Exception edge intersects diagnostic formatter")
        if start <= index <= end:
            continue
        # External jumps into a formatting slice can bypass its tag/prefix.
        if any(re.search(r"(?:^|, | )" + re.escape(label) + r"$", line) and line != label for label in labels):
            raise ValueError("External branch enters diagnostic formatter")


def validate_frame_slice(code, start, end, decoded, locate, method, layout):
    if start < 1:
        raise ValueError("Frame tag missing")
    tag, receiver = capture(r"iget-object (r\d+), (r\d+), Lcom/miui/clock/allInOne/AllInOneBase;->TAG:Ljava/lang/String;", code[start - 1], "Frame tag")
    builder, = capture(r'const-string (r\d+), "\[FrameDebug\] AAR dateTop="', code[start], "Frame prefix")
    suffix, = capture(r'const-string (r\d+), ", timeRect.top="', code[start + 1], "Frame suffix")
    initial, prefix_arg, suffix_arg, create_target = capture(r"invoke-static \{(r\d+), (r\d+), (r\d+)\}, (L[^;]+;->[\w$]+\(ILjava/lang/String;Ljava/lang/String;\)Ljava/lang/StringBuilder;)", code[start + 2], "Frame builder constructor")
    top, rect = capture(r"iget (r\d+), (r\d+), Landroid/graphics/Rect;->top:I", code[start + 4], "Frame rectangle top")
    date_suffix, = capture(r'const-string (r\d+), ", dateAreaH="', code[start + 5], "Frame date label")
    gap_suffix, = capture(r'const-string (r\d+), ", gapDateTime="', code[start + 6], "Frame gap label")
    b, t, ds, height, gs, append_target = capture(r"invoke-static \{(r\d+), (r\d+), (r\d+), (r\d+), (r\d+)\}, (L[^;]+;->[\w$]+\(Ljava/lang/StringBuilder;ILjava/lang/String;ILjava/lang/String;\)V)", code[start + 7], "Frame append outline")
    gap, = capture(r"invoke-virtual \{" + builder + r", (r\d+)\}, Ljava/lang/StringBuilder;->append\(I\)Ljava/lang/StringBuilder;", code[start + 8], "Frame gap")
    if (prefix_arg, suffix_arg, b, t, ds, gs) != (builder, suffix, builder, top, date_suffix, gap_suffix) or top != suffix:
        raise ValueError("Frame outline parameters no longer carry this prefix")
    if len({tag, receiver, builder, suffix, initial, rect, date_suffix, gap_suffix, height, gap}) != 10:
        raise ValueError("Frame diagnostic registers alias")
    expected = [code[start - 1], code[start], code[start + 1], code[start + 2], "move-result-object " + builder,
                code[start + 4], code[start + 5], code[start + 6], code[start + 7], code[start + 8],
                'const-string ' + suffix + ', ", dateTopToTime="',
                invoke("invoke-virtual", [builder, suffix], BUILDER + "->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"),
                "add-int/2addr " + height + ", " + gap,
                invoke("invoke-virtual", [builder, height], BUILDER + "->append(I)Ljava/lang/StringBuilder;"),
                invoke("invoke-virtual", [builder], BUILDER + "->toString()Ljava/lang/String;"), "move-result-object " + height,
                code[end]]
    args, target = capture(r"invoke-static \{([^}]+)\}, (L[^;]+;->[^ ]+)", code[end], "Frame terminal logger")
    if args.split(", ") != [tag, height]:
        raise ValueError("Frame output uses an unproven message/tag")
    same(code[start - 1:end + 1], expected, "Frame argument provenance")
    for member, creating in ((create_target, True), (append_target, False)):
        owner, signature = member.split("->")
        body = method(locate(decoded, owner).read_text(encoding="utf-8"), signature).group()
        flags, _, local_count, total = layout(body)
        if flags != {"public", "static"}:
            raise ValueError("Frame outline is not public static")
        p = ["r" + str(i) for i in range(local_count, total)]
        if creating:
            outline = normalized_code(body, layout)
            register, = capture(r"new-instance (r\d+), Ljava/lang/StringBuilder;", outline[0], "Frame outline builder")
            if register in p:
                raise ValueError("Frame outline builder aliases arguments")
            expected_outline = [outline[0], invoke("invoke-direct", [register, p[1]], BUILDER + "-><init>(Ljava/lang/String;)V"),
                                invoke("invoke-virtual", [register, p[0]], BUILDER + "->append(I)Ljava/lang/StringBuilder;"),
                                invoke("invoke-virtual", [register, p[2]], BUILDER + "->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"), "return-object " + register]
        else:
            expected_outline = [invoke("invoke-virtual", [p[0], p[i]], BUILDER + "->append(" + ("I" if i in (1, 3) else "Ljava/lang/String;") + ")Ljava/lang/StringBuilder;") for i in range(1, 5)] + ["return-void"]
        same(normalized_code(body, layout), expected_outline, "Frame pure outline")
    reject_incoming(code, start, end, expected)
