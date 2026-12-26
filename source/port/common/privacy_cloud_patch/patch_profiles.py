"""Fail-closed, semantic smali patches for three privacy profiles.

Only decoded copies are supported. apply() plans the entire profile before writing.
No APK signing, hashing, image access, device operation or network request occurs.
The small state record contains changed methods, not copies of APKs or source trees.
On repeat runs it verifies actual bodies, reconstructs semantic evidence in memory,
and reruns the complete locator plan (including zero/multiple-candidate rejection).
"""
from __future__ import annotations

import json
import os
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


VERSION = 1
PACKAGES = {
    "systemhelper": "com.mobiletools.systemhelper",
    "analytics": "com.miui.analytics",
    "security": "com.miui.securitycenter",
}
CTX = "Landroid/content/Context;"
INTENT = "Landroid/content/Intent;"
STR = "Ljava/lang/String;"
OBJ = "Lorg/json/JSONObject;"
QUERY = ("Landroid/database/sqlite/SQLiteDatabase;->query("
         "Ljava/lang/String;[Ljava/lang/String;Ljava/lang/String;"
         "[Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;"
         "Ljava/lang/String;Ljava/lang/String;)Landroid/database/Cursor;")
EXCLUDE_SQL = ("(event_name IS NULL OR event_name NOT IN "
               "('onetrack_installed_app','onetrack_usage','onetrack_app_stat'))"
               " AND (package IS NULL OR package NOT IN ("
               "'com.miui.contentcatcher','com.mobiletools.systemhelper','com.miui.packageinstaller',"
               "'com.miui.guardprovider','com.miui.securitycenter','com.miui.systemAdSolution',"
               "'com.xiaomi.trustservice','com.miui.wmsvc','com.xiaomi.hypercomm','com.qti.slaservice',"
               "'com.xiaomi.aicr','com.xiaomi.market','com.miui.misightservice'))"
               " AND (package IS NULL OR package != 'com.android.server.wifi'"
               " OR event_name IS NULL OR event_name != 'app_quality_report')")
METHOD_RE = re.compile(r"^\.method (?P<head>[^\n]+)\n(?P<body>.*?)^\.end method[^\n]*", re.M | re.S)
_METHOD_START_RE = re.compile(r"^\.method\s", re.M)
_SIG_RE = re.compile(r"([^()]+)\((.*?)\)(\S+)")
CLASS_RE = re.compile(r"^\.class\s+[^\n]*?(L[^;\s]+;)\s*$", re.M)
SUPER_RE = re.compile(r"^\.super\s+(L[^;\s]+;)\s*$", re.M)
CALL_RE = re.compile(r"\binvoke-[^\n]*?,\s*(L[^;\s]+;->[^(\s]+\([^\n]*?\)[^\s,]+)")
STRING_RE = re.compile(r'\bconst-string(?:/jumbo)?\s+[vp]\d+,\s*"((?:\\.|[^"\\])*)"')


class PatchError(RuntimeError):
    """The decoded package did not satisfy the complete reviewed profile."""


def require(condition, message):
    if not condition:
        raise PatchError(message)


@dataclass
class Method:
    path: Path
    owner: str
    super: str
    start: int
    end: int
    text: str

    def _populate(self, head: str, body: str):
        self.head = head
        self.body = body
        parts = head.split()
        require(bool(parts), f"Cannot parse method in {self.path}")
        signature = parts[-1]
        lp = signature.find("(")
        rp = signature.find(")", lp + 1) if lp > 0 else -1
        if (lp > 0 and rp != -1 and rp + 1 < len(signature)
                and signature.find(")", 0, lp) == -1
                and signature.find("(", lp + 1) == -1
                and signature.find(")", rp + 1) == -1):
            self.name = signature[:lp]
            self.params = signature[lp + 1:rp]
            self.ret = signature[rp + 1:]
        else:
            sig = _SIG_RE.fullmatch(signature)
            require(sig is not None, f"Invalid prototype: {signature}")
            self.name, self.params, self.ret = sig.groups()
        self.signature = signature
        self.identity = f"{self.owner}->{signature}"
        self.calls = set(CALL_RE.findall(body)) if "invoke-" in body else set()
        self.strings = STRING_RE.findall(body) if "const-string" in body else []
        self.static = "static" in parts

    def refresh(self):
        text = self.text
        if text.startswith(".method "):
            nl = text.find("\n", 8)
            if nl > 8:
                body_start = nl + 1
                if text.startswith(".end method", body_start):
                    end_line_start = body_start
                else:
                    em = text.find("\n.end method", body_start)
                    end_line_start = em + 1 if em != -1 else -1
                if end_line_start != -1 and "\n" not in text[end_line_start:]:
                    self._populate(text[8:nl], text[body_start:end_line_start])
                    return
        match = METHOD_RE.fullmatch(text)
        require(match is not None, f"Cannot parse method in {self.path}")
        self._populate(match["head"], match["body"])


def _walk_smali(root: Path) -> list[Path]:
    results: list[Path] = []
    stack = [str(root)]
    while stack:
        cur = stack.pop()
        with os.scandir(cur) as it:
            for entry in it:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.name.endswith(".smali"):
                    results.append(Path(entry.path))
    results.sort()
    return results


def _parse_smali_text(path: Path, text: str):
    owner_match = CLASS_RE.search(text)
    require(owner_match is not None, f"No .class in {path}")
    owner = owner_match[1]
    super_match = SUPER_RE.search(text) if ".super" in text else None
    super_owner = super_match[1] if super_match else ""
    methods = []
    if ".method" in text:
        n = len(text)
        if text.startswith(".method "):
            idx = 0
        else:
            idx = text.find("\n.method ")
            if idx != -1:
                idx += 1
        while idx != -1:
            nl = text.find("\n", idx)
            require(nl != -1 and nl > idx + 8, f"Unparsed method in {path}")
            head = text[idx + 8:nl]
            body_start = nl + 1
            if text.startswith(".end method", body_start):
                end_line_start = body_start
            else:
                em = text.find("\n.end method", body_start)
                require(em != -1, f"Unparsed method in {path}")
                end_line_start = em + 1
            end_nl = text.find("\n", end_line_start)
            end = n if end_nl == -1 else end_nl
            body = text[body_start:end_line_start]
            method = Method(path, owner, super_owner, idx, end, text[idx:end])
            method._populate(head, body)
            methods.append(method)
            nxt = text.find("\n.method ", end)
            idx = -1 if nxt == -1 else nxt + 1
        if text.count(".method") != len(methods):
            require(len(methods) == len(_METHOD_START_RE.findall(text)), f"Unparsed method in {path}")
    return owner, super_owner, methods


class Tree:
    def __init__(self, decoded: Path):
        self.root = decoded
        self.files = {}
        self.methods = []
        self.by_id = {}
        self.classes = {}
        self.by_owner = {}
        self.callers_of = {}
        roots = sorted(p for p in decoded.iterdir() if p.is_dir() and re.fullmatch(r"smali(?:_classes\d+)?", p.name))
        require(roots, f"No smali directories: {decoded}")
        files = self.files
        methods = self.methods
        by_id = self.by_id
        classes = self.classes
        by_owner = self.by_owner
        callers_of = self.callers_of
        for root in roots:
            for path in _walk_smali(root):
                with open(path, "r", encoding="utf-8") as stream:
                    text = stream.read()
                owner, super_owner, file_methods = _parse_smali_text(path, text)
                require(owner not in classes, f"Duplicate class: {owner}")
                classes[owner] = (path, super_owner)
                files[path] = text
                by_owner[owner] = file_methods
                for method in file_methods:
                    ident = method.identity
                    require(ident not in by_id, f"Duplicate method: {ident}")
                    methods.append(method)
                    by_id[ident] = method
                    for call in method.calls:
                        lst = callers_of.get(call)
                        if lst is None:
                            callers_of[call] = [method]
                        else:
                            lst.append(method)

    def _unlink_methods(self, methods_list):
        by_id = self.by_id
        callers_of = self.callers_of
        for m in methods_list:
            if by_id.get(m.identity) is m:
                del by_id[m.identity]
            for c in m.calls:
                lst = callers_of.get(c)
                if lst is not None:
                    try:
                        lst.remove(m)
                    except ValueError:
                        pass
                    if not lst:
                        del callers_of[c]

    def _link_methods(self, methods_list):
        by_id = self.by_id
        callers_of = self.callers_of
        for m in methods_list:
            ident = m.identity
            require(ident not in by_id, f"Duplicate method: {ident}")
            by_id[ident] = m
            for c in m.calls:
                lst = callers_of.get(c)
                if lst is None:
                    callers_of[c] = [m]
                else:
                    lst.append(m)

    def set_method_text(self, method: Method, new_text: str) -> None:
        old_calls = method.calls
        old_id = method.identity
        method.text = new_text
        method.refresh()
        new_calls = method.calls
        if old_id != method.identity:
            if self.by_id.get(old_id) is method:
                del self.by_id[old_id]
            self.by_id[method.identity] = method
        if old_calls != new_calls:
            callers_of = self.callers_of
            for c in old_calls - new_calls:
                lst = callers_of.get(c)
                if lst is not None:
                    try:
                        lst.remove(method)
                    except ValueError:
                        pass
                    if not lst:
                        del callers_of[c]
            for c in new_calls - old_calls:
                lst = callers_of.get(c)
                if lst is None:
                    callers_of[c] = [method]
                elif method not in lst:
                    lst.append(method)

    def update_file(self, path: Path, text: str) -> None:
        path = Path(path)
        owner, super_owner, new_methods = _parse_smali_text(path, text)
        old_text = self.files.get(path)
        old_methods = []
        if old_text is not None:
            om = CLASS_RE.search(old_text)
            if om is not None:
                old_owner = om[1]
                old_methods = self.by_owner.pop(old_owner, [])
                if self.classes.get(old_owner, (None,))[0] == path:
                    del self.classes[old_owner]
            if old_methods:
                self._unlink_methods(old_methods)
        require(owner not in self.classes, f"Duplicate class: {owner}")
        self.classes[owner] = (path, super_owner)
        self.files[path] = text
        self.by_owner[owner] = new_methods
        self._link_methods(new_methods)
        if old_methods:
            first = old_methods[0]
            count = len(old_methods)
            try:
                idx = self.methods.index(first)
                if self.methods[idx:idx + count] == old_methods:
                    self.methods[idx:idx + count] = new_methods
                    return
            except ValueError:
                pass
            old_ids = {id(m) for m in old_methods}
            self.methods = [m for m in self.methods if id(m) not in old_ids]
        if new_methods:
            lo, hi = 0, len(self.methods)
            while lo < hi:
                mid = (lo + hi) // 2
                if self.methods[mid].path < path:
                    lo = mid + 1
                else:
                    hi = mid
            self.methods[lo:lo] = new_methods

    def remove_file(self, path: Path) -> None:
        path = Path(path)
        old_text = self.files.pop(path, None)
        if old_text is None:
            return
        om = CLASS_RE.search(old_text)
        old_methods = []
        if om is not None:
            old_owner = om[1]
            old_methods = self.by_owner.pop(old_owner, [])
            if self.classes.get(old_owner, (None,))[0] == path:
                del self.classes[old_owner]
        if old_methods:
            self._unlink_methods(old_methods)
            first = old_methods[0]
            count = len(old_methods)
            try:
                idx = self.methods.index(first)
                if self.methods[idx:idx + count] == old_methods:
                    del self.methods[idx:idx + count]
                    return
            except ValueError:
                pass
            old_ids = {id(m) for m in old_methods}
            self.methods = [m for m in self.methods if id(m) not in old_ids]

    def rebuild_indexes(self) -> None:
        by_owner = {}
        callers_of = {}
        for m in self.methods:
            lst = by_owner.get(m.owner)
            if lst is None:
                by_owner[m.owner] = [m]
            else:
                lst.append(m)
            for c in m.calls:
                cl = callers_of.get(c)
                if cl is None:
                    callers_of[c] = [m]
                else:
                    cl.append(m)
        for owner in self.classes:
            by_owner.setdefault(owner, [])
        self.by_owner = by_owner
        self.callers_of = callers_of

    def shallow_copy(self) -> "Tree":
        clone = Tree.__new__(Tree)
        clone.root = self.root
        clone.files = dict(self.files)
        clone.methods = list(self.methods)
        clone.by_id = dict(self.by_id)
        clone.classes = dict(self.classes)
        clone.by_owner = {k: list(v) for k, v in self.by_owner.items()}
        clone.callers_of = {k: list(v) for k, v in self.callers_of.items()}
        return clone

    def find(self, *, strings=(), calls=(), params=None, ret=None, name=None, owner=None, static=None, superclass=None, contains=()):
        used_calls_index = False
        if owner is not None:
            pool = self.by_owner.get(owner, ())
        elif calls:
            pool = None
            callers_of = self.callers_of
            for c in calls:
                cand = callers_of.get(c)
                if not cand:
                    return []
                if pool is None or len(cand) < len(pool):
                    pool = cand
            used_calls_index = True
        else:
            pool = self.methods
        result = [m for m in pool
                  if (params is None or m.params == params)
                  and (ret is None or m.ret == ret)
                  and (name is None or m.name == name)
                  and (owner is None or m.owner == owner)
                  and (static is None or m.static == static)
                  and (superclass is None or m.super == superclass)
                  and all(any(s in candidate for candidate in m.strings) for s in strings)
                  and all(c in m.calls for c in calls)
                  and all(c in m.body for c in contains)]
        if used_calls_index and len(result) > 1:
            result.sort(key=lambda m: (m.path, m.start))
        return result

    def one(self, rule, **kw):
        candidates = self.find(**kw)
        require(len(candidates) == 1,
                f"{rule}: expected exactly 1 candidate, found {len(candidates)}: "
                + ", ".join(m.identity for m in candidates[:12]))
        return candidates[0]


def annotations(body):
    """Retain method annotations; argument debug directives are not executable."""
    blocks, lines = [], body.splitlines(keepends=True)
    index = 0
    while index < len(lines):
        if lines[index].lstrip().startswith(".annotation "):
            block = [lines[index]]
            index += 1
            while index < len(lines):
                block.append(lines[index])
                if lines[index].strip() == ".end annotation":
                    break
                index += 1
            require(block[-1].strip() == ".end annotation", "Unterminated annotation")
            blocks.append("".join(block))
        index += 1
    return "".join(blocks)


class Plan:
    def __init__(self, tree):
        self.tree = tree
        self.changes = []
        self.targets = set()
        self.notes = []

    def add(self, rule, method, new_text, action):
        require(method.identity not in self.targets, f"Overlapping patch: {method.identity}")
        require(new_text != method.text, f"{rule}: original already has replacement without valid state")
        require(" native " not in f" {method.head} " and " abstract " not in f" {method.head} ", f"No executable body: {method.identity}")
        self.targets.add(method.identity)
        self.changes.append({"rule": rule, "identity": method.identity,
                             "file": method.path.relative_to(self.tree.root).as_posix(),
                             "action": action, "before": method.text, "after": new_text})

    def stub(self, rule, method, kind="void", super_call=None):
        if kind == "void":
            require(method.ret == "V" and method.name != "<init>", f"{rule}: void prototype required")
            code, count = "    return-void\n", 0
        elif kind == "false":
            require(method.ret == "Z", f"{rule}: boolean prototype required")
            code, count = "    const/4 v0, 0x0\n\n    return v0\n", 1
        elif kind == "null":
            require(method.ret.startswith(("L", "[")), f"{rule}: reference prototype required")
            code, count = "    const/4 v0, 0x0\n\n    return-object v0\n", 1
        elif kind == "empty_string":
            require(method.ret == STR, f"{rule}: String prototype required")
            code, count = '    const-string v0, ""\n\n    return-object v0\n', 1
        elif kind == "constructor":
            require(method.name == "<init>" and method.ret == "V", f"{rule}: constructor required")
            require(f"{method.super}-><init>()V" in method.calls, f"{rule}: no no-arg superclass constructor")
            code = f"    invoke-direct {{p0}}, {method.super}-><init>()V\n\n    return-void\n"
            count = 0
        else:
            raise PatchError(f"Unknown stub kind: {kind}")
        if super_call:
            require(super_call in method.body, f"{rule}: missing exact superclass lifecycle call")
            code = "    " + super_call.strip() + "\n\n" + code
        anno = annotations(method.body)
        text = f".method {method.head}\n    .locals {count}\n\n{anno}{code}.end method"
        self.add(rule, method, text, kind)

    def remove_call(self, rule, method, identity):
        pattern = re.compile(r"^[ \t]*invoke-[^\n]*,\s*" + re.escape(identity) + r"[ \t]*$", re.M)
        matches = list(pattern.finditer(method.text))
        require(len(matches) == 1, f"{rule}: expected one exact invoke")
        require(identity.endswith(")V"), f"{rule}: removal must not leave move-result")
        self.add(rule, method, pattern.sub("    nop", method.text), "remove-cloud-invoke")


def systemhelper(tree):
    p = Plan(tree)
    collect = tree.one("operator_collect", strings=("enter getCurDeviceInfo--RegType:",), params=CTX+STR, static=True)
    require(collect.ret.startswith("L"), "operator_collect must return reference")
    wrapper = tree.one("operator_wrapper", calls=(collect.identity,), params=CTX+STR, ret=collect.ret, static=True)
    test = tree.one("operator_test", calls=(wrapper.identity,), params="", ret="V", owner="Lcom/mobiletools/systemhelper/Activity/TestActivity;")
    listen = tree.one("operator_listen", strings=("listenNetworkState---->",), params=CTX, ret="V", static=True,
                      calls=("Landroid/telephony/TelephonyManager;->registerTelephonyCallback(Ljava/util/concurrent/Executor;Landroid/telephony/TelephonyCallback;)V",))
    p.stub("operator_collect", collect, "null")
    p.stub("operator_test", test)
    p.stub("operator_listen", listen)
    p.stub("operator_history", tree.one("operator_history", strings=("HistoryPostThread", "post history result:"), name="run", params="", ret="V"))
    for rule, params, marker in [("operator_http", STR+"[B", "sendHttpFallbackRequest()"), ("operator_https", STR+"[B[B", "sendHttpRequest() path =")]:
        p.stub(rule, tree.one(rule, strings=(marker, "application/encrypted-json"), params=params, ret="Z",
                              calls=("Ljava/net/URL;->openConnection()Ljava/net/URLConnection;",)), "false")
    receiver_specs = [
        ("boot", ("OnBootReceiver", "android.intent.action.BOOT_COMPLETED", "android.intent.action.QUICKBOOT_POWERON")),
        ("appinfo", ("AppInfoRegisterReceiver", "onReceive-->intent action:")),
        ("schedule", ("ScheduleRegisterReceiver", "onReceive-->intent action:")),
        ("signal", ("SignalInfoRegisterReceiver", "onReceive-->intent action:")),
        ("signal_collect", ("GetSignalInfoReceiver", "enter GetSignalInfoReceiver")),
        ("sim", ("SIMStateReceiver", "android.intent.action.SIM_STATE_CHANGED", "wait for sim ready")),
        ("connectivity", ("ConnectStateReceiver", "android.net.conn.CONNECTIVITY_CHANGE")),
    ]
    receivers = {}
    for rule, strings in receiver_specs:
        method = tree.one("receiver_"+rule, name="onReceive", params=CTX+INTENT, ret="V", strings=strings, superclass="Landroid/content/BroadcastReceiver;")
        receivers[rule] = method
        p.stub("receiver_"+rule, method)
    p.stub("sim_watch", tree.one("sim_watch", owner=receivers["sim"].owner, params=CTX, ret="V",
                                 strings=("SimStateReceiver startWatch-->", "android.intent.action.SIM_STATE_CHANGED"),
                                 calls=("Landroid/content/Context;->registerReceiver(Landroid/content/BroadcastReceiver;Landroid/content/IntentFilter;)Landroid/content/Intent;",)))
    alarm_seed = tree.one("alarm_appinfo", strings=("AlarmHelper", "AppInfoAlarmAfter--->"), params=CTX+"JJ", ret="V", static=True)
    alarm_methods = tree.find(owner=alarm_seed.owner, ret="V", static=True,
                              calls=("Landroid/app/PendingIntent;->getBroadcast(Landroid/content/Context;ILandroid/content/Intent;I)Landroid/app/PendingIntent;",))
    require(len(alarm_methods) == 6, f"operator alarms: expected 6, found {len(alarm_methods)}")
    for index, method in enumerate(alarm_methods):
        require(method.params in (CTX+"J", CTX+"JJ"), f"Unsupported alarm prototype {method.identity}")
        require("Landroid/app/AlarmManager;->set" in method.body, f"Not an alarm setter: {method.identity}")
        p.stub(f"alarm_{index}", method)
    job_start = tree.one("job_start", name="onStartJob", params="Landroid/app/job/JobParameters;", ret="Z", superclass="Landroid/app/job/JobService;", strings=("on start jobId:",))
    p.stub("job_start", job_start, "false")
    p.stub("job_stop", tree.one("job_stop", owner=job_start.owner, name="onStopJob", params="Landroid/app/job/JobParameters;", ret="Z", strings=("on stop job:",)), "false")
    # Leave Application, binder and Service creation/destruction intact. The
    # registration IntentService has a dedicated reader init after super.onCreate.
    intent_create = tree.one("intentservice_create", name="onCreate", params="", ret="V", superclass="Landroid/app/IntentService;", strings=("RegisterIntentService onCreate-->",))
    p.stub("intentservice_create", intent_create, super_call="invoke-super {p0}, Landroid/app/IntentService;->onCreate()V")
    p.stub("intentservice_work", tree.one("intentservice_work", owner=intent_create.owner, name="onHandleIntent", params=INTENT, ret="V", strings=("RegType",)))
    for rule, strings in [
        ("usage_worker", ("QueryAppInfoThread", "queryAppUsageStatsDescend")),
        ("address_worker", ("GetIPAddressThread", "IPv4:")),
        ("register_worker", ("RegisterThread", "GlobalSetting.isUserPermissionOpen is")),
    ]:
        p.stub(rule, tree.one(rule, name="run", params="", ret="V", strings=strings))
    payload = tree.one("operator_payload", owner=collect.ret, params="", ret=STR, strings=("Manuf", "Model", "AppInfo"))
    p.stub("operator_payload", payload, "empty_string")
    p.notes.append("Dedicated listeners, receivers, six alarm setters, collectors, history and both transports stopped. Existing history is retained; no server-success state is forged. Application/binder/basic Service lifecycle remains.")
    return p


def _safe_empty_event_constructor(tree, p, rule, owner, params, event):
    ctor = tree.one(rule, owner=owner, name="<init>", params=params, ret="V", strings=(event,))
    base_ctor = tree.one(rule+"_base", owner=ctor.super, name="<init>", params="", ret="V")
    instructions = [line.strip() for line in base_ctor.body.splitlines()
                    if line.strip() and not line.strip().startswith((".", "#", ":"))]
    require(instructions == ["invoke-direct {p0}, Ljava/lang/Object;-><init>()V", "return-void"],
            f"{rule}: superclass constructor now has behavior; review required")
    valid = tree.one(rule+"_valid", owner=ctor.super, params="", ret="Z",
                     strings=("H", "B"), calls=("Lorg/json/JSONObject;->has(Ljava/lang/String;)Z",))
    require("if-eqz" in valid.body and "const/4 v0, 0x0" in valid.body,
            f"{rule}: missing null-data invalid-event guard")
    p.stub(rule, ctor, "constructor")


def _filter_queue(tree, p, rule, method, table):
    """Narrow the actual upload batch SELECT before rows are materialized.

    Enforce known 8-arg query layout and no selectionArgs. Existing selection is
    parenthesized, preserving its precedence. NULL names retain prior behavior.
    """
    calls = list(re.finditer(r"^\s*invoke-virtual/range \{v(\d+) \.\. v(\d+)\}, " + re.escape(QUERY) + r"\s*$", method.text, re.M))
    require(len(calls) == 1, f"{rule}: exactly one reviewed SQLite query required")
    call = calls[0]
    first, last = map(int, call.groups())
    require(last-first == 8, f"{rule}: query register range changed")
    locals_match = re.search(r"^[ \t]*\.locals (\d+)[ \t]*$", method.text, re.M)
    require(locals_match is not None and last < int(locals_match[1]),
            f"{rule}: query arguments must use local registers without parameter aliases")
    prefix = method.text[:call.start()]
    # Inspect every label line, so an unfamiliar identifier cannot disappear
    # from the block boundary analysis. Inline comments are not label text.
    labels = list(re.finditer(r"^[ \t]*:[^\r\n]*$", prefix, re.M))
    require(labels, f"{rule}: query argument block label missing")
    require(all(re.fullmatch(r"[ \t]*:[A-Za-z0-9_$]+[ \t]*(?:#.*)?", label[0])
                for label in labels), f"{rule}: unsupported query prefix label")
    block_start = labels[-1].end()
    block = prefix[block_start:]
    require(not re.search(r"^[ \t]*(?:if-|goto|[a-z-]*switch\b)", block, re.M),
            f"{rule}: query arguments are branch-dependent")
    defs = {}
    for line_match in re.finditer(r"^\s*(const-string(?:/jumbo)?|const/4|const/16|move-object(?:/from16)?)\s+(v\d+),\s*([^\n]+)$", prefix, re.M):
        defs[line_match[2]] = line_match
    table_def, select_def, args_def = (defs.get(f"v{first+n}") for n in (1,3,4))
    require(table_def is not None and table_def[3] == json.dumps(table), f"{rule}: unexpected table")
    require(args_def is not None and args_def[1] == "const/4" and args_def[3] == "0x0", f"{rule}: non-null query arguments")
    require(select_def is not None, f"{rule}: missing selection assignment")
    # Only a straight-line, last assignment in the query's own basic block
    # proves the actual arguments. A later move-result, field load, arithmetic
    # or wide write must not silently overwrite the inserted predicate.
    for definition in (table_def, select_def, args_def):
        require(definition.start() >= block_start,
                f"{rule}: query argument defined outside its basic block")
        register = definition[2]
        tail = prefix[definition.end():]
        writes = re.finditer(r"^[ \t]*(?!invoke-|if-|goto|return|[ais]put(?:\b|-))"
                             r"([\w/-]+)[ \t]+([vp]\d+)(?:,|[ \t]*(?:#[^\r\n]*)?$)", tail, re.M)
        for write in writes:
            wide_alias = (("wide" in write[1] or re.search(r"(?:-long|-double)(?:/|$)", write[1]))
                          and write[2].startswith("v")
                          and register == f"v{int(write[2][1:])+1}")
            require(write[2] != register and not wide_alias,
                    f"{rule}: query argument overwritten before query")
    if table == "events":
        original = "appid != \\'001\\' or event_name != \\'onetrack_active\\'"
        require(select_def[1].startswith("const-string") and select_def[3] == '"'+original+'"', f"{rule}: events selection semantics changed")
        sql = "(appid != '001' or event_name != 'onetrack_active') AND " + EXCLUDE_SQL
    else:
        require(select_def[1] == "const/4" and select_def[3] == "0x0", f"{rule}: messages selection semantics changed")
        sql = EXCLUDE_SQL
    replacement = f'\n    const-string {select_def[2]}, "{sql}"'
    new = method.text[:select_def.start()] + replacement + method.text[select_def.end():]
    p.add(rule, method, new, "filter-privacy-events-and-nonime-sources-in-upload-query")


def analytics(tree):
    p = Plan(tree)
    inventory = []
    for suffix, tag in [("event", "InstalledAppEvent"), ("message", "InstalledAppMessage")]:
        method = tree.one("inventory_"+suffix, params="", ret=OBJ,
                          strings=(tag, "getInstalledApps size:", "installer", "fit", "lut"),
                          calls=("Landroid/content/pm/PackageManager;->getInstalledPackages(I)Ljava/util/List;",))
        inventory.append(method)
        p.stub("inventory_"+suffix, method, "null")
        _safe_empty_event_constructor(tree, p, "inventory_ctor_"+suffix, method.owner, "", "onetrack_installed_app")
    usage = []
    for suffix, tag, params in [("event", "UsageEvent", "JJZ"), ("message", "UsageMessage", "JJ")]:
        method = tree.one("usage_"+suffix, params=params, ret=OBJ, strings=(tag,) + (("No new usage data to report",) if suffix == "event" else ()))
        usage.append(method)
        p.stub("usage_"+suffix, method, "null")
        _safe_empty_event_constructor(tree, p, "usage_ctor_"+suffix, method.owner, params, "onetrack_usage")
    publishers = {}
    for suffix, marker, event, params in [
        ("inventory", "publishInstallAppEvent start", "onetrack_installed_app", ""),
        ("usage", "publishUsageEvent start", "onetrack_usage", "JJ"),
        ("appstat", "publishAppStatEvent start", "onetrack_app_stat", INTENT),
    ]:
        method = tree.one("publish_"+suffix, params=params, ret="V", strings=(marker, event))
        publishers[suffix] = method
        p.stub("publish_"+suffix, method)
    require(len({m.owner for m in publishers.values()}) == 1, "Three publishers no longer share reviewed owner")
    runners = {}
    for suffix, tag in [("inventory", "onetrack_installed_app"), ("usage", "last_check_collect_usage_time"), ("appstat", "onetrack_app_stat")]:
        method = tree.one("event_runner_"+suffix, name="run", params="", ret="V", strings=("EventTrack", tag), calls=(publishers[suffix].identity,))
        runners[suffix] = method
        p.stub("event_runner_"+suffix, method)
        ctor_params = INTENT if suffix == "appstat" else "Z"
        queue = tree.one("event_enqueue_"+suffix, params=ctor_params, ret="V", static=True,
                         calls=(f"{method.owner}-><init>({ctor_params})V",))
        p.stub("event_enqueue_"+suffix, queue)
    p.stub("package_watch", tree.one("package_watch", owner="Lcom/miui/analytics/AnalyticsApp;", params="", ret="V",
                                     strings=("android.intent.action.PACKAGE_REMOVED", "android.intent.action.PACKAGE_ADDED", "android.intent.action.PACKAGE_REPLACED")))
    for suffix, tag in [("event", "AppStatEvent"), ("message", "AppStatMessage")]:
        ctor = tree.one("appstat_ctor_"+suffix, name="<init>", params=INTENT, ret="V", strings=(tag, "onetrack_app_stat"))
        _safe_empty_event_constructor(tree, p, "appstat_ctor_"+suffix, ctor.owner, INTENT, "onetrack_app_stat")
        dispatcher = tree.one("appstat_collect_"+suffix, owner=ctor.owner, params=INTENT, ret=OBJ,
                              strings=(tag, "miui.intent.action.analytics.ANALYTICS_DOWNLOAD", "android.intent.action.PACKAGE_REMOVED"))
        p.stub("appstat_collect_"+suffix, dispatcher, "null")
    # Separate SQL-backed upload batches; this filters retained old data without
    # clearing databases, falsifying zero-valued reports or disabling the SDK.
    event_queue = tree.one("event_queue", params="", strings=("events", "priority ASC, _id ASC", "event_name"), calls=(QUERY,))
    _filter_queue(tree, p, "event_queue", event_queue, "events")
    message_queue = tree.one("message_queue", params="I", strings=("messages", "priority ASC, _id ASC"), calls=(QUERY,))
    _filter_queue(tree, p, "message_queue", message_queue, "messages")
    message_compat = tree.one("message_compat_queue", owner=message_queue.owner, params="", strings=("messages", "priority ASC, _id ASC", "event_name"), calls=(QUERY,))
    _filter_queue(tree, p, "message_compat_queue", message_compat, "messages")
    p.notes.append("Installed-app, usage and appstat event creation/collection/enqueue/publish is disabled. Upload SELECTs additionally exclude thirteen selected non-IME source packages and the Wi-Fi app_quality_report event. NULL and unrelated events are retained; existing rows are not deleted. The four input method source packages are not in the added source filter.")
    return p


def security(tree):
    p = Plan(tree)
    enabled = tree.one("ai_cloud_enabled", params=CTX, ret="Z", strings=("ai_guard_function_switch",),
                       calls=("Landroid/content/SharedPreferences;->getBoolean(Ljava/lang/String;Z)Z",))
    setter = tree.one("ai_cloud_setter", params=CTX+"Z", ret="V", owner=enabled.owner,
                      strings=("ai_guard_function_switch", "com.miui.guardprovider.AI_GUARD_PRIVACY_AGREEMENT", "android.permission.RECORD_AUDIO"),
                      calls=("Landroid/content/SharedPreferences$Editor;->putBoolean(Ljava/lang/String;Z)Landroid/content/SharedPreferences$Editor;",
                             "Landroid/provider/Settings$Secure;->putInt(Landroid/content/ContentResolver;Ljava/lang/String;I)Z"))
    restore = tree.one("ai_cloud_restore", params=CTX+OBJ, ret="V", strings=("phone_ai_guard", "casting_protection", "transaction_protection"),
                       calls=(setter.identity, "Lorg/json/JSONObject;->optBoolean(Ljava/lang/String;)Z", "Lorg/json/JSONObject;->getBoolean(Ljava/lang/String;)Z"))
    cache = tree.one("ai_cache_init", params="", ret="V", strings=("initAiGuard", "isAiGuardSupported", "isAiGuardEnabled"),
                     calls=("Landroid/content/Context;->startService(Landroid/content/Intent;)Landroid/content/ComponentName;",))
    daemon = tree.one("ai_scene_init", params="", ret="V", strings=("AiGuardDaemon", "Daemon Started."), superclass="Landroid/app/Service;")
    on_create = tree.one("ai_scene_lifecycle", owner=daemon.owner, name="onCreate", params="", ret="V", calls=(daemon.identity, "Landroid/app/Service;->onCreate()V"))
    require(len(on_create.calls) == 2, "Scene onCreate acquired additional behavior; review required")
    ui_start = tree.one("ai_ui_start", params="", ret="V", contains=(daemon.owner,),
                        calls=("Landroidx/fragment/app/Fragment;->requireContext()Landroid/content/Context;",
                               "Landroid/content/Context;->startService(Landroid/content/Intent;)Landroid/content/ComponentName;"))
    require(re.search(r"const-class\s+[vp]\d+,\s*" + re.escape(daemon.owner), ui_start.body),
            "UI cloud start must reference the exact scene class")
    # isAiGuardEnabledForFraud, prerequisites, AppOps and permission controls are
    # intentionally untouched. A setter no-op avoids revoking shared permissions.
    p.stub("ai_cloud_enabled", enabled, "false")
    p.stub("ai_cloud_setter", setter)
    p.remove_call("ai_cloud_restore", restore, setter.identity)
    p.stub("ai_cache_init", cache)
    p.stub("ai_scene_init", daemon)
    p.stub("ai_ui_start", ui_start)
    p.notes.append("Cloud getter is false; cloud setter does not mutate saved agreement or RECORD_AUDIO permissions. Restore loses only the AI setter invoke, keeping local protection restoration. Cache/UI cloud startup and dedicated scene monitor init are stopped. Service lifecycle, local ForFraud getter, screen protection, AppOps, emergency paths and XSOF remain unchanged.")
    return p


BUILDERS = {"systemhelper": systemhelper, "analytics": analytics, "security": security}


def _manifest_package(decoded):
    try:
        data = (decoded / "AndroidManifest.xml").read_bytes()
        if data.lstrip().startswith(b"<"):
            return ET.fromstring(data).attrib["package"]
        require(len(data) >= 8, "Truncated manifest")
        kind, header, total = struct.unpack_from("<HHI", data)
        require(kind == 3 and header == 8 and total == len(data), "Invalid binary XML header")
        strings = None
        offset = header

        def size_at(pos, wide):
            value = struct.unpack_from("<H" if wide else "<B", data, pos)[0]
            pos += 2 if wide else 1
            mask = 0x8000 if wide else 0x80
            if value & mask:
                low = struct.unpack_from("<H" if wide else "<B", data, pos)[0]
                pos += 2 if wide else 1
                value = ((value & (mask-1)) << (16 if wide else 8)) | low
            return value, pos

        while offset < total:
            require(offset + 8 <= total, "Truncated XML chunk")
            chunk_type, chunk_header, chunk_size = struct.unpack_from("<HHI", data, offset)
            require(8 <= chunk_header <= chunk_size and offset+chunk_size <= total, "Invalid XML chunk bounds")
            if chunk_type == 1:
                require(strings is None and chunk_header >= 28, "Invalid string pool")
                count, _, flags, start, _ = struct.unpack_from("<5I", data, offset+8)
                require(chunk_header + count*4 <= chunk_size and start < chunk_size, "Invalid pool index")
                strings = []
                for index in range(count):
                    rel = struct.unpack_from("<I", data, offset+chunk_header+4*index)[0]
                    pos = offset+start+rel
                    require(offset <= pos < offset+chunk_size, "String pool offset outside chunk")
                    if flags & 0x100:
                        _, pos = size_at(pos, False)
                        length, pos = size_at(pos, False)
                        width, encoding = 1, "utf-8"
                    else:
                        length, pos = size_at(pos, True)
                        width, encoding = 2, "utf-16le"
                    require(pos+length*width+width <= offset+chunk_size, "String outside pool")
                    strings.append(data[pos:pos+length*width].decode(encoding))
            elif chunk_type == 0x102:
                require(strings is not None and chunk_header >= 16 and chunk_size >= chunk_header+20, "Invalid start element")
                ext = offset+chunk_header
                _, name, attr_start, attr_size, count = struct.unpack_from("<IIHHH", data, ext)
                require(name < len(strings), "Element name outside pool")
                if strings[name] == "manifest":
                    require(attr_size >= 20 and ext+attr_start+count*attr_size <= offset+chunk_size, "Invalid manifest attributes")
                    for index in range(count):
                        pos = ext+attr_start+index*attr_size
                        _, key, raw = struct.unpack_from("<III", data, pos)
                        require(key < len(strings), "Attribute name outside pool")
                        if strings[key] == "package":
                            typed_size, _, typed_type, typed_data = struct.unpack_from("<HBBI", data, pos+12)
                            value = raw if raw != 0xffffffff else typed_data
                            require(typed_size == 8 and (raw != 0xffffffff or typed_type == 3) and value < len(strings), "Invalid package value")
                            return strings[value]
                    raise PatchError("Manifest package attribute missing")
            offset += chunk_size
        raise PatchError("Manifest start element missing")
    except (OSError, ET.ParseError, KeyError, struct.error, UnicodeError) as error:
        raise PatchError(f"Cannot read decoded manifest: {error}") from error


def _result(profile, changes, notes, status):
    files = sorted({c["file"] for c in changes})
    dex = []
    for file in files:
        directory = file.split("/", 1)[0]
        require(re.fullmatch(r"smali(?:_classes\d+)?", directory), f"Invalid smali root: {directory}")
        name = "classes.dex" if directory == "smali" else directory.removeprefix("smali_") + ".dex"
        if name not in dex:
            dex.append(name)
    return {"profile": profile, "status": status, "changes": [{k:v for k,v in c.items() if k not in ("before", "after")} for c in changes],
            "files": files, "changed_entries": sorted(dex), "notes": notes}


def apply(profile: str, decoded: Path, tree=None) -> dict:
    require(profile in BUILDERS, f"Unknown profile: {profile}")
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGES[profile], f"Wrong manifest package for {profile}")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / f".privacy-{profile}-state.json"
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid state: {error}") from error
        require(state.get("version") == VERSION and state.get("profile") == profile and state.get("package") == PACKAGES[profile], "State version/profile/package mismatch")
        saved = state.get("changes")
        require(isinstance(saved, list) and saved, "State has no changes")
        seen = set()
        restored = []
        try:
            for item in saved:
                identity = item.get("identity")
                require(identity not in seen, f"Duplicate state identity: {identity}")
                seen.add(identity)
                method = tree.by_id.get(identity)
                require(method is not None and method.path.relative_to(decoded).as_posix() == item.get("file"), f"State method missing/moved: {identity}")
                require(method.text == item.get("after"), f"Patched body differs: {identity}")
                before = item.get("before")
                require(isinstance(before, str), f"No semantic evidence: {identity}")
                restored.append((method, method.text))
                tree.set_method_text(method, before)
                require(method.identity == identity, f"State prototype changed: {identity}")
            plan = BUILDERS[profile](tree)
            require(plan.changes == saved and plan.notes == state.get("notes"), "State no longer matches full semantic plan")
            return _result(profile, saved, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = BUILDERS[profile](tree)
    require(plan.changes, "Empty patch plan")
    edits = {}
    for item in plan.changes:
        method = tree.by_id[item["identity"]]
        edits.setdefault(method.path, []).append((method.start, method.end, item["after"]))
    outputs = {}
    for path, replacements in edits.items():
        text = tree.files[path]
        for start, end, replacement in sorted(replacements, reverse=True):
            text = text[:start] + replacement + text[end:]
        outputs[path] = text
    # All semantic/branch checks precede mutation; a partial external I/O failure
    # leaves no valid state and must be handled by decoding a fresh candidate.
    for path, text in outputs.items():
        path.write_text(text, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, text)
    state = {"version": VERSION, "profile": profile, "package": PACKAGES[profile], "changes": plan.changes, "notes": plan.notes}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return _result(profile, plan.changes, plan.notes, "patched")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PACKAGES)
    parser.add_argument("decoded", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(apply(args.profile, args.decoded), ensure_ascii=False, indent=2))
    except PatchError as error:
        parser.exit(2, f"REVIEW REQUIRED: {error}\n")
