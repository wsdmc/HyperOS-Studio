"""Guard-only cloud branch patches. Standard library; never touches input APKs.

apply(decoded) stages all edits, validates preserved methods, then writes smali and
a small semantic state file. A second invocation revalidates generated code,
remaining safety anchors and exact post-patch instruction counts; markers alone
are never accepted. APK assembly and device validation belong to the caller.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import argparse
import json
import os
import re

STATE = ".guard-cloud-patch-state.json"
VERSION = 4
TAG = "HPG_CLOUD_GUARD_V1"
METHOD_RE = re.compile(r"(?ms)^\.method[^\n]*\n.*?^\.end method[ \t]*(?:\n|$)")


def require(ok, message):
    if not ok:
        raise RuntimeError("Guard patch precondition: " + message)


def one(items, name):
    items = list(items)
    require(len(items) == 1, f"{name}: expected one, got {len(items)}")
    return items[0]


def instructions(body):
    """Ignore formatting/debug metadata, retain executable instructions/labels."""
    output = []
    annotation = 0
    for raw in body.splitlines():
        s = raw.strip()
        if s.startswith(".annotation"):
            annotation += 1
        if annotation:
            if s == ".end annotation":
                annotation -= 1
            continue
        if not s or s.startswith("#"):
            continue
        if s.startswith((".line ", ".local ", ".end local ", ".restart local ",
                         ".param ", ".end param", ".prologue", ".epilogue")):
            continue
        output.append(s)
    return output


def invocations(body):
    return re.findall(r"(?m)^\s*invoke-[^\n]*,\s*(L[^\s]+->[^\s]+)\s*$", body)


def count_exec(body):
    return sum(not x.startswith((".", ":")) for x in instructions(body))


@dataclass
class Method:
    file: "Smali"
    signature: str
    header: str
    body: str

    @property
    def descriptor(self):
        return self.file.cls + "->" + self.signature

    @property
    def code(self):
        return self.file.method(self.signature).body


class Smali:
    def __init__(self, path, root, text=None, cls=None, super_cls=None):
        self.path = path
        self.rel = path.relative_to(root).as_posix()
        if text is None:
            with open(path, "r", encoding="utf-8") as stream:
                self.text = stream.read().replace("\r\n", "\n")
        else:
            self.text = text.replace("\r\n", "\n") if "\r" in text else text
        self.original = self.text
        if cls is not None and super_cls:
            self.cls = cls
            self.super = super_cls
        else:
            self.cls = one(re.findall(r"(?m)^\.class[^\n]* (L[^;\n]+;)\s*$", self.text), self.rel + " class")
            self.super = one(re.findall(r"(?m)^\.super (L[^;\n]+;)\s*$", self.text), self.rel + " superclass")
        self._methods = None
        self._methods_text = None
        self._methods_by_sig = None

    def _ensure_methods(self):
        text = self.text
        if self._methods is None or self._methods_text != text:
            items = []
            by_sig = {}
            if ".method" in text:
                for match in METHOD_RE.finditer(text):
                    body = match.group()
                    nl = body.find("\n")
                    header = body if nl == -1 else body[:nl]
                    sig = one(re.findall(r" (\S+\([^)]*\)\S+)$", header), "method signature")
                    m = Method(self, sig, header, body)
                    items.append(m)
                    by_sig.setdefault(sig, []).append(m)
            self._methods = items
            self._methods_text = text
            self._methods_by_sig = by_sig

    def methods(self):
        self._ensure_methods()
        return iter(self._methods)

    def method(self, signature):
        self._ensure_methods()
        return one(self._methods_by_sig.get(signature, ()), self.cls + "->" + signature)

    def replace(self, method, body):
        current = self.method(method.signature).body
        require(current == method.body, "method changed during staged edits: " + method.descriptor)
        require(self.text.count(current) == 1, "ambiguous replacement " + method.descriptor)
        self.text = self.text.replace(current, body, 1)
        self._methods = None
        self._methods_text = None
        self._methods_by_sig = None


def _walk_guard_smali(root):
    results = []
    for d in sorted(root.glob("smali*")):
        if not d.is_dir():
            continue
        found = []
        stack = [str(d)]
        while stack:
            cur = stack.pop()
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif entry.name.endswith(".smali"):
                        found.append(Path(entry.path))
        found.sort()
        results.extend(found)
    return results


class Patch:
    def __init__(self, root, tree=None):
        self.root = root.resolve()
        if tree is not None:
            owner_by_path = {path: (owner, sup) for owner, (path, sup) in tree.classes.items()}
            self.files = []
            for path, text in tree.files.items():
                owner, sup = owner_by_path.get(path, (None, None))
                self.files.append(Smali(path, self.root, text=text, cls=owner, super_cls=sup))
        else:
            require((self.root / "apktool.yml").is_file(), "expected apktool decoded directory")
            self.files = [Smali(p, self.root) for p in _walk_guard_smali(self.root)]
        require(self.files, "no smali files")
        self.by_cls = {}
        for f in self.files:
            require(f.cls not in self.by_cls, "duplicate class " + f.cls)
            self.by_cls[f.cls] = f
        self.changes = []
        self.records = []
        self.witnesses = []
        self.preserved = {}

    def find(self, name, strings=(), proto=None, cls=None, calls=(), signature=None):
        if cls is not None:
            pool = (self.by_cls[cls],) if cls in self.by_cls else ()
        else:
            pool = self.files
        matches = []
        for f in pool:
            ftext = f.text
            if strings and not all(s in ftext for s in strings):
                continue
            if calls and not all(c in ftext for c in calls):
                continue
            if signature is not None and signature not in ftext:
                continue
            if proto is not None and proto not in ftext:
                continue
            for m in f.methods():
                if ((proto is None or m.signature[m.signature.index("("):] == proto)
                        and (signature is None or m.signature == signature)
                        and all(s in m.body for s in strings)
                        and all(s in m.body for s in calls)):
                    matches.append(m)
        return one(matches, name)

    def preserve(self, method):
        self.preserved[method.descriptor] = (method.file, method.signature, method.body)
        self.witnesses.append({"class": method.file.cls, "signature": method.signature,
                               "strings": [], "calls": [], "exact": instructions(method.body)})

    def witness(self, method, strings=(), calls=()):
        self.witnesses.append({"class": method.file.cls, "signature": method.signature,
                               "strings": list(strings), "calls": list(calls)})

    def commit_method(self, ident, method, new, notes, blocks=(), exact=False,
                      required=(), forbidden=()):
        require(new != method.body, "empty transformation " + ident)
        require(TAG + ":" + ident in new, "missing patch marker " + ident)
        old_calls = invocations(method.body)
        method.file.replace(method, new)
        record = {"id": ident, "file": method.file.rel, "class": method.file.cls,
                  "signature": method.signature, "instruction_count": count_exec(new),
                  "required": list(required), "forbidden": list(forbidden),
                  "blocks": list(blocks), "exact": instructions(new),
                  "before": method.body, "after": new}
        self.records.append(record)
        dexdir = Path(method.file.rel).parts[0]
        dex = "classes.dex" if dexdir == "smali" else dexdir.removeprefix("smali_") + ".dex"
        change = {"id": ident, "methods": [method.descriptor], "dex_entries": [dex],
                  "changed": True, "already_patched": False, "notes": notes,
                  "removed_direct_calls": sorted(set(old_calls) - set(invocations(new)))}
        self.changes.append(change)

    def stub(self, ident, method, lines, notes):
        # Keep method-level annotations (including generic/coroutine metadata).
        annotations = re.findall(r"(?ms)^\s*\.annotation .*?^\s*\.end annotation\s*\n", method.body)
        require(not any(" abstract " in method.header or " native " in method.header for _ in [0]),
                "cannot replace declaration " + method.descriptor)
        body = method.header + "\n    .locals 2\n"
        body += "".join(annotations)
        body += "\n    # " + TAG + ":" + ident + "\n"
        body += "\n".join("    " + l if l else "" for l in lines) + "\n.end method\n"
        self.commit_method(ident, method, body, notes, exact=True)

    def validate(self, records=None, witnesses=None):
        for rec in records if records is not None else self.records:
            f = self.by_cls.get(rec["class"])
            require(f is not None and f.rel == rec["file"], "state class/path mismatch")
            body = f.method(rec["signature"]).body
            require(body.count(TAG + ":" + rec["id"]) == 1, "marker cardinality " + rec["id"])
            require(count_exec(body) == rec["instruction_count"], "instruction count changed: " + rec["id"])
            require(isinstance(rec.get("exact"), list), "missing full post-patch instruction assertion")
            require(instructions(body) == rec["exact"], "generated body changed: " + rec["id"])
            for block in rec["blocks"]:
                require(body.count(block) == 1, "generated block changed: " + rec["id"])
            for s in rec["required"]:
                require(s in body, "missing retained safety anchor " + rec["id"] + ": " + s)
            for s in rec["forbidden"]:
                require(s not in body, "removed behavior returned " + rec["id"] + ": " + s)
            non_payload = re.sub(r"(?ms)^\s*\.(?:packed|sparse)-switch\b.*?^\s*\.end (?:packed|sparse)-switch\b", "", body)
            labels = re.findall(r"(?m)^\s*(:[A-Za-z0-9_$]+)\s*$", non_payload)
            require(len(labels) == len(set(labels)), "duplicate labels " + rec["id"])
            payloads = "\n".join(re.findall(r"(?ms)^\s*\.(?:packed|sparse)-switch\b.*?^\s*\.end (?:packed|sparse)-switch\b", body))
            refs = re.findall(r"(?m)^\s*(?:if-[^\n]*|goto(?:/16|/32)?[^\n]*|(?:packed|sparse)-switch[^\n]*|\.catch[^\n]*)", non_payload)
            for ref in refs + [payloads]:
                for label in re.findall(r":[A-Za-z0-9_$]+", ref):
                    require(label in labels, "dangling branch/catch " + rec["id"] + " " + label)
        for w in witnesses if witnesses is not None else self.witnesses:
            f = self.by_cls.get(w["class"])
            require(f is not None, "missing safety witness class")
            body = f.method(w["signature"]).body
            require(all(s in body for s in w["strings"] + w["calls"]), "safety witness changed")
            if "exact" in w:
                require(instructions(body) == w["exact"], "preserved safety method changed: " + w["class"] + "->" + w["signature"])
        for desc, (f, sig, before) in self.preserved.items():
            require(f.method(sig).body == before, "preserved method changed " + desc)

    def finish(self):
        self.validate()
        for f in self.files:
            if f.text != f.original:
                f.path.write_text(f.text, encoding="utf-8", newline="\n")
        state = {"version": VERSION, "profile": "guard", "records": self.records,
                 "witnesses": self.witnesses, "changes": self.changes}
        (self.root / STATE).write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"profile": "guard", "changed": True, "already_patched": False,
                "changed_entries": sorted({d for c in self.changes for d in c["dex_entries"]}),
                "files": sorted({r["file"] for r in self.records}),
                "changes": self.changes, "runtime_verified": False,
                "limitations": ["Existing report files remain; scan report reads/flush are disabled.",
                                "Persisted WorkManager rows remain; sample worker returns terminal Failure.",
                                "Direct collect action calls throw a deliberate local policy exception.",
                                "Requires APK assembly and device testing; unknown semantic shapes fail closed."]}


def patch_ai(p):
    cls = "Lcom/miui/guardprovider/aiguard/AiGuardService;"
    m = p.find("AI dispatch", cls=cls, signature="onStartCommand(Landroid/content/Intent;II)I",
               strings=('"COMMAND"', '"CAPABILITIES"', '"ai_guard_function_switch"'),
               calls=("Landroid/content/Intent;->getIntExtra(Ljava/lang/String;I)I",))
    for sig in ("onCreate()V", "onDestroy()V", "onBind(Landroid/content/Intent;)Landroid/os/IBinder;"):
        p.preserve(m.file.method(sig))
    # Derive low-register service alias and command/result registers; no register increase.
    alias = one(re.findall(r"move-object(?:/from16)? (v\d+), p0", m.body), "AI this alias")
    matches = list(re.finditer(r'const-string (v\d+), "COMMAND"\s+const/4 (v\d+), 0x0\s+'
                              r'invoke-virtual \{(v\d+), \1, \2\}, Landroid/content/Intent;->getIntExtra\(Ljava/lang/String;I\)I\s+'
                              r'move-result (v\d+)', m.body))
    match = one(matches, "AI command read")
    scratch, command = match.group(1), match.group(4)
    require(int(alias[1:]) < 16 and int(scratch[1:]) < 16 and int(command[1:]) < 16, "AI register width")
    require(m.body[match.end():].lstrip().startswith(f'const-string {scratch}, "CAPABILITIES"'),
            "scratch not immediately redefined")
    block = f"""
    # {TAG}:ai_command_gate
    const/4 {scratch}, 0x1
    if-eq {command}, {scratch}, :hpg_cloud_stop
    const/4 {scratch}, 0x2
    if-ne {command}, {scratch}, :hpg_cloud_continue
    :hpg_cloud_stop
    invoke-virtual {{{alias}}}, Landroid/app/Service;->stopSelf()V
    const/4 {scratch}, 0x2
    return {scratch}
    :hpg_cloud_continue
"""
    new = m.body[:match.end()] + "\n" + block + m.body[match.end():]
    # Deleting our inserted gate must exactly recover the original method.
    require(new.replace("\n" + block, "", 1) == m.body, "AI original path not preserved")
    p.commit_method("ai_command_gate", m, new,
                    "Only COMMAND 1/2 stopSelf and START_NOT_STICKY; command 3 and unknown commands retain original flow; lifecycles unchanged.",
                    blocks=[block], required=['"CAPABILITIES"', '"ai_guard_function_switch"',
                    "invoke-super/range {p0 .. p3}, Landroid/app/Service;->onStartCommand(Landroid/content/Intent;II)I"])
    p.witness(m.file.method("onDestroy()V"), calls=("Landroid/app/Service;->onDestroy()V",))


def _strip_smali_comment(line):
    quoted = False
    escaped = False
    for idx, ch in enumerate(line):
        if ch == '"' and not escaped:
            quoted = not quoted
        elif ch == "#" and not quoted:
            return line[:idx].rstrip()
        escaped = (ch == "\\") and not escaped
    return line.rstrip()


def _analyze_method_registers(header, body):
    """Dalvik CFG definite-assignment and upward-exposed register liveness."""
    sig = one(re.findall(r" (\S+\(([^)]*)\)\S+)$", header), "method signature")
    param_desc = sig[1]
    param_types = re.findall(r"\[*(?:L[^;]+;|[ZBCSIFJD])", param_desc)
    require("".join(param_types) == param_desc, "invalid parameter descriptor")
    pslots = sum(2 if t in ("J", "D") else 1 for t in param_types) + (0 if " static " in header else 1)
    alloc = one(re.findall(r"(?m)^\s*\.(locals|registers)\s+(\d+)\s*$", body), "register allocation")
    nlocals = int(alloc[1]) - (pslots if alloc[0] == "registers" else 0)
    require(nlocals >= 0, "negative local register count")
    total_slots = nlocals + pslots

    def norm_reg(tok):
        tok = tok.strip()
        m = re.fullmatch(r"([vp])(\d+)", tok)
        require(m is not None, "invalid register token: " + tok)
        idx = int(m.group(2)) if m.group(1) == "v" else nlocals + int(m.group(2))
        require(0 <= idx < total_slots, "register out of bounds: " + tok)
        return idx

    def wide_pair(tok):
        idx = norm_reg(tok)
        require(idx + 1 < total_slots, "wide register out of bounds: " + tok)
        return {idx, idx + 1}

    insns = []
    labels = {}
    catches = []
    switch_payloads = {}
    annotation = 0
    in_switch = None
    in_array = False
    last_label = None
    offset = 0
    for raw in body.splitlines(keepends=True):
        line_offset = offset
        offset += len(raw)
        s = raw.strip()
        if s.startswith(".annotation"):
            annotation += 1
        if annotation:
            if s == ".end annotation":
                annotation -= 1
            continue
        if in_switch is not None:
            if s in (".end packed-switch", ".end sparse-switch"):
                in_switch = None
            else:
                clean = _strip_smali_comment(s)
                for tgt in re.findall(r":[A-Za-z0-9_$]+", clean):
                    switch_payloads[in_switch].append(tgt)
            continue
        if in_array:
            if s == ".end array-data":
                in_array = False
            continue
        clean = _strip_smali_comment(s)
        if not clean:
            continue
        if clean.startswith((".packed-switch ", ".sparse-switch")):
            require(last_label is not None, "unlabeled switch payload")
            in_switch = last_label
            switch_payloads[in_switch] = []
            continue
        if clean.startswith(".array-data "):
            in_array = True
            continue
        if clean.startswith((".method ", ".end method", ".locals ", ".registers ",
                             ".line ", ".local ", ".end local ", ".restart local ",
                             ".param ", ".end param", ".prologue", ".epilogue")):
            continue
        if clean.startswith((".catch ", ".catchall ")):
            cm = re.fullmatch(r"\.catch(?: L[^;]+;|all) \{(:[A-Za-z0-9_$]+) \.\. (:[A-Za-z0-9_$]+)\} (:[A-Za-z0-9_$]+)", clean)
            require(cm is not None, "malformed catch directive: " + clean)
            catches.append(cm.groups())
            continue
        if clean.startswith(":"):
            require(re.fullmatch(r":[A-Za-z0-9_$]+", clean) is not None, "invalid label: " + clean)
            labels[clean] = len(insns)
            last_label = clean
            continue
        insns.append((line_offset, clean))

    require(insns, "empty executable method body")
    n = len(insns)
    reads = [set() for _ in range(n)]
    writes = [set() for _ in range(n)]
    normal_succ = [[] for _ in range(n)]
    can_throw = [False] * n
    falls_off = [False] * n

    for i, (_, stmt) in enumerate(insns):
        parts = stmt.split(None, 1)
        op = parts[0]
        rest = parts[1] if len(parts) > 1 else ""
        fallthrough = True
        targets = []
        throws = False
        rset, wset = set(), set()

        if op == "nop":
            pass
        elif op == "return-void":
            fallthrough = False
        elif op in ("return", "return-object"):
            rset = {norm_reg(rest)}
            fallthrough = False
        elif op == "return-wide":
            rset = wide_pair(rest)
            fallthrough = False
        elif op == "throw":
            rset = {norm_reg(rest)}
            fallthrough = False
            throws = True
        elif op in ("goto", "goto/16", "goto/32"):
            fallthrough = False
            targets = [rest.strip()]
        elif op in ("packed-switch", "sparse-switch"):
            r_s, tbl = [x.strip() for x in rest.split(",", 1)]
            rset = {norm_reg(r_s)}
            require(tbl in switch_payloads, "missing switch payload: " + tbl)
            targets = list(switch_payloads[tbl])
        elif op in ("if-eqz", "if-nez", "if-ltz", "if-gez", "if-gtz", "if-lez"):
            r_s, lbl = [x.strip() for x in rest.split(",", 1)]
            rset = {norm_reg(r_s)}
            targets = [lbl]
        elif op in ("if-eq", "if-ne", "if-lt", "if-ge", "if-gt", "if-le"):
            r1, r2, lbl = [x.strip() for x in rest.split(",", 2)]
            rset = {norm_reg(r1), norm_reg(r2)}
            targets = [lbl]
        elif op.startswith(("invoke-", "filled-new-array")):
            bm = re.match(r"\{([^}]*)\}", rest)
            require(bm is not None, "malformed invoke/array register list: " + stmt)
            inner = bm.group(1).strip()
            if ".." in inner:
                a, b = [x.strip() for x in inner.split("..", 1)]
                ia, ib = norm_reg(a), norm_reg(b)
                require(ia <= ib, "reversed register range: " + stmt)
                rset = set(range(ia, ib + 1))
            elif inner:
                rset = {norm_reg(x) for x in inner.split(",")}
            throws = True
        elif op in ("move-result", "move-result-object", "move-exception"):
            wset = {norm_reg(rest)}
        elif op == "move-result-wide":
            wset = wide_pair(rest)
        elif op in ("monitor-enter", "monitor-exit"):
            rset = {norm_reg(rest)}
            throws = True
        elif op == "fill-array-data":
            r_s, _ = rest.split(",", 1)
            rset = {norm_reg(r_s)}
            throws = True
        elif op.startswith("const-wide"):
            r_s, _ = rest.split(",", 1)
            wset = wide_pair(r_s)
        elif op in ("const-string", "const-string/jumbo", "const-class",
                    "const-method-handle", "const-method-type", "new-instance"):
            r_s, _ = rest.split(",", 1)
            wset = {norm_reg(r_s)}
            throws = True
        elif op in ("const/4", "const/16", "const", "const/high16"):
            r_s, _ = rest.split(",", 1)
            wset = {norm_reg(r_s)}
        elif op.startswith("move-wide"):
            r1, r2 = rest.split(",", 1)
            wset = wide_pair(r1)
            rset = wide_pair(r2)
        elif op.startswith("move"):
            r1, r2 = rest.split(",", 1)
            wset = {norm_reg(r1)}
            rset = {norm_reg(r2)}
        elif op == "check-cast":
            r_s, _ = rest.split(",", 1)
            r = norm_reg(r_s)
            rset = {r}
            wset = {r}
            throws = True
        elif op in ("array-length", "new-array", "instance-of"):
            toks = rest.split(",", 2)
            wset = {norm_reg(toks[0])}
            rset = {norm_reg(toks[1])}
            throws = True
        elif op == "sget-wide":
            r_s, _ = rest.split(",", 1)
            wset = wide_pair(r_s)
            throws = True
        elif op.startswith("sget"):
            r_s, _ = rest.split(",", 1)
            wset = {norm_reg(r_s)}
            throws = True
        elif op == "sput-wide":
            r_s, _ = rest.split(",", 1)
            rset = wide_pair(r_s)
            throws = True
        elif op.startswith("sput"):
            r_s, _ = rest.split(",", 1)
            rset = {norm_reg(r_s)}
            throws = True
        elif op == "iget-wide":
            t0, t1, _ = rest.split(",", 2)
            wset = wide_pair(t0)
            rset = {norm_reg(t1)}
            throws = True
        elif op.startswith("iget"):
            t0, t1, _ = rest.split(",", 2)
            wset = {norm_reg(t0)}
            rset = {norm_reg(t1)}
            throws = True
        elif op == "iput-wide":
            t0, t1, _ = rest.split(",", 2)
            rset = wide_pair(t0) | {norm_reg(t1)}
            throws = True
        elif op.startswith("iput"):
            t0, t1, _ = rest.split(",", 2)
            rset = {norm_reg(t0), norm_reg(t1)}
            throws = True
        elif op == "aget-wide":
            t0, t1, t2 = rest.split(",", 2)
            wset = wide_pair(t0)
            rset = {norm_reg(t1), norm_reg(t2)}
            throws = True
        elif op.startswith("aget"):
            t0, t1, t2 = rest.split(",", 2)
            wset = {norm_reg(t0)}
            rset = {norm_reg(t1), norm_reg(t2)}
            throws = True
        elif op == "aput-wide":
            t0, t1, t2 = rest.split(",", 2)
            rset = wide_pair(t0) | {norm_reg(t1), norm_reg(t2)}
            throws = True
        elif op.startswith("aput"):
            t0, t1, t2 = rest.split(",", 2)
            rset = {norm_reg(t0), norm_reg(t1), norm_reg(t2)}
            throws = True
        elif op in ("neg-int", "not-int", "neg-float", "int-to-byte", "int-to-char",
                    "int-to-short", "int-to-float", "float-to-int"):
            r1, r2 = rest.split(",", 1)
            wset = {norm_reg(r1)}
            rset = {norm_reg(r2)}
        elif op in ("int-to-long", "int-to-double", "float-to-long", "float-to-double"):
            r1, r2 = rest.split(",", 1)
            wset = wide_pair(r1)
            rset = {norm_reg(r2)}
        elif op in ("long-to-int", "long-to-float", "double-to-int", "double-to-float"):
            r1, r2 = rest.split(",", 1)
            wset = {norm_reg(r1)}
            rset = wide_pair(r2)
        elif op in ("neg-long", "not-long", "neg-double", "long-to-double", "double-to-long"):
            r1, r2 = rest.split(",", 1)
            wset = wide_pair(r1)
            rset = wide_pair(r2)
        elif op in ("cmpl-float", "cmpg-float"):
            t0, t1, t2 = rest.split(",", 2)
            wset = {norm_reg(t0)}
            rset = {norm_reg(t1), norm_reg(t2)}
        elif op in ("cmp-long", "cmpl-double", "cmpg-double"):
            t0, t1, t2 = rest.split(",", 2)
            wset = {norm_reg(t0)}
            rset = wide_pair(t1) | wide_pair(t2)
        elif op in ("shl-long/2addr", "shr-long/2addr", "ushr-long/2addr"):
            r1, r2 = rest.split(",", 1)
            wset = wide_pair(r1)
            rset = wset | {norm_reg(r2)}
        elif op.endswith(("-long/2addr", "-double/2addr")):
            r1, r2 = rest.split(",", 1)
            wset = wide_pair(r1)
            rset = wset | wide_pair(r2)
            throws = op.startswith(("div-long", "rem-long"))
        elif op.endswith(("-int/2addr", "-float/2addr")):
            r1, r2 = rest.split(",", 1)
            a = norm_reg(r1)
            wset = {a}
            rset = {a, norm_reg(r2)}
            throws = op.startswith(("div-int", "rem-int"))
        elif op.endswith(("/lit8", "/lit16")):
            t0, t1, _ = rest.split(",", 2)
            wset = {norm_reg(t0)}
            rset = {norm_reg(t1)}
            throws = op.startswith(("div-int", "rem-int"))
        elif op in ("shl-long", "shr-long", "ushr-long"):
            t0, t1, t2 = rest.split(",", 2)
            wset = wide_pair(t0)
            rset = wide_pair(t1) | {norm_reg(t2)}
        elif re.fullmatch(r"(?:add|sub|mul|div|rem|and|or|xor)-(?:long|double)", op):
            t0, t1, t2 = rest.split(",", 2)
            wset = wide_pair(t0)
            rset = wide_pair(t1) | wide_pair(t2)
            throws = op in ("div-long", "rem-long")
        elif re.fullmatch(r"(?:add|sub|mul|div|rem|and|or|xor|shl|shr|ushr)-(?:int|float)", op):
            t0, t1, t2 = rest.split(",", 2)
            wset = {norm_reg(t0)}
            rset = {norm_reg(t1), norm_reg(t2)}
            throws = op in ("div-int", "rem-int")
        else:
            require(False, "unsupported Dalvik opcode in register analysis: " + op)

        reads[i] = rset
        writes[i] = wset
        can_throw[i] = throws
        succs = []
        if fallthrough:
            if i + 1 < n:
                succs.append(i + 1)
            else:
                falls_off[i] = True
        for tgt in targets:
            require(tgt in labels, "unresolved branch target: " + tgt)
            succs.append(labels[tgt])
        normal_succ[i] = succs

    catch_succ = [[] for _ in range(n)]
    for s_lbl, e_lbl, h_lbl in catches:
        require(s_lbl in labels and e_lbl in labels and h_lbl in labels, "unresolved catch label")
        sp, ep, hp = labels[s_lbl], labels[e_lbl], labels[h_lbl]
        require(sp <= ep, "reversed catch range")
        for idx in range(sp, ep):
            if can_throw[idx] and hp not in catch_succ[idx]:
                catch_succ[idx].append(hp)

    in_def = [None] * n
    in_def[0] = set(range(nlocals, total_slots))
    work = [0]
    while work:
        i = work.pop()
        cur_in = in_def[i]
        cur_out = cur_in | writes[i]
        for s in normal_succ[i]:
            if in_def[s] is None:
                in_def[s] = set(cur_out)
                work.append(s)
            elif not (cur_out >= in_def[s]):
                in_def[s] &= cur_out
                work.append(s)
        for h in catch_succ[i]:
            if in_def[h] is None:
                in_def[h] = set(cur_in)
                work.append(h)
            elif not (cur_in >= in_def[h]):
                in_def[h] &= cur_in
                work.append(h)

    for i in range(n):
        if in_def[i] is not None:
            require(not falls_off[i], "instruction falls off end of method: " + insns[i][1])
            undef = reads[i] - in_def[i]
            require(not undef, f"uninitialized register read at {insns[i][1]}: {sorted(undef)}")

    ue_in = [set() for _ in range(n)]
    changed = True
    while changed:
        changed = False
        for i in range(n - 1, -1, -1):
            after_normal = set()
            for s in normal_succ[i]:
                after_normal |= ue_in[s]
            after_catch = set()
            for h in catch_succ[i]:
                after_catch |= ue_in[h]
            new_ue = reads[i] | (after_normal - writes[i]) | after_catch
            if new_ue != ue_in[i]:
                ue_in[i] = new_ue
                changed = True

    return {
        "nlocals": nlocals,
        "insns": insns,
        "labels": labels,
        "writes": writes,
        "in_def": in_def,
        "ue_in": ue_in,
        "reg_name": lambda idx: f"v{idx}" if idx < nlocals else f"p{idx - nlocals}",
        "norm_reg": norm_reg,
    }


def patch_feedback(p):
    # Interface owning both endpoints must be one class and both are actually called.
    api = one((f for f in p.files if '"/aiVideo/pcc/rbi"' in f.text
               and '"/ai/audio/text/pcc/rbi"' in f.text), "feedback endpoint interface")
    m = p.find("audio/video feedback", signature="run()V", strings=("AlertActivity_Feedback", "submitFeedback:"))
    calls = [x for x in invocations(m.body) if x.startswith(api.cls + "->")]
    require(len(calls) == 2, "feedback must have two endpoint calls")
    fields = re.findall(rf"iget-object (\w+), p0, {re.escape(m.file.cls)}->[^:\n]+:Landroid/content/Context;", m.body)
    context = one(fields, "feedback context field register")
    field_ref = one(re.findall(rf"iget-object {context}, p0, ({re.escape(m.file.cls)}->[^:\n]+:Landroid/content/Context;)", m.body), "context ref")
    clean = one(list(re.finditer(r"invoke-static \{(\w+)\}, (L[^;]+;->[^(]+\(Landroid/content/Context;\)(L[^;]+;))\s+move-result-object (\w+)", m.body)), "feedback cleanup getter")
    require(clean.group(1) == context, "cleanup getter context")
    holder_cls = clean.group(3)
    obj = clean.group(4)
    tail = m.body[clean.end():]
    if "Ljava/nio/file/Files;->deleteIfExists(Ljava/nio/file/Path;)Z" in tail:
        filefields = re.findall(rf"iget-object (\w+), {obj}, ({re.escape(holder_cls)}->[^:]+:Ljava/nio/file/Path;)", tail)
        require(len(filefields) == 2 and m.body.count("Files;->deleteIfExists") == 2, "feedback cleanup fields")
        path_fields = [field for _, field in filefields]
        buf_fields = []
    else:
        require("Files;->deleteIfExists" not in m.body, "unexpected inline feedback cleanup")
        helper_sig = one(re.findall(rf"invoke-(?:virtual|direct) \{{{obj}\}}, {re.escape(holder_cls)}->([^\s(]+\(\)V)", tail),
                         "feedback cleanup helper call")
        holder = p.by_cls.get(holder_cls)
        require(holder is not None, "missing feedback cleanup holder")
        helper = holder.method(helper_sig)
        require(" static " not in helper.header, "feedback cleanup helper must be instance method")
        path_fields = re.findall(rf"iget-object \w+, p0, ({re.escape(holder_cls)}->[^:\n]+:Ljava/nio/file/Path;)", helper.body)
        buf_fields = re.findall(rf"iget-object \w+, p0, ({re.escape(holder_cls)}->[^:\n]+:Ljava/lang/StringBuffer;)", helper.body)
        require(len(path_fields) == 2 and len(set(path_fields)) == 2
                and helper.body.count("Ljava/nio/file/Files;->deleteIfExists(Ljava/nio/file/Path;)Z") == 2,
                "feedback helper path cleanup")
        require(len(buf_fields) <= 1
                and helper.body.count("Ljava/lang/StringBuffer;->setLength(I)V") == len(buf_fields),
                "feedback helper buffer cleanup")
        if buf_fields:
            require(re.search(r"const(?:/4|/16)? \w+, 0x0\s+invoke-virtual \{\w+, \w+\}, Ljava/lang/StringBuffer;->setLength\(I\)V",
                              helper.body) is not None, "feedback helper buffer reset")
        allowed_calls = {"Ljava/nio/file/Files;->deleteIfExists(Ljava/nio/file/Path;)Z"}
        if buf_fields:
            allowed_calls.add("Ljava/lang/StringBuffer;->setLength(I)V")
        require(set(invocations(helper.body)) == allowed_calls, "feedback helper unexpected calls")
        for fref in path_fields + buf_fields:
            fname = fref.split("->", 1)[1]
            fdecl = one(re.findall(rf"(?m)^\.field([^\n]*)\s+{re.escape(fname)}\s*$", holder.text),
                        "feedback cleanup field declaration")
            if holder.rel.split("/", 1)[0] != m.file.rel.split("/", 1)[0] or holder.cls.rsplit("/", 1)[0] != m.file.cls.rsplit("/", 1)[0]:
                require(" public " in fdecl + " ", "feedback cleanup field not accessible across DEX/package")
        p.preserve(helper)
    # Separate catches guarantee a failure deleting one file/buffer does not skip the others.
    lines = [f"iget-object v0, p0, {field_ref}",
             ":hpg_get_paths", f"invoke-static {{v0}}, {clean.group(2)}",
             "move-result-object v0", ":hpg_get_paths_end",
             ".catch Ljava/lang/Exception; {:hpg_get_paths .. :hpg_get_paths_end} :hpg_done"]
    for i, field in enumerate(path_fields):
        lines += [f":hpg_delete_{i}", f"iget-object v1, v0, {field}",
                  "invoke-static {v1}, Ljava/nio/file/Files;->deleteIfExists(Ljava/nio/file/Path;)Z",
                  f":hpg_delete_{i}_end",
                  f".catch Ljava/lang/Exception; {{:hpg_delete_{i} .. :hpg_delete_{i}_end}} :hpg_delete_{i}_caught",
                  f"goto :hpg_delete_{i}_next", f":hpg_delete_{i}_caught", "move-exception v1",
                  f":hpg_delete_{i}_next"]
    for i, field in enumerate(buf_fields):
        lines += [f":hpg_clear_{i}", f"iget-object v1, v0, {field}",
                  "const/4 v0, 0x0",
                  "invoke-virtual {v1, v0}, Ljava/lang/StringBuffer;->setLength(I)V",
                  f":hpg_clear_{i}_end",
                  f".catch Ljava/lang/Exception; {{:hpg_clear_{i} .. :hpg_clear_{i}_end}} :hpg_clear_{i}_caught",
                  f"goto :hpg_clear_{i}_next", f":hpg_clear_{i}_caught", "move-exception v1",
                  f":hpg_clear_{i}_next"]
    # Exception handler target must start with move-exception, not return.
    lines += ["return-void", ":hpg_done", "move-exception v1", "return-void"]
    p.stub("feedback_cleanup_only", m, lines, "Removed both feedback submissions and payload reads; preserved original audio/video paths and independently attempted deletion.")
    for endpoint in api.methods():
        p.witness(endpoint, strings=("/pcc/rbi",))


def patch_inventory(p):
    enum = p.find("app inventory enumerate", strings=("AntiDefraudAppManager", "getUnSystemAppList error,"),
                  calls=("Landroid/content/pm/PackageManager;->getInstalledPackages(I)Ljava/util/List;",))
    require(" static " in enum.header and enum.signature.endswith(")Ljava/util/ArrayList;"), "inventory shape")
    payload = p.find("app inventory payload", cls=enum.file.cls,
                     proto="(Ljava/util/ArrayList;)Ljava/lang/String;", strings=('"biz_id"', '"virus_scan"', '"uuid"'))
    update = p.find("app inventory update", cls=enum.file.cls, proto="(Landroid/content/Context;)V",
                    strings=("updateAllDetectApps error,",), calls=(enum.descriptor, payload.descriptor))
    local = p.find("existing local app status", cls=enum.file.cls, proto="(Ljava/lang/String;)Ljava/lang/String;")
    p.preserve(local)
    p.witness(local, calls=invocations(local.body)[:1])
    p.stub("inventory_enumerate", enum, ["new-instance v0, Ljava/util/ArrayList;",
          "invoke-direct {v0}, Ljava/util/ArrayList;-><init>()V", "return-object v0"],
           "Stop only cloud inventory enumeration; local package APIs elsewhere untouched.")
    p.stub("inventory_payload", payload, ["const/4 v0, 0x0", "return-object v0"],
           "No flash inventory request construction or transport; null represents no cloud result.")
    p.stub("inventory_update", update, ["return-void"],
           "Stop all dedicated update callers; existing local cached lookup unchanged, cloud list no longer refreshes.")


def patch_scan(p):
    pending = p.find("scan pending store", proto="()Ljava/util/List;",
                     strings=("parseOrDrop(Ljava/io/File;)Lcom/miui/guardprovider/sdk/android/report/ReportStore$PendingReport;",))
    flush = one((m for m in pending.file.methods() if m.signature.endswith(")Ljava/lang/Object;")
                 and pending.descriptor in m.body), "scan flush caller")
    unit = p.find("Kotlin Unit", signature="toString()Ljava/lang/String;", strings=('"kotlin.Unit"',))
    field = one(re.findall(rf"(?m)^\.field[^\n]*\bstatic\b[^\n]* ([^:\s]+):{re.escape(unit.file.cls)}\s*$", unit.file.text), "Unit singleton")
    p.witness(unit, strings=('"kotlin.Unit"',))
    merge = p.find("scan merge/persistence", proto="(Ljava/lang/Object;)Ljava/lang/Object;",
                   strings=("Scan result:(", "Failed to persist report", ".json.tmp"),
                   calls=("Ljava/io/File;->renameTo(Ljava/io/File;)Z",))
    body = merge.body
    # Keep exception check, original app objects and local merge suffix byte-for-byte.
    # Locate persistence leading iget chain by ReportStore field type, allowing an erased
    # continuation field check-cast when R8 merges coroutine continuations.
    lead = one(list(re.finditer(rf"(?m)^    iget-object (\w+), \1, {re.escape(merge.file.cls)}->[^:]+:L[^;]+;\s+"
                                rf"(?:check-cast \1, (L[^;]+;)\s+)?"
                                rf"iget-object \1, \1, (L[^;]+;)->[^:]+:{re.escape(pending.file.cls)}", body)),
               "merge report store access")
    require(lead.group(2) is None or lead.group(2) == lead.group(3), "merge continuation cast mismatch")
    cutoff = body.index('"Failed to persist report"')
    suffix_m = one(list(re.finditer(r"(?m)^    sget-object (\w+), (L[^;]+;)->[^:]+:\2\s+"
                                    r"invoke-virtual \{(\w+)\}, Ljava/lang/Object;->getClass\(\)Ljava/lang/Class;", body[cutoff:])),
                   "merge suffix start")
    suffix_start = cutoff + suffix_m.start()
    require(lead.end() < cutoff < suffix_start, "merge persistence slice bounds")
    removed = body[lead.start():suffix_start]
    require("FileOutputStream;" in removed and "renameTo" in removed, "persistence block")
    suffix = body[suffix_start:]
    inst = one(list(re.finditer(r"invoke-virtual \{(\w+)\}, Ljava/lang/Object;->getClass\(\)Ljava/lang/Class;\s+"
                                r"instance-of (\w+), \1, (L[^;]+;)", body[lead.end():suffix_start])),
               "merge result type guard")
    app_reg, flag_reg, threat_cls = inst.group(1), inst.group(2), inst.group(3)
    require(f"{threat_cls}->getThreatInfo()Ljava/util/List;" in suffix
            and "ThreatInfo;->isIntercept$flamingo_android()Z" in suffix
            and "BlackGrayInfo;->isIntercept$flamingo_android()Z" in suffix
            and "return-object" in suffix, "local merge suffix")
    removed_labels = set(re.findall(r"(?m)^\s*(:[A-Za-z0-9_$]+)\s*$", removed))
    outside_text = body[:lead.start()] + suffix
    for lbl in removed_labels:
        require(re.search(re.escape(lbl) + r"(?![A-Za-z0-9_$])", outside_text) is None,
                "external branch into removed persistence block: " + lbl)

    cfg = _analyze_method_registers(merge.header, body)
    lead_idx = one([i for i, (off, _) in enumerate(cfg["insns"]) if off >= lead.start()][:1], "lead instruction index")
    suffix_idx = one([i for i, (off, _) in enumerate(cfg["insns"]) if off >= suffix_start][:1], "suffix instruction index")
    require(cfg["in_def"][lead_idx] is not None and cfg["in_def"][suffix_idx] is not None,
            "persistence block unreachable")
    flag_slot = cfg["norm_reg"](flag_reg)
    defined_after_guard = cfg["in_def"][lead_idx] | {flag_slot}
    missing_slots = sorted(cfg["ue_in"][suffix_idx] - defined_after_guard)
    init_lines = []
    for slot in missing_slots:
        require(slot < cfg["nlocals"], "unexpected parameter register initialized in persistence block")
        require(slot in cfg["in_def"][suffix_idx], "suffix register not definitely assigned before suffix")
        reg = cfg["reg_name"](slot)
        const_vals = set()
        for idx in range(lead_idx, suffix_idx):
            if slot in cfg["writes"][idx]:
                stmt = cfg["insns"][idx][1]
                cm = re.fullmatch(rf"const(?:/4|/16)? {re.escape(reg)}, (-?0x[0-9a-fA-F]+)", stmt)
                require(cm is not None, f"non-constant initialization of live register {reg}: {stmt}")
                const_vals.add((int(cm.group(1), 16), cm.group(1)))
        cval, clit = one(const_vals, f"live constant initialization for {reg}")
        if slot < 16 and -8 <= cval <= 7:
            init_lines.append(f"const/4 {reg}, {clit}")
        else:
            require(-32768 <= cval <= 32767, f"live constant width out of const/16 range for {reg}")
            init_lines.append(f"const/16 {reg}, {clit}")

    gen_lines = [
        f"invoke-virtual {{{app_reg}}}, Ljava/lang/Object;->getClass()Ljava/lang/Class;",
        f"instance-of {flag_reg}, {app_reg}, {threat_cls}",
        *init_lines,
    ]
    inst_text = "\n\n    ".join(gen_lines)
    block = f"    # {TAG}:scan_persistence_removed\n    {inst_text}\n\n"
    new = body[:lead.start()] + block + suffix
    _analyze_method_registers(merge.header, new)
    p.commit_method("scan_persistence_removed", merge, new,
                    "Removed only report serialization/write/rename/error block; local type flag and entire risk merge suffix preserved.",
                    blocks=[block], required=("ThreatInfo;->isIntercept$flamingo_android()Z",
                    "BlackGrayInfo;->isIntercept$flamingo_android()Z"),
                    forbidden=("Ljava/io/FileOutputStream;", "Ljava/io/File;->renameTo", '"uuid"', '"payload"'))
    p.stub("scan_flush_unit", flush, [f"sget-object v0, {unit.file.cls}->{field}:{unit.file.cls}", "return-object v0"],
           "Stop reading/transmitting/deleting pending reports; return actual coroutine Unit. Existing dedicated queue files remain.")
    p.witness(pending, strings=("parseOrDrop",))


def patch_device(p):
    app = "Lcom/miui/guardprovider/GuardApplication;"
    m = p.find("device state launch", cls=app, signature="onCreate()V", strings=('"device_state_check"',),
               calls=("Ljava/lang/Thread;->start()V",))
    block = one(list(re.finditer(r"(?ms)^    new-instance (\w+), Ljava/lang/Thread;\s+"
        r"new-instance (\w+), (L[^;]+;)\s+"
        r"const(?:/4|/16)? (\w+), (0x[0-9a-f]+)\s+"
        r"invoke-direct \{\2, \4\}, \3-><init>\(I\)V\s+"
        r"iput-object p0, \2, \3->[^:]+:Ljava/lang/Object;\s+"
        r"invoke-static \{\}, Ljava/lang/invoke/VarHandle;->storeStoreFence\(\)V\s+"
        r'const-string (\w+), "device_state_check"\s+'
        r"invoke-direct \{\1, \2, \6\}, Ljava/lang/Thread;-><init>\(Ljava/lang/Runnable;Ljava/lang/String;\)V\s+"
        r"invoke-virtual \{\1\}, Ljava/lang/Thread;->start\(\)V", m.body)), "device dedicated launch block")
    runner = p.by_cls[block.group(3)].method("run()V")
    require('"DeviceStateReporter"' in runner.body and '"device_state"' in runner.body, "device runnable identity")
    table = one(list(re.finditer(r"(?ms)\.packed-switch (0x[0-9a-f]+)\n(.*?)\.end packed-switch", runner.body)), "Runnable switch table")
    labels = re.findall(r":\w+", table.group(2))
    idx = int(block.group(5), 16) - int(table.group(1), 16)
    require(0 <= idx < len(labels), "Runnable discriminator")
    target = labels[idx]
    start = runner.body.index("\n    " + target + "\n")
    nextcase = re.search(r"\n    :pswitch_[^\n]+\n", runner.body[start + len(target) + 6:])
    stop = start + len(target) + 6 + nextcase.start() if nextcase else runner.body.index(".packed-switch")
    branch = runner.body[start:stop]
    require('"device_state"' in branch and '"DeviceStateReporter"' in branch, "selected Runnable case is not telemetry")
    require("putInt" not in branch and "putString" not in branch and "startActivity" not in branch, "unexpected local state side effect")
    p.preserve(runner)
    p.witness(runner, strings=('"device_state"', '"DeviceStateReporter"'))
    repl = "    # " + TAG + ":device_state_launch_removed"
    new = m.body[:block.start()] + repl + m.body[block.end():]
    p.commit_method("device_state_launch_removed", m, new,
                    "Only verified device_state Runnable construction/start removed; all remaining application initialization and shared Runnable unchanged.",
                    blocks=[repl], required=("isAllowConnectNetwork(Landroid/content/Context;)Z",),
                    forbidden=('"device_state_check"',))


def patch_remote(p):
    collect = p.find("collect APK action",
                     strings=("missing required arg: pkg", "upload scheduled:", "check API exception"))
    require(collect.signature.split(")", 1)[0].endswith("(Landroid/content/Context;Ljava/lang/Object;"),
            "collect action parameter shape")
    require('name = "collect_package"' in collect.file.text, "action annotation must bind sample command")
    registry = one((m for f in p.files if "GeneratedActionRegistry;" == f.cls.split("/")[-1]
                    for m in f.methods()
                    if f"new-instance" in m.body and collect.file.cls + "-><init>()V" in m.body),
                   "generated action registry")
    p.witness(registry, calls=(collect.file.cls + "-><init>()V",))
    actionif = one(re.findall(r"(?m)^\.implements (L[^;]+;)", collect.file.text), "sample action interface")
    interface_method = actionif + "->" + collect.signature
    wrapper = p.find("action wrapper", strings=("unknown command:", "ActionDispatcher"), calls=(interface_method,))
    require(".catch Ljava/lang/Exception;" in wrapper.body, "direct sample rejection must be caught by dispatcher")
    p.witness(wrapper, strings=("unknown command:", "ActionDispatcher"), calls=(interface_method,))
    dispatch = p.find("signed action loops", signature="run()V",
                      strings=("[pipeline] stopping due to failure at ", "[ordered] ", "validation failed:"),
                      calls=(wrapper.descriptor,))
    # Verify actual ECDSA validation invocation precedes both action loops.
    verifier = p.find("ECDSA verifier", strings=('"SHA256withECDSA"', "signature verification failed",
                                                "message lifetime exceeds 3600000ms"))
    require(verifier.descriptor in dispatch.body, "dispatcher does not call signature verifier")
    require(dispatch.body.index(verifier.descriptor) < dispatch.body.index(wrapper.descriptor), "signature ordering")
    p.preserve(verifier)
    p.witness(verifier, strings=('"SHA256withECDSA"', "message lifetime exceeds 3600000ms"),
              calls=("Ljava/security/Signature;->verify([B)Z",))
    p.preserve(wrapper)

    original = dispatch.body
    locals_match = one(list(re.finditer(r"(?m)^    \.locals (\d+)$", original)), "dispatcher locals")
    nlocals = int(locals_match.group(1))
    require(nlocals < 15, "dispatcher needs low register for per-batch skip flag")
    regs = [int(x) for x in re.findall(r"\bv(\d+)\b", original)]
    require(max(regs) < nlocals, "dispatcher uses parameter through explicit v register alias")
    flag = f"v{nlocals}"
    new = original[:locals_match.start(1)] + str(nlocals + 1) + original[locals_match.end(1):]
    init = f"\n    # {TAG}:remote_dispatch_skip\n    const/4 {flag}, 0x0\n"
    at = new.index("\n", new.index(".locals ")) + 1
    new = new[:at] + init + new[at:]
    # wrapper second parameter class is action spec; getAction is bound through wrapper map lookup.
    spec = one(re.findall(r"\(Landroid/content/Context;(L[^;]+;)\)", wrapper.signature), "action spec type")
    getter = one(set(re.findall(rf"invoke-virtual \{{p1\}}, ({re.escape(spec)}->[^(\s]+\(\)Ljava/lang/String;)",
                              wrapper.body)), "action name getter")
    callpattern = re.compile(rf"invoke-static \{{(\w+), (\w+)\}}, {re.escape(wrapper.descriptor)}\s+move-result-object (\w+)")
    calls = list(callpattern.finditer(new))
    require(len(calls) == 2, "must locate ordered and pipeline invokes")
    blocks = [init]
    for i, call in reversed(list(enumerate(calls))):
        actionreg, outreg = call.group(2), call.group(3)
        previous = new[:call.start()]
        # Each body has a preceding iterator test label; jumping there advances next iteration.
        loop = list(re.finditer(r"(?m)^    (:\w+)\n\s+invoke-interface \{(\w+)\}, Ljava/util/Iterator;->hasNext\(\)Z", previous))
        test = one(loop[-1:], "action loop test")
        label, itreg = test.group(1), test.group(2)
        bodyprefix = previous[test.end():]
        require(f"invoke-interface {{{itreg}}}, Ljava/util/Iterator;->next()Ljava/lang/Object;" in bodyprefix
                and f"check-cast {actionreg}, {spec}" in bodyprefix, "skip must follow iterator advancement")
        require(actionreg != outreg, "action overwritten by scratch")
        # One additional temp is guaranteed to be defined before its first original read.
        scratch = f"v{int(outreg[1:]) + 1}"
        require(int(scratch[1:]) < nlocals and scratch not in (actionreg, itreg), "scratch width/liveness")
        suffix_lines = new[call.end():].splitlines()
        first = one([l.strip() for l in suffix_lines if re.search(r"\b" + scratch + r"\b", l)][:1], "temp definition")
        require(first.startswith(("move-result-object " + scratch, "new-instance " + scratch + ",")),
                "dispatcher scratch is live after inserted guard")
        block = f"""    invoke-virtual {{{actionreg}}}, {getter}
    move-result-object {outreg}
    const-string {scratch}, "collect_package"
    invoke-virtual {{{scratch}, {outreg}}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result {outreg}
    if-eqz {outreg}, :hpg_collect_execute_{i}
    const/4 {flag}, 0x1
    const-string {outreg}, "PrivacyGuard"
    const-string {scratch}, "collect_package skipped by local privacy policy"
    invoke-static {{{outreg}, {scratch}}}, Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I
    goto/16 {label}
    :hpg_collect_execute_{i}
    """
        # Reuse indentation already present before original invoke.
        new = new[:call.start()] + block.lstrip() + new[call.start():]
        blocks.append(block.lstrip())

    # The normal ACK call is identified from common post-loop label and payload getter.
    ack = one(list(re.finditer(r"(?m)^    iget-object (\w+), (\w+), (L[^;]+;)->[^:]+:Ljava/lang/String;\s+"
         r"invoke-virtual \{(\w+), \1, p0, (\w+), (\w+)\}, (L[^;]+;->[^(]+\(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;Ljava/util/List;\)V)",
         new)), "normal batch result callback")
    result_list = ack.group(6)
    temp = ack.group(1)  # immediately overwritten by original getter on retained path
    ackblock = f"""    if-eqz {flag}, :hpg_batch_ack
    invoke-virtual {{{result_list}}}, Ljava/util/ArrayList;->isEmpty()Z
    move-result {temp}
    if-eqz {temp}, :hpg_batch_ack
    return-void
    :hpg_batch_ack
"""
    new = new[:ack.start()] + ackblock + new[ack.start():]
    blocks.append(ackblock)
    require(new.count(wrapper.descriptor) == 2, "other action calls lost")
    require(new.count(ack.group(7)) == original.count(ack.group(7)), "normal/error callbacks changed")
    p.commit_method("remote_dispatch_skip", dispatch, new,
                    "After signature validation skip only annotated collect_package in both loops; iterator advances normally; mixed-batch other results and failure ACKs unchanged. Suppress empty ACK only when local skip flag is set.",
                    blocks=blocks, required=(verifier.descriptor, wrapper.descriptor,
                    "[pipeline] stopping due to failure at ", "_dispatch_error", ack.group(7)))

    worker = p.find("sample WorkManager worker",
                    strings=('"upload rejected ("', '"server error ("', '"upload completed: "',
                             "lock timeout (409)", '"uploadUrl"', '"apkHash"'))
    require(worker.file.super == "Landroidx/work/Worker;" and " static " not in worker.header, "worker class/kind")
    require(worker.signature[worker.signature.index("("):].startswith("()L"), "worker parameters")
    rettype = worker.signature.split(")", 1)[1]
    failure = one((f for f in p.files if f.super == rettype and "Failure {mOutputData=" in f.text), "WorkManager Failure subtype")
    constructor = failure.method("<init>()V")
    p.witness(constructor, calls=("Ljava/lang/Object;-><init>()V",))
    p.stub("sample_worker_failure", worker, [f"new-instance v0, {failure.cls}",
           f"invoke-direct {{v0}}, {failure.cls}-><init>()V", "return-object v0"],
           "Existing sample work returns actual terminal Failure; no retry, upload, fake success or Work DB wipe.")
    p.stub("sample_action_reject", collect,
           ["new-instance v0, Ljava/lang/UnsupportedOperationException;",
            'const-string v1, "collect_package disabled by local privacy policy"',
            "invoke-direct {v0, v1}, Ljava/lang/UnsupportedOperationException;-><init>(Ljava/lang/String;)V",
            "throw v0"],
           "Direct sample-action fallback deliberately rejects locally before package reads; normal signed loop skips it, and original generic wrapper catches exceptions.")


def build_plan(p):
    """Run the same complete locators on first application and every replay."""
    require(not any(TAG in f.text for f in p.files), "found partial patch markers without valid state")
    patch_ai(p)
    patch_feedback(p)
    patch_inventory(p)
    patch_scan(p)
    patch_device(p)
    patch_remote(p)
    require(len(p.records) == 11, "unexpected patch count")
    p.validate()


def replay(p, state):
    require(isinstance(state, dict) and state.get("version") == VERSION
            and state.get("profile") == "guard",
            "unsupported saved state; rebuild from the original APK")
    records = state.get("records")
    require(isinstance(records, list) and len(records) == 11, "incomplete saved patch manifest")
    require(isinstance(state.get("witnesses"), list) and isinstance(state.get("changes"), list),
            "invalid saved witnesses/changes")
    seen = set()
    # Verify every saved target before restoring any evidence in memory.
    restored = []
    for rec in records:
        require(isinstance(rec, dict) and all(k in rec for k in
                ("id", "file", "class", "signature", "instruction_count", "required",
                 "forbidden", "blocks", "exact", "before", "after")), "malformed saved target")
        identity = (rec["class"], rec["signature"])
        require(identity not in seen, "duplicate saved target")
        seen.add(identity)
        f = p.by_cls.get(rec["class"])
        require(f is not None and f.rel == rec["file"], "state class/path mismatch")
        method = f.method(rec["signature"])
        require(isinstance(rec["before"], str) and isinstance(rec["after"], str),
                "missing original semantic evidence")
        require(method.body == rec["after"], "patched body differs: " + method.descriptor)
        match = METHOD_RE.fullmatch(rec["before"])
        require(match is not None and rec["before"].splitlines()[0] == method.header
                and TAG not in rec["before"], "invalid original semantic evidence")
        restored.append((method, rec["before"]))
    p.validate(records, state["witnesses"])
    for method, before in restored:
        method.file.replace(method, before)
    # A new candidate or changed relationship anywhere in the decoded tree must
    # fail the original locator, rather than being hidden by a saved marker.
    build_plan(p)
    require(p.records == records and p.witnesses == state["witnesses"]
            and p.changes == state["changes"], "saved state differs from full Guard semantic plan")


def apply(decoded: Path, tree=None) -> dict:
    root = Path(decoded).resolve()
    p = Patch(root, tree=tree)
    statepath = root / STATE
    if statepath.exists():
        try:
            state = json.loads(statepath.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RuntimeError("Guard patch precondition: invalid saved state") from error
        replay(p, state)
        changes = [dict(c, changed=False, already_patched=True) for c in state["changes"]]
        return {"profile": "guard", "changed": False, "already_patched": True,
                "changed_entries": sorted({d for c in changes for d in c["dex_entries"]}),
                "files": sorted({r["file"] for r in state["records"]}),
                "changes": changes, "runtime_verified": False}
    build_plan(p)
    result = p.finish()
    if tree is not None:
        for f in p.files:
            if f.text != f.original:
                tree.update_file(f.path, f.text)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    args = parser.parse_args()
    print(json.dumps(apply(args.decoded), ensure_ascii=False, indent=2))
