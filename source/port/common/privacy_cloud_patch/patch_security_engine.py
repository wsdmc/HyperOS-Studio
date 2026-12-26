"""Stop SecurityCenter's independent risky-app scan and rule download scheduling.

This profile changes only the proven dedicated cloud scheduler and its foreground
listener registration. Existing risk records and framework block lists are kept.
There is no scan result, success callback, queue deletion, or shared network gate.
Only a caller-supplied decoded candidate is writable; inputs must not be a ROM.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import Tree, Plan, PatchError, require, _manifest_package, _result

VERSION = 1
PROFILE = "security-risky-engine"
PACKAGE = "com.miui.securitycenter"
STATE = ".privacy-security-risky-engine-state.json"
CTX = "Landroid/content/Context;"
STR = "Ljava/lang/String;"
LIST = "Ljava/util/List;"
RULES = "Lcom/miui/riskyapp/model/RiskyAppDescriptionList;"
ASYNC = "Landroid/os/AsyncTask;"
EXECUTE = ASYNC + "->execute([Ljava/lang/Object;)Landroid/os/AsyncTask;"
LOG = "Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
FOREGROUND = "Lmiui/process/ForegroundInfo;"


def unique(values, rule):
    values = list(values)
    require(len(values) == 1, f"{rule}: expected exactly 1 candidate, found {len(values)}")
    return values[0]


def _instructions(method):
    """Instructions only, for exact validation of the two empty completion hooks."""
    return [line.strip() for line in method.body.splitlines()
            if line.strip() and not line.lstrip().startswith((".", "#", ":"))]


def build(tree):
    plan = Plan(tree)
    witnesses = {}

    def witness(method):
        witnesses[method.identity] = {"class": method.owner, "signature": method.signature,
                                      "exact": method.text, "strings": [], "calls": []}
        return method

    def one(rule, **kwargs):
        return witness(tree.one(rule, **kwargs))

    def method(identity, rule):
        require(identity in tree.by_id, f"{rule}: missing method {identity}")
        return witness(tree.by_id[identity])

    def incoming(target, allowed, rule):
        callers = {m.identity for m in tree.callers_of.get(target.identity, ())}
        require(callers == {m.identity for m in allowed},
                f"{rule}: direct caller set changed: {sorted(callers)}")

    def ctor_from(caller, owner, rule):
        identity = unique((c for c in caller.calls if c.startswith(owner + "-><init>(")), rule)
        return method(identity, rule)

    def sole_external_creation(owner, expected, rule):
        prefix = owner + "-><init>("
        external = {m.identity for c, ms in tree.callers_of.items() if c.startswith(prefix)
                    for m in ms if m.owner != owner}
        require(external == {expected.identity}, f"{rule}: new task construction path: {sorted(external)}")
        require(not any(sup == owner and tree.by_owner.get(cls) for cls, (_, sup) in tree.classes.items()),
                f"{rule}: new task subclass")

    # URLs are only anchors; follow the dedicated worker, payload builder and
    # caller graph before choosing an upstream cut. Obfuscated names are derived.
    scan = one("engine-scan-request", strings=("https://virus-engine.sec.miui.com/risk/scan",
               "requestCloudScanV2 failed"), params=CTX + LIST, ret=LIST, static=True)
    rules = one("engine-rules-request", strings=("https://virus-engine.sec.miui.com/risk/issueGrade",
                "requestRiskyApp failed"), params=CTX + STR, ret=RULES, static=True)
    require(scan.owner == rules.owner, "engine request class split; review required")
    payload = one("engine-package-payload", strings=("buildInstalledPackageList failed",),
                  params=CTX + STR, ret=LIST, static=True,
                  calls=("Landroid/content/pm/PackageManager;->getInstalledPackages(I)Ljava/util/List;",
                         "Landroid/content/pm/PackageManager;->getPackageInfo(Ljava/lang/String;I)Landroid/content/pm/PackageInfo;"))
    worker = one("engine-scan-worker", strings=("start build all installed packageList",
                 "RequestRiskyAppListTask finish", "no installed packages to scan"),
                 params="[" + STR, ret=LIST, superclass=ASYNC, static=False,
                 calls=(scan.identity, payload.identity))
    require(worker.body.index(payload.identity) < worker.body.index(scan.identity),
            "engine collection no longer precedes cloud scan")
    rule_worker = one("engine-rules-worker", strings=("start request dataVersion=",
                      "entering mergeRiskyAppData", "no merge needed"),
                      params="[" + STR, ret=RULES, superclass=ASYNC, static=False,
                      calls=(rules.identity,))
    incoming(scan, [worker], "engine scan bypass")
    incoming(rules, [rule_worker], "engine rules bypass")
    incoming(payload, [worker], "engine payload bypass")
    # The private shared request helpers must also have no newly exposed callers.
    for candidate in tree.by_owner.get(scan.owner, ()):
        callers = {m.identity for m in tree.callers_of.get(candidate.identity, ()) if m.owner != scan.owner}
        permitted = {worker.identity} if candidate == scan else {rule_worker.identity} if candidate == rules else set()
        require(callers == permitted, "engine transport/helper acquired external caller: " + candidate.identity)

    scheduler = tree.one("engine-dedicated-scheduler", strings=("RiskyAppManager",
                         "isSupportRiskAppIntercept = false", "isConnectNetworkAlow = false"),
                         params=CTX + STR, ret="V", static=False, calls=(EXECUTE,))
    support = one("engine-framework-support", owner=scheduler.owner, params="", ret="Z", static=False,
                  strings=("addStartupBlockedPackage", "isSupportRiskAppIntercept error"))
    require(support.identity in scheduler.calls, "engine support gate changed")
    scan_ctor = ctor_from(scheduler, worker.owner, "engine scan constructor")
    query = one("engine-local-rule-query", strings=("RiskyAppDescriptionList query finish",),
                params="[" + STR, ret=RULES, superclass=ASYNC, static=False)
    query_ctor = ctor_from(scheduler, query.owner, "engine local rule query constructor")
    rule_callback = one("engine-rule-continuation", params=RULES, ret="V", static=False,
                       calls=(EXECUTE,), contains=(rule_worker.owner + "-><init>(",))
    rule_ctor = ctor_from(rule_callback, rule_worker.owner, "engine rule constructor")
    callback_ctor = ctor_from(scheduler, rule_callback.owner, "engine rule continuation constructor")
    require(rule_callback.owner != scheduler.owner, "engine rule callback became externally owned")
    require(rule_callback.calls == {rule_ctor.identity, EXECUTE, RULES + "->getDataVersion()I"},
            "engine rule continuation acquired other completion effects")
    query_result = one("engine-local-rule-result", owner=query.owner, params=RULES, ret="V", static=False)
    callback_api = unique((c for c in query_result.calls if c.endswith("(" + RULES + ")V")),
                          "engine local rule callback API")
    callback_interface = callback_api.split("->", 1)[0]
    require(re.search(r"^\.implements\s+" + re.escape(callback_interface) + r"\s*$",
                      tree.files[rule_callback.path], re.M), "engine rule callback no longer owns queried result")
    require(callback_api.split("->", 1)[1] == rule_callback.signature,
            "engine callback interface prototype changed")
    query_api_callers = {m.identity for m in tree.callers_of.get(callback_api, ())}
    require(query_api_callers == {query_result.identity}, "engine local rule callback gained external delivery")
    require(query_result.calls == {callback_api}, "engine local rule result acquired extra completion")

    # Neither network task has a consumer/UI completion result. Suppress creation,
    # rather than delivering null/empty and relying on interpretation by a caller.
    for name, task, ret in (("scan", worker, LIST), ("rules", rule_worker, RULES)):
        bridge = one("engine-" + name + "-post-bridge", owner=task.owner,
                     name="onPostExecute", params="Ljava/lang/Object;", ret="V", static=False)
        completed = method(unique(bridge.calls, "engine " + name + " post hook"), "engine post hook")
        require(completed.owner == task.owner and completed.params == ret and completed.ret == "V"
                and not completed.static, "engine " + name + " completion prototype changed")
        require(_instructions(completed) == ["return-void"], "engine " + name + " completion contract changed")
        require(bridge.calls == {completed.identity}, "engine completion bridge acquired external effects")
        background = one("engine-" + name + "-background", owner=task.owner,
                         name="doInBackground", params="[Ljava/lang/Object;", ret="Ljava/lang/Object;",
                         calls=(task.identity,))
        require(background.calls == {task.identity}, "engine background bridge changed")
        incoming(task, [background], "engine direct " + name + " worker bypass")
    sole_external_creation(worker.owner, scheduler, "engine scan")
    sole_external_creation(rule_worker.owner, rule_callback, "engine rules")
    sole_external_creation(query.owner, scheduler, "engine query")
    sole_external_creation(rule_callback.owner, scheduler, "engine continuation")
    remaining = scheduler.calls - {support.identity, scan_ctor.identity, query_ctor.identity,
                                  callback_ctor.identity, EXECUTE, LOG}
    require(len(remaining) == 2, "engine scheduler acquired unrelated work")
    network_gates = [method(c, "engine network gate") for c in remaining]
    require(sorted((m.params, m.ret, m.static) for m in network_gates) ==
            [("", "Z", True), (CTX, "Z", True)], "engine network gate signatures changed")
    require("Landroid/net/NetworkInfo;->isConnected()Z" in next(m.calls for m in network_gates if m.params),
            "engine connectivity gate semantics changed")
    require(len(re.findall(re.escape(EXECUTE), scheduler.body)) == 2,
            "engine scheduler no longer starts exactly two tasks")
    require(not re.search(r"\b(?:[is]put[\w-]*|monitor-enter|monitor-exit)\b", scheduler.body),
            "engine scheduler gained retained state or lock effects")
    new_classes = set(re.findall(r"\bnew-instance\s+[vp]\d+,\s*(L[^;\s]+;)", scheduler.body))
    require(new_classes == {worker.owner, query.owner, rule_callback.owner},
            "engine scheduler creates unrelated objects")

    registration = tree.one("engine-foreground-registration", strings=("RiskyAppLaunchMonitor",
                            "register: fwk not supported, skip", "register: listener registered"),
                            params="", ret="V", static=True, calls=(support.identity,))
    field = unique(re.findall(r"sget-object\s+[vp]\d+,\s*(" + re.escape(registration.owner) +
                              r"->[^:\s]+:(L[^;\s]+;))", registration.body), "engine foreground listener field")
    field_id, listener_interface = field
    static_init = one("engine-foreground-holder", owner=registration.owner, name="<clinit>", params="", ret="V")
    listener_owner = unique(re.findall(r"\bnew-instance\s+[vp]\d+,\s*(L[^;\s]+;)", static_init.body),
                            "engine foreground listener class")
    require(field_id in static_init.body and "sput-object" in static_init.body,
            "engine foreground listener holder changed")
    foreground = one("engine-foreground-callback", owner=listener_owner, name="onForegroundInfoChanged",
                     params=FOREGROUND, ret="Z", static=False)
    require(FOREGROUND + "->mForegroundPackageName:Ljava/lang/String;" in foreground.body,
            "engine foreground package source changed")
    launch = one("engine-launch-query-scheduler", owner=scheduler.owner, params=CTX + STR, ret="V", static=False,
                 contains=("Ljava/lang/String;->isEmpty()Z",), calls=(EXECUTE,))
    require(launch.identity in foreground.calls, "engine foreground no longer targets launch query")
    # The launch callback reads the existing risk table; unknown packages reach the
    # same disabled scheduler. Existing package management remains untouched.
    launch_completion = one("engine-launch-query-completion", params="Ljava/lang/Boolean;", ret="V",
                            strings=("checkAppOnLaunch: no record for", "scan for it"), calls=(scheduler.identity,))
    launch_ctor = ctor_from(launch, launch_completion.owner, "engine launch-query constructor")
    require(launch.calls == {"Ljava/lang/String;->isEmpty()Z", launch_ctor.identity, EXECUTE},
            "engine foreground launch scheduler acquired unrelated work")
    singleton = one("engine-manager-singleton", owner=scheduler.owner, params="", ret=scheduler.owner, static=True)
    mux_register = unique((c for c in registration.calls if c.endswith("(" + listener_interface + ")V")),
                          "engine shared foreground registration API")
    mux = mux_register.split("->", 1)[0]
    mux_get = one("engine-shared-foreground-singleton", owner=mux, params="", ret=mux, static=True)
    mux_method = method(mux_register, "engine shared foreground API")
    require("Ljava/util/concurrent/ConcurrentHashMap;->put(Ljava/lang/Object;Ljava/lang/Object;)Ljava/lang/Object;"
            in mux_method.calls, "engine shared foreground registration contract changed")
    require(registration.calls == {singleton.identity, support.identity, mux_get.identity, mux_register, LOG},
            "engine registration acquired other work")
    require(not re.search(r"\b(?:[is]put[\w-]*|new-instance|monitor-enter|monitor-exit)\b", registration.body),
            "engine registration acquired state/allocation effects")
    uses = {m.identity for m in tree.methods if field_id in m.body}
    require(uses == {registration.identity, static_init.identity}, "engine listener has another registration/cleanup path")
    require(any(registration.identity in m.calls for m in tree.by_owner.get("Lcom/miui/securitycenter/Application;", ())),
            "engine foreground Application entry missing")

    # Tiny replacements are intentionally chosen after all fail-closed checks.
    plan.stub("engine-stop-cloud-scheduler", scheduler)
    plan.stub("engine-stop-foreground-listener", registration)
    require(not plan.targets & witnesses.keys(), "engine target overlaps preserved witness")
    plan.witnesses = [witnesses[k] for k in sorted(witnesses)]
    plan.notes = [
        "Stops SecurityCenter's own /risk/scan and /risk/issueGrade before task creation, installed-package metadata collection, cloud transport, and result database/framework writes.",
        "Dedicated foreground listener registration is stopped; shared foreground monitor, ordinary package receiver work, permissions/AppOps, and existing risk database/framework block lists are retained.",
        "Both cloud workers originally have empty post-result hooks; the scheduler is void with no caller completion object. No empty/clean/success result is fabricated and no result waiter is left pending.",
        "The complete decoded direct-call and task-construction graph is checked, including repeat application. Runtime reflection/native invocation and already-running old processes are not certified by this host-only profile.",
    ]
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong manifest package for SecurityCenter engine profile")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / STATE
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid SecurityCenter engine state: {error}") from error
        require(isinstance(state, dict) and state.get("version") == VERSION and
                state.get("profile") == PROFILE and state.get("package") == PACKAGE,
                "SecurityCenter engine state identity mismatch")
        saved = state.get("changes")
        require(isinstance(saved, list) and saved, "SecurityCenter engine state has no changes")
        seen = set()
        restored = []
        try:
            for item in saved:
                require(isinstance(item, dict), "Malformed SecurityCenter engine state entry")
                identity = item.get("identity")
                require(isinstance(identity, str) and identity not in seen, "Duplicate/invalid engine state identity")
                seen.add(identity)
                current = tree.by_id.get(identity)
                require(current is not None and current.path.relative_to(decoded).as_posix() == item.get("file"),
                        "Engine state method missing/moved: " + identity)
                require(current.text == item.get("after"), "Patched engine body differs: " + identity)
                require(isinstance(item.get("before"), str), "Engine original evidence missing: " + identity)
                restored.append((current, current.text))
                tree.set_method_text(current, item["before"])
                require(current.identity == identity, "Engine state prototype changed: " + identity)
            plan = build(tree)
            require(plan.changes == saved and plan.notes == state.get("notes") and
                    plan.witnesses == state.get("witnesses"), "Engine state differs from full semantic plan")
            return _result(PROFILE, saved, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                for current, after_text in restored:
                    tree.set_method_text(current, after_text)
    plan = build(tree)
    edits = {}
    for item in plan.changes:
        current = tree.by_id[item["identity"]]
        edits.setdefault(current.path, []).append((current.start, current.end, item["after"]))
    outputs = {}
    for path, replacements in edits.items():
        value = tree.files[path]
        for start, end, replacement in sorted(replacements, reverse=True):
            value = value[:start] + replacement + value[end:]
        outputs[path] = value
    for path, value in outputs.items():
        path.write_text(value, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, value)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "notes": plan.notes, "witnesses": plan.witnesses}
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
