#!/usr/bin/env python3
"""OTA-resilient DexKit-style clock-depth restriction remover & APK max-version patcher.

Covers the two lockscreen depth cutout clock-overlap restrictions:
- MIUIAod.apk (`aod`): Lockscreen editor (`ClockEditor`) allows clock overlap in
  depth preview & clock layout templates while keeping notification-area checks stock.
- MiuiSystemUI.apk (`systemui`): Lockscreen runtime (`ClockRuntime`) returns 0
  occluded pixels in `com.android.systemui` when threshold > 0 so screen-on re-checks
  never fade out the foreground subject.

Also sets `android:versionCode = 2147483647` (Integer.MAX_VALUE) surgically inside
binary `AndroidManifest.xml` for modified APKs without re-encoding resources or
altering the original APK Signing Block.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[2]
for _p in (PORT / "tools", PORT / "common/privacy_cloud_patch"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from apk_io import MAX_VERSION, patch_version  # noqa: E402
from native_smali import register_layout, reserve_locals  # noqa: E402

METHOD_RE = re.compile(r"^\.method[ \t]+([^\n]+?)\s*\n(.*?)^\.end method[ \t]*$", re.M | re.S)
CLASS_RE = re.compile(r"^\.class[ \t]+[^\n]*?(L[^\s;]+;)\s*$", re.M)
DEFAULT_CLOCK_KEYS = (
    "hierarchy_check_small_screen",
    "hierarchy_check_small_screen_dual_clock",
    "hierarchy_check_large_screen_port",
    "hierarchy_check_large_screen_port_dual_clock",
    "hierarchy_check_large_screen_land",
    "hierarchy_check_large_screen_land_dual_clock",
)


def _load_stock_clock_mod():
    path = PORT / "devices/oneplus13/native_ui/clock/patch_clock.py"
    spec = importlib.util.spec_from_file_location("_op13_stock_clock_patch", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def smali_roots(decoded: Path) -> list[Path]:
    return sorted(
        p for p in decoded.iterdir()
        if p.is_dir() and not p.is_symlink() and re.fullmatch(r"smali(?:_classes[1-9]\d*)?", p.name)
    )


def _class_desc(text: str) -> str:
    m = CLASS_RE.search(text)
    if not m:
        raise RuntimeError("Missing .class declaration")
    return m.group(1)


def _ensure_field_getter(text: str, owner_desc: str, field_name: str, field_type: str, flags_str: str) -> tuple[str, str | None]:
    """Return `(updated_text, static_getter_sig_or_None_if_public)`."""
    if "public" in flags_str.split():
        return text, None
    sig = f"op13$get_{field_name}({owner_desc}){field_type}"
    if not re.search(r"^\.method [^\n]* " + re.escape(sig) + r"$", text, re.M):
        getter = (
            f".method public static synthetic {sig}\n"
            f"    .locals 0\n"
            f"    iget-object p0, p0, {owner_desc}->{field_name}:{field_type}\n"
            f"    return-object p0\n"
            f".end method\n\n"
        )
        m0 = METHOD_RE.search(text)
        if not m0:
            raise RuntimeError(f"Class {owner_desc} has no methods")
        text = text[: m0.start()] + getter + text[m0.start() :]
    return text, sig


def _render_dynamic_aod_helper(
    helper_desc: str,
    worker_desc: str,
    view_desc: str,
    ctrl_desc: str,
    rect_access: tuple[str, str | None],
    ref_access: tuple[str, str | None],
    view_ctrl_sig: str,
    preview_access: tuple[str, str | None],
    map_access: tuple[str, str | None],
    clock_keys: list[str],
) -> str:
    def load_obj(dst: str, obj: str, owner: str, f_name: str, f_type: str, getter_sig: str | None) -> str:
        if getter_sig:
            return f"    invoke-static {{{obj}}}, {owner}->{getter_sig}\n    move-result-object {dst}"
        return f"    iget-object {dst}, {obj}, {owner}->{f_name}:{f_type}"

    key_checks = []
    for idx, key in enumerate(clock_keys):
        is_last = idx == len(clock_keys) - 1
        branch = "if-ne v1, p0, :stock" if is_last else "if-eq v1, p0, :clock"
        key_checks.append(
            f'    const-string v1, "{key}"\n'
            f"    invoke-interface {{v0, v1}}, Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;\n"
            f"    move-result-object v1\n"
            f"    {branch}"
        )
    keys_block = "\n\n".join(key_checks)

    return (
        f".class public final {helper_desc}\n"
        f".super Ljava/lang/Object;\n\n"
        f".field private static final previewLogged:Ljava/util/concurrent/atomic/AtomicBoolean;\n"
        f".field private static final templateLogged:Ljava/util/concurrent/atomic/AtomicBoolean;\n\n"
        f".method static constructor <clinit>()V\n"
        f"    .locals 1\n"
        f"    new-instance v0, Ljava/util/concurrent/atomic/AtomicBoolean;\n"
        f"    invoke-direct {{v0}}, Ljava/util/concurrent/atomic/AtomicBoolean;-><init>()V\n"
        f"    sput-object v0, {helper_desc}->previewLogged:Ljava/util/concurrent/atomic/AtomicBoolean;\n"
        f"    new-instance v0, Ljava/util/concurrent/atomic/AtomicBoolean;\n"
        f"    invoke-direct {{v0}}, Ljava/util/concurrent/atomic/AtomicBoolean;-><init>()V\n"
        f"    sput-object v0, {helper_desc}->templateLogged:Ljava/util/concurrent/atomic/AtomicBoolean;\n"
        f"    return-void\n"
        f".end method\n\n"
        f".method public static afterCalculate({worker_desc}Ljava/lang/Boolean;)Ljava/lang/Boolean;\n"
        f"    .locals 4\n"
        f"    sget-object v0, Ljava/lang/Boolean;->FALSE:Ljava/lang/Boolean;\n"
        f"    invoke-virtual {{v0, p1}}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z\n"
        f"    move-result v0\n"
        f"    if-eqz v0, :stock\n\n"
        f"    :try_start\n"
        f"    invoke-static {{}}, Landroid/app/Application;->getProcessName()Ljava/lang/String;\n"
        f"    move-result-object v0\n"
        f'    const-string v1, "com.miui.aod:keyguardeditor"\n'
        f"    invoke-virtual {{v1, v0}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n"
        f"    move-result v0\n"
        f"    if-eqz v0, :stock\n\n"
        + load_obj("v0", "p0", worker_desc, rect_access[0], "Landroid/graphics/Rect;", rect_access[1]) + "\n"
        f"    if-eqz v0, :stock\n"
        f"    invoke-virtual {{v0}}, Landroid/graphics/Rect;->isEmpty()Z\n"
        f"    move-result v0\n"
        f"    if-nez v0, :stock\n\n"
        + load_obj("v0", "p0", worker_desc, ref_access[0], "Ljava/lang/ref/WeakReference;", ref_access[1]) + "\n"
        f"    if-eqz v0, :stock\n"
        f"    invoke-virtual {{v0}}, Ljava/lang/ref/Reference;->get()Ljava/lang/Object;\n"
        f"    move-result-object v0\n"
        f"    instance-of v1, v0, {view_desc}\n"
        f"    if-eqz v1, :stock\n"
        f"    check-cast v0, {view_desc}\n"
        f"    invoke-virtual {{v0}}, {view_desc}->{view_ctrl_sig}\n"
        f"    move-result-object v0\n"
        f"    if-eqz v0, :stock\n\n"
        + load_obj("v1", "v0", ctrl_desc, preview_access[0], worker_desc, preview_access[1]) + "\n"
        f"    if-ne v1, p0, :template\n"
        f"    sget-object v0, {helper_desc}->previewLogged:Ljava/util/concurrent/atomic/AtomicBoolean;\n"
        f'    const-string v1, "Allowed clock overlap in the depth preview"\n'
        f"    goto :allow\n\n"
        f"    :template\n"
        + load_obj("v0", "v0", ctrl_desc, map_access[0], "Ljava/util/Map;", map_access[1]) + "\n"
        f"    if-eqz v0, :stock\n\n"
        f"{keys_block}\n"
        f"    :clock\n"
        f"    sget-object v0, {helper_desc}->templateLogged:Ljava/util/concurrent/atomic/AtomicBoolean;\n"
        f'    const-string v1, "Allowed clock overlap in the depth template check"\n'
        f"    :allow\n"
        f"    const/4 v2, 0x0\n"
        f"    const/4 v3, 0x1\n"
        f"    invoke-virtual {{v0, v2, v3}}, Ljava/util/concurrent/atomic/AtomicBoolean;->compareAndSet(ZZ)Z\n"
        f"    move-result v0\n"
        f"    if-eqz v0, :done\n"
        f'    const-string v0, "HyperOSDepthFix"\n'
        f"    invoke-static {{v0, v1}}, Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I\n"
        f"    :done\n"
        f"    sget-object v0, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;\n"
        f"    :try_end\n"
        f"    return-object v0\n"
        f"    .catch Ljava/lang/RuntimeException; {{:try_start .. :try_end}} :failed\n"
        f"    .catch Ljava/lang/LinkageError; {{:try_start .. :try_end}} :failed\n\n"
        f"    :failed\n"
        f"    move-exception v0\n"
        f'    const-string v1, "HyperOSDepthFix"\n'
        f'    const-string v2, "Could not identify the depth clock check"\n'
        f"    invoke-static {{v1, v2, v0}}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I\n"
        f"    :stock\n"
        f"    return-object p1\n"
        f".end method\n"
    )


def _dynamic_aod(trees: list[Path]) -> list[tuple[Path, str]]:
    """DexKit-style semantic discovery for MIUIAod ClockEditor across arbitrary R8/OTA changes."""
    ctrl_hits = []
    for root in trees:
        for p in root.rglob("*.smali"):
            if p.name == "Op13ClockOverlap.smali":
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if '"hierarchy_check_small_screen"' in txt and "Ljava/util/Map;" in txt:
                ctrl_hits.append((p, txt))
    if len(ctrl_hits) != 1:
        raise RuntimeError(f"Dynamic AOD locator: expected 1 controller with hierarchy_check_small_screen, found {len(ctrl_hits)}")
    ctrl_path, ctrl_txt = ctrl_hits[0]
    ctrl_desc = _class_desc(ctrl_txt)

    # Extract all clock template keys (excluding *_with_notification notification-area checks!)
    raw_keys = re.findall(r'"(hierarchy_check_[A-Za-z0-9_]+)"', ctrl_txt)
    clock_keys = []
    for k in (*DEFAULT_CLOCK_KEYS, *raw_keys):
        if not k.endswith("_with_notification") and k not in clock_keys and (k in raw_keys or k in DEFAULT_CLOCK_KEYS):
            if k in raw_keys:
                clock_keys.append(k)
    if not clock_keys:
        clock_keys = list(DEFAULT_CLOCK_KEYS)

    # Resolve worker field & map field on controller
    map_fields = re.findall(r"^\.field ([ \t\w$-]*?) ([A-Za-z0-9_$-]+):Ljava/util/Map;\s*$", ctrl_txt, re.M)
    map_pick = next((f for f in map_fields if f[1] == "calculateWorkers"), map_fields[0] if len(map_fields) == 1 else None)
    if map_pick is None:
        raise RuntimeError("Dynamic AOD locator: unable to identify calculateWorkers Map field on controller")

    obj_fields = re.findall(r"^\.field ([ \t\w$-]*?) ([A-Za-z0-9_$-]+):(L[^;\s]+;)\s*$", ctrl_txt, re.M)
    worker_candidates = []
    for flags, fname, ftype in obj_fields:
        if ftype.startswith(("Ljava/", "Landroid/", "Lkotlin/", "Lkotlinx/")):
            continue
        for root in trees:
            wp = root / (ftype[1:-1] + ".smali")
            if wp.is_file():
                wtxt = wp.read_text(encoding="utf-8", errors="ignore")
                if ":Landroid/graphics/Rect;" in wtxt and ":Ljava/lang/ref/WeakReference;" in wtxt:
                    worker_candidates.append((flags, fname, ftype, wp, wtxt))
    if len(worker_candidates) != 1:
        raise RuntimeError(f"Dynamic AOD locator: expected 1 CalculateWorker field on controller, found {len(worker_candidates)}")
    w_flags, w_fname, worker_desc, worker_path, worker_txt = worker_candidates[0]

    # Locate HierarchyImageView class that exposes `()ctrl_desc` virtual method
    view_hits = []
    for root in trees:
        for p in root.rglob("*.smali"):
            if p in (ctrl_path, worker_path) or p.name == "Op13ClockOverlap.smali":
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if ctrl_desc not in txt:
                continue
            m_getters = [
                m.group(1).split()[-1]
                for m in METHOD_RE.finditer(txt)
                if m.group(1).split()[-1].endswith(f"(){ctrl_desc}") and "static" not in m.group(1).split()
            ]
            if m_getters:
                view_hits.append((p, _class_desc(txt), m_getters[0]))
    if len(view_hits) != 1:
        raise RuntimeError(f"Dynamic AOD locator: expected 1 view class exposing (){ctrl_desc}, found {len(view_hits)}")
    _, view_desc, view_ctrl_sig = view_hits[0]

    helper_path = worker_path.with_name("Op13ClockOverlap.smali")
    pkg_prefix = worker_desc[:-1].rsplit("/", 1)[0] + "/"
    helper_desc = pkg_prefix + "Op13ClockOverlap;"

    if "op13StockCalculate$0()Ljava/lang/Boolean;" in worker_txt and helper_path.is_file():
        return []

    rect_fields = re.findall(r"^\.field ([ \t\w$-]*?) ([A-Za-z0-9_$-]+):Landroid/graphics/Rect;\s*$", worker_txt, re.M)
    ref_fields = re.findall(r"^\.field ([ \t\w$-]*?) ([A-Za-z0-9_$-]+):Ljava/lang/ref/WeakReference;\s*$", worker_txt, re.M)
    rect_pick = next((f for f in rect_fields if f[1] == "checkRect"), rect_fields[0] if len(rect_fields) == 1 else None)
    ref_pick = next((f for f in ref_fields if f[1] == "hierarchyImageViewRef"), ref_fields[0] if len(ref_fields) == 1 else None)
    if rect_pick is None or ref_pick is None:
        raise RuntimeError("Dynamic AOD locator: unable to identify checkRect or hierarchyImageViewRef on worker")

    # Locate the overlap calculation method `()Ljava/lang/Boolean;` on worker
    calc_methods = []
    for m in METHOD_RE.finditer(worker_txt):
        sig = m.group(1).split()[-1]
        body = m.group(2)
        if sig == "calculateUnAlphaPercent()Ljava/lang/Boolean;" or (
            sig.endswith("()Ljava/lang/Boolean;")
            and "Ljava/nio/IntBuffer;" in body
            and "Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;" in body
        ):
            calc_methods.append(m)
    if len(calc_methods) != 1:
        raise RuntimeError(f"Dynamic AOD locator: expected 1 overlap Boolean method on worker, found {len(calc_methods)}")
    calc_m = calc_methods[0]
    orig_header = calc_m.group(1)
    orig_sig = orig_header.split()[-1]
    orig_access = " ".join(orig_header.split()[:-1])

    ctrl_new = ctrl_txt
    ctrl_new, preview_getter = _ensure_field_getter(ctrl_new, ctrl_desc, w_fname, worker_desc, w_flags)
    ctrl_new, map_getter = _ensure_field_getter(ctrl_new, ctrl_desc, map_pick[1], "Ljava/util/Map;", map_pick[0])

    renamed_method = (
        f".method private final op13StockCalculate$0()Ljava/lang/Boolean;\n"
        f"{calc_m.group(2)}.end method\n\n"
        f".method {orig_access} {orig_sig}\n"
        f"    .locals 1\n"
        f"    invoke-direct {{p0}}, {worker_desc}->op13StockCalculate$0()Ljava/lang/Boolean;\n"
        f"    move-result-object v0\n"
        f"    invoke-static {{p0, v0}}, {helper_desc}->afterCalculate({worker_desc}Ljava/lang/Boolean;)Ljava/lang/Boolean;\n"
        f"    move-result-object v0\n"
        f"    return-object v0\n"
        f".end method"
    )
    worker_new = worker_txt[: calc_m.start()] + renamed_method + worker_txt[calc_m.end() :]
    worker_new, rect_getter = _ensure_field_getter(worker_new, worker_desc, rect_pick[1], "Landroid/graphics/Rect;", rect_pick[0])
    worker_new, ref_getter = _ensure_field_getter(worker_new, worker_desc, ref_pick[1], "Ljava/lang/ref/WeakReference;", ref_pick[0])

    helper_txt = _render_dynamic_aod_helper(
        helper_desc=helper_desc,
        worker_desc=worker_desc,
        view_desc=view_desc,
        ctrl_desc=ctrl_desc,
        rect_access=(rect_pick[1], rect_getter),
        ref_access=(ref_pick[1], ref_getter),
        view_ctrl_sig=view_ctrl_sig,
        preview_access=(w_fname, preview_getter),
        map_access=(map_pick[1], map_getter),
        clock_keys=clock_keys,
    )

    changes = [(helper_path, helper_txt), (worker_path, worker_new)]
    if ctrl_new != ctrl_txt:
        changes.append((ctrl_path, ctrl_new))
    return changes


def _dynamic_systemui(trees: list[Path]) -> list[tuple[Path, str]]:
    """DexKit-style semantic discovery for MiuiSystemUI ClockRuntime across arbitrary R8/OTA changes."""
    hits = []
    sig_re = re.compile(r"^[A-Za-z0-9_$-]+\(Ljava/nio/IntBuffer;I+Z*I\)I$")
    for root in trees:
        for p in root.rglob("*.smali"):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "Ljava/nio/IntBuffer;->get(I)I" not in txt:
                continue
            for m in METHOD_RE.finditer(txt):
                hdr_tokens = m.group(1).split()
                sig = hdr_tokens[-1]
                body = m.group(2)
                if (
                    "static" in hdr_tokens[:-1]
                    and sig_re.match(sig)
                    and "Ljava/nio/IntBuffer;->get(I)I" in body
                    and ("Landroid/graphics/Color;->alpha(I)I" in body or "ushr-int/lit8" in body)
                ):
                    hits.append((p, txt, m))
    # Prefer forEachCheckUnPixelInRect if multiple static methods exist
    if len(hits) > 1:
        exact = [h for h in hits if h[2].group(1).split()[-1].startswith("forEachCheckUnPixelInRect(")]
        if len(exact) == 1:
            hits = exact
    if len(hits) != 1:
        raise RuntimeError(f"Dynamic SystemUI locator: expected 1 IntBuffer pixel-count method, found {len(hits)}")

    eval_path, eval_txt, m_target = hits[0]
    full_method = m_target.group(0)
    if 'const-string v1, "com.android.systemui"' in full_method or ":op13_clock_stock" in full_method:
        return []

    layout = register_layout(full_method)
    th_param = f"p{layout['parameter_words'] - 1}"
    if layout["locals"] >= 2:
        r0, r1 = "v0", "v1"
        working = full_method
        th_reg = th_param
    else:
        working, scratch = reserve_locals(full_method, 2)
        r0, r1 = scratch[0], scratch[1]
        th_reg = f"v{layout['locals'] + layout['parameter_words'] - 1}"

    if int(r0[1:]) <= 15 and int(r1[1:]) <= 15:
        guard_lines = [
            f"    if-lez {th_reg}, :op13_clock_stock",
            "    invoke-static {}, Landroid/app/Application;->getProcessName()Ljava/lang/String;",
            f"    move-result-object {r0}",
            f'    const-string {r1}, "com.android.systemui"',
            f"    invoke-virtual {{{r1}, {r0}}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
            f"    move-result {r0}",
            f"    if-eqz {r0}, :op13_clock_stock",
            f"    const/4 {r0}, 0x0",
            f"    return {r0}",
            "    :op13_clock_stock",
        ]
    else:
        guard_lines = [
            f"    if-lez {th_reg}, :op13_clock_stock",
            f'    const-string/jumbo {r0}, "com.android.systemui"',
            "    invoke-static {}, Landroid/app/Application;->getProcessName()Ljava/lang/String;",
            f"    move-result-object {r1}",
            f"    invoke-virtual/range {{{r0} .. {r1}}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
            f"    move-result {r0}",
            f"    if-eqz {r0}, :op13_clock_stock",
            f"    const/16 {r0}, 0x0",
            f"    return {r0}",
            "    :op13_clock_stock",
        ]
    decl_m = re.search(r"(?m)^\s*\.(?:locals|registers)\s+\d+[^\n]*\n", working)
    if not decl_m:
        raise RuntimeError("Dynamic SystemUI locator: missing .locals/.registers")
    insert_at = decl_m.end()
    patched_method = working[:insert_at] + "\n" + "\n".join(guard_lines) + "\n" + working[insert_at:]
    return [(eval_path, eval_txt[: m_target.start()] + patched_method + eval_txt[m_target.end() :])]


def plan_clock_changes(decoded: Path, target: str) -> tuple[list[tuple[Path, str]], str]:
    """Return `(changes, mode)` using stock locator when exact, or dynamic DexKit fallback on OTA drift."""
    stock_mod = _load_stock_clock_mod()
    trees = stock_mod.roots(decoded)
    try:
        stock_fn = {"aod": stock_mod.aod, "systemui": stock_mod.systemui}[target]
        changes = stock_fn(trees)
        return changes, "stock_exact"
    except Exception:
        dyn_trees = smali_roots(decoded) or [decoded]
        dyn_fn = {"aod": _dynamic_aod, "systemui": _dynamic_systemui}[target]
        changes = dyn_fn(dyn_trees)
        return changes, "dynamic_semantic"


def ensure_session_max_version(session: Path) -> dict:
    """Set binary AndroidManifest.xml versionCode = 2147483647 inside an open APK session."""
    session = Path(session)
    manifest_path = session / "decoded/AndroidManifest.xml"
    if not manifest_path.is_file():
        raise RuntimeError(f"Missing binary AndroidManifest.xml in session: {manifest_path}")
    raw = manifest_path.read_bytes()
    patched, info = patch_version(raw, maximum=True)
    if info["versionCode"] != MAX_VERSION:
        raise RuntimeError(f"Failed to set maximum versionCode ({info})")
    changed = patched != raw
    if changed:
        manifest_path.write_bytes(patched)
        entries_file = session / "changed.entries"
        existing = set(entries_file.read_text(encoding="utf-8").splitlines()) if entries_file.exists() else set()
        existing.add("AndroidManifest.xml")
        entries_file.write_text("\n".join(sorted(existing - {""})) + "\n", encoding="utf-8")
    return {"package": info["package"], "versionCode": info["versionCode"], "manifest_updated": changed}
