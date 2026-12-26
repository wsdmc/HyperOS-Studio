"""Stop PrivacyRiskDetection's cloud app scan before collection, with honest UI.

Only a decoded candidate is modified. The async task still completes, every
remaining local row is awaited, and an unavailable result never becomes a clean
app list or a fabricated risk card. Replays reconstruct and validate the complete
semantic plan and preserved witnesses. No device, signing, network, or hash work.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import (
    Tree, Plan, PatchError, annotations, require, _manifest_package, _result,
)

VERSION = 1
PROFILE = "security-risk-app"
PACKAGE = "com.miui.securitycenter"
STATE = ".privacy-security-risk-app-state.json"
ACT = "Lcom/miui/permcenter/detection/PrivacyRiskDetectionActivity;"
CTX = "Landroid/content/Context;"
STR = "Ljava/lang/String;"
LIST = "Ljava/util/List;"
OBJECT = "Ljava/lang/Object;"
SPARSE = "Landroid/util/SparseArray;"
MAP = "Ljava/util/HashMap;"
TEXT = "Landroid/widget/TextView;"
IMAGE = "Landroid/widget/ImageView;"
VIEW = "Landroid/view/View;"
GET = LIST + "->get(I)Ljava/lang/Object;"
CANCEL = "Landroid/os/AsyncTask;->cancel(Z)Z"
CLOUD_NOTICE = "云端风险应用检测未执行 / Cloud app check not performed"
LOCAL_FAILURE = "本地权限检测未完成 / Local permission check incomplete"


def _one(items, rule):
    require(len(items) == 1, f"{rule}: expected exactly 1 candidate, found {len(items)}")
    return items[0]


def _hit(pattern, text, rule, flags=0):
    return _one(list(re.finditer(pattern, text, flags)), rule)


def _replace(plan, rule, method, body, count, action):
    plan.add(rule, method,
             f".method {method.head}\n    .locals {count}\n\n"
             + annotations(method.body) + body + ".end method", action)


def _field(accessor, kind):
    hit = _hit(r"iget(?:-object)?\s+p0,\s*p0,\s*(" + re.escape(ACT)
               + r"->[^\s:]+:" + re.escape(kind) + r")", accessor.body,
               "accessor field " + accessor.identity)
    require(not accessor.calls, "Accessor now performs additional work: " + accessor.identity)
    return hit[1]


def _retired_upstream_plan(tree, plan, keep):
    if ACT in tree.classes:
        return False
    legacy_classes = [
        cls for cls in tree.classes
        if cls.endswith(("/PrivacyRiskDetectionActivity;", "/RiskAppDeleteActivity;", "/RiskAppTask;"))
    ]
    if legacy_classes or any("/user/ra" in text for text in tree.files.values()):
        return False
    perm_acts = sorted(cls for cls in tree.classes if cls.endswith("/PermOptimizeDetectionActivity;"))
    require(len(perm_acts) == 1 and any("/permoptimize/" in cls for cls in tree.classes),
            "Legacy PrivacyRiskDetection absent without verified PermOptimizeDetectionActivity replacement")
    keep(tree.one("permoptimize replacement activity", owner=perm_acts[0], name="<init>", params="", ret="V"))
    cat_endpoints = keep(tree.one(
        "surviving category endpoint initializer", name="<clinit>", params="", ret="V",
        strings=("/user/cat",),
        calls=("Lcom/miui/securitykey/ConfigManager;->getSecurityHttpKey()Ljava/lang/String;",),
        static=True,
    ))
    require("/user/ra" not in cat_endpoints.body, "Unexpected /user/ra endpoint in retired-upstream tree")
    plan.retired_upstream = True
    return True


def build(tree):
    plan = Plan(tree)
    witnesses = {}

    def keep(method):
        witnesses[method.identity] = {
            "class": method.owner,
            "signature": method.signature,
            "file": method.path.relative_to(tree.root).as_posix(),
            "exact": method.text,
            "strings": [],
            "calls": [],
        }
        return method

    if _retired_upstream_plan(tree, plan, keep):
        plan.witnesses = [witnesses[key] for key in sorted(witnesses)]
        plan.notes = [
            "PrivacyRiskDetectionActivity, RiskAppDeleteActivity, RiskAppTask, and the /user/ra cloud endpoint were retired upstream in favor of local PermOptimizeDetectionActivity; verified absent across the full smali tree.",
        ]
        return plan

    # Follow the endpoint's actual field, transport wrapper and sole task caller.
    endpoints = keep(tree.one("risk endpoints", name="<clinit>", params="", ret="V",
                              strings=("/user/ra", "/user/cat"), static=True))
    endpoint_tail = endpoints.body[endpoints.body.index('"/user/ra"'):]
    endpoint_field = _hit(r"invoke-virtual \{(?P<builder>[vp]\d+)\}, Ljava/lang/StringBuilder;->toString\(\)Ljava/lang/String;\s+"
                          r"move-result-object (?P<value>[vp]\d+)\s+sput-object (?P=value),\s*(?P<field>L[^\s]+;->[^\s]+:"
                          + re.escape(STR) + r")", endpoint_tail, "risk endpoint field")["field"]
    request = keep(tree.one("risk endpoint wrapper", owner=endpoints.owner,
                            params=STR, ret=STR, static=True, contains=(endpoint_field,)))
    transport = keep(_one([tree.by_id[c] for c in request.calls if c in tree.by_id
                          and tree.by_id[c].owner == endpoints.owner
                          and tree.by_id[c].params == STR * 3 and tree.by_id[c].ret == STR],
                         "risk HTTP transport"))
    require("POST" in transport.strings
            and "Ljava/net/URL;->openConnection()Ljava/net/URLConnection;" in transport.calls
            and "Ljava/io/OutputStream;->write([B)V" in transport.calls,
            "Risk transport no longer has the reviewed POST payload contract")
    task = _one(tree.find(calls=(request.identity,)), "all direct risk endpoint callers")
    require(task.params == "" and task.ret == LIST and not task.static,
            "Risk task return contract changed")
    require(tree.classes.get(task.super, (None, None))[1] == "Landroid/os/AsyncTask;",
            "Risk task no longer extends the reviewed AsyncTask base")
    payload = keep(_one([tree.by_id[c] for c in task.calls if c in tree.by_id
                        and tree.by_id[c].owner == request.owner
                        and tree.by_id[c].params == LIST and tree.by_id[c].ret == STR],
                       "risk package/version payload"))
    require("apps" in payload.strings and "->versionCode:J" in payload.body
            and "->packageName:" + STR in payload.body,
            "Risk payload lost package/version evidence")
    collector = keep(_one([tree.by_id[c] for c in task.calls if c in tree.by_id
                          and tree.by_id[c].params == CTX and tree.by_id[c].ret == LIST
                          and tree.by_id[c].static], "risk inventory collector"))
    require("Landroid/content/pm/PackageManager;->getInstalledPackages(I)Ljava/util/List;" in collector.calls
            and "->flags:I" in collector.body and "and-int/lit8" in collector.body,
            "Risk inventory no longer enumerates/filter installed packages")
    require(task.body.index(collector.identity) < task.body.index(payload.identity)
            < task.body.index(request.identity), "Risk collection/request order changed")
    require("Lcom/google/gson/Gson;->fromJson(Ljava/lang/String;Ljava/lang/reflect/Type;)Ljava/lang/Object;" in task.calls,
            "Risk response parsing contract changed")
    bridge = keep(tree.one("risk task bridge", owner=task.owner, params="", ret=OBJECT,
                           calls=(task.identity,)))
    require("bridge" in bridge.head.split() and "synthetic" in bridge.head.split(),
            "Risk typed bridge changed")
    task_ctor = keep(tree.one("risk task constructor", owner=task.owner, name="<init>", ret="V"))
    listener = re.fullmatch(re.escape(CTX) + r"(L[^;]+;)", task_ctor.params)
    require(listener is not None, "Risk constructor listener changed")
    listener = listener[1]
    base_post = keep(tree.one("preserved async completion", owner=task.super,
                              name="onPostExecute", params=OBJECT, ret="V"))
    require("Landroid/os/AsyncTask;->isCancelled()Z" in base_post.calls
            and listener + "->a(Ljava/lang/Object;)V" in base_post.calls
            and "Ljava/lang/ref/Reference;->get()Ljava/lang/Object;" in base_post.calls,
            "Async completion/cancellation contract changed")
    base_worker = keep(tree.one("preserved async bridge dispatch", owner=task.super,
                                params="[Ljava/lang/Void;", ret=OBJECT))
    require(task.super + "->" + bridge.signature in base_worker.calls,
            "Async base no longer dispatches the typed worker bridge")

    start = tree.one("risk page start", owner=ACT, params="", ret="V",
                     calls=(task_ctor.identity, SPARSE + "->clear()V"))
    require([method.identity for method in tree.find(calls=(task_ctor.identity,))] == [start.identity],
            "Risk task has a new/unpaired constructor consumer")
    require([method.identity for method in tree.find(calls=(task.identity,))] == [bridge.identity],
            "Risk typed worker has a new direct consumer")
    require(not tree.find(calls=(bridge.identity,)),
            "Risk bridge now has a direct consumer outside reviewed AsyncTask dispatch")
    require(start.body.count("Landroid/os/AsyncTask;->execute([Ljava/lang/Object;)Landroid/os/AsyncTask;") == 3,
            "Risk page initial task set changed")
    listener_field = _hit(r"iget-object\s+(?P<listener>[vp]\d+),\s*p0,\s*(?P<field>"
                          + re.escape(ACT) + r"->[^\s:]+:" + re.escape(listener)
                          + r")\s+invoke-direct\s+\{(?P<task>[vp]\d+), p0, (?P=listener)\},\s*"
                          + re.escape(task_ctor.identity), start.body, "risk listener field")["field"]
    activity_ctor = keep(tree.one("risk activity constructor", owner=ACT, name="<init>", params="", ret="V"))
    callback_owner = _hit(r"new-instance\s+(?P<reg>[vp]\d+),\s*(?P<owner>L[^;]+;)\s+"
                          r"invoke-direct\s+\{(?P=reg), p0, [vp]\d+\},[^\n]+\n\s*"
                          r"iput-object\s+(?P=reg),\s*p0,\s*" + re.escape(listener_field),
                          activity_ctor.body, "risk listener construction")["owner"]
    callback = tree.one("risk list callback", owner=callback_owner, params=LIST, ret="V")
    callback_bridge = keep(tree.one("risk callback bridge", owner=callback_owner,
                                    params=OBJECT, ret="V", calls=(callback.identity,)))
    require(callback_bridge.signature == "a(Ljava/lang/Object;)V",
            "Risk callback interface dispatch changed")
    require(SPARSE + "->remove(I)V" in callback.calls and SPARSE + "->put(ILjava/lang/Object;)V" in callback.calls,
            "Risk callback no longer implements reviewed empty/positive result branches")
    _hit(r"const/16\s+[vp]\d+,\s*0xd\b", callback.body, "risk result key")
    weak_field = _hit(r"iget-object\s+[vp]\d+,\s*p0,\s*(L[^\s]+;->[^\s]+:Ljava/lang/ref/WeakReference;)",
                      callback.body, "risk callback weak activity")[1]

    list_calls = list(re.finditer(r"invoke-static\s+\{[vp]\d+\},\s*("
                                 + re.escape(ACT) + r"->[^\s(]+\(" + re.escape(ACT)
                                 + r"\)" + re.escape(LIST) + r")", callback.body))
    require(len(list_calls) == 3, "Risk callback row accessors changed")
    accessors = {}
    for index, hit in enumerate(list_calls):
        segment = callback.body[hit.end():list_calls[index + 1].start() if index + 1 < len(list_calls) else len(callback.body)]
        cast = _one([kind for kind in (VIEW, IMAGE, TEXT) if ", " + kind in segment],
                    "risk row accessor cast")
        accessors[cast] = keep(tree.by_id[hit[1]])
    require(set(accessors) == {VIEW, IMAGE, TEXT}, "Risk row accessors ambiguous")
    progress_field = _field(accessors[VIEW], LIST)
    icon_field = _field(accessors[IMAGE], LIST)
    label_field = _field(accessors[TEXT], LIST)
    finish_bridge = keep(_one([tree.by_id[c] for c in callback.calls if c in tree.by_id
                              and tree.by_id[c].owner == ACT and tree.by_id[c].params == ACT
                              and tree.by_id[c].ret == "V"], "risk callback completion bridge"))
    finish = _one([tree.by_id[c] for c in finish_bridge.calls if c in tree.by_id], "risk completion target")
    require(finish.owner == ACT and finish.params == "" and finish.ret == "V", "Risk completion target changed")
    stop = _one([tree.by_id[c] for c in finish.calls if c in tree.by_id
                 and tree.by_id[c].owner == ACT and tree.by_id[c].params == "Z"
                 and tree.by_id[c].ret == "V"], "risk completion cancel target")
    require(CANCEL in stop.calls, "Risk page cancellation contract changed")
    loop = _hit(r"const/4 (?P<one>[vp]\d+), 0x1\s+move (?P<index>[vp]\d+), (?P=one)\s+"
                 r"(?P<label>:[\w]+)\s+iget-object (?P<list>[vp]\d+), p0, " + re.escape(progress_field),
                 finish.body, "risk completion loop starting at one")
    require(VIEW + "->getVisibility()I" in finish.calls and GET in finish.calls
            and "add-int/lit8 " + loop["index"] + ", " + loop["index"] + ", 0x1" in finish.body,
            "Risk completion row-wait loop changed")

    renderer = tree.one("risk result renderer", owner=ACT, params="", ret="V",
                        calls=(TEXT + "->setSingleLine(Z)V", TEXT + "->setEllipsize(Landroid/text/TextUtils$TruncateAt;)V",
                               SPARSE + "->size()I", IMAGE + "->setImageResource(I)V"))
    cancelled = _hit(r"iget (?P<state>[vp]\d+), p0, (?P<field>" + re.escape(ACT)
                     + r"->[^\s:]+:I)\s+const/4 (?P<two>[vp]\d+), 0x2\s+"
                     r"if-ne (?P=state), (?P=two), (?P<label>:[\w]+)", renderer.body, "risk canceled renderer")
    canceled_body = renderer.body[cancelled.end():renderer.body.index(cancelled["label"] + "\n", cancelled.end())]
    neutral = _hit(r"iget-object (?P<image>[vp]\d+), p0, (?P<field>" + re.escape(ACT)
                   + r"->[^\s:]+:" + re.escape(IMAGE) + r")\s+const (?P<res>[vp]\d+), (?P<id>0x[\da-f]+)\s+"
                   r"invoke-virtual \{(?P=image), (?P=res)\}, " + re.escape(IMAGE + "->setImageResource(I)V"),
                   canceled_body, "existing incomplete icon")
    header_field = _one(re.findall(r"iget-object [vp]\d+, p0, (" + re.escape(ACT)
                                  + r"->[^\s:]+:" + re.escape(TEXT) + r")", canceled_body),
                        "risk header TextView")
    count_call = _one([c for c in renderer.calls if c in tree.by_id
                      and tree.by_id[c].params == "" and tree.by_id[c].ret == "I"
                      and tree.by_id[c].owner != ACT], "risk adapter real count")
    keep(tree.by_id[count_call])
    adapter_owner = tree.by_id[count_call].owner
    adapter_fields = set(re.findall(r"iget-object [vp]\d+, p0, (" + re.escape(ACT)
                                    + r"->[^\s:]+:" + re.escape(adapter_owner) + r")", renderer.body))
    adapter_field = _one(list(adapter_fields), "risk results adapter field")
    # Preserve the recommendation-only list used on user cancellation.
    reset_start = canceled_body.index("    new-instance v0, Ljava/util/ArrayList;")
    reset_end = canceled_body.rindex("    return-void")
    canceled_reset = canceled_body[reset_start:reset_end]
    require("->v(Ljava/util/List;)V" in canceled_reset and "new-instance v1," in canceled_reset,
            "Canceled recommendation list shape changed")
    preserved_prefix = renderer.body[:cancelled.start()]
    require(re.search(r"\.locals\s+4\b", preserved_prefix), "Risk renderer registers changed")

    local_callback = tree.one("permission result callback", params=MAP, ret="V",
                              contains=("Lcom/miui/permission/PermissionManager;->PERM_ID_LOCATION:J",
                                        "Lcom/miui/permission/PermissionManager;->PERM_ID_CONTACT:J",
                                        ACT))
    map_writer = keep(_one([tree.by_id[c] for c in local_callback.calls if c in tree.by_id
                           and tree.by_id[c].owner == ACT and tree.by_id[c].params == ACT + MAP
                           and tree.by_id[c].ret == "V"], "permission result map writer"))
    map_field = _hit(r"iput-object p1, p0, (" + re.escape(ACT) + r"->[^\s:]+:" + re.escape(MAP) + r")",
                     map_writer.body, "permission result map field")[1]
    permission_null = _hit(r"invoke-static \{(?P<activity>[vp]\d+), p1\}, " + re.escape(map_writer.identity)
                          + r"\s+(?P<branch>if-eqz p1, :[\w]+)", local_callback.body,
                          "permission null early return")
    require(permission_null["activity"] == "v0", "Permission result activity register changed")
    permission_task_owner = _one([owner for owner, (_, superclass) in tree.classes.items()
                                  if superclass == "Landroid/os/AsyncTask;"
                                  and owner[:-1] + "$a;" in tree.files[local_callback.path]],
                                 "permission AsyncTask callback owner")
    permission_task = keep(tree.one("permission map producer", owner=permission_task_owner,
                                    params="[Ljava/lang/String;", ret=MAP))
    require(".catch Ljava/lang/Exception;" in permission_task.body
            and "const/4 v0, 0x0" in permission_task.body
            and "get all app data error" in permission_task.strings
            and permission_task.body.rstrip().endswith("return-object v0"),
            "Permission source null failure contract changed")
    permission_post = keep(tree.one("permission callback dispatch", owner=permission_task_owner,
                                    params=MAP, ret="V"))
    require(permission_task_owner[:-1] + "$a;->a(Ljava/util/HashMap;)V" in permission_post.calls
            and "if-eqz" in permission_post.body,
            "Permission callback dispatch changed")
    keep(tree.one("permission platform post bridge", owner=permission_task_owner,
                  name="onPostExecute", params=OBJECT, ret="V", calls=(permission_post.identity,)))

    follow_callback = keep(tree.one("local row one initial callback", params="Ljava/lang/Boolean;", ret="V",
                                    contains=("IS_INTERNATIONAL_BUILD:Z", ACT)))
    follow_ctor = keep(_one([tree.by_id[c] for c in follow_callback.calls if c in tree.by_id
                            and tree.by_id[c].name == "<init>" and tree.by_id[c].params == listener],
                           "local row one follow-on task"))
    follow_writer = keep(_one([tree.by_id[c] for c in follow_callback.calls if c in tree.by_id
                              and tree.by_id[c].owner == ACT
                              and tree.by_id[c].params == ACT + follow_ctor.owner],
                             "follow-on task field writer"))
    follow_field = _hit(r"iput-object p1, p0, (" + re.escape(ACT) + r"->[^\s:]+:" + re.escape(follow_ctor.owner) + r")",
                        follow_writer.body, "follow-on task field")[1]
    # Both retained local producers must still terminate their own row. Merely
    # preserving the count/render accessors cannot prove the new all-row wait.
    local_chain_bridge = keep(_one([tree.by_id[c] for c in local_callback.calls if c in tree.by_id
                                   and tree.by_id[c].owner == ACT
                                   and tree.by_id[c].params == ACT + "I" and tree.by_id[c].ret == "V"],
                                  "permission chain start bridge"))
    local_chain = keep(_one([tree.by_id[c] for c in local_chain_bridge.calls if c in tree.by_id],
                            "permission chain start"))
    require(local_chain.owner == ACT and local_chain.params == "I" and local_chain.ret == "V",
            "Permission chain target changed")
    permission_follow_ctor = keep(_one([tree.by_id[c] for c in local_chain.calls if c in tree.by_id
                                       and tree.by_id[c].name == "<init>"
                                       and tree.by_id[c].params == CTX + listener],
                                      "permission follow-on task"))

    def local_listener(task_call_site, ctor, row):
        direct = re.escape(ctor.identity)
        match = _hit(r"iget-object\s+(?P<reg>[vp]\d+), p0, (?P<field>" + re.escape(ACT)
                     + r"->[^\s:]+:" + re.escape(listener) + r")\s+"
                     r"invoke-direct \{[vp]\d+, p0, (?P=reg)\}, " + direct,
                     task_call_site.body, "local listener field row " + str(row))
        construct = _hit(r"new-instance\s+(?P<reg>[vp]\d+),\s*(?P<owner>L[^;]+;)\s+"
                         r"invoke-direct\s+\{(?P=reg), p0, [vp]\d+\},[^\n]+\n\s*"
                         r"iput-object\s+(?P=reg),\s*p0,\s*" + re.escape(match["field"]),
                         activity_ctor.body, "local listener construction row " + str(row))
        return construct["owner"]

    row0_owner = local_listener(local_chain, permission_follow_ctor, 0)
    follow_listener_bridge = keep(_one([tree.by_id[c] for c in follow_callback.calls if c in tree.by_id
                                       and tree.by_id[c].owner == ACT
                                       and tree.by_id[c].params == ACT and tree.by_id[c].ret == listener],
                                      "input method follow-on listener accessor"))
    follow_listener_field = _field(follow_listener_bridge, listener)
    row1_owner = _hit(r"new-instance\s+(?P<reg>[vp]\d+),\s*(?P<owner>L[^;]+;)\s+"
                      r"invoke-direct\s+\{(?P=reg), p0, [vp]\d+\},[^\n]+\n\s*"
                      r"iput-object\s+(?P=reg),\s*p0,\s*" + re.escape(follow_listener_field),
                      activity_ctor.body, "input method listener construction")["owner"]
    for row, owner, params in ((0, row0_owner, LIST), (1, row1_owner, "Ljava/lang/Boolean;")):
        terminal = keep(tree.one("local terminal callback row " + str(row), owner=owner, params=params, ret="V",
                                 calls=(finish_bridge.identity, accessors[VIEW].identity, VIEW + "->setVisibility(I)V")))
        _hit(r"invoke-static \{[vp]\d+\}, " + re.escape(accessors[VIEW].identity)
             + r"\s+move-result-object (?P<view>[vp]\d+)\s+"
             r"const/4 (?P<row>[vp]\d+), " + re.escape(hex(row)) + r"\s+"
             r"invoke-interface \{(?P=view), (?P=row)\}, " + re.escape(GET)
             + r"\s+move-result-object (?P=view)\s+check-cast (?P=view), " + re.escape(VIEW)
             + r"\s+const/16 (?P<gone>[vp]\d+), 0x8\s+"
             r"invoke-virtual \{(?P=view), (?P=gone)\}, " + re.escape(VIEW + "->setVisibility(I)V"),
             terminal.body, "local terminal must hide own spinner row " + str(row))
        keep(tree.one("local interface callback bridge row " + str(row), owner=owner,
                      params=OBJECT, ret="V", calls=(terminal.identity,)))
    require(base_post.owner == follow_ctor.super == permission_follow_ctor.super,
            "Local tasks no longer share reviewed asynchronous completion base")
    destroy = tree.one("risk activity destroy", owner=ACT, name="onDestroy", params="", ret="V", calls=(CANCEL,))
    require(follow_field not in stop.body and follow_field not in destroy.body,
            "Follow-on task cancellation already present; review this version")

    # The null is an unavailable result only because the paired callback is
    # replaced below. A transport-only null/empty patch would be incorrect.
    _replace(plan, "risk-no-inventory", task,
             "    const/4 v0, 0x0\n\n    return-object v0\n", 1,
             "unavailable result before app inventory, payload, and POST")

    def row_result(row, message, regs=("v1", "v2", "v3")):
        view, index, value = regs
        return (
            f"    invoke-static {{v0}}, {accessors[VIEW].identity}\n\n"
            f"    move-result-object {view}\n\n    const/4 {index}, {hex(row)}\n\n"
            f"    invoke-interface {{{view}, {index}}}, {GET}\n\n"
            f"    move-result-object {view}\n\n    check-cast {view}, {VIEW}\n\n"
            f"    const/16 {value}, 0x8\n\n    invoke-virtual {{{view}, {value}}}, {VIEW}->setVisibility(I)V\n\n"
            f"    invoke-static {{v0}}, {accessors[IMAGE].identity}\n\n    move-result-object {view}\n\n"
            f"    invoke-interface {{{view}, {index}}}, {GET}\n\n    move-result-object {view}\n\n"
            f"    check-cast {view}, {IMAGE}\n\n    const {value}, {neutral['id']}\n\n"
            f"    invoke-virtual {{{view}, {value}}}, {IMAGE}->setImageResource(I)V\n\n"
            f"    invoke-static {{v0}}, {accessors[TEXT].identity}\n\n    move-result-object {view}\n\n"
            f"    invoke-interface {{{view}, {index}}}, {GET}\n\n    move-result-object {view}\n\n"
            f"    check-cast {view}, {TEXT}\n\n    const-string {value}, {json.dumps(message, ensure_ascii=False)}\n\n"
            f"    invoke-virtual {{{view}, {value}}}, {TEXT}->setText(Ljava/lang/CharSequence;)V\n\n"
            f"    invoke-static {{v0}}, {finish_bridge.identity}\n\n"
        )

    callback_body = (
        f"    iget-object v0, p0, {weak_field}\n\n"
        "    invoke-virtual {v0}, Ljava/lang/ref/Reference;->get()Ljava/lang/Object;\n\n"
        f"    move-result-object v0\n\n    check-cast v0, {ACT}\n\n"
        "    if-eqz v0, :privacy_risk_callback_done\n\n"
        "    invoke-virtual {v0}, Lmiuix/appcompat/app/AppCompatActivity;->isFinishing()Z\n\n"
        "    move-result v1\n\n    if-nez v1, :privacy_risk_callback_done\n\n"
        "    invoke-virtual {v0}, Landroid/app/Activity;->isDestroyed()Z\n\n"
        "    move-result v1\n\n    if-nez v1, :privacy_risk_callback_done\n\n"
        + row_result(2, CLOUD_NOTICE)
        + "    :privacy_risk_callback_done\n    return-void\n"
    )
    _replace(plan, "risk-unavailable-callback", callback, callback_body, 4,
             "complete risk row explicitly unavailable; no safe result or fake risk card")

    # Reset both completion markers and stale success presentation on every run.
    reset = f"\n    const/4 v1, 0x0\n\n    iput-object v1, p0, {map_field}\n\n"
    for tag, field, cast, call in (
        ("progress", progress_field, VIEW, VIEW + "->setVisibility(I)V"),
        ("icons", icon_field, IMAGE, IMAGE + "->setImageResource(I)V"),
        ("labels", label_field, TEXT, TEXT + "->setText(Ljava/lang/CharSequence;)V"),
    ):
        reset += (
            f"    iget-object v1, p0, {field}\n\n"
            "    invoke-interface {v1}, Ljava/util/List;->iterator()Ljava/util/Iterator;\n\n"
            f"    move-result-object v1\n\n    :privacy_risk_reset_{tag}\n"
            "    invoke-interface {v1}, Ljava/util/Iterator;->hasNext()Z\n\n    move-result v2\n\n"
            f"    if-eqz v2, :privacy_risk_reset_{tag}_done\n\n"
            "    invoke-interface {v1}, Ljava/util/Iterator;->next()Ljava/lang/Object;\n\n    move-result-object v2\n\n"
            f"    check-cast v2, {cast}\n\n    invoke-virtual {{v2, v0}}, {call}\n\n"
            f"    goto :privacy_risk_reset_{tag}\n\n    :privacy_risk_reset_{tag}_done\n"
        )
    start_clear = _hit(r"    invoke-virtual \{[vp]\d+\}, " + re.escape(SPARSE + "->clear()V") + r"\n",
                       start.text, "risk results reset")
    require("const/4 v0, 0x0" in start.text[:start_clear.start()]
            and re.search(r"\.locals 3\b", start.text), "Risk start zero/register contract changed")
    plan.add("risk-reset-every-run", start,
             start.text[:start_clear.end()] + reset + start.text[start_clear.end():],
             "reset three progress rows, old result icons/text and local failure state before tasks")
    seed = f"move {loop['index']}, {loop['one']}"
    require(finish.text.count(seed) == 1, "Completion loop seed is ambiguous")
    finish_new = finish.text.replace(seed, f"const/4 {loop['index']}, 0x0")
    finish_new = finish_new.replace("    const/4 " + loop["one"] + ", 0x1",
        f"    iget {loop['one']}, p0, {cancelled['field']}\n\n"
        f"    if-eqz {loop['one']}, :privacy_risk_wait_rows\n\n    return-void\n\n"
        f"    :privacy_risk_wait_rows\n    const/4 {loop['one']}, 0x1", 1)
    plan.add("risk-wait-all-local-rows", finish, finish_new,
             "wait rows zero, one, two; preserve true completion flag and all local result assembly")

    old_branch = permission_null["branch"]
    require(local_callback.text.count(old_branch) == 1, "Permission null branch is ambiguous")
    null_body = ("if-nez p1, :privacy_risk_permissions_available\n\n"
                 + row_result(0, LOCAL_FAILURE)
                 + "    return-void\n\n    :privacy_risk_permissions_available")
    plan.add("risk-local-failure-completes", local_callback,
             local_callback.text.replace(old_branch, null_body),
             "null permission source is explicit failure; finish this dependent row without fabricating zero")

    # Keep actual local cards/counts. The original canceled-page recommendations
    # are retained; all three result branches now carry the unavailable scope.
    prefix = re.sub(r"^\s*\.locals 4\s*", "", preserved_prefix, count=1)
    title = (
        prefix
        + f"    iget v0, p0, {cancelled['field']}\n\n    const/4 v1, 0x2\n\n"
        "    if-ne v0, v1, :privacy_risk_make_title\n\n"
        + canceled_reset
        + "    :privacy_risk_make_title\n    new-instance v0, Ljava/lang/StringBuilder;\n\n"
        "    invoke-direct {v0}, Ljava/lang/StringBuilder;-><init>()V\n\n"
        f"    const-string v1, {json.dumps(CLOUD_NOTICE, ensure_ascii=False)}\n\n"
        "    invoke-virtual {v0, v1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
        f"    iget v1, p0, {cancelled['field']}\n\n    const/4 v2, 0x2\n\n"
        "    if-ne v1, v2, :privacy_risk_local_status\n\n"
        '    const-string v1, "\\n本地检查已中止 / Local checks stopped"\n\n'
        "    invoke-virtual {v0, v1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
        "    goto :privacy_risk_local_count\n\n    :privacy_risk_local_status\n"
        f"    iget-object v1, p0, {map_field}\n\n    if-nez v1, :privacy_risk_local_count\n\n"
        f"    const-string v1, {json.dumps(chr(10) + LOCAL_FAILURE, ensure_ascii=False)}\n\n"
        "    invoke-virtual {v0, v1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
        "    :privacy_risk_local_count\n"
        '    const-string v1, "\\n本地待处理项 / Local findings: "\n\n'
        "    invoke-virtual {v0, v1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
        f"    iget-object v1, p0, {adapter_field}\n\n    invoke-virtual {{v1}}, {count_call}\n\n"
        "    move-result v1\n\n    invoke-virtual {v0, v1}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;\n\n"
        "    invoke-virtual {v0}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;\n\n    move-result-object v0\n\n"
        f"    iget-object v1, p0, {header_field}\n\n    const/4 v2, 0x0\n\n"
        f"    invoke-virtual {{v1, v2}}, {TEXT}->setSingleLine(Z)V\n\n"
        f"    invoke-virtual {{v1, v2}}, {TEXT}->setEllipsize(Landroid/text/TextUtils$TruncateAt;)V\n\n"
        f"    invoke-virtual {{v1, v0}}, {TEXT}->setText(Ljava/lang/CharSequence;)V\n\n"
        f"    iget-object v1, p0, {neutral['field']}\n\n    const v2, {neutral['id']}\n\n"
        f"    invoke-virtual {{v1, v2}}, {IMAGE}->setImageResource(I)V\n\n    return-void\n"
    )
    _replace(plan, "risk-final-unavailable-summary", renderer, title, 4,
             "persistent unperformed cloud scope, cancellation/failure and true local findings; incomplete icon")
    rerender = tree.one("risk result removal rerender", owner=ACT, params="I", ret="V",
                        calls=(renderer.identity, "Landroid/graphics/Paint;->measureText(Ljava/lang/String;)F"))
    count_write = _hit(r"    invoke-static \{[vp]\d+, [vp]\d+, [vp]\d+\}, L[^\s]+;->[^\s(]+\("
                       + re.escape(TEXT) + r"II\)V", rerender.text, "remaining findings title write")
    plan.add("risk-rerender-keeps-unavailable", rerender,
             rerender.text[:count_write.start()] + f"    invoke-direct {{p0}}, {renderer.identity}"
             + rerender.text[count_write.end():],
             "retain unavailable scope after local findings are handled")

    # The original owner forgot its chained input-method task in both paths.
    # Cancelling it prevents old callbacks from satisfying a newly reset row.
    for method, rule, reg, flag in ((stop, "risk-stop-all-tasks", "p1", "v0"),
                                    (destroy, "risk-destroy-all-tasks", "v0", "v1")):
        anchor = _hit(r"    iget-object " + reg + r", p0, " + re.escape(ACT)
                      + r"->[^\s:]+:" + re.escape(permission_task_owner)
                      + r"\n(?=\s*if-eqz " + reg + r", :[\w]+)", method.text,
                      rule + " last task anchor")
        add = (f"    iget-object {reg}, p0, {follow_field}\n\n"
               f"    if-eqz {reg}, :privacy_risk_follow_cancelled\n\n"
               f"    invoke-virtual {{{reg}, {flag}}}, {CANCEL}\n\n"
               "    :privacy_risk_follow_cancelled\n")
        # There are two reads of the permission task (cancel and its cleanup).
        plan.add(rule, method, method.text[:anchor.start()] + add + method.text[anchor.start():],
                 "cancel pending local input-method task on stop/destroy; prevent stale rerun callbacks")

    require(len(plan.changes) == 9, "Risk patch target set changed")
    plan.witnesses = [witnesses[key] for key in sorted(witnesses) if key not in plan.targets]
    plan.notes = [
        "RiskAppTask completes with unavailable null only together with its explicit unavailable callback; no app inventory, JSON payload or /user/ra POST is executed.",
        "No risk card or clean result is fabricated. Other permission/blur/input-method checks and real local findings remain; every run waits all three terminal rows.",
        "The existing null permission-map failure now terminates that dependent row as incomplete; its downstream permission subtask cannot produce a fabricated zero result.",
        "Every result render and local finding removal retains cloud-not-performed scope and the existing incomplete icon. Pending chained tasks are cancelled on stop/destroy.",
        "Only these new method bodies are changed. The shared /user/cat and HTTP helpers, local AppOps implementation, ordinary app actions and existing databases remain untouched.",
        "Host semantic/replay checks and any assembly verification are separate from Android runtime/UI validation; no device or network observation is claimed.",
    ]
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong manifest package for SecurityCenter risk patch")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / STATE
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid risk patch state: {error}") from error
        require(state.get("version") == VERSION and state.get("profile") == PROFILE
                and state.get("package") == PACKAGE, "Risk state version/profile/package mismatch")
        changes = state.get("changes")
        if state.get("retired_upstream") is True:
            require(changes == [] and isinstance(state.get("witnesses"), list) and state["witnesses"],
                    "Invalid retired-upstream risk state")
            for witness in state["witnesses"]:
                require(isinstance(witness, dict), "Malformed retired-upstream risk witness")
                w_id = witness.get("class", "") + "->" + witness.get("signature", "")
                w_method = tree.by_id.get(w_id)
                require(w_method is not None
                        and w_method.path.relative_to(decoded).as_posix() == witness.get("file")
                        and w_method.text == witness.get("exact"),
                        "Retired-upstream risk witness differs: " + w_id)
            plan = build(tree)
            require(getattr(plan, "retired_upstream", False) is True and plan.changes == []
                    and plan.notes == state.get("notes") and plan.witnesses == state.get("witnesses"),
                    "Retired-upstream risk state no longer matches semantic verification")
            return _result(PROFILE, [], plan.notes, "already-patched-verified")
        require(isinstance(changes, list) and changes, "Risk state has no changes")
        seen = set()
        restored = []
        try:
            for item in changes:
                require(isinstance(item, dict), "Invalid risk state change")
                identity = item.get("identity")
                require(isinstance(identity, str) and identity not in seen, "Duplicate/invalid risk state identity")
                seen.add(identity)
                method = tree.by_id.get(identity)
                require(method is not None and method.path.relative_to(decoded).as_posix() == item.get("file"),
                        "Risk state method missing/moved")
                require(method.text == item.get("after"), "Patched risk body differs: " + identity)
                require(isinstance(item.get("before"), str), "Missing risk semantic evidence")
                restored.append((method, method.text))
                tree.set_method_text(method, item["before"])
                require(method.identity == identity, "Risk state prototype changed")
            plan = build(tree)
            require(not getattr(plan, "retired_upstream", False)
                    and plan.changes == changes and plan.notes == state.get("notes")
                    and plan.witnesses == state.get("witnesses"), "Risk state no longer matches full semantic plan")
            return _result(PROFILE, changes, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = build(tree)
    if getattr(plan, "retired_upstream", False):
        require(not plan.changes and plan.witnesses, "Malformed retired-upstream risk plan")
        state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
                 "retired_upstream": True, "changes": [], "witnesses": plan.witnesses, "notes": plan.notes}
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        return _result(PROFILE, [], plan.notes, "retired-upstream")
    edits = {}
    for change in plan.changes:
        method = tree.by_id[change["identity"]]
        edits.setdefault(method.path, []).append((method.start, method.end, change["after"]))
    outputs = {}
    for path, replacements in edits.items():
        content = tree.files[path]
        for start, end, replacement in sorted(replacements, reverse=True):
            content = content[:start] + replacement + content[end:]
        outputs[path] = content
    for path, content in outputs.items():
        path.write_text(content, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, content)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "witnesses": plan.witnesses, "notes": plan.notes}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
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
