"""Stop the reviewed payment SIGN inventory/upload before collection and dispatch.

Requires the existing SecurityCenter scan-scheduling patch: its no-scan payment
callback and no-false-safe UI are verified prerequisites, never applied here.
Only the proven private collection/AsyncTask caller is edited. Other payment
checks, existing data, platform permissions and APK signing are untouched.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import Tree, Plan, PatchError, require, _manifest_package, _result


VERSION = 1
PROFILE = "security-payment-sign"
PACKAGE = "com.miui.securitycenter"
STATE = ".privacy-security-payment-sign-state.json"
STR = "Ljava/lang/String;"
CTX = "Landroid/content/Context;"
OBJ = "Ljava/lang/Object;"
LIST = "Ljava/util/List;"
ARRAY = "Lorg/json/JSONArray;"
ASYNC = "Landroid/os/AsyncTask;"
LOG = "Landroid/util/Log;->i(" + STR * 2 + ")I"
NOTICE = "App signature cloud check disabled; no assessment performed."


def unique(values, rule):
    values = list(values)
    require(len(values) == 1, f"{rule}: expected exactly 1, found {len(values)}")
    return values[0]


def instructions(method):
    return [line.strip() for line in method.body.splitlines()
            if line.strip() and not line.strip().startswith((".", "#"))]


def build(tree):
    plan = Plan(tree)
    witnesses = {}

    def witness(method):
        witnesses[method.identity] = {
            "class": method.owner, "signature": method.signature,
            "file": method.path.relative_to(tree.root).as_posix(),
            "exact": method.text, "strings": [], "calls": [],
        }
        return method

    def resolved(identity):
        method = tree.by_id.get(identity)
        require(method is not None, "Missing reviewed SIGN method: " + identity)
        return witness(method)

    collector = witness(tree.one(
        "sign-inventory", params="", ret="V", static=False,
        strings=("PaySafetyCheckManager", "signatureHash", "installerPackage",
                 "packageName", "versionCode", "timeStamp", "nonce"),
        calls=("Landroid/content/pm/PackageManager;->getPackageInfo(" + STR + "I)Landroid/content/pm/PackageInfo;",
               ARRAY + "->put(" + OBJ + ")" + ARRAY)))
    require("private" in collector.head.split(), "SIGN collector must remain private")
    owner = collector.owner
    log_tag = unique((s for s in set(collector.strings) if "PaySafetyCheckManager" in s),
                     "SIGN log tag")
    endpoint = witness(tree.one("sign-endpoint", strings=("pinstaller/apkinfos",),
                               params="", ret="V", static=True))
    endpoint_field = unique(re.findall(r"sput-object [vp]\d+, (L[^\s]+;->[^\s:]+:" + re.escape(STR) + ")",
                                       endpoint.body), "SIGN endpoint field")
    origin = witness(tree.one("sign-origin", owner=endpoint.owner, name="<clinit>",
                             strings=("https://a0.app.xiaomi.com/pi/",), calls=(endpoint.identity,)))
    base_field = unique(re.findall(r"sget-object [vp]\d+, (L[^\s]+;->[^\s:]+:" + re.escape(STR) + ")",
                                   endpoint.body), "SIGN base field")
    require(base_field in origin.body, "SIGN base URL is no longer supplied by reviewed initializer")
    worker = witness(tree.one("sign-request-worker", superclass=ASYNC,
                              params="[Ljava/lang/Void;", ret=LIST,
                              strings=("active request url = ", "params", "PaySafetyCheckManager"),
                              contains=(endpoint_field,)))
    ctor = witness(tree.one("sign-worker-constructor", owner=worker.owner, name="<init>", ret="V"))
    ctor_match = re.fullmatch(re.escape(owner) + r"(L[^;]+;)" + re.escape(ARRAY) + r"(I?)", ctor.params)
    require(ctor_match is not None, "SIGN task constructor shape changed")
    callback, has_gen = ctor_match[1], (ctor_match[2] == "I")
    post = witness(tree.one("sign-response-completion", owner=worker.owner, params=LIST, ret="V",
                            strings=("background scan : unofficial app risk = ",),
                            calls=(LIST + "->iterator()Ljava/util/Iterator;",)))
    risk = unique((call for call in post.calls if call.startswith(callback + "->")
                   and call.endswith("(I)V")), "SIGN actual-risk callback")
    resolved(risk)
    if not has_gen:
        complete = unique((call for call in post.calls if call.startswith(callback + "->")
                           and call.endswith("()V")), "SIGN counting callback")
        resolved(complete)
        require(re.search(r"invoke-interface \{[vp]\d+\}, " + re.escape(complete) +
                          r"\s+return-void\s*$", post.body), "SIGN must finish after processing real risks")
        countdown = None
    else:
        post_bridge = witness(unique(
            (tree.by_id[call] for call in post.calls
             if call in tree.by_id and tree.by_id[call].owner == owner
             and tree.by_id[call].static and tree.by_id[call].params == owner + callback + "I"
             and tree.by_id[call].ret == "V"),
            "SIGN generation completion bridge"))
        require("stale sign onPostExecute" in "\n".join(post.strings) and
                re.search(r"invoke-static \{[vp]\d+, [vp]\d+, [vp]\d+\}, " +
                          re.escape(post_bridge.identity) + r"\s+return-void\s*$", post.body),
                "SIGN must finish via generation completion bridge")
        countdown = witness(unique(
            (tree.by_id[call] for call in post_bridge.calls
             if call in tree.by_id and tree.by_id[call].owner == owner
             and not tree.by_id[call].static and tree.by_id[call].params == callback + "I"
             and tree.by_id[call].ret == "V"),
            "Payment generation countdown helper"))
        require(instructions(post_bridge) == [
            f"invoke-direct {{p0, p1, p2}}, {countdown.identity}", "return-void"],
            "SIGN generation bridge acquired extra work")
        complete = None
    request_ctor = unique((call for call in worker.calls
                           if call.endswith("-><init>(" + STR + CTX + ")V")), "SIGN HTTP constructor")
    request_owner = request_ctor.split("->")[0]
    resolved(request_ctor)
    request = resolved(unique((call for call in worker.calls
                                        if call.startswith(request_owner + "->")
                                        and re.search(r"\(\)" + re.escape(request_owner[:-1]) + r"\$[^;]+;$", call)), "SIGN HTTP execute"))
    transport = witness(tree.one("sign-http-transport", owner=request_owner,
                                 strings=("POST", "hosted connection url: "),
                                 calls=("Ljava/net/URL;->openConnection()Ljava/net/URLConnection;",
                                        "Ljava/net/URLConnection;->getOutputStream()Ljava/io/OutputStream;")))
    request_bridge = witness(unique((tree.by_id[call] for call in request.calls
                                     if call in tree.by_id and transport.identity in tree.by_id[call].calls),
                                    "SIGN HTTP execute-to-transport chain"))
    require(request_bridge.owner == request_owner, "SIGN HTTP ownership changed")

    # The same endpoint also appears in the dedicated antivirus screen. Its
    # lifecycle is already replaced by scan-scheduling, before fragment restore
    # or ViewModel work. Keep that reviewed reader as evidence, not a second cut.
    screen_reader = witness(tree.one(
        "sign-screen-reader", params="", static=False,
        strings=("total packages:", "signatureHash", "installerPackage", "signs check failed:"),
        contains=(endpoint_field,), calls=(request.identity,)))
    disabled_screen = witness(tree.one(
        "sign-screen-disabled-prerequisite", name="onCreate", params="Landroid/os/Bundle;", ret="V",
        strings=("Virus scanning is disabled. No scan was performed; device safety has not been assessed.",),
        calls=("Landroid/widget/TextView;->setText(Ljava/lang/CharSequence;)V",)))
    screen_instructions = instructions(disabled_screen)
    require(screen_instructions[:2] == [
        "const/4 v0, 0x0",
        "invoke-super {p0, v0}, " + disabled_screen.super + "->onCreate(Landroid/os/Bundle;)V"],
        "Apply scan-scheduling first: antivirus screen must suppress saved fragment restore")
    require(all(call.startswith(("Landroid/", disabled_screen.super + "->"))
                for call in disabled_screen.calls),
            "Disabled antivirus screen has acquired application/scan work")
    require("new-instance v0, Landroid/widget/TextView;" in disabled_screen.body,
            "Explicit no-assessment antivirus screen missing")

    entry = tree.one("sign-scheduling-entry", owner=owner, params=OBJ + callback, ret="V", static=False,
                     strings=("WIFI", "SYSTEM", "VIRUS", "SIGN", "Exception in active scan :"),
                     calls=(collector.identity, ctor.identity))
    require(log_tag in entry.strings, "Payment entry log tag differs from SIGN collector")
    locals_match = re.search(r"^\s*\.locals (\d+)\s*$", entry.body, re.M)
    require("declared-synchronized" in entry.head.split() and locals_match is not None
            and int(locals_match[1]) >= (4 if has_gen else 2)
            and (has_gen or int(locals_match[1]) == 2),
            "Payment entry synchronization/register shape changed")
    require([m.identity for m in tree.callers_of.get(collector.identity, ())] == [entry.identity],
            "Additional SIGN inventory caller requires review")
    require([m.identity for m in tree.callers_of.get(ctor.identity, ())] == [entry.identity],
            "Additional SIGN task constructor caller requires review")
    sget_re = re.compile(r"sget-object [vp]\d+, " + re.escape(endpoint_field))
    readers = {m.identity for m in tree.methods
               if endpoint_field in m.body and sget_re.search(m.body)}
    require(readers == {worker.identity, screen_reader.identity},
            "Additional apkinfos endpoint reader requires review")
    sput_re = re.compile(r"sput-object [vp]\d+, " + re.escape(endpoint_field))
    writer_ids = {m.identity for m in tree.methods
                  if endpoint_field in m.body and sput_re.search(m.body)}
    require(writer_ids == {endpoint.identity}, "SIGN endpoint assignment changed")
    live_caller = witness(tree.one("payment-reviewed-caller", name="run", params="", ret="V",
                                   calls=(entry.identity,)))
    require({m.identity for m in tree.callers_of.get(entry.identity, ())} == {live_caller.identity},
            "New payment entry caller requires callback review")

    if not has_gen:
        virus = witness(tree.one("payment-disabled-virus", owner=owner, params="[" + STR + callback,
                                 ret="V", static=False))
        expected_virus = ["if-eqz p2, :done", "invoke-interface {p2}, " + complete,
                          ":done", "return-void"]
        require(instructions(virus) == expected_virus,
                "Apply scan-scheduling first: virus subcheck must only perform unavailable completion")
        root = witness(tree.one("payment-preserved-root", owner=owner, params=callback, ret="V",
                                strings=("background scan : root risk !",), calls=(risk,)))
        wifi = witness(tree.one("payment-preserved-wifi", owner=owner, params=callback, ret="V",
                                calls=(complete,)))
        require(instructions(wifi) == ["invoke-interface {p1}, " + complete, "return-void"],
                "Reviewed WIFI completion semantics changed")
    else:
        virus = witness(tree.one("payment-disabled-virus", owner=owner, params="[" + STR + callback + "I",
                                 ret="V", static=False))
        expected_virus = ["if-eqz p2, :done", "invoke-direct {p0, p2, p3}, " + countdown.identity,
                          ":done", "return-void"]
        require(instructions(virus) == expected_virus,
                "Apply scan-scheduling first: virus subcheck must only perform unavailable completion")
        root = witness(tree.one("payment-preserved-root", owner=owner, params=callback, ret="V",
                                strings=("background scan : root risk !",), calls=(risk,)))
        wifi = witness(tree.one("payment-preserved-wifi", owner=owner, params=callback + "I",
                                ret="V", static=False, calls=(countdown.identity,)))
        require(instructions(wifi) == ["invoke-direct {p0, p1, p2}, " + countdown.identity, "return-void"],
                "Reviewed WIFI completion semantics changed")
    for method in (root, wifi):
        require(method.identity in entry.calls, "Local payment check moved outside reviewed entry")

    # The shared counter is completion only. Derive and preserve its real-risk
    # consumer, and require the existing UI patch before completing a skipped
    # SIGN slot. Otherwise the stock consumer can emit safe statuses 2 or 4.
    impl_re = re.compile(r"^\.implements " + re.escape(callback) + r"\s*$", re.M)
    implementors = [cls for cls, (path, _) in tree.classes.items()
                    if callback in tree.files[path] and impl_re.search(tree.files[path])]
    impl = unique(implementors, "Payment callback implementation")
    timeout = witness(tree.one("payment-timeout-handler", name="handleMessage", params="Landroid/os/Message;", ret="V",
                               superclass="Landroid/os/Handler;", contains=("check-cast p1, " + callback,)))
    force_id = unique((call for call in timeout.calls if call.startswith(callback + "->")),
                      "Payment fallback callback")
    resolved(force_id)
    fallback_finish = witness(tree.one("payment-fallback-finish", owner=impl,
                              name=force_id.split("->")[1].split("(")[0], params="", ret="V",
                              calls=("Landroid/os/Handler;->sendEmptyMessage(I)Z",)))
    if not has_gen:
        counted = witness(tree.one("payment-counted-finish", owner=impl,
                                   name=complete.split("->")[1].split("(")[0], params="", ret="V"))
        require("add-int/lit8 v1, v1, 0x1" in counted.body and
                re.search(r"const/4 v1, 0x3\s+if-lt v0, v1, :[\w]+", counted.body) and
                re.search(r"const/4 v1, 0x2\s+invoke-virtual \{v0, v1\}, Landroid/os/Handler;->sendEmptyMessage\(I\)Z", counted.body),
                "Payment counter no longer finishes at three completed checks")
        require(risk not in counted.calls, "Completion counter must not manufacture a risk/safe result")
        for call in counted.calls:
            if call in tree.by_id:
                witness(tree.by_id[call])
    else:
        cb_voids = sorted(c for c in countdown.calls
                          if c.startswith(callback + "->") and c.endswith("()V"))
        require(len(cb_voids) == 2 and force_id in cb_voids and risk not in countdown.calls,
                "Payment generation countdown callback contract changed")
        slot_id = unique((c for c in cb_voids if c != force_id), "Payment generation slot callback")
        resolved(slot_id)
        slot_cb = witness(tree.one("payment-slot-callback", owner=impl,
                                   name=slot_id.split("->")[1].split("(")[0], params="", ret="V"))
        require(instructions(slot_cb) == ["return-void"],
                "Generation-counted payment slot callback acquired unexpected side effects")
        count_field = unique(
            {m["field"] for m in re.finditer(
                r"const/4 (?P<three>[vp]\d+), 0x3\s+goto (?P<j>:[\w]+)\s+"
                r":[\w]+\s+move (?P=three), [vp]\d+\s+(?P=j)\s+"
                r"iput (?P=three), p0, (?P<field>" + re.escape(owner) + r"->[^:\s]+:I)",
                entry.body)},
            "Payment CN three-subtask counter field")
        require(re.search(
            r"iget (?P<cnt>[vp]\d+), p0, " + re.escape(count_field) + r"\s+"
            r"(?:sub-int/2addr (?P=cnt), [vp]\d+|(?:sub-int|add-int/lit8) (?P=cnt), (?P=cnt), [^\n]+)\s+"
            r"iput (?P=cnt), p0, " + re.escape(count_field) + r"\s+"
            r"if-gtz (?P=cnt), :[\w]+", countdown.body)
            and "Landroid/os/Handler;->removeMessages(I)V" in countdown.calls
            and f"invoke-interface {{p1}}, {force_id}" in countdown.body
            and re.search(r"const/4 v1, 0x2\s+invoke-virtual \{v0, v1\}, Landroid/os/Handler;->sendEmptyMessage\(I\)Z",
                          fallback_finish.body),
            "Payment generation countdown no longer finishes at three completed CN checks")
        for call in countdown.calls | fallback_finish.calls:
            if call in tree.by_id:
                witness(tree.by_id[call])
    start_id = unique((call for call in entry.calls if call.startswith(callback + "->")
                       and call.endswith("()V")), "Payment start callback")
    start = witness(tree.one("payment-start-reset", owner=impl,
                             name=start_id.split("->")[1].split("(")[0], params="", ret="V",
                             strings=("onStartScan",), calls=("Ljava/util/ArrayList;->clear()V",)))
    require("const/4 v1, 0x1" in start.body and "const/4 v1, 0x0" in start.body,
            "Payment callback reset changed")
    for call in start.calls:
        if call in tree.by_id:
            witness(tree.by_id[call])
    witness(tree.one("payment-real-risk", owner=impl,
                     name=risk.split("->")[1].split("(")[0], params="I", ret="V",
                     calls=("Ljava/util/ArrayList;->add(" + OBJ + ")Z",)))
    finish = witness(tree.one("payment-honest-finish", params="", ret="V",
                              strings=("payment checks finished; antivirus scan disabled",
                                       "com.miui.safepay.SHOW_WARNING_DIALOG", "background security scan: RiskPriority = ")))
    status = re.search(
        r"iget (?P<reg>[vp]\d+), p0, (?P<field>L[^\s]+;->[^:]+:I)\s+"
        r"if-lez (?P=reg), (?P<skip>:[\w]+)\s+const/4 (?P=reg), 0x3\s+"
        r"goto (?P<join>:[\w]+)\s+(?P=join)\s+"
        r"(?:const-string(?:/jumbo)? [vp]\d+, \"[^\"]*\"\s+)?"
        r"new-instance (?P<bundle>[vp]\d+), Landroid/os/Bundle;",
        finish.body)
    require(status is not None, "Apply scan-scheduling first: positive-risk-only payment UI required")
    require(re.search(re.escape(status["skip"]) + r"\s+iget [vp]\d+, p0, " +
                      re.escape(status["field"]) + r"\s+if-lez", finish.body),
            "No-risk branch must skip status output and reach the unchanged real-risk warning test")
    require(not re.search(r"const(?:/4|/16)? " + re.escape(status["reg"]) + r", 0x[24]\b", finish.body),
            "Payment safe status 2/4 unexpectedly remains")
    status_calls = re.findall(r"invoke-static \{p0, " + re.escape(status["reg"]) +
                             r", [vp]\d+, [vp]\d+, " + re.escape(status["bundle"]) +
                             r"\}, (L[^\s]+;->[^\s]+\(" + re.escape(CTX) + r"I" + re.escape(STR) +
                             r"ZLandroid/os/Bundle;\)V)", finish.body)
    require(len(status_calls) == 1, "Payment status sender changed")

    finish_bridge = witness(tree.one("payment-finish-bridge", owner=finish.owner, ret="V", static=True,
                                     calls=(finish.identity,)))
    witness(tree.one("payment-finish-handler", name="handleMessage", params="Landroid/os/Message;", ret="V",
                     superclass="Landroid/os/Handler;", calls=(finish_bridge.identity,)))

    # Narrow edits keep the monitor, catch handlers, local check calls and
    # existing bounded timeout untouched, including the international branch.
    new = entry.text
    collect_call = "    invoke-direct {p0}, " + collector.identity
    require(new.count(collect_call) == 1, "SIGN collection invoke changed")
    new = new.replace(collect_call, "    nop", 1)
    virus_tail = r"p0, (?P=arr), (?P<v_cb>[vp]\d+)" + (r", (?P<v_gen>[vp]\d+)" if has_gen else r"")
    virus_block = re.compile(
        r"    iget-object (?P<arr>[vp]\d+), p0, " + re.escape(owner) + r"->[^:\s]+:Ljava/util/ArrayList;\s+"
        r"invoke-virtual \{(?P=arr)\}, Ljava/util/ArrayList;->size\(\)I\s+move-result (?P<sz>[vp]\d+)\s+"
        r"new-array (?P=sz), (?P=sz), \[Ljava/lang/String;\s+"
        r"invoke-virtual \{(?P=arr), (?P=sz)\}, Ljava/util/ArrayList;->toArray\(\[Ljava/lang/Object;\)\[Ljava/lang/Object;\s+"
        r"move-result-object (?P=arr)\s+check-cast (?P=arr), \[Ljava/lang/String;\s+"
        r"invoke-direct \{" + virus_tail + r"\}, " + re.escape(virus.identity))
    v_hit = unique(virus_block.finditer(new), "Reviewed unused virus-path array")
    v_call_args = f"p0, {v_hit['arr']}, {v_hit['v_cb']}" + (f", {v_hit['v_gen']}" if has_gen else "")
    new = (new[:v_hit.start()] + f"    const/4 {v_hit['arr']}, 0x0\n\n"
           f"    invoke-direct {{{v_call_args}}}, {virus.identity}" + new[v_hit.end():])
    ctor_args = r"(?P=task), p0, (?P<s_cb>[vp]\d+), (?P=jarr)" + (r", (?P<s_gen>[vp]\d+)" if has_gen else r"")
    sign_block = re.compile(
        r"(?P<branch>    if-nez (?P<intl>[vp]\d+), (?P<end>:[\w]+)\s+)"
        r"const-string(?:/jumbo)? (?P<tag_reg>[vp]\d+), " + re.escape(json.dumps(log_tag)) + r"\s+"
        r"const-string(?:/jumbo)? (?P<msg_reg>[vp]\d+), \"SIGN\"\s+"
        r"invoke-static \{(?P=tag_reg), (?P=msg_reg)\}, " + re.escape(LOG) + r"\s+"
        r"new-instance (?P<task>[vp]\d+), " + re.escape(worker.owner) + r"\s+"
        r"iget-object (?P<jarr>[vp]\d+), p0, " + re.escape(owner) + r"->[^:\s]+:" + re.escape(ARRAY) + r"\s+"
        r"invoke-direct \{" + ctor_args + r"\}, " + re.escape(ctor.identity) + r"\s+"
        r"const/4 (?P<void_arr>[vp]\d+), 0x0\s+new-array (?P=void_arr), (?P=void_arr), \[Ljava/lang/Void;\s+"
        r"invoke-virtual \{(?P=task), (?P=void_arr)\}, Landroid/os/AsyncTask;->execute\(\[Ljava/lang/Object;\)Landroid/os/AsyncTask;"
        r"(?=\s+(?:(?P=end)|:try_end_\w+)\b)")
    hit = unique(sign_block.finditer(new), "Reviewed conditional SIGN dispatch")
    require(re.search(r"^[ \t]*" + re.escape(hit["end"]) + r"[ \t]*$", new[hit.end():], re.M),
            "Conditional SIGN skip label missing after dispatch")
    require(hit["s_cb"] == v_hit["v_cb"], "SIGN callback register differs from VIRUS check")
    distinct_regs = {hit["tag_reg"], hit["msg_reg"], "p0", hit["s_cb"]}
    if has_gen:
        require(hit["s_gen"] == v_hit["v_gen"], "SIGN generation register differs from VIRUS check")
        require(f"invoke-direct {{p0, {hit['s_cb']}, {hit['s_gen']}}}, {wifi.identity}" in new and
                re.search(r"\biput " + re.escape(hit["s_gen"]) + r", [vp]\d+, Landroid/os/Message;->arg1:I\b", new),
                "SIGN generation register differs from WIFI/timeout round id")
        distinct_regs.add(hit["s_gen"])
        require(len(distinct_regs) == 5, "SIGN log registers clobber live completion operands")
        finish_sign = f"invoke-direct {{p0, {hit['s_cb']}, {hit['s_gen']}}}, {countdown.identity}"
    else:
        require(len(distinct_regs) == 4, "SIGN log registers clobber live callback operand")
        finish_sign = f"invoke-interface {{{hit['s_cb']}}}, {complete}"
    replacement = (hit["branch"] + f"const-string {hit['tag_reg']}, {json.dumps(log_tag)}\n\n"
                   f"    const-string {hit['msg_reg']}, \"{NOTICE}\"\n\n"
                   f"    invoke-static {{{hit['tag_reg']}, {hit['msg_reg']}}}, {LOG}\n\n"
                   f"    {finish_sign}")
    new = new[:hit.start()] + replacement + new[hit.end():]
    timeout_hit = unique(re.finditer(
        r"const-wide(?:/16|/32)? (?P<treg>[vp]\d+), (?P<ms>0x[0-9a-f]+)\s+"
        r"invoke-virtual \{[vp]\d+, [vp]\d+, (?P=treg), [vp]\d+\}, "
        r"Landroid/os/Handler;->sendMessageDelayed\(Landroid/os/Message;J\)Z",
        new), "Payment bounded timeout fallback")
    timeout_ms = int(timeout_hit["ms"], 16)
    require(5000 <= timeout_ms <= 120000 and timeout_ms % 1000 == 0,
            "Payment fallback timeout outside reviewed bounds")
    timeout_seconds = timeout_ms // 1000
    require(collector.identity not in new and ctor.identity not in new and worker.owner not in new,
            "SIGN collection/dispatch remains reachable")
    require(new.count(root.identity) == 1 and new.count(wifi.identity) == 1 and new.count(virus.identity) == 1,
            "Local checks or unavailable-virus completion changed")
    plan.add("payment-sign-no-collection-or-dispatch", entry, new,
             "skip SIGN inventory and task; finish its CN slot without assessing safety")
    require(not (plan.targets & witnesses.keys()), "Changed method overlaps preserved SIGN witness")
    plan.witnesses = [witnesses[identity] for identity in sorted(witnesses)]
    plan.notes.extend([
        "One payment orchestrator method changes: no application/signature enumeration, path-array construction or SIGN AsyncTask launch. The private collector and HTTP worker have no remaining reviewed entry caller; shared networking is preserved.",
        "The second apkinfos reader belongs to the dedicated antivirus screen, already cut by the verified no-assessment onCreate with null saved state. It is preserved and witnessed; any additional endpoint reader fails review.",
        f"CN WIFI, root and the previously disabled virus subcheck remain. SIGN contributes exactly one completion-only count after a static no-assessment notice; it emits no risk, item or safe result. The original three-count handler and bounded {timeout_seconds}-second fallback remain.",
        "Requires and verifies the existing scan-scheduling virus no-work callback and payment positive-risk-only UI. No-risk completion emits no safe status 2/4; existing real root/risk warnings and platform AppOps/IME protection remain. This patch does not display a new failure banner.",
        "No existing data, manifest, resources, signing materials or device state are changed. Static/host checks cannot prove Android rendering, concurrent callbacks or device network behavior.",
    ])
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong manifest package for payment SIGN")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_file = decoded / STATE
    if state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid payment SIGN state: {error}") from error
        require(isinstance(state, dict), "Malformed payment SIGN state")
        require(state.get("version") == VERSION and state.get("profile") == PROFILE
                and state.get("package") == PACKAGE, "Payment SIGN state identity mismatch")
        saved = state.get("changes")
        require(isinstance(saved, list) and saved, "Empty payment SIGN state")
        seen = set()
        restored = []
        try:
            for item in saved:
                require(isinstance(item, dict), "Malformed payment SIGN state entry")
                identity = item.get("identity")
                require(isinstance(identity, str) and identity not in seen, "Duplicate/malformed SIGN method")
                seen.add(identity)
                method = tree.by_id.get(identity)
                require(method is not None and method.path.relative_to(decoded).as_posix() == item.get("file"),
                        "Payment SIGN method missing/moved: " + identity)
                require(method.text == item.get("after"), "Patched payment SIGN body differs: " + identity)
                require(isinstance(item.get("before"), str), "Missing SIGN original semantic evidence")
                restored.append((method, method.text))
                tree.set_method_text(method, item["before"])
                require(method.identity == identity, "Payment SIGN prototype changed")
            plan = build(tree)
            require(plan.changes == saved and plan.notes == state.get("notes")
                    and plan.witnesses == state.get("witnesses"), "Payment SIGN state no longer matches full semantic plan")
            return _result(PROFILE, saved, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = build(tree)
    outputs = {}
    for item in plan.changes:
        method = tree.by_id[item["identity"]]
        require(method.path not in outputs, "Unexpected multiple payment SIGN changes in one file")
        outputs[method.path] = tree.files[method.path][:method.start] + item["after"] + tree.files[method.path][method.end:]
    for path, content in outputs.items():
        path.write_text(content, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, content)
    state_file.write_text(json.dumps({"version": VERSION, "profile": PROFILE, "package": PACKAGE,
                                      "changes": plan.changes, "notes": plan.notes, "witnesses": plan.witnesses},
                                     ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return _result(PROFILE, plan.changes, plan.notes, "patched")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(apply(args.decoded), ensure_ascii=False, indent=2))
    except PatchError as error:
        parser.exit(2, f"REVIEW REQUIRED: {error}\n")
