"""Order real local results before optimization and disclose excluded antivirus.

This profile follows scan-scheduling. It changes seven previously unmodified
methods; generated callbacks carry a per-invocation queue identity. Lifecycle
requests and publication are serialized on the existing manager Handler.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import Tree, Plan, Method, PatchError, require, _manifest_package, _result, METHOD_RE, CLASS_RE, SUPER_RE
import arsc_ids

VERSION = 1
PROFILE = "security-local-completion"
PACKAGE = "com.miui.securitycenter"
STATE = ".privacy-security-local-completion-state.json"
CTX = "Landroid/content/Context;"
OBJ = "Ljava/lang/Object;"
STR = "Ljava/lang/String;"
LIST = "Ljava/util/List;"
HANDLER = "Landroid/os/Handler;"
SCOPE = "病毒扫描已停用，未执行病毒评估。 Virus scanning disabled; no virus assessment."
LOCAL = "本地检查与优化状态，非完整安全评估。 Local checks and optimization; not a complete safety assessment."
ERROR = "本地检查未完成，未生成安全结论。 Local check incomplete; no safety assessment."


def one(values, reason):
    values = list(values)
    require(len(values) == 1, f"{reason}: expected one, found {len(values)}")
    return values[0]


def body(method, code, *, head=None):
    return f".method {head or method.head}\n{code.strip()}\n.end method"


def strip_insns(method):
    return [line.strip() for line in method.body.splitlines()
            if line.strip() and not line.strip().startswith((".", "#"))]


def replace_once(text, old, new, reason):
    require(text.count(old) == 1, reason)
    return text.replace(old, new, 1)


def build(tree):
    plan = Plan(tree)
    witnesses = {}
    extras = []
    files = {}

    def witness(method):
        witnesses[method.identity] = {"class": method.owner, "signature": method.signature,
            "file": method.path.relative_to(tree.root).as_posix(), "exact": method.text,
            "strings": [], "calls": []}
        return method

    start = tree.one("local-optimize-start", params=None, ret="V",
                     strings=("SecurityManager startScanAndOptimize:---------------------------------",))
    manager = start.owner
    predict = tree.one("local-predict-start", owner=manager, ret="V",
                       strings=("SecurityManager startPredictScan:---------------------------------",))
    launch = tree.one("local-config-launch", owner=manager, ret="V", static=False,
                      strings=("SecurityManager startScanAutoItem(2)",))
    config = tree.one("local-config-worker", name="run", params="", ret="V",
                      strings=("scanSystemConfig start", "scanSystemConfig end"))
    cancel = one(
        [m for m in tree.find(owner=manager, params="", ret="V", static=False,
                              calls=("Ljava/lang/Thread;->interrupt()V",), contains=("monitor-enter",))
         if "public" in m.head.split()],
        "local-cancel",
    )
    root_parts = start.path.relative_to(tree.root).parts
    prefix = manager[:-1].rsplit("/", 1)[0] + "/PrivacyLocalCompletion"
    dispatch, worker, progress = prefix + "Dispatch;", prefix + "Worker;", prefix + "Progress;"
    for cls in (dispatch, worker, progress):
        require(cls not in tree.classes, "Generated completion class already present without state: " + cls)

    # Derive original owners/fields/callbacks from the known collaboration shape.
    params = re.fullmatch(r"(L[^;]+;)(L[^;]+;)(L[^;]+;)(L[^;]+;)", start.params)
    require(params is not None and start.static is False, "Optimize callback prototype changed")
    optimizer, manual, observer, interrupted = params.groups()
    require(predict.params == manual + interrupted and launch.params == "Z" + interrupted,
            "Predict/config callback prototype changed")
    interrupted_method = one(tree.by_owner.get(interrupted, ()), "Interrupted callback method")
    require("abstract" in interrupted_method.head.split() and interrupted_method.params == ""
            and interrupted_method.ret == "V", "Interrupted callback contract changed")
    publisher = witness(tree.one("local-publication-runnable", name="run", params="", ret="V",
                                  contains=("startScanAutoItem onFinishScan()  InterruptedException",)))
    # Enclosing callback is the owner of the callback field on the publication runnable.
    original_cb = one(set(re.findall(r"iget-object [vp]\d+, p0, " + re.escape(publisher.owner) +
                                 r"->[^:\s]+:(L[^;]+;)\s+\n?\s*iget-object", publisher.body)),
                      "Publication enclosing callback")
    original_cb_path = tree.classes[original_cb][0]
    callback_cls = one(re.findall(r"^\.implements (L[^;]+;)\s*$", tree.files[original_cb_path], re.M),
                       "Config callback interface")
    original_cb_ctor = witness(one(
        [m for m in tree.by_owner.get(original_cb, ()) if m.name == "<init>" and m.ret == "V"],
        "local-config-callback-constructor",
    ))
    require(original_cb_ctor.params in (manager + "Z" + interrupted, manager + "ZJ" + interrupted),
            "Config callback constructor prototype changed")
    has_generation_ctor = original_cb_ctor.params == manager + "ZJ" + interrupted
    gen_get = (witness(tree.one("manager-generation-getter", owner=manager, static=True,
                                params=manager, ret="Ljava/util/concurrent/atomic/AtomicLong;"))
               if has_generation_ctor else None)
    callback_finish = witness(tree.one("local-config-callback-finish", owner=original_cb, params=LIST + "I", ret="V",
                                      strings=("startScanAutoItem =============> onFinishScan",)))
    callback_progress = witness(tree.one("local-config-callback-progress", owner=original_cb,
                                        params="II" + OBJ, ret="V"))
    callback_start = witness(tree.one("local-config-callback-start", owner=original_cb, params="", ret="V",
                                      strings=("startScanAutoItem -------------> onStartScan",)))
    callback_error = witness(tree.one("local-config-callback-error", owner=original_cb, params="", ret="V",
                                      strings=("startScanAutoItem onInterrupted()",)))
    require(re.search(r"^\.class (?![^\n]*\bfinal\b)", tree.files[original_cb_ctor.path], re.M),
            "Config callback must remain subclassable")
    score_publish_id = one((c for c in publisher.calls if c.endswith("(" + LIST + ")V") and "ScoreManager" in c),
                           "Real system score publication")
    score_publish = witness(tree.by_id[score_publish_id])
    score_owner = score_publish.owner
    score_get = witness(tree.one("manager-score-getter", owner=manager, static=True, params=manager, ret=score_owner))
    handler_get = witness(tree.one("manager-handler-getter", owner=manager, static=True, params=manager, ret=HANDLER))
    context_get = witness(tree.one("manager-context-getter", owner=manager, static=True, params=manager, ret=CTX))
    queue_calls = sorted(c for c in publisher.calls if c.endswith(")V") and re.search(r"\(L[^;]+;L[^;]+;\)V$", c))
    queue_puts = [tree.by_id[c] for c in queue_calls if c in tree.by_id and "Ljava/util/concurrent/BlockingQueue;->put(" in tree.by_id[c].body]
    require(len(queue_puts) == 2, "Two original CONFIG completion queues required")
    flag_field = one(re.findall(r"iget-boolean [vp]\d+, [vp]\d+, " + re.escape(original_cb) + r"->([^:\s]+):Z", publisher.body), "Predict flag")
    queue_reset_fields = re.findall(r"iget-object [vp]\d+, p0, (" + re.escape(manager) + r"->[^:\s]+:L[^;]+;)\s+\n?\s*invoke-virtual \{[vp]\d+\}, L[^;]+;->a\(\)V", start.body)
    false_queue_field = one((field for field in queue_reset_fields if field.split(":", 1)[1] in {m.owner for m in queue_puts}), "Optimize queue reset")
    queue_owner = false_queue_field.split(":", 1)[1]
    queue_get = witness(tree.one("manager-round-queue-getter", owner=manager, static=True, params=manager, ret=queue_owner))
    false_put = witness(one((m for m in queue_puts if m.owner == queue_owner), "Optimize CONFIG queue"))
    true_put = witness(one((m for m in queue_puts if m.owner != queue_owner), "Predict CONFIG queue"))
    true_get = witness(tree.one("manager-predict-queue-getter", owner=manager, static=True, params=manager, ret=true_put.owner))
    false_enum = re.fullmatch(r"(L[^;]+;)(L[^;]+;)", false_put.params)
    true_enum = re.fullmatch(r"(L[^;]+;)(L[^;]+;)", true_put.params)
    require(false_enum and true_enum and false_enum[2] == true_enum[2], "Queue entry prototype changed")
    entry_cls = false_enum[2]
    false_stage = one(re.findall(r"sget-object [vp]\d+, (" + re.escape(false_enum[1]) + r"->[^:\s]+:" + re.escape(false_enum[1]) + r")", publisher.body), "CONFIG optimize stage")
    true_stage = one(re.findall(r"sget-object [vp]\d+, (" + re.escape(true_enum[1]) + r"->[^:\s]+:" + re.escape(true_enum[1]) + r")", publisher.body), "CONFIG predict stage")
    entry_ctor_id = one((c for c in publisher.calls if c.startswith(entry_cls + "-><init>(")), "Completion entry constructor")
    entry_ctor = witness(tree.by_id[entry_ctor_id])
    end_flag = one(set(re.findall(r"sget-object [vp]\d+, (" + re.escape(entry_ctor.params) + r"->[^:\s]+:" + re.escape(entry_ctor.params) + r")", publisher.body)), "Completion enum")
    queue_ctor = witness(tree.one("fresh-round-queue-constructor", owner=queue_owner, name="<init>", params="", ret="V"))
    config_owner = config.owner.rsplit("$", 1)[0] + ";"
    config_ctor = witness(tree.one("local-config-worker-constructor", owner=config.owner, name="<init>",
                                   params=config_owner + callback_cls, ret="V"))
    config_field = one(re.findall(r"iget-object [vp]\d+, p0, (" + re.escape(manager) + r"->[^:\s]+:" + re.escape(config_owner) + ")", launch.body), "SystemCheckManager field")
    continuation = witness(tree.one("existing-excluded-virus-continuation", params="I", ret="V",
                                    strings=("Virus scan disabled; excluded from this check.",)))
    viral_cb = continuation.owner
    viral_ctor = witness(tree.one("local-followup-constructor", owner=viral_cb, name="<init>",
                                  params=manager + "Z" + observer + interrupted + optimizer + STR, ret="V"))
    viral_bridge = witness(tree.one("local-followup-bridge", owner=viral_cb, static=True,
                                    params=viral_cb + "I", ret="V", calls=(continuation.identity,)))
    viral_start = witness(tree.one("local-followup-start", owner=viral_cb, params="", ret="V",
                                   strings=("startScanSystemApps -------------> onStartScan",)))
    cloud_launch = witness(tree.one("old-home-viral-launch", owner=manager, params="Z" + observer + interrupted + optimizer,
                                    ret="V", strings=("prepare to startHomeScan, isPredict=",)))
    disabled_virus = witness(one(
        [m for m in tree.by_owner.get(config_owner, ())
         if not m.static and m.ret == "V"
         and re.fullmatch("Z" + re.escape(callback_cls) + r"ZLjava/util/Map;" + re.escape(STR) + r"L[^;]+;I", m.params)],
        "disabled-home-virus-prerequisite",
    ))
    require(strip_insns(disabled_virus) == [
        "if-eqz p2, :done",
        f"invoke-interface {{p2}}, {callback_cls}->{callback_start.signature}",
        f"invoke-interface {{p2}}, {callback_cls}->{callback_error.signature}",
        ":done",
        "return-void",
    ], "Apply scan-scheduling first; homepage virus callback shape changed")
    require(continuation.identity not in {start.identity, predict.identity, launch.identity, config.identity, cancel.identity}, "Old profile target collision")
    require("->U()V" not in continuation.body and "VirusScanModel;" not in continuation.body,
            "Honest excluded-virus continuation prerequisite missing")
    for call in (original_cb_ctor.identity, config_ctor.identity):
        require(bool(tree.callers_of.get(call)), "Configuration construction missing")

    # New same-owner methods may access private manager fields. Their signatures
    # are recorded as additions, and the full affected class is replay-checked.
    begin_sig = "privacyLocalBegin()V"
    start_now_sig = "privacyLocalOptimizeNow(" + start.params + ")V"
    predict_now_sig = "privacyLocalPredictNow(" + predict.params + ")V"
    cancel_now_sig = "privacyLocalCancelNow()V"
    helper_begin = manager + "->" + begin_sig
    start_now, predict_now, cancel_now = (manager + "->" + s for s in (start_now_sig, predict_now_sig, cancel_now_sig))
    run_launch_sig = "privacyLocalLaunch(Z" + interrupted + viral_cb + ")V"
    run_launch = manager + "->" + run_launch_sig
    for sig in (begin_sig, start_now_sig, predict_now_sig, cancel_now_sig, run_launch_sig):
        require(manager + "->" + sig not in tree.by_id, "Generated manager method exists without state")

    def added(rule, owner, signature, text, file):
        identity = owner + "->" + signature
        extras.append({"rule": rule, "identity": identity, "file": file,
                       "action": "generated-local-completion", "before": None, "after": text})

    manager_file = start.path.relative_to(tree.root).as_posix()
    round_field = false_queue_field
    # This block is the original cancel method's poller interrupt/null section.
    interrupt_section = re.search(r"    iget-object v0, p0, " + re.escape(manager) + r"->[^:\s]+:" + re.escape(OBJ) +
                                  r"\n.*?\.catchall \{:try_start_0 \.\. :try_end_0\} :catchall_0", cancel.body, re.S)
    require(interrupt_section is not None, "Original poller cancellation block changed")
    tail = re.search(r"    :goto_1\n.*?throw v1", cancel.body, re.S)
    require(tail is not None, "Original poller monitor exit changed")
    begin_text = (f".method {begin_sig}\n    .locals 3\n\n" + interrupt_section[0] +
                  f"\n\n    new-instance v0, {queue_owner}\n\n    invoke-direct {{v0}}, {queue_ctor.identity}\n\n"
                  f"    iput-object v0, p0, {round_field}\n\n    return-void\n\n" + tail[0] + "\n.end method")
    added("round-poller-cancel-and-new-queue", manager, begin_sig, begin_text, manager_file)

    def wrapper(method, action, args):
        # m request removes pending starts exactly once before scheduling Stop.
        values = "\n".join(args)
        clear = f"    const-class v1, {dispatch}\n\n    invoke-virtual {{v0, v1}}, {HANDLER}->removeCallbacksAndMessages({OBJ})V\n\n" if action == 2 else ""
        return body(method, f"""
    .locals 8
    invoke-static {{p0}}, {handler_get.identity}
    move-result-object v0
{clear}    invoke-virtual {{v0}}, {HANDLER}->getLooper()Landroid/os/Looper;
    move-result-object v1
    invoke-static {{}}, Landroid/os/Looper;->myLooper()Landroid/os/Looper;
    move-result-object v2
    if-eq v1, v2, :direct
    new-instance v1, {dispatch}
    move-object v2, p0
    const/4 v3, 0x{action:x}
{values}
    invoke-direct/range {{v1 .. v7}}, {dispatch}-><init>({manager}I{optimizer}{manual}{observer}{interrupted})V
    const/4 v2, 0x{int(action != 2):x}
    invoke-static {{v0, v1, v2}}, {dispatch}->enqueue({HANDLER}Ljava/lang/Runnable;Z)V
    return-void
    :direct
    invoke-virtual {{{'p0, p1, p2, p3, p4' if action == 0 else 'p0, p1, p2' if action == 1 else 'p0'}}}, {start_now if action == 0 else predict_now if action == 1 else cancel_now}
    return-void
""")
    plan.add("main-handler-optimize-request", start, wrapper(start, 0, ["    move-object v4, p1", "    move-object v5, p2", "    move-object v6, p3", "    move-object v7, p4"]), "serialize-optimize-start")
    plan.add("main-handler-predict-request", predict, wrapper(predict, 1, ["    const/4 v4, 0x0", "    move-object v5, p1", "    const/4 v6, 0x0", "    move-object v7, p2"]), "serialize-predict-start")
    plan.add("main-handler-cancel-request", cancel, wrapper(cancel, 2, ["    const/4 v4, 0x0", "    const/4 v5, 0x0", "    const/4 v6, 0x0", "    const/4 v7, 0x0"]), "cancel-prior-pending-starts-once")

    # Preserve original optimize body, except replace x+C with one owned worker.
    now_text = start.text.replace(start.head, start_now_sig, 1)
    locals_decl = one(re.finditer(r"^    \.locals (\d+)\n", now_text, re.M), "Optimize register declaration")
    require(3 <= int(locals_decl[1]) <= 8, "Optimize register count out of reviewed bounds")
    now_text = replace_once(now_text, locals_decl[0], "    .locals 8\n\n    invoke-virtual {p0}, " + helper_begin + "\n", "Optimize register declaration changed")
    now_text = now_text.replace("SecurityManager startScanAndOptimize:---------------------------------", "Privacy local optimize start")
    old_sequence = (f"    invoke-direct {{p0, v0, p4}}, {launch.identity}\n\n"
                    f"    invoke-direct {{p0, v0, p3, p4, p1}}, {cloud_launch.identity}")
    new_sequence = f"""    new-instance v1, {viral_cb}
    move-object v2, p0
    const/4 v3, 0x0
    move-object v4, p3
    move-object v5, p4
    move-object v6, p1
    const-string v7, "incremental_scan_bg"
    invoke-direct/range {{v1 .. v7}}, {viral_ctor.identity}
    invoke-virtual {{v1}}, {viral_start.identity}
    invoke-virtual {{p0, v0, p4, v1}}, {run_launch}"""
    now_text = replace_once(now_text, old_sequence, new_sequence, "Adjacent config and virus starts changed")
    added("owned-optimize-start", manager, start_now_sig, now_text, manager_file)
    pred_text = predict.text.replace(predict.head, predict_now_sig, 1)
    pred_text = replace_once(pred_text, "    .locals 2\n", "    .locals 2\n\n    invoke-virtual {p0}, " + helper_begin + "\n", "Predict register declaration changed")
    pred_text = pred_text.replace("SecurityManager startPredictScan:---------------------------------", "Privacy local predict start")
    added("owned-predict-start", manager, predict_now_sig, pred_text, manager_file)
    cancel_text = cancel.text.replace(cancel.head, cancel_now_sig, 1)
    # Fresh identity after all original poller cleanup, before existing unbind.
    cancel_marker = f"    iget-object v0, p0, {config_field}"
    insert = f"    new-instance v0, {queue_owner}\n\n    invoke-direct {{v0}}, {queue_ctor.identity}\n\n    iput-object v0, p0, {round_field}\n\n"
    cancel_text = replace_once(cancel_text, cancel_marker, insert + cancel_marker, "Cancel generation point changed")
    added("owned-cancel-now", manager, cancel_now_sig, cancel_text, manager_file)

    plan.add("owned-predict-config-launch", launch, body(launch, f"""
    .locals 1
    const/4 v0, 0x0
    invoke-virtual {{p0, p1, p2, v0}}, {run_launch}
    return-void
"""), "round-bound-config-launch")
    launch_text = f""".method {run_launch_sig}
    .locals 5
    new-instance v0, {worker}
    move-object v1, p0
    move v2, p1
    move-object v3, p2
    move-object v4, p3
    invoke-direct/range {{v0 .. v4}}, {worker}-><init>({manager}Z{interrupted}{viral_cb})V
    :try_start_0
    iget-object v1, p0, {config_field}
    new-instance v2, {config.owner}
    invoke-direct {{v2, v1, v0}}, {config_ctor.identity}
    iput-object v2, v0, {worker}->task:Ljava/lang/Runnable;
    const-string v1, "SysCheck"
    invoke-static {{v0, v1}}, Lcom/miui/common/utils/g;->c(Ljava/lang/Runnable;Ljava/lang/String;)V
    :try_end_0
    .catch Ljava/lang/RuntimeException; {{:try_start_0 .. :try_end_0}} :failed
    return-void
    :failed
    move-exception v1
    invoke-virtual {{v0}}, {worker}->{callback_error.signature}
    return-void
.end method"""
    added("owned-local-worker-launch", manager, run_launch_sig, launch_text, manager_file)

    # Original null list used to return without a terminal callback. Convert
    # only that branch and runtime failure into explicit interruption callback.
    callback_field = one(set(re.findall(r"iget-object [vp]\d+, p0, (" + re.escape(config.owner) + r"->[^:\s]+:" + re.escape(callback_cls) + ")", config.body)), "Local worker callback field")
    config_text = replace_once(config.text, "    if-eqz v1, :cond_3",
        "    if-nez v1, :privacy_list_ready\n\n    iget-object v2, p0, " + callback_field +
        f"\n\n    invoke-interface {{v2}}, {callback_cls}->{callback_error.signature}\n\n    return-void\n\n    :privacy_list_ready",
        "Local null-list branch changed")
    exception_directive = "    .catch Ljava/lang/InterruptedException; {:try_start_0 .. :try_end_0} :catch_0"
    config_text = replace_once(config_text, exception_directive, exception_directive + "\n    .catch Ljava/lang/RuntimeException; {:try_start_0 .. :try_end_0} :catch_0", "Local worker exception range changed")
    plan.add("local-null-and-runtime-failure-terminal", config, config_text, "explicit-local-unavailable-completion")

    # Helpers live in the same package to retain existing package-private API.
    dispatch_text = f""".class public final {dispatch}
.super Ljava/lang/Object;
.implements Ljava/lang/Runnable;
.field private final manager:{manager}
.field private final kind:I
.field private final optimizer:{optimizer}
.field private final manual:{manual}
.field private final observer:{observer}
.field private final error:{interrupted}

.method constructor <init>({manager}I{optimizer}{manual}{observer}{interrupted})V
    .locals 0
    invoke-direct {{p0}}, Ljava/lang/Object;-><init>()V
    iput-object p1, p0, {dispatch}->manager:{manager}
    iput p2, p0, {dispatch}->kind:I
    iput-object p3, p0, {dispatch}->optimizer:{optimizer}
    iput-object p4, p0, {dispatch}->manual:{manual}
    iput-object p5, p0, {dispatch}->observer:{observer}
    iput-object p6, p0, {dispatch}->error:{interrupted}
    return-void
.end method

.method static enqueue({HANDLER}Ljava/lang/Runnable;Z)V
    .locals 3
    if-eqz p2, :untagged
    const-class v0, {dispatch}
    invoke-static {{}}, Landroid/os/SystemClock;->uptimeMillis()J
    move-result-wide v1
    invoke-virtual {{p0, p1, v0, v1, v2}}, {HANDLER}->postAtTime(Ljava/lang/Runnable;{OBJ}J)Z
    move-result v0
    goto :check
    :untagged
    invoke-virtual {{p0, p1}}, {HANDLER}->post(Ljava/lang/Runnable;)Z
    move-result v0
    :check
    if-nez v0, :done
    const-string v0, "SecurityManager"
    const-string v1, "Local check dispatch unavailable; no completion was reported."
    invoke-static {{v0, v1}}, Landroid/util/Log;->w({STR}{STR})I
    :done
    return-void
.end method

.method public run()V
    .locals 5
    iget-object v0, p0, {dispatch}->manager:{manager}
    iget v1, p0, {dispatch}->kind:I
    const/4 v2, 0x2
    if-eq v1, v2, :cancel
    const/4 v2, 0x1
    if-eq v1, v2, :predict
    iget-object v1, p0, {dispatch}->optimizer:{optimizer}
    iget-object v2, p0, {dispatch}->manual:{manual}
    iget-object v3, p0, {dispatch}->observer:{observer}
    iget-object v4, p0, {dispatch}->error:{interrupted}
    invoke-virtual {{v0, v1, v2, v3, v4}}, {start_now}
    return-void
    :predict
    iget-object v1, p0, {dispatch}->manual:{manual}
    iget-object v2, p0, {dispatch}->error:{interrupted}
    invoke-virtual {{v0, v1, v2}}, {predict_now}
    return-void
    :cancel
    invoke-virtual {{v0}}, {cancel_now}
    return-void
.end method

.method public static scope({STR}){STR}
    .locals 1
    if-eqz p0, :unchanged
    invoke-virtual {{p0}}, Ljava/lang/String;->isEmpty()Z
    move-result v0
    if-nez v0, :unchanged
    const-string v0, "\\n{SCOPE}"
    invoke-virtual {{p0, v0}}, Ljava/lang/String;->concat({STR}){STR}
    move-result-object p0
    :unchanged
    return-object p0
.end method
"""
    if has_generation_ctor:
        worker_ctor_body = f"""    .locals 6
    invoke-static {{p1}}, {gen_get.identity}
    move-result-object v0
    invoke-virtual {{v0}}, Ljava/util/concurrent/atomic/AtomicLong;->get()J
    move-result-wide v3
    move-object v0, p0
    move-object v1, p1
    move v2, p2
    move-object v5, p3
    invoke-direct/range {{v0 .. v5}}, {original_cb_ctor.identity}
    iput-object p1, p0, {worker}->owner:{manager}
    iput-boolean p2, p0, {worker}->predict:Z
    iput-object p3, p0, {worker}->error:{interrupted}
    iput-object p4, p0, {worker}->next:{viral_cb}
    invoke-static {{p1}}, {queue_get.identity}
    move-result-object v0
    iput-object v0, p0, {worker}->generation:{queue_owner}
    return-void"""
    else:
        worker_ctor_body = f"""    .locals 1
    invoke-direct {{p0, p1, p2, p3}}, {original_cb_ctor.identity}
    iput-object p1, p0, {worker}->owner:{manager}
    iput-boolean p2, p0, {worker}->predict:Z
    iput-object p3, p0, {worker}->error:{interrupted}
    iput-object p4, p0, {worker}->next:{viral_cb}
    invoke-static {{p1}}, {queue_get.identity}
    move-result-object v0
    iput-object v0, p0, {worker}->generation:{queue_owner}
    return-void"""
    worker_text = f""".class final {worker}
.super {original_cb}
.implements Ljava/lang/Runnable;
.field private final owner:{manager}
.field private final generation:{queue_owner}
.field private final predict:Z
.field private final error:{interrupted}
.field private final next:{viral_cb}
.field private finished:Z
.field task:Ljava/lang/Runnable;

.method constructor <init>({manager}Z{interrupted}{viral_cb})V
{worker_ctor_body}
.end method

.method private post(I{LIST}II{OBJ})V
    .locals 7
    new-instance v0, {progress}
    move-object v1, p0
    move v2, p1
    move-object v3, p2
    move v4, p3
    move v5, p4
    move-object v6, p5
    invoke-direct/range {{v0 .. v6}}, {progress}-><init>({worker}I{LIST}II{OBJ})V
    iget-object v1, p0, {worker}->owner:{manager}
    invoke-static {{v1}}, {handler_get.identity}
    move-result-object v1
    const/4 v2, 0x0
    invoke-static {{v1, v0, v2}}, {dispatch}->enqueue({HANDLER}Ljava/lang/Runnable;Z)V
    return-void
.end method

.method public {callback_progress.signature}
    .locals 6
    move-object v0, p0
    const/4 v1, 0x0
    const/4 v2, 0x0
    move v3, p1
    move v4, p2
    move-object v5, p3
    invoke-direct/range {{v0 .. v5}}, {worker}->post(I{LIST}II{OBJ})V
    return-void
.end method

.method public {callback_finish.signature}
    .locals 6
    move-object v0, p0
    const/4 v1, 0x1
    move-object v2, p1
    move v3, p2
    const/4 v4, 0x0
    const/4 v5, 0x0
    invoke-direct/range {{v0 .. v5}}, {worker}->post(I{LIST}II{OBJ})V
    return-void
.end method

.method public {callback_error.signature}
    .locals 6
    move-object v0, p0
    const/4 v1, 0x2
    const/4 v2, 0x0
    const/4 v3, 0x0
    const/4 v4, 0x0
    const/4 v5, 0x0
    invoke-direct/range {{v0 .. v5}}, {worker}->post(I{LIST}II{OBJ})V
    return-void
.end method

.method public {callback_start.signature}
    .locals 6
    move-object v0, p0
    const/4 v1, 0x3
    const/4 v2, 0x0
    const/4 v3, 0x0
    const/4 v4, 0x0
    const/4 v5, 0x0
    invoke-direct/range {{v0 .. v5}}, {worker}->post(I{LIST}II{OBJ})V
    return-void
.end method

.method public run()V
    .locals 1
    :try_start_0
    iget-object v0, p0, {worker}->task:Ljava/lang/Runnable;
    invoke-interface {{v0}}, Ljava/lang/Runnable;->run()V
    :try_end_0
    .catch Ljava/lang/RuntimeException; {{:try_start_0 .. :try_end_0}} :failed
    return-void
    :failed
    move-exception v0
    invoke-virtual {{p0}}, {worker}->{callback_error.signature}
    return-void
.end method

.method private current()Z
    .locals 2
    iget-boolean v0, p0, {worker}->finished:Z
    if-nez v0, :no
    iget-object v0, p0, {worker}->owner:{manager}
    invoke-static {{v0}}, {queue_get.identity}
    move-result-object v0
    iget-object v1, p0, {worker}->generation:{queue_owner}
    if-ne v0, v1, :no
    const/4 v0, 0x1
    return v0
    :no
    const/4 v0, 0x0
    return v0
.end method

.method private failed()V
    .locals 3
    invoke-direct {{p0}}, {worker}->current()Z
    move-result v0
    if-eqz v0, :done
    const/4 v0, 0x1
    iput-boolean v0, p0, {worker}->finished:Z
    iget-object v0, p0, {worker}->owner:{manager}
    invoke-static {{v0}}, {context_get.identity}
    move-result-object v0
    const-string v1, "{ERROR}"
    const/4 v2, 0x1
    invoke-static {{v0, v1, v2}}, Landroid/widget/Toast;->makeText({CTX}Ljava/lang/CharSequence;I)Landroid/widget/Toast;
    move-result-object v0
    invoke-virtual {{v0}}, Landroid/widget/Toast;->show()V
    iget-object v0, p0, {worker}->error:{interrupted}
    if-eqz v0, :done
    invoke-interface {{v0}}, {interrupted}->{interrupted_method.signature}
    :done
    return-void
.end method

.method deliver(I{LIST}II{OBJ})V
    .locals 4
    invoke-direct {{p0}}, {worker}->current()Z
    move-result v0
    if-eqz v0, :done
    :try_start_0
    const/4 v0, 0x2
    if-eq p1, v0, :failure
    const/4 v0, 0x3
    if-eq p1, v0, :start
    const/4 v0, 0x1
    if-eq p1, v0, :complete
    invoke-super {{p0, p3, p4, p5}}, {callback_progress.identity}
    goto :done
    :start
    invoke-super {{p0}}, {callback_start.identity}
    goto :done
    :complete
    const/16 v0, 0xb
    if-ne p3, v0, :failure
    if-eqz p2, :failure
    iget-object v0, p0, {worker}->owner:{manager}
    invoke-static {{v0}}, {score_get.identity}
    move-result-object v1
    invoke-virtual {{v1, p2}}, {score_publish.identity}
    new-instance v1, {entry_cls}
    sget-object v2, {end_flag}
    invoke-direct {{v1, v2}}, {entry_ctor.identity}
    iget-boolean v2, p0, {worker}->predict:Z
    if-nez v2, :predict
    invoke-static {{v0}}, {queue_get.identity}
    move-result-object v0
    sget-object v2, {false_stage}
    invoke-virtual {{v0, v2, v1}}, {false_put.identity}
    iget-object v0, p0, {worker}->next:{viral_cb}
    if-eqz v0, :failure
    const/16 v1, 0xa
    invoke-static {{v0, v1}}, {viral_bridge.identity}
    goto :finish
    :predict
    invoke-static {{v0}}, {true_get.identity}
    move-result-object v0
    sget-object v2, {true_stage}
    invoke-virtual {{v0, v2, v1}}, {true_put.identity}
    :finish
    const/4 v0, 0x1
    iput-boolean v0, p0, {worker}->finished:Z
    :try_end_0
    .catch Ljava/lang/InterruptedException; {{:try_start_0 .. :try_end_0}} :caught
    .catch Ljava/lang/RuntimeException; {{:try_start_0 .. :try_end_0}} :caught
    goto :done
    :caught
    move-exception v0
    :failure
    invoke-direct {{p0}}, {worker}->failed()V
    :done
    return-void
.end method
"""
    progress_text = f""".class final {progress}
.super Ljava/lang/Object;
.implements Ljava/lang/Runnable;
.field private final callback:{worker}
.field private final kind:I
.field private final list:{LIST}
.field private final first:I
.field private final second:I
.field private final value:{OBJ}

.method constructor <init>({worker}I{LIST}II{OBJ})V
    .locals 0
    invoke-direct {{p0}}, Ljava/lang/Object;-><init>()V
    iput-object p1, p0, {progress}->callback:{worker}
    iput p2, p0, {progress}->kind:I
    iput-object p3, p0, {progress}->list:{LIST}
    iput p4, p0, {progress}->first:I
    iput p5, p0, {progress}->second:I
    iput-object p6, p0, {progress}->value:{OBJ}
    return-void
.end method

.method public run()V
    .locals 6
    iget-object v0, p0, {progress}->callback:{worker}
    iget v1, p0, {progress}->kind:I
    iget-object v2, p0, {progress}->list:{LIST}
    iget v3, p0, {progress}->first:I
    iget v4, p0, {progress}->second:I
    iget-object v5, p0, {progress}->value:{OBJ}
    invoke-virtual/range {{v0 .. v5}}, {worker}->deliver(I{LIST}II{OBJ})V
    return-void
.end method
"""
    for cls, contents in ((dispatch, dispatch_text), (worker, worker_text), (progress, progress_text)):
        rel = root_parts[0] + "/" + cls[1:-1] + ".smali"
        files[rel] = contents
        for match in METHOD_RE.finditer(contents):
            signature = match["head"].split()[-1]
            added("generated-completion-helper", cls, signature, match[0], rel)

    # Several interruption callbacks refresh MainFragment through a weak reference.
    # Select the callback actually constructed and passed to the cached homepage probe.
    cached_wrapper = witness(tree.one("cached-home-virus-wrapper", owner=config_owner,
        params=callback_cls + "Z", ret="V", static=False, strings=("HOMEPAGE_SCAN",),
        calls=(disabled_virus.identity,)))
    cached_probe = witness(tree.one("cached-home-virus-probe", owner=config_owner,
        params=callback_cls, ret="V", static=False, calls=(cached_wrapper.identity,)))
    cached_entry = witness(tree.one("cached-home-entry", params="", ret="V", static=False,
        strings=("incremental_scan_fg",), calls=(cached_probe.identity, predict.identity)))
    cached_construction = one(re.finditer(
        r"new-instance (?P<reg>[vp]\d+), (?P<owner>L[^;]+;)\s+"
        r"invoke-direct \{(?P=reg), [^}]+\}, (?P=owner)-><init>\((?P<params>[^)]*)\)V\s+"
        r"invoke-virtual \{[vp]\d+, (?P=reg)\}, " + re.escape(cached_probe.identity),
        cached_entry.body), "Cached callback construction and probe argument")
    cached_owner = cached_construction["owner"]
    require(cached_construction["params"] == cached_entry.owner + "JI", "Cached callback prototype changed")
    cached_ctor = witness(tree.one("cached-home-callback-constructor", owner=cached_owner,
        name="<init>", params=cached_construction["params"], ret="V"))
    require(re.search(r"^\.implements " + re.escape(callback_cls) + r"\s*$", tree.files[cached_ctor.path], re.M),
        "Cached callback no longer implements the scan callback")
    cached = tree.one("cached-antivirus-cancel", owner=cached_owner, name=callback_error.name,
                      params="", ret="V", static=False,
                      contains=("Ljava/lang/ref/Reference;->get()Ljava/lang/Object;",
                                "check-cast v0, Lcom/miui/securityscan/MainFragment;"))
    mf_cancel_id = one([c for c in cached.calls if c.startswith("Lcom/miui/securityscan/MainFragment;->")
                        and c.endswith("()V")], "MainFragment cached cancel UI refresh")
    mf_cancel = tree.by_id.get(mf_cancel_id)
    require(mf_cancel is not None and not mf_cancel.static and "public" in mf_cancel.head.split()
            and "Landroid/os/Handler;->post(Ljava/lang/Runnable;)Z" in mf_cancel.calls,
            "MainFragment cached cancel UI refresh contract changed")
    cached_new = replace_once(cached.text, "    .locals 1\n", "    .locals 3\n", "Cached callback register declaration changed")
    cached_new = replace_once(cached_new, f"    invoke-virtual {{v0}}, {mf_cancel_id}",
        f"""    invoke-virtual {{v0}}, {mf_cancel_id}
    invoke-virtual {{v0}}, Landroidx/fragment/app/Fragment;->getContext(){CTX}
    move-result-object v0
    if-eqz v0, :cond_0
    const-string v1, "{SCOPE}"
    const/4 v2, 0x1
    invoke-static {{v0, v1, v2}}, Landroid/widget/Toast;->makeText({CTX}Ljava/lang/CharSequence;I)Landroid/widget/Toast;
    move-result-object v0
    invoke-virtual {{v0}}, Landroid/widget/Toast;->show()V""", "Cached cancel transition changed")
    plan.add("cached-check-exclusion-notice", cached, cached_new, "retain-cancel-and-disclose-exclusion")
    status = tree.one("home-summary-status", params=CTX, ret=STR, static=True,
                      calls=("Landroid/content/Context;->getString(I)Ljava/lang/String;",
                             "Lcom/miui/securityscan/scanner/ScoreManager;->k()Lcom/miui/securityscan/scanner/ScoreManager;"),
                      contains=("const/16 v1, 0x64", "const/16 v1, 0x50", "const/16 v1, 0x3c"))
    status_callers = {m.owner for m in tree.callers_of.get(status.identity, ())}
    require({"Lcom/miui/securityscan/MainFragment;", "Lcom/miui/securityscan/OptimizeAndResultActivity;"} <= status_callers,
            "Home summary status lost MainFragment/OptimizeAndResultActivity callers")
    get_str = re.escape("Landroid/content/Context;->getString(I)Ljava/lang/String;")
    status_branches = re.search(
        r"const/16 v1, 0x64\s+if-ne v0, v1, :\w+\s+"
        r"const v0, (?P<r100>0x7f[0-9a-f]{6})\s+invoke-virtual \{p0, v0\}, " + get_str + r"\s+move-result-object p0\s+return-object p0\s+"
        r":\w+\s+const/16 v1, 0x50\s+if-le v0, v1, :\w+\s+"
        r"const v0, (?P<r80_100>0x7f[0-9a-f]{6})\s+invoke-virtual \{p0, v0\}, " + get_str + r"\s+move-result-object p0\s+return-object p0\s+"
        r":\w+\s+const/16 v1, 0x3c\s+if-lt v0, v1, :\w+\s+"
        r"const v0, (?P<r80_60>0x7f[0-9a-f]{6})\s+invoke-virtual \{p0, v0\}, " + get_str + r"\s+move-result-object p0\s+return-object p0\s+"
        r":\w+\s+"
        r"const v0, (?P<r60_0>0x7f[0-9a-f]{6})\s+invoke-virtual \{p0, v0\}, " + get_str + r"\s+move-result-object p0\s+return-object p0\s+"
        r":\w+\s+:\w+\s+"
        r"const v0, (?P<rvirus>0x7f[0-9a-f]{6})\s+invoke-virtual \{p0, v0\}, " + get_str + r"\s+move-result-object p0\s+return-object p0",
        status.body,
    )
    require(status_branches is not None and status.body.count("Landroid/content/Context;->getString(I)Ljava/lang/String;") == 5,
            "Home summary status score-threshold branches changed")
    res_ids = status_branches.groupdict()
    require(len(set(res_ids.values())) == 5, "Home summary status resource IDs overlap")
    if arsc_ids.has_resources(tree.root):
        expected_ids = arsc_ids.resolve_resource_ids(tree.root, (
            ("string", "examination_score_100"),
            ("string", "examination_score_80_100"),
            ("string", "examination_score_80_60"),
            ("string", "examination_score_60_0"),
            ("string", "examination_score_has_virus"),
        ))
        require(
            int(res_ids["r100"], 16) == expected_ids[("string", "examination_score_100")]
            and int(res_ids["r80_100"], 16) == expected_ids[("string", "examination_score_80_100")]
            and int(res_ids["r80_60"], 16) == expected_ids[("string", "examination_score_80_60")]
            and int(res_ids["r60_0"], 16) == expected_ids[("string", "examination_score_60_0")]
            and int(res_ids["rvirus"], 16) == expected_ids[("string", "examination_score_has_virus")],
            "Home summary status resource IDs disagree with resources.arsc",
        )
    status_new = status.text
    for res in (res_ids["r100"], res_ids["r80_100"]):
        block = f"    const v0, {res}\n\n    invoke-virtual {{p0, v0}}, Landroid/content/Context;->getString(I)Ljava/lang/String;\n\n    move-result-object p0"
        status_new = replace_once(status_new, block, f'    const-string p0, "{LOCAL}"', "Reviewed blanket-safe status branch changed")
    status_new = status_new.replace("    return-object p0", f"    invoke-static {{p0}}, {dispatch}->scope({STR}){STR}\n    move-result-object p0\n    return-object p0")
    plan.add("home-local-status-no-whole-device-safe", status, status_new, "preserve-real-risk-text-and-disclose-scan-scope")
    require(len(plan.changes) == 7, "Expected seven preexisting completion methods")
    require(not (plan.targets & witnesses.keys()), "Completion target overlaps preserved witness")
    plan.changes.extend(extras)
    plan.generated_files = files
    plan.witnesses = [witnesses[key] for key in sorted(witnesses)]
    plan.notes = [
        "Real system configuration publication and CONFIG FINISH precede inline optimization continuation. No virus result or safe assessment is manufactured; original manual/memory/cache work remains.",
        "w/v/m retain synchronous behavior on the manager Handler; background void requests post to that Handler. Only m request removes already-queued tagged starts, once. Its Stop runnable invokes same-owner cancelNow without removing later requests.",
        "Each start creates a fresh queue container and per-invocation terminal callback. Old results, progress and errors are discarded before publication. Main Handler serialization avoids holding manager locks across UI interruption callbacks.",
        "Original worker null lists and RuntimeException, including executor dispatch failure after callback construction, report interruption. Errors do not start optimization. OSBot retains its original bounded 25-second fallback; old queue consumers still have their original 10-second fallback. Handler enqueue refusal is logged without reporting success. No universal immediate completion or cancellation of background work is claimed.",
        "Cached cancellation preserves J1 and adds no-scan disclosure. Previously blanket-safe score text becomes local-check scope; existing positive-risk and lower-score strings remain with the exclusion notice. Existing data and scores are not erased.",
        "All new helper methods and same-class bridges are recorded as changes; full generated/modified class text is replay-checked. Host DEX checks are not ART or runtime verification.",
    ]
    return plan


def _outputs(tree, plan):
    outputs = {}
    for change in plan.changes:
        path = tree.root / change["file"]
        if change["before"] is not None:
            method = tree.by_id[change["identity"]]
            outputs.setdefault(path, tree.files[path])
    for path in list(outputs):
        replacements = [(tree.by_id[c["identity"]].start, tree.by_id[c["identity"]].end, c["after"])
                        for c in plan.changes if c["before"] is not None and tree.root / c["file"] == path]
        for start, end, text in sorted(replacements, reverse=True):
            outputs[path] = outputs[path][:start] + text + outputs[path][end:]
        additions = [c["after"] for c in plan.changes if c["before"] is None and tree.root / c["file"] == path]
        if additions:
            outputs[path] = outputs[path].rstrip() + "\n\n" + "\n\n".join(additions) + "\n"
    for rel, text in plan.generated_files.items():
        outputs[tree.root / rel] = text
    return outputs


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong manifest package for local completion")
    state_path = decoded / STATE
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError("Invalid completion state: " + str(error)) from error
        require(isinstance(state, dict) and state.get("version") == VERSION and state.get("profile") == PROFILE
                and state.get("package") == PACKAGE, "Completion state identity mismatch")
        require(not state.get("records"), "Completion state records must not shadow changes")
        saved = state.get("changes")
        originals, outputs = state.get("original_files"), state.get("output_files")
        require(isinstance(saved, list) and saved and isinstance(originals, dict) and isinstance(outputs, dict), "Malformed completion state")
        require(all(isinstance(c, dict) and isinstance(c.get("identity"), str) for c in saved), "Malformed completion methods")
        require(len({c["identity"] for c in saved}) == len(saved), "Duplicate completion method state")
        for rel, expected in outputs.items():
            require(isinstance(rel, str) and re.fullmatch(r"smali(?:_classes\d+)?/(?:[^./][^/]*/)*[^/]+\.smali", rel), "Unsafe completion state file")
            path = decoded / rel
            require(isinstance(expected, str) and path in tree.files and tree.files[path] == expected,
                    "Completion full class differs: " + rel)
        for change in saved:
            method = tree.by_id.get(change["identity"])
            require(method is not None and method.text == change.get("after") and method.path.relative_to(decoded).as_posix() == change.get("file"),
                    "Completion method differs: " + change["identity"])
        # Reconstruct originals solely in memory, dropping every generated class
        # and bridge before rerunning zero/multiple semantic locator checks.
        work_tree = tree if own_tree else tree.shallow_copy()
        for rel in outputs:
            work_tree.remove_file(decoded / rel)
        for rel, text in originals.items():
            require(rel in outputs and isinstance(text, str), "Completion original class evidence malformed")
            work_tree.update_file(decoded / rel, text)
        plan = build(work_tree)
        expected_outputs = {str(path.relative_to(decoded).as_posix()): content for path, content in _outputs(work_tree, plan).items()}
        require(plan.changes == saved and plan.witnesses == state.get("witnesses") and plan.notes == state.get("notes")
                and expected_outputs == outputs, "Completion state no longer matches full semantic plan")
        return _result(PROFILE, saved, plan.notes, "already-patched-verified")
    plan = build(tree)
    outputs = _outputs(tree, plan)
    originals = {path.relative_to(decoded).as_posix(): tree.files[path] for path in outputs if path in tree.files}
    for path, text in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, text)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE, "changes": plan.changes,
             "witnesses": plan.witnesses, "notes": plan.notes, "original_files": originals,
             "output_files": {path.relative_to(decoded).as_posix(): text for path, text in outputs.items()}}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return _result(PROFILE, plan.changes, plan.notes, "patched")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    try:
        print(json.dumps(apply(parser.parse_args().decoded), ensure_ascii=False, indent=2))
    except PatchError as error:
        parser.exit(2, "REVIEW REQUIRED: " + str(error) + "\n")
