"""Narrow logging transform for current SLA code; acquisition is never skipped."""
from pathlib import Path
import re

CLASS = "Lcom/xiaomi/NetworkBoost/slaservice/SlaHalClient;"
HIDL = "Lvendor/qti/sla/service/V1_0/ISlaService;"
LOGGER_NAME = "op13LogSlaLookupFailure(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)V"
RESET_NAME = "op13ResetSlaLookupLog()V"
KEY = "mOp13SlaLookupLogKey:[Ljava/lang/StackTraceElement;"
FULL = "mOp13SlaLookupLogFull:J"
SEEN = "mOp13SlaLookupLogSeen:J"
FIELDS = "".join(".field private " + field + "\n" for field in (KEY, FULL, SEEN))
ERROR = "Landroid/util/Slog;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I"
REPEAT_MESSAGE = "ensureSlaHalLocked: failed (identical lookup failure; full stack every 30s)"
RESET = f""".method private {RESET_NAME}
    .locals 1
    monitor-enter p0
    :op13_reset_try
    const/4 v0, 0x0
    iput-object v0, p0, {CLASS}->{KEY}
    :op13_reset_try_end
    .catchall {{:op13_reset_try .. :op13_reset_try_end}} :op13_reset_catchall
    monitor-exit p0
    return-void
    :op13_reset_catchall
    move-exception v0
    monitor-exit p0
    throw v0
.end method
"""


def frame_check(index, cls, method, native=False):
    code = f"""    const/4 v1, {index:#x}
    aget-object v0, v7, v1
"""
    code += f"""    invoke-virtual {{v0}}, Ljava/lang/StackTraceElement;->isNativeMethod()Z
    move-result v1
    {'if-eqz' if native else 'if-nez'} v1, :op13_log_reset_full
    const/4 v1, {index:#x}
    aget-object v0, v7, v1
"""
    code += f"""    invoke-virtual {{v0}}, Ljava/lang/StackTraceElement;->getClassName()Ljava/lang/String;
    move-result-object v0
    const-string v1, "{cls}"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :op13_log_reset_full
    const/4 v1, {index:#x}
    aget-object v0, v7, v1
    invoke-virtual {{v0}}, Ljava/lang/StackTraceElement;->getMethodName()Ljava/lang/String;
    move-result-object v0
    const-string v1, "{method}"
    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :op13_log_reset_full
"""
    return code


LOGGER = f""".method private {LOGGER_NAME}
    .locals 8
    monitor-enter p0
    :op13_monitor_try
    :op13_log_try
    invoke-virtual {{p3}}, Ljava/lang/Object;->getClass()Ljava/lang/Class;
    move-result-object v0
    const-class v1, Ljava/util/NoSuchElementException;
    if-ne v0, v1, :op13_log_reset_full
    invoke-virtual {{p3}}, Ljava/lang/Throwable;->getMessage()Ljava/lang/String;
    move-result-object v0
    if-nez v0, :op13_log_reset_full
    invoke-virtual {{p3}}, Ljava/lang/Throwable;->getCause()Ljava/lang/Throwable;
    move-result-object v0
    if-nez v0, :op13_log_reset_full
    invoke-virtual {{p3}}, Ljava/lang/Throwable;->getSuppressed()[Ljava/lang/Throwable;
    move-result-object v0
    array-length v0, v0
    if-nez v0, :op13_log_reset_full
    invoke-virtual {{p3}}, Ljava/lang/Throwable;->getStackTrace()[Ljava/lang/StackTraceElement;
    move-result-object v7
    array-length v0, v7
    const/4 v1, 0x5
    if-lt v0, v1, :op13_log_reset_full
""" + "".join(frame_check(i, cls, method, i == 0) for i, (cls, method) in enumerate((
    ("android.os.HwBinder", "getService"), ("android.os.HwBinder", "getService"),
    ("vendor.qti.sla.service.V1_0.ISlaService", "getService"),
    ("vendor.qti.sla.service.V1_0.ISlaService", "getService"),
    ("com.xiaomi.NetworkBoost.slaservice.SlaHalClient", "ensureSlaHalLocked")))) + f"""
    invoke-virtual {{v7}}, [Ljava/lang/StackTraceElement;->clone()Ljava/lang/Object;
    move-result-object v2
    check-cast v2, [Ljava/lang/StackTraceElement;
    invoke-static {{}}, Landroid/os/SystemClock;->elapsedRealtime()J
    move-result-wide v3
    iget-object v0, p0, {CLASS}->{KEY}
    invoke-static {{v2, v0}}, Ljava/util/Arrays;->equals([Ljava/lang/Object;[Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :op13_log_new_full
    iget-wide v5, p0, {CLASS}->{SEEN}
    sub-long v5, v3, v5
    const-wide/16 v0, 0x0
    cmp-long v0, v5, v0
    if-ltz v0, :op13_log_new_full
    const-wide/16 v0, 0x1388
    cmp-long v0, v5, v0
    if-gtz v0, :op13_log_new_full
    iget-wide v5, p0, {CLASS}->{FULL}
    sub-long v5, v3, v5
    const-wide/16 v0, 0x7530
    cmp-long v0, v5, v0
    if-gez v0, :op13_log_new_full
    iput-wide v3, p0, {CLASS}->{SEEN}
    const-string v0, "{REPEAT_MESSAGE}"
    invoke-static {{p1, v0}}, Landroid/util/Slog;->e(Ljava/lang/String;Ljava/lang/String;)I
    goto :op13_monitor_exit
    :op13_log_reset_full
    const/4 v0, 0x0
    iput-object v0, p0, {CLASS}->{KEY}
    goto :op13_log_full
    :op13_log_new_full
    iput-object v2, p0, {CLASS}->{KEY}
    iput-wide v3, p0, {CLASS}->{FULL}
    iput-wide v3, p0, {CLASS}->{SEEN}
    :op13_log_try_end
    .catch Ljava/lang/Exception; {{:op13_log_try .. :op13_log_try_end}} :op13_log_catch
    :op13_log_full
    invoke-static {{p1, p2, p3}}, {ERROR}
    goto :op13_monitor_exit
    :op13_log_catch
    move-exception v0
    const/4 v0, 0x0
    iput-object v0, p0, {CLASS}->{KEY}
    goto :op13_log_full
    :op13_monitor_try_end
    .catchall {{:op13_monitor_try .. :op13_monitor_try_end}} :op13_monitor_catchall
    :op13_monitor_exit
    monitor-exit p0
    return-void
    :op13_monitor_catchall
    move-exception v0
    monitor-exit p0
    throw v0
.end method
"""


def install(api):
    """Reuse existing parser/session primitives without retaining old runtime guard."""
    global codec
    codec = api


def validate_tag_flow(rows, labels, catches, error_index, tag):
    """Prove the known tag reaches the error call on every executable path."""
    literal = f'const-string {tag}, "SLM-SRV-SlaHalClient"'
    uses_only = ("invoke-", "if-", "goto", "return", "throw", "monitor-",
                 "iput", "sput", "aput", "nop")
    definitions = []
    for index, row in enumerate(rows):
        op = row.split()[0]
        dst = re.match(r"\S+ ([vp]\d+)(?:,|$)", row)
        if dst and dst[1] == tag and not op.startswith(uses_only):
            if row != literal:
                raise ValueError("SLA catch tag register reassigned")
            definitions.append(index)
    if len(definitions) != 1:
        raise ValueError("expected one known SLA catch tag definition")
    reached = [set() for _ in rows]
    pending = [(0, False)]
    while pending:
        index, defined = pending.pop()
        if index < 0 or index >= len(rows):
            raise ValueError("unknown SLA tag control flow")
        if defined in reached[index]:
            continue
        reached[index].add(defined)
        row = rows[index]
        after = True if index == definitions[0] else defined
        if row.startswith("goto "):
            successors = [labels.get(row.split()[1], -1)]
        elif row.startswith("if-"):
            successors = [index + 1, labels.get(row.rsplit(", ", 1)[1], -1)]
        elif row.startswith(("return", "throw ")):
            successors = []
        elif "switch" in row:
            raise ValueError("unsupported SLA tag switch control flow")
        else:
            successors = [index + 1]
        pending.extend((target, after) for target in successors)
        # Conservatively consider each protected instruction as throwing.
        for _, start, end, handler in catches:
            if labels[start] <= index < labels[end]:
                pending.append((labels[handler], defined))
    if reached[error_index] != {True}:
        raise ValueError("known SLA catch tag does not reach every error path")


def locate_error(method):
    instructions, labels, catches, count = codec.method_code(method)
    codec.locate(method)
    rows = [item.text for item in instructions]
    handlers = [labels[handler] for kind, start, end, handler in catches
                if kind == "Ljava/lang/Exception;" and
                any(codec.CALL == row for row in rows[labels[start]:labels[end]])]
    if len(handlers) != 1:
        raise ValueError("expected one acquisition Exception handler")
    handler = handlers[0]
    caught = re.fullmatch(r"move-exception (v\d+)", rows[handler])
    message = re.fullmatch(r'const-string (v\d+), "ensureSlaHalLocked: failed"', rows[handler + 1])
    if not caught or not message:
        raise ValueError("original caught exception/message flow changed")
    error = re.fullmatch(r"invoke-static \{(v\d+), " + message[1] + ", " + caught[1] + r"\}, " + re.escape(ERROR), rows[handler + 2])
    if not error or (handler + 3 < len(rows) and rows[handler + 3].startswith("move-result")):
        raise ValueError("original error log/result flow changed")
    validate_tag_flow(rows, labels, catches, handler + 2, error[1])
    # Parameter aliases would change meaning when adding scratch locals.
    if any(int(reg[1:]) >= count for row in rows for part in re.split(r'("(?:[^"\\]|\\.)*")', row)[::2]
           for reg in re.findall(r"\bv\d+\b", part)):
        raise ValueError("unsupported local-register parameter aliases")
    return instructions, handler + 2, (error[1], message[1], caught[1]), count


def restore_logging(method):
    instructions, labels, catches, count = codec.method_code(method)
    reset = f"invoke-direct {{p0}}, {CLASS}->{RESET_NAME}"
    edits, calls = [], []
    for index, item in enumerate(instructions):
        if item.text == reset:
            edits.append((item.start, item.end, ""))
        elif item.text.endswith(CLASS + "->" + LOGGER_NAME):
            calls.append(index)
    if len(calls) != 1:
        raise ValueError("expected one SLA logging helper call")
    index = calls[0]
    if index < 4:
        raise ValueError("partial SLA logging argument flow")
    moves = []
    for item in instructions[index - 4:index]:
        move = re.fullmatch(r"move-object(?:/from16|/16)? (v\d+), ([vp]\d+)", item.text)
        if not move:
            raise ValueError("SLA logging arguments changed")
        moves.append(move.groups())
    base = count - 4
    if [dst for dst, _ in moves] != [f"v{base + i}" for i in range(4)] or moves[0][1] != "p0":
        raise ValueError("SLA logging scratch register flow changed")
    expected = f"invoke-direct/range {{v{base} .. v{base + 3}}}, {CLASS}->{LOGGER_NAME}"
    if instructions[index].text != expected:
        raise ValueError("SLA logging invoke range changed")
    args = ", ".join(src for _, src in moves[1:])
    edits.append((instructions[index - 4].start, instructions[index].end,
                  f"    invoke-static {{{args}}}, {ERROR}\n"))
    out = method
    for start, end, text in sorted(edits, reverse=True):
        out = out[:start] + text + out[end:]
    out = re.sub(r"(?m)^(\s*)\.(locals|registers) \d+", lambda m: m[1] + "." + m[2] + " " + str(base if m[2] == "locals" else base + 1), out, count=1)
    locate_error(out)
    return out


def transform(source):
    if any(marker in source for marker in ("mOp13SlaHidlCapability", "op13HasSlaHidlTransport")):
        raise ValueError("retired EMPTY guard present; consume an unguarded current carrier, never old DEX")
    declarations = [codec.clean(line) for line in source.splitlines() if line.startswith(".class ")]
    if len(declarations) != 1 or declarations[0].split()[-1] != CLASS:
        raise ValueError("unexpected SLA class descriptor")
    match = codec.find_method(source, "ensureSlaHalLocked()Z")
    if "mOp13SlaLookupLog" in source or "op13LogSlaLookupFailure" in source or "op13ResetSlaLookupLog" in source:
        expected_fields = [line for line in FIELDS.splitlines() if line]
        actual_fields = [codec.clean(line) for line in source.splitlines() if line.startswith(".field ") and "mOp13SlaLookupLog" in line]
        if sorted(actual_fields) != sorted(expected_fields):
            raise ValueError("partial or conflicting SLA logging fields")
        for name, expected in ((LOGGER_NAME, LOGGER), (RESET_NAME, RESET)):
            helper = codec.find_method(source, name)[0]
            if codec.clean(helper.splitlines()[0]) != ".method private " + name or codec.signature(helper) != codec.signature(expected):
                raise ValueError("partial or conflicting SLA logging helper")
        restored = restore_logging(match[0])
        if emit(restored) != codec.signature(match[0]):
            raise ValueError("SLA logging/reset instruction flow changed")
        if source.count("->" + LOGGER_NAME) != 1 or source.count("->" + RESET_NAME) != 4:
            raise ValueError("unexpected users of SLA logging helpers")
        return source, "already_applied"
    changed = emit_method(match[0])
    if codec.signature(restore_logging(changed)) != codec.signature(match[0]):
        raise ValueError("SLA logging transform changed original acquisition/failure graph")
    out = source[:match.start()] + changed + source[match.end():]
    insertion = re.search(r"(?m)^# instance fields\s*$", out)
    if not insertion:
        raise ValueError("instance field section not recognized")
    out = out[:insertion.end()] + "\n" + FIELDS + out[insertion.end():]
    return out.rstrip("\n") + "\n\n" + RESET + "\n" + LOGGER, "applied"


def emit(method):
    return codec.signature(emit_method(method))


def emit_method(method):
    instructions, error_index, args, count = locate_error(method)
    if count > 251:
        raise ValueError("insufficient SLA scratch registers")
    reset = f"    invoke-direct/range {{p0 .. p0}}, {CLASS}->{RESET_NAME}\n"
    edits = []
    for index, item in enumerate(instructions):
        if item.text.startswith("return ") and item.text != "return v0":
            edits.append((item.start, item.start, reset))
        elif item.text.endswith(', "ensureSlaHalLocked: HAL not yet available"'):
            edits.append((item.start, item.start, reset))
    if len(edits) != 4:
        raise ValueError("original SLA success/null return flow changed")
    log = "".join(f"    move-object/from16 v{count + i}, {arg}\n" for i, arg in enumerate(("p0", *args)))
    log += f"    invoke-direct/range {{v{count} .. v{count + 3}}}, {CLASS}->{LOGGER_NAME}\n"
    item = instructions[error_index]
    edits.append((item.start, item.end, log))
    out = method
    for start, end, text in sorted(edits, reverse=True):
        out = out[:start] + text + out[end:]
    return re.sub(r"(?m)^(\s*)\.(locals|registers) \d+", lambda m: m[1] + "." + m[2] + " " + str(count + 4 if m[2] == "locals" else count + 5), out, count=1)


def validate_hidl(decoded):
    source = codec.class_file(Path(decoded), HIDL).read_text(encoding="utf-8")
    for takes_name in (False, True):
        name = f"getService({'Ljava/lang/String;' if takes_name else ''}){HIDL}"
        method = codec.find_method(source, name)[0]
        header = set(codec.clean(method.splitlines()[0]).split()[1:-1])
        if header != {"public", "static"}:
            raise ValueError("current generated SLA lookup ABI/chain changed")
        instructions, _, catches, count = codec.method_code(method)
        rows = [item.text for item in instructions]
        # Only the generated straight-line ABI is understood. Labels and debug
        # metadata may move; executable branches, handlers and extra calls fail.
        if catches or len(rows) != (6 if takes_name else 4):
            raise ValueError("unknown generated SLA wrapper control flow")
        literal = "vendor.qti.sla.service@1.0::ISlaService" if takes_name else "default"
        first = re.fullmatch(r'const-string (v\d+), "' + re.escape(literal) + '"', rows[0])
        if not first or int(first[1][1:]) >= count:
            raise ValueError("generated SLA wrapper literal/register changed")
        reg = first[1]
        lookup = ("Landroid/os/HwBinder;->getService(Ljava/lang/String;Ljava/lang/String;)Landroid/os/IHwBinder;"
                  if takes_name else HIDL + f"->getService(Ljava/lang/String;){HIDL}")
        args = f"{reg}, p0" if takes_name else reg

        def invoke(row, expected_args, expected_target):
            match = re.fullmatch(r"invoke-static(?:/range)? \{([^}]*)\}, (.+)", row)
            if not match:
                return False
            actual_args = match[1]
            if " .. " in actual_args:
                start, end = actual_args.split(" .. ")
                if start[0] != end[0]:
                    return False
                actual_args = ", ".join(start[0] + str(i) for i in range(int(start[1:]), int(end[1:]) + 1))
            return actual_args == expected_args and match[2] == expected_target

        if not invoke(rows[1], args, lookup):
            raise ValueError("generated SLA lookup arguments/call changed")
        binder = re.fullmatch(r"move-result-object (v\d+)", rows[2])
        if not binder or int(binder[1][1:]) >= count:
            raise ValueError("generated SLA lookup result changed")
        result = binder[1]
        if takes_name:
            if not invoke(rows[3], result, HIDL + f"->asInterface(Landroid/os/IHwBinder;){HIDL}"):
                raise ValueError("generated SLA asInterface argument/call changed")
            interface = re.fullmatch(r"move-result-object (v\d+)", rows[4])
            if not interface or int(interface[1][1:]) >= count:
                raise ValueError("generated SLA asInterface result changed")
            result = interface[1]
        if rows[-1] != "return-object " + result:
            raise ValueError("generated SLA wrapper return flow changed")
