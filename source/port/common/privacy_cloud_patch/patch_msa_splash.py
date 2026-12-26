"""Reviewed MSA activity-start advertising entry cutoffs.

Return the caller's unchanged Intent before splash work or ad-deeplink dispatch.
The existing MSA fourteen-request profile and OneTrack stages remain independent.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from patch_profiles import Tree, Plan, require, annotations, _manifest_package, _result
from fresh_evidence import canonical

VERSION = 1
PROFILE = "msa-splash-entry"
PACKAGE = "com.miui.systemAdSolution"
STATE = ".privacy-msa-splash-state.json"
CONTRACT = "msa_splash_reviewed_contract.json"
INTENT = "Landroid/content/Intent;"
INFO = "Landroid/content/pm/ActivityInfo;"
ARGS = INTENT + INFO
OBJ = "Ljava/lang/Object;"
CONTROLLER = "Lcom/miui/app/splashad/SplashController;"
VM = "Lcom/miui/app/splashad/SplashViewManager;"
PARCEL = "Landroid/os/Parcel;"
TARGETS = ("service_v1", "service_v2", "controller")


def one(values, label):
    require(len(values) == 1, f"{label}: expected one match, found {len(values)}")
    return values[0]


def called(tree, caller, label, **spec):
    return one([m for m in tree.find(**spec) if m.identity in caller.calls], label)


def implementations(tree, interface):
    declared = {owner: set(re.findall(r"^\.implements (L[^;\s]+;)\s*$", tree.files[path], re.M))
                for owner, (path, _) in tree.classes.items()}
    result = {owner for owner, interfaces in declared.items() if interface in interfaces}
    while True:
        more = {owner for owner, (_, parent) in tree.classes.items()
                if parent in result or declared[owner] & result}
        if more <= result:
            return result
        result |= more


def locate(tree):
    found = {}
    found["service_v1"] = tree.one(
        "msa_splash_v1", name="requestSplashScreen", params=ARGS, ret=INTENT,
        static=False, superclass="Lcom/miui/server/ISplashScreenService$Stub;",
        strings=("requestSplashScreen, start ", "msa_request_splash_time"),
        calls=("Ljava/util/concurrent/ScheduledExecutorService;"
               "->submit(Ljava/util/concurrent/Callable;)Ljava/util/concurrent/Future;",))
    found["service_v2"] = tree.one(
        "msa_splash_v2", name="requestSplashScreenBlocked", params=ARGS, ret=INTENT,
        static=False, superclass="Lcom/miui/server/ISplashScreenServiceV2$Stub;",
        strings=("SplashScreenServiceV2", "requestSplashScreen failed"),
        calls=("Ljava/util/concurrent/ExecutorService;"
               "->submit(Ljava/util/concurrent/Callable;)Ljava/util/concurrent/Future;",
               "Ljava/util/concurrent/Future;->get(JLjava/util/concurrent/TimeUnit;)Ljava/lang/Object;"))
    found["controller"] = tree.one(
        "msa_splash_controller", owner=CONTROLLER, params=ARGS, ret=INTENT,
        static=False, strings=("requestSplashScreen duration:",
                               "Whoops! How intent or aInfo was null when splash?"),
        calls=(VM + "->a(Ljava/lang/String;Lcom/miui/bean/SplashRequestConfig;)Z",))
    controller = found["controller"]
    found["dispatcher"] = tree.one(
        "msa_activity_start_dispatch", params=ARGS, ret=INTENT, static=False,
        strings=("ActivityManagerInterceptor", "onActivityStart"),
        calls=(controller.identity, "Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;"))
    dispatcher = found["dispatcher"]
    found["register_dispatch"] = called(
        tree, dispatcher, "MSA registered interceptor dispatch", params=ARGS, ret=INTENT,
        strings=("onActivityStart -----start",), static=False)
    register = found["register_dispatch"]
    found["async_dispatch"] = tree.one(
        "msa_async_monitor_dispatch", owner=register.owner, params=ARGS, ret="V",
        static=False, strings=("onActivityStart ----do-",))

    sync_api = one([tree.by_id[c] for c in register.calls if c in tree.by_id
                    and tree.by_id[c].params == ARGS and tree.by_id[c].ret == INTENT
                    and "abstract" in tree.by_id[c].head.split()], "MSA synchronous interceptor interface")
    async_api = one([tree.by_id[c] for c in found["async_dispatch"].calls if c in tree.by_id
                     and tree.by_id[c].params == ARGS and tree.by_id[c].ret == "V"
                     and "abstract" in tree.by_id[c].head.split()], "MSA monitor interface")
    sync_owners, async_owners = implementations(tree, sync_api.owner), implementations(tree, async_api.owner)
    require(controller.owner in sync_owners and len(sync_owners) == 2,
            "MSA synchronous interceptor implementation set changed")
    require(len(async_owners) == 1, "MSA asynchronous interceptor implementation set changed")
    found["ad_deeplink_interceptor"] = tree.one(
        "msa_ad_deeplink_interceptor", owner=one(list(sync_owners - {controller.owner}), "ad deeplink owner"),
        params=ARGS, ret=INTENT, static=False,
        strings=("deep link wake up exception :",))
    found["deeplink_monitor"] = tree.one(
        "msa_deeplink_monitor", owner=one(list(async_owners), "deeplink monitor owner"),
        params=ARGS, ret="V", static=False,
        strings=("DEEPLINK_MONITOR", "callerPackageName", "calleePackageName", "url"))

    ad_api = one([tree.by_id[c] for c in found["ad_deeplink_interceptor"].calls if c in tree.by_id
                  and tree.by_id[c].params == ARGS and tree.by_id[c].ret == "V"
                  and "abstract" in tree.by_id[c].head.split()], "MSA ad deeplink callback API")
    ad_owner = one(list(implementations(tree, ad_api.owner)), "MSA ad deeplink callback implementation")
    found["ad_deeplink_callback"] = tree.one(
        "msa_ad_deeplink_callback", owner=ad_owner, params=ARGS, ret="V", static=False,
        strings=("on activity start request intent deep link data",))
    found["ad_deeplink_decision"] = called(
        tree, found["ad_deeplink_callback"], "MSA ad deeplink decision", owner=ad_owner,
        params=ARGS, ret="V", strings=("wakeup_failed_not_launcher",))
    found["ad_deeplink_rewrite"] = called(
        tree, found["ad_deeplink_decision"], "MSA ad deeplink rewrite", owner=ad_owner,
        params=INTENT, ret="V", calls=(INTENT + "->setData(Landroid/net/Uri;)" + INTENT,))
    found["ad_deeplink_launch"] = tree.one(
        "msa_ad_deeplink_launch", owner=ad_owner, params="", ret="V", static=False,
        strings=("android.intent.action.VIEW", "wakeup_failed_open_exception"),
        calls=("Landroid/content/Context;->startActivity(Landroid/content/Intent;)V",))
    # Record the preserved decision helpers as well, without expanding into SDK
    # telemetry or the request methods changed by existing parent-owned stages.
    for role in ("ad_deeplink_decision", "ad_deeplink_launch"):
        for method in sorted((tree.by_id[c] for c in found[role].calls
                              if c in tree.by_id and tree.by_id[c].owner == ad_owner),
                             key=lambda m: m.identity):
            if method.identity not in {m.identity for m in found.values()}:
                found["ad_helper_" + method.signature] = method

    for role in ("service_v1", "service_v2"):
        service = found[role]
        ctor = called(tree, service, role + " callable constructor", name="<init>", params=ARGS, ret="V")
        require(ctor.owner in implementations(tree, "Ljava/util/concurrent/Callable;"),
                role + " worker is not a Callable")
        found[role + "_ctor"] = ctor
        worker = tree.one(role + " callable", owner=ctor.owner, name="call", params="", ret=OBJ, static=False)
        found[role + "_call"] = worker
        found[role + "_bridge"] = called(
            tree, worker, role + " bridge", owner=service.owner, params=ARGS,
            ret=INTENT, static=True, calls=(dispatcher.identity,))
        interface = service.super.removesuffix("$Stub;") + ";"
        found[role + "_binder"] = tree.one(
            role + " binder transaction", owner=service.super, name="onTransact",
            params="I" + PARCEL + PARCEL + "I", ret="Z", static=False,
            calls=(PARCEL + "->enforceInterface(Ljava/lang/String;)V",
                   interface + "->" + service.signature))
        require("return-object p1" in service.body, role + " native original-Intent exit missing")

    require(len({m.identity for m in found.values()}) == len(found), "MSA semantic roles overlap")
    return found


def normalized_contract(found):
    member_roles = {m.identity: m.owner + "->review_" + str(index) + "(" + m.params + ")" + m.ret
                    for index, m in enumerate(found.values())}
    owner_roles = {found[role].owner: "Lprivacy/review/" + role + ";"
                   for role in ("service_v1_ctor", "service_v2_ctor", "dispatcher",
                                "register_dispatch", "ad_deeplink_interceptor", "deeplink_monitor",
                                "ad_deeplink_callback")}
    result = {}
    for role, method in found.items():
        lines = []
        for line in canonical(method.text):
            if line.startswith(".locals "):
                continue
            if line.startswith(".method "):
                line = ".method " + " ".join(method.head.split()[:-1]) + " review(" + method.params + ")" + method.ret
            parts = re.split(r'("(?:\\.|[^"\\])*")', line)
            for index in range(0, len(parts), 2):
                value = parts[index]
                for identity, replacement in sorted(member_roles.items(), key=lambda item: -len(item[0])):
                    value = value.replace(identity, replacement)
                for owner, replacement in owner_roles.items():
                    value = value.replace(owner, replacement)
                parts[index] = value
            lines.append("".join(parts))
        result[role] = lines
    return result


def build(tree):
    found = locate(tree)
    contract_path = Path(__file__).with_name(CONTRACT)
    require(contract_path.is_file() and not contract_path.is_symlink(), "MSA splash reviewed contract missing")
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    require(contract.get("schema") == 1 and contract.get("package") == PACKAGE,
            "MSA splash reviewed contract identity differs")
    require(normalized_contract(found) == contract.get("methods"),
            "MSA splash opcode, side effect, callback, or branch differs; review required")
    plan = Plan(tree)
    for role in TARGETS:
        method = found[role]
        require(not method.static and method.params == ARGS and method.ret == INTENT,
                "MSA original-Intent return prototype changed")
        replacement = (f".method {method.head}\n    .locals 0\n\n" + annotations(method.body)
                       + "    return-object p1\n.end method")
        plan.add("msa_splash_" + role, method, replacement, "original-intent-before-ad-dispatch")
    plan.witnesses = [{"class": m.owner, "signature": m.signature, "exact": m.text}
                      for role, m in found.items() if role not in TARGETS]
    plan.notes = [
        "V1 and V2 stop before executor submission; the Intent controller stops before "
        "splash eligibility, view/cache work or ad tracking. All return the original Intent.",
        "The shared activity-start chain also dispatches ad deeplink monitoring and "
        "delayed ad deeplink rewriting/launching. These dispatches are intentionally stopped; "
        "ordinary caller Intent delivery remains intact.",
        "Both Binder onTransact interface checks, activity destruction/listener registration, "
        "installation authorization, generic networking and existing data remain unchanged.",
        "Full current-Dex interface implementations and reviewed methods are verified. "
        "New implementations, side effects or unsupported variants require review; "
        "this static result is not a device or network-observation claim.",
    ]
    return plan


def apply(decoded):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong package for MSA splash")
    state_path = decoded / STATE
    require(not state_path.is_symlink(), "MSA splash state cannot be a symlink")
    tree = Tree(decoded)
    if state_path.exists():
        from fresh_evidence import _remap_state, _generic_replay
        state = json.loads(state_path.read_text(encoding="utf-8"))
        require(state.get("version") == VERSION and state.get("profile") == PROFILE
                and state.get("package") == PACKAGE, "MSA splash state identity mismatch")
        return _generic_replay(tree, sys.modules[__name__], "build", _remap_state(state, tree))
    plan = build(tree)
    edits = {}
    for change in plan.changes:
        method = tree.by_id[change["identity"]]
        require(not method.path.is_symlink(), "MSA splash target cannot be a symlink")
        edits.setdefault(method.path, []).append((method.start, method.end, change["after"]))
    for path, replacements in edits.items():
        content = tree.files[path]
        for start, end, replacement in sorted(replacements, reverse=True):
            content = content[:start] + replacement + content[end:]
        path.write_text(content, encoding="utf-8", newline="\n")
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "notes": plan.notes, "witnesses": plan.witnesses}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return _result(PROFILE, plan.changes, plan.notes, "patched")
