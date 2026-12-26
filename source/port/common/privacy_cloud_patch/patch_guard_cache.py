"""GuardProvider-only OneTrack system-cache replay cut.

Stops the dedicated replay entry before cache singleton creation, database reads,
or Binder delivery. Does not alter the shared Analytics package, SDK transport,
ordinary configuration/push traffic, or independent cache maintenance.
"""
from __future__ import annotations

import json
from pathlib import Path

from patch_profiles import Tree, Plan, PatchError, require, _manifest_package, _result

VERSION = 1
PROFILE = "guard-cache"
PACKAGE = "com.miui.guardprovider"
STATE = ".privacy-guard-cache-state.json"
SDK = "Lcom/xiaomi/onetrack/"
STR = "Ljava/lang/String;"
CONFIG = SDK + "Configuration;"
DISABLE = SDK + "OneTrack;->isDisable()Z"
POST = "Landroid/os/Handler;->post(Ljava/lang/Runnable;)Z"


def build(tree):
    plan = Plan(tree)
    entry = tree.one(
        "guard-system-cache-entry", strings=("trackCachedEvents: ", "OneTrackSystemImp"),
        calls=(CONFIG + "->getAppId()" + STR, CONFIG + "->getAdEventAppId()" + STR),
        params="", ret="V", static=False,
    )
    require(entry.owner.startswith(SDK + "api/"), "Cache entry left OneTrack SDK namespace")
    require("private" in entry.head.split(), "Cache replay entry is no longer private")
    require(DISABLE not in entry.calls, "Cache entry already has a disable gate; review before patching")
    candidates = [tree.by_id[c] for c in entry.calls if c in tree.by_id
                  and tree.by_id[c].params == STR and tree.by_id[c].ret == "V"
                  and tree.by_id[c].owner.startswith(SDK + "c/")]
    require(len(candidates) == 1, "Cache replay scheduler is missing or ambiguous")
    scheduler = candidates[0]
    require(not scheduler.static and POST in scheduler.calls,
            "Cache replay scheduler no longer posts dedicated work")
    require({m.identity for m in tree.callers_of.get(scheduler.identity, ())} == {entry.identity},
            "Another caller bypasses the dedicated cache replay entry")
    require(entry.body.count(scheduler.identity) == 2, "Expected app and ad-app replay calls")
    singleton = tree.one("guard-cache-singleton", owner=scheduler.owner, params="",
                         ret=scheduler.owner, static=True)
    require(singleton.identity in entry.calls, "Cache entry singleton evidence missing")
    # Only the reviewed bookkeeping/logging and dispatch calls are accepted.
    # A new policy gate, callback or unrelated job fails before any file write.
    allowed = {
        singleton.identity, scheduler.identity, CONFIG + "->getAppId()" + STR,
        CONFIG + "->getAdEventAppId()" + STR,
        "Landroid/text/TextUtils;->isEmpty(Ljava/lang/CharSequence;)Z",
        "Ljava/lang/Object;->toString()Ljava/lang/String;",
        "Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V",
        "Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;",
        "Ljava/lang/StringBuilder;->toString()Ljava/lang/String;",
    }
    extra = entry.calls - allowed
    require(len(extra) == 1 and next(iter(extra)).startswith(SDK + "util/")
            and next(iter(extra)).endswith("(" + STR * 2 + ")V"),
            "Cache entry has unreviewed calls or changed logger")
    wrapper = tree.one("guard-cache-private-bridge", owner=entry.owner, params=entry.owner,
                       ret="V", static=True, calls=(entry.identity,))
    require(wrapper.calls == {entry.identity}, "Cache bridge has extra behavior")
    require({m.identity for m in tree.callers_of.get(entry.identity, ())} == {wrapper.identity},
            "Cache entry has an unexpected direct caller")
    trigger = tree.one("guard-cache-network-worker", name="run", params="", ret="V",
                       calls=(wrapper.identity,), static=False)
    require(trigger.owner.startswith(SDK + "api/"), "Replay worker left SDK namespace")
    network_calls = trigger.calls - {wrapper.identity}
    require(len(network_calls) == 1, "Replay worker has new gates or callbacks")
    network = tree.by_id.get(next(iter(network_calls)))
    require(network is not None and network.static and network.params == "" and network.ret == "Z"
            and ".ot_net_disallowed" in network.strings and DISABLE not in network.calls,
            "Replay worker network gate changed; re-audit required")
    replay = tree.one("guard-cache-replay-body", owner=scheduler.owner, params=STR * 4 + "Z",
                      ret="V", static=False,
                      strings=("SystemImpCacheManager", "trackSystemImpCache error: ",
                               "Failed to trackEvent by binder, break!"))
    require(DISABLE not in replay.calls, "Replay body already has disable gate")
    constructors = [tree.by_id[c] for c in scheduler.calls if c in tree.by_id
                    and tree.by_id[c].name == "<init>"
                    and tree.by_id[c].params == scheduler.owner + STR]
    require(len(constructors) == 1, "Replay Runnable constructor changed")
    worker = tree.one("guard-cache-replay-worker", owner=constructors[0].owner,
                      name="run", params="", ret="V", static=False, calls=(replay.identity,))
    require(worker.calls == {replay.identity}, "Replay worker gained another operation")
    # The reviewed PubSub route reaches the same replay body but has no caller
    # in Guard 330. Keep that absence as an adaptation precondition instead of
    # patching a dormant route or assuming it stays dormant in future versions.
    dormant = tree.one("guard-cache-dormant-pubsub-scheduler", owner=scheduler.owner,
                       params=STR * 4, ret="V", static=False, calls=(POST,),
                       strings=("SystemImpCacheManager", "trackPubSubSystemImpCache has id is null"))
    require(not tree.callers_of.get(dormant.identity),
            "Dormant PubSub cache scheduler gained a caller; review required")
    dormant_constructors = [tree.by_id[c] for c in dormant.calls if c in tree.by_id
                            and tree.by_id[c].name == "<init>"
                            and tree.by_id[c].params == scheduler.owner + STR * 4]
    require(len(dormant_constructors) == 1, "Dormant PubSub Runnable constructor changed")
    dormant_constructor = dormant_constructors[0]
    require(dormant_constructor.owner.startswith(SDK + "c/")
            and dormant_constructor.owner != worker.owner,
            "Dormant PubSub Runnable identity changed")
    dormant_worker = tree.one("guard-cache-dormant-pubsub-worker", owner=dormant_constructor.owner,
                              name="run", params="", ret="V", static=False, calls=(replay.identity,))
    require(dormant_worker.calls == {replay.identity}, "Dormant PubSub worker gained another operation")
    require({m.identity for m in tree.callers_of.get(replay.identity, ())}
            == {worker.identity, dormant_worker.identity},
            "Cache replay body caller closure changed; review required")
    for ctor, dispatch, task in ((constructors[0], scheduler, worker),
                                 (dormant_constructor, dormant, dormant_worker)):
        require({m.identity for m in tree.callers_of.get(ctor.identity, ())} == {dispatch.identity},
                "Cache replay Runnable gained an alternate construction path")
        require(not tree.callers_of.get(task.identity),
                "Cache replay Runnable gained a direct run caller")
    plan.stub("guard-onetrack-stop-cached-events", entry)
    plan.notes.extend([
        "GuardProvider-only dedicated OneTrack system-cache replay entry returns before singleton creation, app/ad-app queue scheduling, database read, Binder send, or replay deletion.",
        "No callback or success result exists at this private void entry; no fake success, retry, data removal, global Analytics or transport modification is introduced.",
        "Independent original SDK initialization/retention maintenance and data already handed to Analytics are outside this replay cut; this is not a guarantee that all historical SDK files are frozen.",
    ])
    return plan


def apply(decoded: Path, tree=None) -> dict:
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong manifest package for Guard cache patch")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / STATE
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid Guard cache state: {error}") from error
        require(isinstance(state, dict) and state.get("version") == VERSION
                and state.get("profile") == PROFILE and state.get("package") == PACKAGE,
                "Guard cache state identity mismatch")
        saved = state.get("changes")
        require(isinstance(saved, list) and len(saved) == 1, "Guard cache state needs exactly one change")
        restored = []
        try:
            for item in saved:
                require(isinstance(item, dict), "Invalid Guard cache state change")
                identity = item.get("identity")
                require(isinstance(identity, str), "Invalid Guard cache state identity")
                method = tree.by_id.get(identity)
                require(method is not None and method.path.relative_to(decoded).as_posix() == item.get("file"),
                        "Guard cache state method missing or moved")
                require(method.text == item.get("after"), "Guard cached-event patched body changed")
                require(isinstance(item.get("before"), str), "Guard cache original evidence missing")
                restored.append((method, method.text))
                tree.set_method_text(method, item["before"])
                require(method.identity == identity, "Guard cache state prototype changed")
            plan = build(tree)
            require(plan.changes == saved and plan.notes == state.get("notes"),
                    "Guard cache state differs from complete semantic replay")
            return _result(PROFILE, saved, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = build(tree)
    require(len(plan.changes) == 1, "Guard cache patch must change exactly one method")
    item = plan.changes[0]
    method = tree.by_id[item["identity"]]
    text = tree.files[method.path]
    text = text[:method.start] + item["after"] + text[method.end:]
    method.path.write_text(text, encoding="utf-8", newline="\n")
    if not own_tree:
        tree.update_file(method.path, text)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "notes": plan.notes}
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
