#!/usr/bin/env python3
"""Patch the current HyperOS clock-depth checks within a decoded APK. No APK I/O."""
import argparse
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

U = "Lcom/miui/keyguard/editor/utils/"
WORKER = U + "CalculateWorker;"
CTRL = U + "HierarchyImageAvoidController;"
VIEW = "Lcom/miui/keyguard/editor/edit/wallpaper/HierarchyImageView;"
HELPER = U + "Op13ClockOverlap;"
EVAL = "Lcom/miui/clock/utils/avoid/DepthAvoidEvaluator;"
UPDATE = "Lcom/android/keyguard/depth/KeyguardDepthInteractor$updateAvoidStatus$1;"
BOOL = "Ljava/lang/Boolean;"
OBJ = "Ljava/lang/Object;"
RECT = "Landroid/graphics/Rect;"
WEAK = "Ljava/lang/ref/WeakReference;"
MAP = "Ljava/util/Map;"
BUF = "Ljava/nio/IntBuffer;"
CALC = "calculateUnAlphaPercent()" + BOOL
CHECK = "checkBitmapInTargetRect()" + BOOL
AFTER = "afterCalculate(" + WORKER + BOOL + ")" + BOOL
COUNT = "forEachCheckUnPixelInRect(" + BUF + "IIIIIIZZI)I"
EDGE = "checkUnAlphaPixelFromEdge(" + BUF + "IIIIII)I"
GET_PROCESS = "Landroid/app/Application;->getProcessName()Ljava/lang/String;"
NAMES = ["hierarchy_check_" + s for s in (
    "small_screen", "small_screen_dual_clock", "large_screen_port",
    "large_screen_port_dual_clock", "large_screen_land", "large_screen_land_dual_clock")]
REG = r"[vp]\d+"
METHODS = re.compile(r"^\.method[ \t]+([^\n]+?)\s*\n(.*?)^\.end method[ \t]*$", re.M | re.S)


class Reject(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise Reject(message)


def methods(text):
    return list(METHODS.finditer(text))


def method(text, sig, flags=()):
    found = [m for m in methods(text) if m[1].split()[-1] == sig]
    need(len(found) == 1, f"{sig}: expected one method, found {len(found)}")
    m = found[0]
    need(set(flags) <= set(m[1].split()[:-1]), f"{sig}: method access changed")
    return m


def field(text, desc, flags=()):
    found = [s.split() for s in text.splitlines() if s.startswith(".field ") and s.split()[-1] == desc]
    need(len(found) == 1 and set(flags) <= set(found[0][1:-1]), f"{desc}: missing/ambiguous/inaccessible field")


def class_decl(text, desc):
    found = re.findall(r"^\.class[ \t]+[^\n]+$", text, re.M)
    need(len(found) == 1 and found[0].split()[-1] == desc, f"{desc}: class declaration mismatch")


def roots(root):
    root = root.absolute()
    need(root.is_dir() and root.resolve() == root, f"unsafe or missing smali root: {root}")
    children = sorted(p for p in root.iterdir() if re.fullmatch(r"smali(?:_classes[1-9]\d*)?", p.name))
    need(all(p.is_dir() and not p.is_symlink() for p in children), "invalid smali directory")
    return children or [root]


def locate(trees, desc, optional=False):
    relative = desc[1:-1] + ".smali"
    paths = [base / relative for base in trees]
    need(all(p.resolve() == p for p in paths), f"{desc}: symlinked class or directory")
    matches = [p for p in paths if p.exists()]
    if optional and not matches:
        return None
    need(len(matches) == 1 and matches[0].is_file(), f"{desc}: expected one file; found {len(matches)}")
    class_decl(matches[0].read_text(encoding="utf8"), desc)
    return matches[0]


def statements(body, catches=False):
    offset = 0
    annotation = False
    for line in body.splitlines(keepends=True):
        start = offset
        offset += len(line)
        s = line.strip()
        if s.startswith(".annotation "):
            annotation = True
        if annotation:
            if s == ".end annotation":
                annotation = False
            continue
        if not s or s[0] == "#" or (s[0] == "." and not (catches and s.startswith(".catch"))):
            continue
        # Smali annotations / debug directives do not execute; preserve original insertion offsets.
        yield start, offset, s.split("    #", 1)[0]


def instructions(body):
    return [(a, b, s) for a, b, s in statements(body) if not s.startswith(":")]


def regbase(body, params):
    found = re.findall(r"^\s*\.(locals|registers)\s+(\d+)\s*$", body, re.M)
    need(len(found) == 1, "method requires one .locals/.registers")
    mode, value = found[0]
    n = int(value) - (params if mode == "registers" else 0)
    need(n >= 0, "invalid register count")
    return n


def param(reg, n):
    if reg[0] == "v" and int(reg[1:]) >= n:
        return "p" + str(int(reg[1:]) - n)
    return reg


def canonical(body, params):
    """Normalize symbolically equivalent labels, baksmali register mode and jumbo strings.

    Keep branch targets, exception ranges, catch types, operands, and every instruction.
    """
    n = regbase(body, params)
    ops = list(statements(body, catches=True))
    labels, pc = {}, 0
    for _, _, s in ops:
        if s.startswith(":"):
            need(s not in labels, "duplicate smali label")
            labels[s] = str(pc)
        elif not s.startswith(".catch"):
            pc += 1
    code, catches = [], []
    for _, _, s in ops:
        if s.startswith(":"):
            continue
        # Limit register/label rewriting to actual instruction operands, not quoted strings.
        prefix, quote, literal = s.partition('"')
        prefix = re.sub(r":([A-Za-z0-9_$-]+)(?![A-Za-z0-9_$/;-])",
                        lambda m: "@" + labels[m[0]] if m[0] in labels else m[0], prefix)
        prefix = re.sub(r"(?<![\w/$;])[vp]\d+\b", lambda m: param(m[0], n), prefix)
        prefix = prefix.replace("const-string/jumbo ", "const-string ")
        item = prefix + quote + literal
        (catches if s.startswith(".catch") else code).append(item)
    return n, code, catches


def helper_matches(text, source):
    class_decl(text, HELPER)
    class_decl(source, HELPER)
    # Extra fields, methods, different access flags, exception ranges or a single broadened key are a mismatch.
    hdr = lambda t: sorted(l.strip() for l in t.splitlines() if l.startswith((".class ", ".super ", ".field ")))
    need(hdr(text) == hdr(source), "helper declarations differ")
    need(sorted(m[1] for m in methods(text)) == sorted(m[1] for m in methods(source)), "helper method set differs")
    for sig, params in [("<clinit>()V", 0), (AFTER, 2)]:
        received = canonical(method(text, sig)[2], params)
        expected = canonical(method(source, sig)[2], params)
        need(received == expected, f"helper implementation differs: {sig}")


def contains(body, *markers):
    for marker in markers:
        need(marker in body, f"unsupported stock behavior: missing {marker}")


def count_ref(body, desc, n):
    amount = sum(s.endswith(", " + desc) and s.startswith("invoke-") for _, _, s in instructions(body))
    need(amount == n, f"{desc}: expected {n} call(s), found {amount}")


def aod(trees):
    worker = locate(trees, WORKER)
    w = worker.read_text(encoding="utf8")
    view = locate(trees, VIEW).read_text(encoding="utf8")
    ctl = locate(trees, CTRL).read_text(encoding="utf8")
    for data, fields in [(w, ["checkRect:" + RECT, "hierarchyImageViewRef:" + WEAK]),
                         (ctl, ["calculateWorker:" + WORKER, "calculateWorkers:" + MAP])]:
        for f in fields:
            field(data, f, ("public", "final"))
    getter = method(view, "getAvoidController()" + CTRL, ("public", "final"))[2]
    contains(getter, VIEW + "->avoidController:" + CTRL, "return-object")
    checktype = method(ctl, "currentCheckType()Ljava/lang/String;")[2]
    for key in NAMES:
        need(checktype.count('"' + key + '"') == 1, f"clock key missing or ambiguous: {key}")
    gate = method(ctl, "checkRectRunnable$lambda$1$lambda$0(" + CTRL + BOOL + ")V")[2]
    contains(gate, CTRL + "->isUserOpenHierarchy:Z", CTRL + "->isUserOpenDepthVideo:Z",
             BOOL + "->booleanValue()Z", CTRL + "->onHierarchyEnableChange(ZZ)V")
    _, gate_ir, _ = canonical(gate, 2)
    gate_sequence = [
        r"iget-boolean (?P<toggle>[vp]\d+), p0, " + re.escape(CTRL + "->isUserOpenHierarchy:Z"),
        r"if-nez (?P=toggle), @\d+",
        r"iget-boolean (?P<video>[vp]\d+), p0, " + re.escape(CTRL + "->isUserOpenDepthVideo:Z"),
        r"if-eqz (?P=video), @\d+"
    ]
    need(len(re.findall("\n".join(gate_sequence), "\n".join(gate_ir))) == 1,
         "stock preview toggle branch changed")
    notify = method(ctl, "notifyScreenshotCheckListener(Lkotlin/coroutines/Continuation;)" + OBJ)[2]
    contains(notify, CTRL + "->unSupportHierarchyTypes:Ljava/util/Set;",
             CTRL + "->screenshotCheckResult:" + MAP, "->onHierarchyCheckEnd(")
    count_ref(notify, MAP + "->put(" + OBJ * 2 + ")" + OBJ, 2)
    _, notify_ir, _ = canonical(notify, 2)
    unsupported = [
        r"iget-object (?P<map>[vp]\d+), p0, " + re.escape(CTRL + "->screenshotCheckResult:" + MAP),
        r"const/4 (?P<value>[vp]\d+), 0x0",
        r"invoke-static \{(?P=value)\}, " + re.escape("Lkotlin/coroutines/jvm/internal/Boxing;->boxBoolean(Z)" + BOOL),
        r"move-result-object (?P<boxed>[vp]\d+)",
        r"invoke-interface \{(?P=map), [vp]\d+, (?P=boxed)\}, " + re.escape(MAP + "->put(" + OBJ * 2 + ")" + OBJ)
    ]
    need(len(re.findall("\n".join(unsupported), "\n".join(notify_ir))) == 1,
         "stock unsupported-layout False assignment changed")
    calc = method(w, CALC, ("public", "final"))[2]
    contains(calc, WORKER + "->bitmapPixelColors:" + BUF, WORKER + "->findUnAlphaPixelFromEdge()I",
             WORKER + "->imageCanUnAlphaPixelCount:I", WORKER + "->videoCanUnAlphaPixelCount:I",
             BOOL + "->valueOf(Z)" + BOOL)
    count_ref(method(w, "get()" + BOOL)[2], WORKER + "->" + CHECK, 1)
    caller = method(w, CHECK, ("public", "final"))
    body = caller[2]
    n = regbase(body, 1)
    contains(body, "Landroid/graphics/drawable/BitmapDrawable;->getBitmap()Landroid/graphics/Bitmap;",
             "->getBitmap()Landroid/graphics/Bitmap;", "->recycle(" + BUF + ")V",
             "checkBitmapInTargetRect: bitmap not ready, skip")
    il = instructions(body)
    count_ref(body, WORKER + "->" + CALC, 1)
    i = next(k for k, (_, _, s) in enumerate(il) if s.endswith(", " + WORKER + "->" + CALC))
    need(0 < i < len(il) - 2, "unexpected calculation placement")
    prev, call, result = [il[k][2] for k in (i-1, i, i+1)]
    one = re.fullmatch(r"invoke-virtual \{(" + REG + r")\}, " + re.escape(WORKER + "->" + CALC), call)
    dest = re.fullmatch(r"move-result-object (" + REG + ")", result)
    need(one and dest and prev == "invoke-virtual {" + one[1] + "}, " + WORKER + "->getBitmapAllPixelsColor()V",
         "stock sampler/result data flow changed")
    this, ret = one[1], dest[1]
    need(param(this, n) == "p0" and param(ret, n) != "p0", "worker receiver not preserved")
    need(n < 16 and ret.startswith("v") and int(ret[1:]) < 16, "unsupported 35c invocation registers")
    invocation = "invoke-static {" + this + ", " + ret + "}, " + HELPER + "->" + AFTER
    source = Path(__file__).with_name("Op13ClockOverlap.smali").read_text(encoding="utf8")
    helper = locate(trees, HELPER, optional=True)
    target = worker.with_name("Op13ClockOverlap.smali")
    after = i + 2
    if helper is not None or HELPER in w:
        need(helper == target and len(il) > after+2 and il[after][2] == invocation and il[after+1][2] == result,
             "partial or unknown clock editor patch")
        need(w.count(HELPER) == 1, "unexpected extra clock helper reference")
        helper_matches(helper.read_text(encoding="utf8"), source)
        after += 2
        patched = True
    else:
        patched = False
    need(il[after][2].startswith("sget-object ") and ", " + WORKER + "->Companion:" in il[after][2],
         "stock buffer cleanup after result changed")
    if patched:
        return []
    at = caller.start(2) + il[i+1][1]
    return [(target, source), (worker, w[:at] + "\n    " + invocation + "\n    " + result + "\n" + w[at:])]


def systemui(trees):
    path = locate(trees, EVAL)
    text = path.read_text(encoding="utf8")
    caller = locate(trees, UPDATE).read_text(encoding="utf8")
    update = method(caller, "invokeSuspend(" + OBJ + ")" + OBJ, ("public", "final"))[2]
    count_ref(update, EVAL + "->" + EDGE, 4)
    count_ref(update, EVAL + "->" + COUNT, 1)
    contains(update, "evaluate: missing isDepthVideo, return true", "evaluate: missing depthBitmap, return true",
             "evaluate: empty avoidRect, return true", EVAL + "->IMAGE_THRESHOLD:",
             EVAL + "->VIDEO_THRESHOLD:", "updateAvoidStatus: ")
    edge = method(text, EDGE, ("public", "static"))[2]
    count_ref(edge, EVAL + "->" + COUNT, 2)
    target = method(text, COUNT, ("public", "static"))
    body = target[2]
    n, ir, _ = canonical(body, 10)
    need(2 <= n <= 246, "unsupported count register allocation")
    contains(body, BUF + "->get(I)I", "Landroid/graphics/Color;->alpha(I)I")
    process = 'const-string v1, "com.android.systemui"'
    prefix = ["if-lez p9, @9", "invoke-static {}, " + GET_PROCESS, "move-result-object v0", process,
              "invoke-virtual {v1, v0}, Ljava/lang/String;->equals(" + OBJ + ")Z", "move-result v0",
              "if-eqz v0, @9", "const/4 v0, 0x0", "return v0"]
    patched = (GET_PROCESS in body or process in body or "op13_clock_stock" in body)
    if patched:
        need(ir[:len(prefix)] == prefix, "partial/unknown lockscreen count guard")
        ir = ir[len(prefix):]
    # The current R8 body first reads the threshold parameter and uses it for both early exits.
    th = re.fullmatch(r"move(?:/from16)? (v\d+), p9", ir[0]) if ir else None
    need(th and ir[1] == "mul-int/2addr p2, p1", "stock threshold/data flow changed")
    for op in ("if-lt", "if-ge"):
        need(any(re.fullmatch(op + r" v\d+, " + th[1] + r", @\d+", s) for s in ir),
             "stock coverage threshold comparison changed")
    need(sum(s.startswith("return ") for s in ir) == 2, "stock count exits changed")
    if patched:
        need(body.count(GET_PROCESS) == 1, "duplicate process guard")
        return []
    label = ":op13_clock_stock"
    need(label not in body, "local label collision")
    at = target.start(2) + instructions(body)[0][0]
    addition = "\n".join("    " + op.replace("@9", label) for op in prefix + [label]) + "\n"
    return [(path, text[:at] + addition + text[at:])]


def write_changes(changes):
    staged = []
    try:
        for p, content in changes:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", newline="\n",
                                              dir=p.parent, prefix=".op13-clock-", delete=False) as f:
                staged.append((Path(f.name), p))
                f.write(content)
            if p.exists():
                shutil.copymode(p, f.name)
            else:
                os.chmod(f.name, 0o644)
        for tmp, final in staged:
            os.replace(tmp, final)
    finally:
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--smali-root", required=True, type=Path)
    cli.add_argument("--target", choices=["aod", "systemui"], required=True)
    action = cli.add_mutually_exclusive_group()
    action.add_argument("--probe", action="store_true", help="read-only: accept supported stock or exact applied state")
    action.add_argument("--check", action="store_true", help="read-only: require the exact applied state")
    args = cli.parse_args()
    trees = roots(args.smali_root)
    changes = {"aod": aod, "systemui": systemui}[args.target](trees)
    if args.check:
        need(not changes, "stock input; patch is not present")
    elif not args.probe:
        write_changes(changes)
    state = ("supported stock" if args.probe else "patched") if changes else "already patched"
    print(f"clock/{args.target}: {state}")


if __name__ == "__main__":
    try:
        main()
    except (Reject, OSError, UnicodeError) as e:
        print(f"clock: {e}", file=sys.stderr)
        sys.exit(1)
