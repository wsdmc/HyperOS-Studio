"""Market-only telemetry cutoffs, planned across the complete current DEX tree.

Package/build/signing/version handling belongs to the parent's existing transaction.
No IME, networking framework, local recommendation cache or database is modified.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from patch_profiles import Tree, Plan, PatchError, require, annotations, _manifest_package, _result
from fresh_evidence import canonical

VERSION = 1
PROFILE = "market-privacy"
PACKAGE = "com.xiaomi.market"
STATE = ".privacy-market-state.json"
CONTRACT = "market_reviewed_contract.json"
STR = "Ljava/lang/String;"
OBJ = "Ljava/lang/Object;"
LIST = "Ljava/util/List;"
JSONARRAY = "Lorg/json/JSONArray;"
INTENT = "Landroid/content/Intent;"
ACTIVE = "Lcom/xiaomi/market/service/AppActiveStatService;"
TRACKER = "Lcom/xiaomi/market/cloudprofile/CloudProfileTracker;"
COLLECTOR = "Lcom/xiaomi/market/cloudprofile/AppColdStartInfoCollector;"
TRACK = ("Lcom/xiaomi/market/common/analytics/onetrack/OneTrackAnalyticUtils$Companion;"
         "->trackEvent(Ljava/lang/String;Ljava/util/HashMap;)V")
ENQUEUE = ("Lcom/xiaomi/market/model/DataUploader;"
           "->enqueOperation(Lcom/xiaomi/market/model/DataUploader$UploadOperation;)V")
QUERY = "Lcom/xiaomi/market/common/db/Db;->queryAll(Ljava/lang/Class;)Ljava/util/List;"
DELETE = "Lcom/xiaomi/market/common/db/Db;->deleteAll(Ljava/util/Collection;)V"


def _one(values, label):
    require(len(values) == 1, f"{label}: expected one match, found {len(values)}")
    return values[0]


def _callers(tree, method):
    return [m for m in tree.methods if method.identity in m.calls]


def _witness(method):
    return {"class": method.owner, "signature": method.signature, "exact": method.text}


def locate(tree):
    """Every source target is rediscovered before reading the reviewed contract."""
    found = {}
    found["active_schedule"] = tree.one(
        "market_activation_schedule", params="", ret="V", static=True,
        strings=("uploadAppActiveData DEBUG_SILENCE_SCENE_ENABLE:true",),
        calls=(ENQUEUE,))
    schedule = found["active_schedule"]
    require(schedule.owner == ACTIVE, "Activation owner changed")
    worker_ctor = _one([tree.by_id[c] for c in schedule.calls if c in tree.by_id
                        and tree.by_id[c].name == "<init>"
                        and tree.by_id[c].owner.startswith(ACTIVE[:-1] + "$")],
                       "activation worker constructor")
    found["active_worker_ctor"] = worker_ctor
    found["active_worker"] = tree.one(
        "market_activation_worker", owner=worker_ctor.owner,
        name="doOperation", params="", ret="V", static=False,
        calls=(QUERY, DELETE), strings=("packageName", "versionCode", "activeTime", "userId"))
    found["active_sender"] = tree.one(
        "market_activation_sender", owner=ACTIVE, params=STR, ret="Z", static=True,
        calls=("Lcom/xiaomi/market/common/network/connection/Connection;"
               "->requestJSON()Lcom/xiaomi/market/common/network/connection/Connection$NetworkError;",))
    sender = found["active_sender"]
    found["active_sender_bridge"] = tree.one(
        "market_activation_sender_bridge", owner=ACTIVE, params=STR, ret="Z",
        static=True, calls=(sender.identity,))
    require(found["active_sender_bridge"].identity in found["active_worker"].calls,
            "Activation worker no longer reaches reviewed sender")
    require(len(_callers(tree, sender)) == 1, "New independent activation sender caller")
    require(_callers(tree, found["active_sender_bridge"]) == [found["active_worker"]],
            "New independent activation sender bridge caller")
    found["active_ingress"] = tree.one(
        "market_preserved_service", owner=ACTIVE, name="onHandleIntent",
        params=INTENT, ret="V", strings=("activeData",),
        calls=("Lcom/xiaomi/market/business_core/update/huanji/HuanjiManager;"
               "->onReceiveAppActive(Ljava/lang/String;)V",))
    schedule_callers = sorted(_callers(tree, schedule), key=lambda m: m.identity)
    require(len(schedule_callers) == 3, "Activation scheduling caller set changed")
    for index, method in enumerate(schedule_callers):
        found[f"active_schedule_caller_{index}"] = method

    found["profile_event"] = tree.one(
        "market_cloud_profile_event", owner=TRACKER, params=STR + STR + "I" + JSONARRAY,
        ret="V", static=False, strings=("package_name_list",), calls=(TRACK,))
    found["cold_event"] = tree.one(
        "market_cold_start_event", owner=TRACKER, params=LIST, ret="V", static=False,
        strings=("cold_start_duration", "package_name", "version_code"), calls=(TRACK,))
    found["cold_worker"] = tree.one(
        "market_cold_worker", name="invokeSuspend", params=OBJ, ret=OBJ, static=False,
        strings=("uploadColdStartInfoAndResetDb() uploadJob",
                 "uploadColdStartInfoAndResetDb() after delay"),
        calls=(found["cold_event"].identity,))
    worker = found["cold_worker"]
    found["cold_query"] = _one(
        [tree.by_id[c] for c in worker.calls if c in tree.by_id
         and tree.by_id[c].owner == COLLECTOR and tree.by_id[c].params == ""
         and tree.by_id[c].ret == LIST], "cold-start reader")
    found["cold_update_bridge"] = _one(
        [tree.by_id[c] for c in worker.calls if c in tree.by_id
         and tree.by_id[c].owner == COLLECTOR and tree.by_id[c].params == COLLECTOR + "[" + STR
         and tree.by_id[c].ret == "V"], "cold-start completion bridge")
    bridge = found["cold_update_bridge"]
    found["cold_update"] = _one(
        [tree.by_id[c] for c in bridge.calls if c in tree.by_id
         and tree.by_id[c].owner == COLLECTOR and tree.by_id[c].params == "[" + STR
         and tree.by_id[c].ret == "V"], "cold-start completion")
    found["cold_worker_ctor"] = tree.one(
        "market_cold_worker_ctor", owner=worker.owner, name="<init>",
        ret="V", params="Lkotlin/coroutines/c;")
    found["cold_schedule"] = tree.one(
        "market_cold_schedule", owner=COLLECTOR, params="", ret="V",
        static=False, strings=("uploadColdStartInfoAndResetDb()",),
        calls=(found["cold_worker_ctor"].identity,))
    found["cold_screen_off"] = tree.one(
        "market_cold_screen_off", owner=COLLECTOR, params="", ret="V",
        strings=("onScreenOff()",), calls=(found["cold_schedule"].identity,))
    require(_callers(tree, found["cold_schedule"]) == [found["cold_screen_off"]],
            "Cold-start scheduling caller set changed")
    require(_callers(tree, found["cold_event"]) == [worker],
            "Independent cold-start event reader appeared")
    require("content://com.miui.providers.baseline/cold_start" in found["cold_query"].strings,
            "Cold-start reader provider changed")
    require("content://com.miui.providers.baseline/cold_start" in found["cold_update"].strings,
            "Cold-start completion provider changed")
    unit_fields = re.findall(r"sget-object [vp]\d+, (Lkotlin/Unit;->[^\s]+:Lkotlin/Unit;)", worker.body)
    require(len(set(unit_fields)) == 1, "Cold-start native Unit completion missing")
    found["unit_field"] = unit_fields[0]
    return found


TARGETS = ("active_schedule", "active_worker", "profile_event",
           "cold_event", "cold_schedule", "cold_worker")


def normalized_contract(found):
    """Keep every instruction and side effect; allow selected private symbols to rename.

    Roles come from the full-tree locators, not names recorded in an earlier APK.
    Non-role API identities, strings, constants, annotations, register operands and
    branch destinations remain literal. Canonical .registers/parameter aliases are
    accepted; arbitrary register renaming is not accepted because wide/range
    instructions have implicit adjacency constraints.
    """
    methods = {k: v for k, v in found.items() if hasattr(v, "identity")}
    owner_roles = {}
    for key in ("active_worker", "cold_worker"):
        owner_roles[methods[key].owner] = "Lprivacy/review/" + key + ";"
    member_roles = {m.identity: m.owner + "->review_" + role + "(" + m.params + ")" + m.ret
                    for role, m in methods.items()}
    output = {}
    for role, method in methods.items():
        lines = []
        for line in canonical(method.text):
            if line.startswith(".locals "):
                continue
            if line.startswith(".method "):
                line = ".method " + " ".join(method.head.split()[:-1]) + " review_" + role + "(" + method.params + ")" + method.ret
            pieces = re.split(r'("(?:\\.|[^"\\])*")', line)
            for index in range(0, len(pieces), 2):
                value = pieces[index]
                for identity, replacement in sorted(member_roles.items(), key=lambda x: -len(x[0])):
                    value = value.replace(identity, replacement)
                for owner, replacement in owner_roles.items():
                    value = value.replace(owner, replacement)
                pieces[index] = value
            lines.append("".join(pieces))
        output[role] = lines
    return output


def build(tree):
    found = locate(tree)
    contract_path = Path(__file__).with_name(CONTRACT)
    require(contract_path.is_file() and not contract_path.is_symlink(),
            "Market reviewed instruction contract missing")
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    require(contract.get("schema") == 1 and contract.get("package") == PACKAGE,
            "Market reviewed contract identity differs")
    require(normalized_contract(found) == contract.get("methods"),
            "Market source opcode, call, constant, or branch differs; review required")
    plan = Plan(tree)
    for role in TARGETS:
        method = found[role]
        if role != "cold_worker":
            plan.stub("market_" + role, method)
        else:
            text = (f".method {method.head}\n    .locals 1\n\n"
                    + annotations(method.body)
                    + f"    sget-object v0, {found['unit_field']}\n\n"
                    + "    return-object v0\n.end method")
            plan.add("market_" + role, method, text, "native-unit-before-read")
    plan.witnesses = [_witness(method) for role, method in found.items()
                      if hasattr(method, "identity") and role not in TARGETS]
    plan.notes = [
        "Activation scheduling and the dedicated queued operation stop before reading "
        "retained activation rows; sender/network-success values are unchanged.",
        "CloudProfile status and cold-start event construction stop at dedicated "
        "telemetry methods. Cold-start scheduling and its coroutine stop before "
        "provider reads or uploaded-state changes, returning the original Unit.",
        "Mixed service lifecycle, install notification cleanup, Huanji callback, "
        "deep-link cleanup, local behavior caches, ART profile collection/transfer, "
        "installation, download and account functions are preserved.",
        "Per-package OneTrack entry/queue handling is a separate parent-owned stage. "
        "No old database is cleared, no send success is fabricated, and no runtime "
        "enforcement claim follows from this static patch.",
    ]
    return plan


def apply(decoded):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong package for Market privacy")
    state_path = decoded / STATE
    require(not state_path.is_symlink(), "Market state cannot be a symlink")
    tree = Tree(decoded)
    if state_path.exists():
        from fresh_evidence import _remap_state, _generic_replay
        state = json.loads(state_path.read_text(encoding="utf-8"))
        require(state.get("version") == VERSION and state.get("profile") == PROFILE
                and state.get("package") == PACKAGE, "Market state identity mismatch")
        return _generic_replay(tree, sys.modules[__name__], "build", _remap_state(state, tree))
    plan = build(tree)
    rewritten = {}
    for change in plan.changes:
        method = tree.by_id[change["identity"]]
        require(not method.path.is_symlink(), "Market target cannot be a symlink")
        rewritten.setdefault(method.path, []).append((method.start, method.end, change["after"]))
    for path, changes in rewritten.items():
        content = tree.files[path]
        for start, end, text in sorted(changes, reverse=True):
            content = content[:start] + text + content[end:]
        path.write_text(content, encoding="utf-8", newline="\n")
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "notes": plan.notes, "witnesses": plan.witnesses}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8", newline="\n")
    return _result(PROFILE, plan.changes, plan.notes, "patched")
