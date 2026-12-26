#!/usr/bin/env python3
"""Live OTA-resilient smali patcher for MiuiAttentionDetector in miui-services.jar.

Applies the OnePlus 13 (23821) AOC explicit-result magic (0x4d494f01) and
signed FPS dim-recovery protocol inside the shared native_integration session,
locating classes, inner listeners, synthetic fields, dim-recovery methods, and
scratch registers dynamically from bytecode semantics rather than hardcoded
synthetic lambda indices or fixed v0..v3 register numbers.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys

PORT_TOOLS = Path(__file__).resolve().parents[4] / "tools"
if str(PORT_TOOLS) not in sys.path:
    sys.path.insert(0, str(PORT_TOOLS))
from native_smali import entry_for, record, register_layout, reserve_locals, rg_smali_files, smali_roots  # noqa: E402

DEFAULT_OWNER = "Lcom/android/server/power/MiuiAttentionDetector;"
LISTENER_METHOD = "onCallbackListener(I[I)V"
METHOD_RE = re.compile(r"^\.method [^\n]+\n.*?^\.end method$", re.MULTILINE | re.DOTALL)


def must(condition: bool, detail: str) -> None:
    if not condition:
        raise RuntimeError("AON miui-services patch: " + detail)


def class_descriptor(text: str) -> str:
    m = re.search(r"^\.class[ \t]+(?:[^\n]*?[ \t]+)?(L[^\s;]+;)\s*$", text, re.MULTILINE)
    must(m is not None, "Missing .class header")
    return m.group(1)


def find_owner_and_listener(decoded: Path) -> tuple[Path, str, Path, str, str]:
    """Locate MiuiAttentionDetector and its IAONListener inner class dynamically."""
    roots = smali_roots(decoded)
    owner_rel = Path(DEFAULT_OWNER[1:-1] + ".smali")
    owners = [folder / owner_rel for folder in roots if (folder / owner_rel).is_file()]
    if len(owners) != 1:
        # DexKit-style semantic fallback across smali* if package/class was renamed
        owners = []
        for smali in rg_smali_files(roots, ["FPS_CHECK_ATTENTION_SCREEN_OFF"], fixed=True):
            data = smali.read_text(encoding="utf-8", errors="ignore")
            if '"dim duration"' in data and "checkAttention(" in data and "FPS_CHECK_ATTENTION_SCREEN_OFF" in data:
                owners.append(smali)
    must(len(owners) == 1, f"Expected one MiuiAttentionDetector class under {decoded}; found {len(owners)}")
    detector = owners[0]
    owner_desc = class_descriptor(detector.read_text(encoding="utf-8"))
    stem = detector.stem

    listeners = []
    candidates = sorted(detector.parent.glob(f"{stem}$*.smali"))
    if not candidates:
        candidates = sorted(detector.parent.glob("*.smali"))
    for candidate in candidates:
        if candidate == detector:
            continue
        text = candidate.read_text(encoding="utf-8")
        if not re.search(r"^\.method[ \t]+(?:[^\n]*?[ \t]+)?" + re.escape(LISTENER_METHOD) + r"\s*$", text, re.M):
            continue
        outer_fields = re.findall(r"^\.field[ \t]+(?:[^\n]*?[ \t]+)?([A-Za-z0-9_$-]+):" + re.escape(owner_desc) + r"\s*$", text, re.M)
        if outer_fields:
            listeners.append((candidate, class_descriptor(text), outer_fields[0]))
    must(len(listeners) == 1, f"Expected one inner listener implementing {LISTENER_METHOD}; found {len(listeners)}")
    return detector, owner_desc, listeners[0][0], listeners[0][1], listeners[0][2]


def _resolve_boolean_field(source: str, preferred: str, context_hint: str) -> str:
    if re.search(r"^\.field[ \t]+(?:[^\n]*?[ \t]+)?" + re.escape(preferred) + r":Z\s*$", source, re.M):
        return preferred
    # Semantic fallback: find boolean field read/written in a method containing context_hint
    for m in METHOD_RE.finditer(source):
        body = m.group(0)
        if context_hint in body:
            fields = re.findall(r"->([A-Za-z0-9_$-]+):Z\b", body)
            unique = sorted(set(fields))
            if len(unique) == 1:
                return unique[0]
    raise RuntimeError(f"AON miui-services patch: unable to locate boolean field ({preferred} / {context_hint})")


def ensure_static_bool_getter(source: str, owner_desc: str, field_name: str, getter_name: str) -> tuple[str, str]:
    sig = f"{getter_name}({owner_desc})Z"
    if re.search(r"^\.method[ \t]+(?:[^\n]*?[ \t]+)?" + re.escape(sig) + r"\s*$", source, re.M):
        return source, sig
    # Check if D8 already synthesized `-$$Nest$fget<field_name>(owner_desc)Z`
    nest_sig = f"-$$Nest$fget{field_name}({owner_desc})Z"
    if re.search(r"^\.method[ \t]+(?:[^\n]*?[ \t]+)?" + re.escape(nest_sig) + r"\s*$", source, re.M):
        return source, nest_sig
    synth = (
        f".method static synthetic {sig}\n"
        f"    .locals 0\n"
        f"    iget-boolean p0, p0, {owner_desc}->{field_name}:Z\n"
        f"    return p0\n"
        f".end method"
    )
    first_method = METHOD_RE.search(source)
    must(first_method is not None, "Detector class has no methods")
    updated = source[: first_method.start()] + synth + "\n\n" + source[first_method.start() :]
    return updated, sig


def _emit_const_int(reg: str, value: int) -> str:
    idx = int(reg[1:])
    if idx <= 15 and -8 <= value <= 7:
        return f"    const/4 {reg}, {value:#x}"
    if idx <= 255 and -32768 <= value <= 32767:
        return f"    const/16 {reg}, {value:#x}"
    return f"    const {reg}, {value:#x}"


def _invoke_static_1(reg: str, target: str) -> str:
    idx = int(reg[1:])
    if idx <= 15:
        return f"    invoke-static {{{reg}}}, {target}"
    return f"    invoke-static/range {{{reg} .. {reg}}}, {target}"


def _invoke_static_2_consecutive(r0: str, r1: str, target: str) -> str:
    i0, i1 = int(r0[1:]), int(r1[1:])
    if i0 <= 15 and i1 <= 15:
        return f"    invoke-static {{{r0}, {r1}}}, {target}"
    must(i1 == i0 + 1, f"Non-consecutive high registers for invoke-static/range: {r0}, {r1}")
    return f"    invoke-static/range {{{r0} .. {r1}}}, {target}"


def scoped_properties(r_val: str, r_scr: str, fallback: str) -> str:
    must(int(r_val[1:]) <= 255 and int(r_scr[1:]) <= 255, f"Scratch registers exceed 8-bit frame: {r_val}, {r_scr}")
    lines = []
    for prop, expected in (("ro.miui.support.aon.faceaoc", 1), ("ro.separate.soft", 0x5D0D)):
        lines += [
            f'    const-string/jumbo {r_val}, "{prop}"',
            _emit_const_int(r_scr, 0),
            _invoke_static_2_consecutive(r_val, r_scr, "Landroid/os/SystemProperties;->getInt(Ljava/lang/String;I)I"),
            f"    move-result {r_val}",
            _emit_const_int(r_scr, expected),
            # Note: if-ne requires 4-bit registers; compare via sub-int/2addr + if-nez when > 15
            *(
                [f"    if-ne {r_val}, {r_scr}, {fallback}"]
                if int(r_val[1:]) <= 15 and int(r_scr[1:]) <= 15
                else [f"    sub-int {r_val}, {r_val}, {r_scr}", f"    if-nez {r_val}, {fallback}"]
            ),
            "",
        ]
    return "\n".join(lines) + "\n"


def patch_callback(
    source: str,
    listener_desc: str,
    owner_desc: str,
    outer_field: str,
    screen_off_getter: str,
    interactive_getter: str,
) -> str:
    matches = [m for m in METHOD_RE.finditer(source) if re.search(r" " + re.escape(LISTENER_METHOD) + r"$", m.group(0).splitlines()[0])]
    must(len(matches) == 1, f"Expected one {LISTENER_METHOD}; found {len(matches)}")
    method = matches[0].group(0)
    if ":mio_check_properties" in method and "0x4d494f01" in method:
        return source

    # Allocate 2 dedicated scratch registers via reserve_locals so p1/p2 become safe vN aliases
    expanded, scratch = reserve_locals(method, 2)
    s0, s1 = scratch[0], scratch[1]
    layout = register_layout(method)
    p0_alias = f"v{layout['locals']}"
    p1_alias = f"v{layout['locals'] + 1}"
    p2_alias = f"v{layout['locals'] + 2}"

    # Dynamically match the p2 null + length >= 12 (0xc) guard regardless of register assignment
    gate_re = re.compile(
        r"(?m)^(\s*if-eqz " + re.escape(p2_alias) + r", :[A-Za-z0-9_$-]+\s*\n"
        r"(?:\s*(?:\.line[^\n]*|#[^\n]*)\n)*"
        r"\s*array-length (?P<len>[vp]\d+), " + re.escape(p2_alias) + r"\s*\n"
        r"(?:\s*(?:\.line[^\n]*|#[^\n]*)\n)*"
        r"\s*const(?:/16|/4)? (?P<min>[vp]\d+), (?:0xc|12)\s*\n"
        r"(?:\s*(?:\.line[^\n]*|#[^\n]*)\n)*"
        r"\s*if-(?:ge|lt) (?P=len), (?P=min), (?P<lbl>:[A-Za-z0-9_$-]+)\s*)$"
    )
    m_gate = gate_re.search(expanded)
    must(m_gate is not None and ":mio_" not in expanded, "Could not dynamically match onCallbackListener array-length >= 12 gate")

    target_lbl = m_gate.group("lbl")
    is_ge = "if-ge " in m_gate.group(0)
    if is_ge:
        # Stock jumps to target_lbl when length >= 12
        anchor_re = re.compile(r"(?m)^(\s*" + re.escape(target_lbl) + r"\s*\n)")
        m_anchor = anchor_re.search(expanded, m_gate.end())
        must(m_anchor is not None, f"Missing target label {target_lbl} after array-length gate")
        insert_pos = m_anchor.end()
    else:
        # `if-lt len, 12, :early_return` falls through when length >= 12
        insert_pos = m_gate.end() + 1

    outer_load = f"    iget-object {s0}, {p0_alias}, {listener_desc}->{outer_field}:{owner_desc}\n"
    need_outer_helper = not (int(s0[1:]) <= 15 and int(p0_alias[1:]) <= 15)
    if need_outer_helper:
        outer_load = (
            _invoke_static_1(p0_alias, f"{listener_desc}->mio$getOuter({listener_desc}){owner_desc}")
            + f"\n    move-result-object {s0}\n"
        )

    # Compare type (p1_alias) against 1 and 4 using 8-bit safe sub-int/if-eqz
    guard = (
        f"\n"
        f"    {_emit_const_int(s0, 1).strip()}\n"
        f"    sub-int {s0}, {p1_alias}, {s0}\n"
        f"    if-eqz {s0}, :mio_check_properties\n"
        f"    {_emit_const_int(s0, 4).strip()}\n"
        f"    sub-int {s0}, {p1_alias}, {s0}\n"
        f"    if-nez {s0}, :mio_stock\n\n"
        f"    :mio_check_properties\n"
        + scoped_properties(s0, s1, ":mio_stock")
        + f"    {_emit_const_int(s0, 9).strip()}\n"
        f"    aget {s0}, {p2_alias}, {s0}\n"
        f"    {_emit_const_int(s1, 0x4D494F01).strip()}\n"
        f"    sub-int {s0}, {s0}, {s1}\n"
        f"    if-nez {s0}, :mio_discard\n\n"
        + outer_load
        + _invoke_static_1(s0, f"{owner_desc}->{screen_off_getter}") + "\n"
        f"    move-result {s1}\n"
        f"    if-eqz {s1}, :mio_discard\n\n"
        + _invoke_static_1(s0, f"{owner_desc}->{interactive_getter}") + "\n"
        f"    move-result {s1}\n"
        f"    if-eqz {s1}, :mio_discard\n\n"
        f"    :mio_stock\n"
    )
    patched = expanded[:insert_pos] + guard + expanded[insert_pos:]
    must(patched.endswith(".end method"), "Unexpected method footer")
    patched = patched[: -len(".end method")] + "\n    :mio_discard\n    return-void\n.end method"
    if need_outer_helper and f"mio$getOuter({listener_desc}){owner_desc}" not in source:
        helper_m = (
            f".method static synthetic mio$getOuter({listener_desc}){owner_desc}\n"
            f"    .locals 0\n"
            f"    iget-object p0, p0, {listener_desc}->{outer_field}:{owner_desc}\n"
            f"    return-object p0\n"
            f".end method\n\n"
        )
        patched = helper_m + patched
    return source[: matches[0].start()] + patched + source[matches[0].end() :]


def patch_detector(source: str, owner_desc: str) -> tuple[str, dict]:
    screen_off_field = _resolve_boolean_field(source, "mAonScreenOffEnabled", "aon_screen_off")
    interactive_field = _resolve_boolean_field(source, "mInteractive", "Interactive")
    source, screen_off_getter = ensure_static_bool_getter(
        source, owner_desc, screen_off_field, "mio$getScreenOffEnabled"
    )
    source, interactive_getter = ensure_static_bool_getter(
        source, owner_desc, interactive_field, "mio$getInteractive"
    )

    # Dynamically locate the dim-recovery method by semantic string `"dim duration"` + `->checkAttention(`
    candidates = [
        m for m in METHOD_RE.finditer(source)
        if '"dim duration"' in m.group(0) and "->checkAttention(" in m.group(0)
    ]
    must(len(candidates) == 1, f"Expected one dim-recovery method containing 'dim duration'; found {len(candidates)}")
    m_rec = candidates[0]
    method = m_rec.group(0)
    rec_header = method.splitlines()[0]
    if ":mio_dim_register" in method:
        return source, {
            "recovery_method": rec_header,
            "screen_off_field": screen_off_field,
            "interactive_field": interactive_field,
            "screen_off_getter": screen_off_getter,
            "interactive_getter": interactive_getter,
        }

    expanded, scratch = reserve_locals(method, 2)
    s0, s1 = scratch[0], scratch[1]

    # Locate `sget <fps_reg>, <owner_desc>->FPS_CHECK_ATTENTION_SCREEN_OFF:I` (or 2nd arg to checkAttention)
    fps_sget = re.search(
        r"(?m)^(\s*sget (?P<reg>[vp]\d+), " + re.escape(owner_desc) + r"->FPS_CHECK_ATTENTION_SCREEN_OFF:I\s*\n)",
        expanded,
    )
    must(fps_sget is not None and ":mio_" not in expanded, "Missing sget FPS_CHECK_ATTENTION_SCREEN_OFF in dim-recovery method")
    fps_reg = fps_sget.group("reg")

    negate_lines = (
        f"    neg-int {fps_reg}, {fps_reg}\n"
        if int(fps_reg[1:]) <= 15
        else f"    rsub-int/lit8 {fps_reg}, {fps_reg}, 0x0\n"
    )
    splice = (
        fps_sget.group(1)
        + "\n"
        + scoped_properties(s0, s1, ":mio_dim_register")
        + negate_lines
        + "\n    :mio_dim_register\n"
    )
    patched = expanded[: fps_sget.start()] + splice + expanded[fps_sget.end() :]
    source = source[: m_rec.start()] + patched + source[m_rec.end() :]
    return source, {
        "recovery_method": rec_header,
        "screen_off_field": screen_off_field,
        "interactive_field": interactive_field,
        "screen_off_getter": screen_off_getter,
        "interactive_getter": interactive_getter,
    }


def patch_session(session: Path, report_dir: Path) -> dict:
    session = Path(session)
    decoded = session / "decoded"
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)

    detector, owner_desc, callback, listener_desc, outer_field = find_owner_and_listener(decoded)
    dex_entry = entry_for(detector, decoded)
    must(entry_for(callback, decoded) == dex_entry, "Listener and detector must reside in the same DEX")

    det_before = detector.read_text(encoding="utf-8")
    cb_before = callback.read_text(encoding="utf-8")
    det_after, det_meta = patch_detector(det_before, owner_desc)
    cb_after = patch_callback(
        cb_before,
        listener_desc,
        owner_desc,
        outer_field,
        det_meta["screen_off_getter"],
        det_meta["interactive_getter"],
    )

    already_patched = cb_before == cb_after and det_before == det_after
    record(session, callback, cb_before, cb_after, report_dir)
    record(session, detector, det_before, det_after, report_dir)

    result = {
        "status": "already_patched" if already_patched else "patched",
        "dex_entry": dex_entry,
        "detector": detector.relative_to(decoded).as_posix(),
        "detector_descriptor": owner_desc,
        "listener": callback.relative_to(decoded).as_posix(),
        "listener_descriptor": listener_desc,
        "outer_field": outer_field,
        **det_meta,
        "explicit_magic": "0x4d494f01",
    }
    (report_dir / "aon-miui-services.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
