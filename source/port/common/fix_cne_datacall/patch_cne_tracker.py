#!/usr/bin/env python3
"""DexKit-style dynamic Smali patcher for Qualcomm CneApp NetworkCallback lifecycle.

Discovers target tracker classes across all DEX shards purely by Android SDK framework
signatures (ConnectivityManager.requestNetwork + ConnectivityManager.unregisterNetworkCallback),
without relying on class names, method names, field names, DEX shard numbers, or fixed
virtual register indices. Survives full R8 obfuscation and preserves surrounding method logic.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

CM_DESC = "Landroid/net/ConnectivityManager;"
CB_DESC = "Landroid/net/ConnectivityManager$NetworkCallback;"
REQ_PREFIX = f"{CM_DESC}->requestNetwork(Landroid/net/NetworkRequest;{CB_DESC}"
UNREG_SIG = f"{CM_DESC}->unregisterNetworkCallback({CB_DESC})V"

GUARD_FIELD_NAME = "mOp13CallbackRegistered"
MARK_METHOD_NAME = "op13MarkCallbackRegistered"
SAFE_UNREG_NAME = "op13SafeUnregisterCallback"
SAFE_UNREG_PROTO = f"({CM_DESC}{CB_DESC})V"


class PatchError(RuntimeError):
    pass


METHOD_RE = re.compile(r"(?ms)^(\.method[^\n]*\n)(.*?)(^\.end method[ \t]*$)")
CLASS_RE = re.compile(r"(?m)^\.class[^\n]* (L[^;\s]+;)[ \t]*$")

REQ_INVOKE_RE = re.compile(
    r"^([ \t]*invoke-virtual(?:/range)? \{([^}]+)\}, "
    + re.escape(REQ_PREFIX)
    + r"[^\s]*\)V[ \t]*)$",
    re.M,
)

UNREG_INVOKE_RE = re.compile(
    r"^([ \t]*)(invoke-virtual(?:/range)? \{([^}]+)\}, "
    + re.escape(UNREG_SIG)
    + r")[ \t]*$",
    re.M,
)


def parse_reg_list(spec: str) -> list[str]:
    spec = spec.strip()
    if ".." in spec:
        left, right = [x.strip() for x in spec.split("..", 1)]
        if left[0] != right[0] or left[0] not in ("v", "p"):
            raise PatchError(f"Unsupported register range: {spec}")
        prefix = left[0]
        start, end = int(left[1:]), int(right[1:])
        return [f"{prefix}{i}" for i in range(start, end + 1)]
    return [x.strip() for x in spec.split(",") if x.strip()]


def reg_index_in_frame(reg: str, locals_count: int) -> int:
    if reg.startswith("v"):
        return int(reg[1:])
    if reg.startswith("p"):
        return locals_count + int(reg[1:])
    raise PatchError(f"Unknown register token: {reg}")


def method_is_static_or_abstract(header: str) -> bool:
    tokens = header.split()
    return "static" in tokens or "abstract" in tokens or "native" in tokens


def get_locals_count(body: str) -> int:
    m = re.search(r"(?m)^[ \t]*\.locals (\d+)[ \t]*$", body)
    if not m:
        m_reg = re.search(r"(?m)^[ \t]*\.registers (\d+)[ \t]*$", body)
        if not m_reg:
            raise PatchError("Method missing .locals/.registers directive")
        return int(m_reg.group(1))
    return int(m.group(1))


def build_helpers(class_desc: str) -> str:
    field_ref = f"{class_desc}->{GUARD_FIELD_NAME}:Z"
    return f"""
.method private {MARK_METHOD_NAME}()V
    .locals 1

    const/4 v0, 0x1

    iput-boolean v0, p0, {field_ref}

    return-void
.end method

.method private {SAFE_UNREG_NAME}{SAFE_UNREG_PROTO}
    .locals 2

    iget-boolean v0, p0, {field_ref}

    if-nez v0, :cond_op13_registered

    return-void

    :cond_op13_registered
    const/4 v0, 0x0

    iput-boolean v0, p0, {field_ref}

    if-eqz p1, :cond_op13_done

    if-eqz p2, :cond_op13_done

    :try_start_op13_unreg
    invoke-virtual {{p1, p2}}, {UNREG_SIG}
    :try_end_op13_unreg
    .catch Ljava/lang/IllegalArgumentException; {{:try_start_op13_unreg .. :try_end_op13_unreg}} :catch_op13_unreg

    goto :cond_op13_done

    :catch_op13_unreg
    move-exception v0

    const-string v0, "QCNEJ/Op13Guard"

    const-string v1, "Ignored unregistered NetworkCallback teardown"

    invoke-static {{v0, v1}}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I

    :cond_op13_done
    return-void
.end method
"""


def instrument_request_method(header: str, body: str, footer: str, class_desc: str) -> tuple[str, int]:
    mark_call = f"{class_desc}->{MARK_METHOD_NAME}()V"
    matches = list(REQ_INVOKE_RE.finditer(body))
    if not matches:
        return header + body + footer, 0

    if mark_call in body:
        # Verify idempotency: every requestNetwork call is already followed by mark_call
        if body.count(mark_call) != len(matches):
            raise PatchError(f"Partial {MARK_METHOD_NAME} instrumentation in {header.strip()}")
        return header + body + footer, 0

    out = []
    last = 0
    for m in matches:
        out.append(body[last : m.end()])
        out.append(f"\n\n    invoke-direct/range {{p0 .. p0}}, {mark_call}")
        last = m.end()
    out.append(body[last:])
    return header + "".join(out) + footer, len(matches)


def instrument_unregister_method(header: str, body: str, footer: str, class_desc: str) -> tuple[str, int]:
    if f" {SAFE_UNREG_NAME}{SAFE_UNREG_PROTO}" in header:
        return header + body + footer, 0

    safe_call = f"{class_desc}->{SAFE_UNREG_NAME}{SAFE_UNREG_PROTO}"
    matches = list(UNREG_INVOKE_RE.finditer(body))
    if not matches:
        if safe_call in body:
            return header + body + footer, 0
        return header + body + footer, 0

    locals_count = get_locals_count(body)
    param_alias_used = any(int(n) >= locals_count for n in re.findall(r"\bv(\d+)\b", body))

    # Determine if all call sites fit 4-bit invoke-direct {p0, cm, cb} (indices < 16)
    need_high_staging = False
    parsed_sites = []
    for m in matches:
        regs = parse_reg_list(m.group(3))
        if len(regs) != 2:
            raise PatchError(f"Expected 2 registers in unregisterNetworkCallback, got {regs}")
        cm_reg, cb_reg = regs
        p0_idx = reg_index_in_frame("p0", locals_count)
        cm_idx = reg_index_in_frame(cm_reg, locals_count)
        cb_idx = reg_index_in_frame(cb_reg, locals_count)
        if max(p0_idx, cm_idx, cb_idx) >= 16:
            need_high_staging = True
        parsed_sites.append((m, cm_reg, cb_reg))

    new_body = body
    if not need_high_staging:
        out = []
        last = 0
        for m, cm_reg, cb_reg in parsed_sites:
            indent = m.group(1)
            out.append(new_body[last : m.start()])
            out.append(f"{indent}invoke-direct {{p0, {cm_reg}, {cb_reg}}}, {safe_call}")
            last = m.end()
        out.append(new_body[last:])
        return header + "".join(out) + footer, len(parsed_sites)

    # High-register (>15) fallback: stage p0, cm_reg, cb_reg into 3 contiguous scratch locals
    if param_alias_used:
        raise PatchError("High-register method uses v-alias for parameters; cannot safely bump .locals")
    s0, s1, s2 = f"v{locals_count}", f"v{locals_count + 1}", f"v{locals_count + 2}"
    out = []
    last = 0
    for m, cm_reg, cb_reg in parsed_sites:
        indent = m.group(1)
        out.append(new_body[last : m.start()])
        out.append(
            f"{indent}move-object/16 {s0}, p0\n"
            f"{indent}move-object/16 {s1}, {cm_reg}\n"
            f"{indent}move-object/16 {s2}, {cb_reg}\n"
            f"{indent}invoke-direct/range {{{s0} .. {s2}}}, {safe_call}"
        )
        last = m.end()
    out.append(new_body[last:])
    updated = "".join(out)
    updated = re.sub(
        r"(?m)^([ \t]*\.locals )\d+([ \t]*)$",
        rf"\g<1>{locals_count + 3}\2",
        updated,
        count=1,
    )
    return header + updated + footer, len(parsed_sites)


def insert_guard_field(text: str) -> str:
    field_decl = f".field private {GUARD_FIELD_NAME}:Z"
    if field_decl in text:
        return text
    # Anchor after the last instance/static .field declaration, or before the first .method
    field_matches = list(re.finditer(r"(?m)^\.field[^\n]*(?:\n(?:[ \t]+[^\n]*|\.[a-zA-Z]+[^\n]*))*\n?(?:\.end field)?", text))
    if field_matches:
        pos = field_matches[-1].end()
        return text[:pos] + f"\n\n{field_decl}\n" + text[pos:]
    first_method = METHOD_RE.search(text)
    if not first_method:
        raise PatchError("Target class contains neither fields nor methods")
    pos = first_method.start()
    return text[:pos] + f"\n# instance fields\n{field_decl}\n\n" + text[pos:]


def patch_tracker_smali(text: str) -> tuple[str, str, dict]:
    cls_m = CLASS_RE.search(text)
    if not cls_m:
        raise PatchError("Missing .class header")
    class_desc = cls_m.group(1)

    has_field = f".field private {GUARD_FIELD_NAME}:Z" in text
    has_mark = f".method private {MARK_METHOD_NAME}()V" in text
    has_safe = f".method private {SAFE_UNREG_NAME}{SAFE_UNREG_PROTO}" in text

    if has_field or has_mark or has_safe:
        if not (has_field and has_mark and has_safe):
            raise PatchError(f"Partial patch state detected in {class_desc}")
        # Ensure no raw unregisterNetworkCallback remains outside SAFE_UNREG_NAME
        for m in METHOD_RE.finditer(text):
            hdr, bdy = m.group(1), m.group(2)
            if f" {SAFE_UNREG_NAME}{SAFE_UNREG_PROTO}" in hdr:
                continue
            if UNREG_INVOKE_RE.search(bdy):
                raise PatchError(f"Unpatched unregisterNetworkCallback remained in {class_desc}: {hdr.strip()}")
            if REQ_INVOKE_RE.search(bdy) and f"{class_desc}->{MARK_METHOD_NAME}()V" not in bdy:
                raise PatchError(f"Unpatched requestNetwork remained in {class_desc}: {hdr.strip()}")
        return text, "already_patched", {"class": class_desc, "request_sites": 0, "unregister_sites": 0}

    req_total = 0
    unreg_total = 0
    out_parts = []
    last = 0
    for m in METHOD_RE.finditer(text):
        out_parts.append(text[last : m.start()])
        hdr, bdy, ftr = m.group(1), m.group(2), m.group(3)
        if method_is_static_or_abstract(hdr):
            if REQ_INVOKE_RE.search(bdy) or UNREG_INVOKE_RE.search(bdy):
                raise PatchError(f"Unexpected static ConnectivityManager callback method in {class_desc}: {hdr.strip()}")
            out_parts.append(m.group(0))
        else:
            whole, r_cnt = instrument_request_method(hdr, bdy, ftr, class_desc)
            if r_cnt:
                req_total += r_cnt
                m2 = METHOD_RE.match(whole)
                assert m2 is not None
                hdr, bdy, ftr = m2.group(1), m2.group(2), m2.group(3)
            whole, u_cnt = instrument_unregister_method(hdr, bdy, ftr, class_desc)
            unreg_total += u_cnt
            out_parts.append(whole)
        last = m.end()
    out_parts.append(text[last:])

    if req_total == 0 or unreg_total == 0:
        raise PatchError(f"Class {class_desc} did not have both requestNetwork ({req_total}) and unregisterNetworkCallback ({unreg_total})")

    patched = "".join(out_parts)
    patched = insert_guard_field(patched)
    patched = patched.rstrip() + "\n" + build_helpers(class_desc)
    return patched, "patched", {"class": class_desc, "request_sites": req_total, "unregister_sites": unreg_total}


def find_candidate_smali_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if not target.is_dir():
        raise PatchError(f"Target path does not exist: {target}")
    candidates = []
    for path in sorted(target.glob("smali*/**/*.smali")):
        raw = path.read_text(encoding="utf-8")
        if REQ_PREFIX in raw and (UNREG_SIG in raw or SAFE_UNREG_NAME in raw):
            candidates.append(path)
    if not candidates:
        raise PatchError(f"No Smali class in {target} matched ConnectivityManager requestNetwork + unregisterNetworkCallback signatures")
    return candidates


def smali_dir_to_dex_entry(rel_file: str) -> str:
    top = Path(rel_file).parts[0]
    if top == "smali":
        return "classes.dex"
    if top.startswith("smali_classes"):
        return f"{top[len('smali_'):]}.dex"
    raise PatchError(f"Cannot map Smali folder {top!r} to DEX entry")


def run_on_target(mode: str, target: Path, report_path: Path | None = None, session_dir: Path | None = None) -> dict:
    candidates = find_candidate_smali_files(target)
    states = []
    details = []
    changed_dex: list[str] = []
    for smali_file in candidates:
        original = smali_file.read_text(encoding="utf-8")
        updated, state, info = patch_tracker_smali(original)
        rel_str = str(smali_file.relative_to(target) if target.is_dir() else smali_file.name)
        info["file"] = rel_str
        info["state"] = state
        if mode == "patch" and state == "patched":
            smali_file.write_text(updated, encoding="utf-8", newline="\n")
            if target.is_dir():
                dex_entry = smali_dir_to_dex_entry(rel_str)
                if dex_entry not in changed_dex:
                    changed_dex.append(dex_entry)
        states.append(state)
        details.append(info)

    if mode == "patch" and session_dir is not None and changed_dex:
        entries_file = session_dir / "changed.entries"
        existing = (
            [line.strip() for line in entries_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            if entries_file.is_file()
            else []
        )
        for dex_entry in changed_dex:
            if dex_entry not in existing:
                existing.append(dex_entry)
        entries_file.write_text("\n".join(existing) + "\n", encoding="utf-8", newline="\n")

    overall = "patched" if "patched" in states else "already_patched"
    summary = {"status": overall, "matched_classes": len(candidates), "changed_dex": changed_dex, "classes": details}
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "patch"))
    parser.add_argument("target", type=Path, help="Decoded APK directory or single .smali file")
    parser.add_argument("--session", type=Path, default=None, help="apk_patcher.sh session directory")
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()

    summary = run_on_target(args.mode, args.target, args.report, args.session)
    print(summary["status"])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PatchError as exc:
        print(f"[!] CNE dynamic patch error: {exc}", file=sys.stderr)
        raise SystemExit(1)
