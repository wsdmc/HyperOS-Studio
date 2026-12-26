#!/usr/bin/env python3
"""Suppress repeated ENOENT thermal logs while preserving current sample paths."""
from __future__ import annotations
import re
from runtime_refresh_manual_patch import (
    one, rows, call_row, invoke, result_register, get_method, replace_method,
    scratch, stage, apply_edits, parameter_alias,
)
CLASS = "com/miui/server/mirim/scenario/customscenario/resourceredline/ThermalResourceMonitor"
DESC = f"L{CLASS};"
FIELD = "mOp13MissingTemperatureNodeLogged"
READ = "readTemperature()I"
LOG = "op13LogTemperatureError(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)V"
RESET = "op13TemperatureReadSucceeded()V"
SLOG = "Landroid/util/Slog;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I"

HELPERS = f"""
.method private {LOG}
    .locals 2
    instance-of v0, p3, Ljava/io/FileNotFoundException;
    if-eqz v0, :op13_log_other
    invoke-virtual {{p3}}, Ljava/lang/Throwable;->getCause()Ljava/lang/Throwable;
    move-result-object v0
    instance-of v1, v0, Landroid/system/ErrnoException;
    if-eqz v1, :op13_log_other
    check-cast v0, Landroid/system/ErrnoException;
    iget v0, v0, Landroid/system/ErrnoException;->errno:I
    sget v1, Landroid/system/OsConstants;->ENOENT:I
    if-ne v0, v1, :op13_log_other
    iget-boolean v0, p0, {DESC}->{FIELD}:Z
    if-nez v0, :op13_log_done
    const/4 v0, 0x1
    iput-boolean v0, p0, {DESC}->{FIELD}:Z
    const-string v1, "Temperature node unavailable; retaining invalid samples"
    invoke-static {{p1, v1}}, Landroid/util/Slog;->w(Ljava/lang/String;Ljava/lang/String;)I
    return-void
    :op13_log_other
    invoke-static {{p1, p2, p3}}, {SLOG}
    :op13_log_done
    return-void
.end method

.method private {RESET}
    .locals 1
    const/4 v0, 0x0
    iput-boolean v0, p0, {DESC}->{FIELD}:Z
    return-void
.end method
"""

def validate(text):
    body = get_method(text, READ)
    if not re.search(r"(?m)^\.field [^\n]* " + FIELD + r":Z$", text):
        raise ValueError("Thermal missing-node field not declared")
    if LOG in text:
        log, reset = get_method(text, LOG), get_method(text, RESET)
        for sig in [LOG, RESET]:
            if sum(row[2].endswith("->" + sig) for row in rows(body)) != 1:
                raise ValueError("Incomplete thermal call site: " + sig)
        for token in ["FileNotFoundException;", "getCause()", "ErrnoException;", "->errno:I",
                      "OsConstants;->ENOENT:I", SLOG, "Slog;->w(", FIELD + ":Z"]:
            if token not in log:
                raise ValueError("Incomplete thermal log helper: " + token)
        if FIELD + ":Z" not in reset:
            raise ValueError("Incomplete thermal reset helper")
        return "semantic_helpers"
    for token in ["FileNotFoundException;", "getCause()", "ErrnoException;", "->errno:I",
                  "OsConstants;->ENOENT:I", SLOG, "Slog;->w(", "-0x80000000"]:
        if token not in body:
            raise ValueError("Partial legacy thermal patch: " + token)
    if len(re.findall(r"iput-boolean [vp]\d+, [vp]\d+, " + re.escape(DESC + "->" + FIELD + ":Z"), body)) != 2:
        raise ValueError("Thermal legacy set/reset contract changed")
    return "legacy_verified"

def transform(text):
    get_method(text, READ)
    if FIELD in text:
        return text, {"state": validate(text), "changed": False}
    if LOG in text or RESET in text:
        raise ValueError("Partial thermal helper set")
    original = get_method(text, READ)
    body, regs = scratch(original, 4)
    code = rows(body)
    error = call_row(code, SLOG)
    args, _ = invoke(error[2])
    if len(args) != 3:
        raise ValueError("Thermal logging API changed")
    tail = code[code.index(error) + 1:]
    if tail and tail[0][2].startswith("move-result"):
        raise ValueError("Thermal logger result unexpectedly consumed")
    parse = call_row(code, "Ljava/lang/Integer;->parseInt(Ljava/lang/String;)I")
    parsed, value_reg = result_register(code, parse, "move-result")
    success = one((row for row in code if row[0] > parsed[0] and row[2] == "return " + value_reg),
                  "successful parsed sample return")
    between = [row for row in code if parsed[1] <= row[0] < success[0]]
    if not between or between[-1][2].split("}, ")[-1] != "Ljava/io/FileReader;->close()V":
        raise ValueError("Sample no longer returns directly after reader close")
    if any(row[2].startswith(("if-", "goto", "return", "throw")) for row in between):
        raise ValueError("Unexpected successful thermal sample control flow")
    self_reg = parameter_alias(body, 0)
    replacement = stage(regs, [("object", self_reg)] + [("object", arg) for arg in args])
    replacement += f"    invoke-direct/range {{{regs[0]} .. {regs[-1]}}}, {DESC}->{LOG}\n"
    edits = [(error[0], error[1], replacement),
             (success[0], success[0], f"    invoke-direct/range {{{self_reg} .. {self_reg}}}, {DESC}->{RESET}\n")]
    after = replace_method(text, READ, apply_edits(body, edits))
    first_method = re.search(r"(?m)^\.method ", after)
    if first_method is None:
        raise ValueError("Missing thermal method section")
    after = after[:first_method.start()] + f".field private {FIELD}:Z\n\n" + after[first_method.start():]
    after += "\n" + HELPERS
    validate(after)
    return after, {"state": "semantic_helpers", "changed": True,
                   "sample_flow": "original parser, close, catches and invalid sentinel retained"}
