"""Normalize the explicitly authorized MiTrust environment predicate to 4.

Only one decoded method is replaced. Locate it and its MRM/channel call chain
dynamically from R8-invariant semantic anchors, verify hardware certificate and
callback boundaries, and replay per-method evidence in memory on repeat runs.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from patch_profiles import (
    Tree, Plan, PatchError, require, annotations, _manifest_package, _result,
)

VERSION = 3
PROFILE = "trust-environment"
PACKAGE = "com.xiaomi.trustservice"
STATE = ".privacy-trust-environment-state.json"
STR = "Ljava/lang/String;"
ANCHORS = ("unlock_l1", "root_l1", "selinux_l1", "unlock_l2", "Permissive")
EXPECTED_TARGET_STRINGS = frozenset({
    *ANCHORS, "unlocked", "root", "unsupport",
})
CALLER_ANCHORS = frozenset({
    "handleRemoteStatus",
    "RETURN_REMOTE_STATUS",
    "GET_REMOTE_STATUS",
    "checkRemoteStatus",
    "verifyStatus failed",
    "getStatusByCert failed",
    "event_name",
    "data",
    "cert",
    "hash",
    "cert_chain",
    "challenge",
})
STRING_EQUALS = "Ljava/lang/String;->equals(Ljava/lang/Object;)Z"
MAP_GET = "Landroid/util/ArrayMap;->get(Ljava/lang/Object;)Ljava/lang/Object;"
MAP_CONTAINS = "Landroid/util/ArrayMap;->containsKey(Ljava/lang/Object;)Z"
MAP_REMOVE = "Landroid/util/ArrayMap;->remove(Ljava/lang/Object;)Ljava/lang/Object;"
CERT_VERIFY = "Lvendor/xiaomi/hardware/mrm/IMrm;->verifyStatusByCert([B)B"
CERT_GET = "Lvendor/xiaomi/hardware/mrm/IMrm;->getStatusByCert([B[B[B)[B"
MRM_AS_INTERFACE = "Lvendor/xiaomi/hardware/mrm/IMrm$Stub;->asInterface(Landroid/os/IBinder;)Lvendor/xiaomi/hardware/mrm/IMrm;"
MRM_SERVICE_NAME = "vendor.xiaomi.hardware.mrm.IMrm/default"


def _parameters(method):
    values = re.findall(r"\[*L[^;]+;|\[*[ZBCSIFJD]", method.params)
    require("".join(values) == method.params, "Invalid MiTrust parameter descriptor")
    return values


def _invoke_positions(method, identity):
    pattern = re.compile(r"^[ \t]*invoke-[^\n]*,\s*" + re.escape(identity) + r"[ \t]*$", re.M)
    return [m.start() for m in pattern.finditer(method.body)]


def _witness(method):
    return {"class": method.owner, "signature": method.signature, "exact": method.text}


def _verify_target_semantics(target):
    """Verify R8-invariant control-flow, field-write closure, and return set of target."""
    from fresh_evidence import canonical

    require(set(target.strings) == EXPECTED_TARGET_STRINGS,
            "MiTrust environment key/value string closure changed")
    parameters = _parameters(target)
    readers = [call for call in target.calls
               if call.startswith(parameters[0] + "->")
               and call.endswith("(" + STR + ")" + STR)]
    require(len(readers) == 1 and target.calls == {readers[0], STRING_EQUALS, MAP_GET},
            "MiTrust environment acquired unknown calls or changed its JSON reader")

    lines = canonical(target.text)
    owner_prefix = target.owner + "->"

    # Must read exactly one ArrayMap field on `this` and no other fields on `this`.
    igets = [line for line in lines if re.match(r"^(?:iget|sget)", line)]
    map_fields = {
        m[1] for line in igets
        for m in [re.match(r"^iget-object [vp]\d+, p0, (" + re.escape(owner_prefix) + r"[^\s:]+:Landroid/util/ArrayMap;)$", line)]
        if m
    }
    require(len(igets) == 1 and len(map_fields) == 1,
            "MiTrust environment field read closure changed")
    map_field = next(iter(map_fields))

    # Must cast ArrayMap entries to a single request-state class and write only its int reason field.
    casts = {m[1] for line in lines for m in [re.match(r"^check-cast [vp]\d+, (L[^;\s]+;)$", line)] if m}
    require(len(casts) == 1, "MiTrust environment request-state type ambiguous")
    req_cls = next(iter(casts))

    writes = [line for line in lines if re.match(r"^(?:iput|sput)", line)]
    reason_fields = {
        m[2] for line in writes
        for m in [re.match(r"^iput ([vp]\d+), [vp]\d+, (" + re.escape(req_cls) + r"->[^\s:]+:I)$", line)]
        if m
    }
    require(len(writes) == 4 and len(reason_fields) == 1,
            "MiTrust environment failure-reason write closure changed")
    reason_field = next(iter(reason_fields))

    # Verify all integer constants in target are the reviewed failure/result codes {1, 2, 4, 5, 6}.
    int_consts = set()
    returns = []
    for idx, line in enumerate(lines):
        cm = re.match(r"^const(?:/4|/16)? ([vp]\d+), (-?0x[0-9a-fA-F]+)$", line)
        if cm:
            int_consts.add(int(cm[2], 16))
        rm = re.match(r"^return ([vp]\d+)$", line)
        if rm:
            returns.append((idx, rm[1]))
    require(int_consts == {1, 2, 4, 5, 6},
            "MiTrust environment integer constant set changed")
    require(len(returns) == 3, "MiTrust environment return branch count changed")

    # Terminal normal branch must load 0x4 and immediately return without any field mutation.
    native_four = re.findall(
        r"^[ \t]*const/(?:4|16) ([vp]\d+), 0x4\s+"
        r"(?:[ \t]*\.(?:line|local|end local) [^\n]*\n\s*)*"
        r"return \1[ \t]*(?:\n|$)", target.body, re.M)
    require(len(native_four) == 1, "MiTrust native return-4 branch missing or ambiguous")
    require(lines[-3:-1] == [f"const/4 {returns[-1][1]}, 0x4", f"return {returns[-1][1]}"],
            "MiTrust terminal normal-pass return-4 structure changed")

    require(not re.search(r"^\s*\.param\b(?:(?!^\s*\.end param).)*"
                          r"^\s*\.annotation\b", target.body, re.M | re.S),
            "MiTrust annotated parameters require preservation review")
    return map_field, req_cls, reason_field


def _verify_caller_and_mrm(tree, target, caller, map_field, req_cls, reason_field):
    """Verify R8-invariant MRM certificate verification, local/remote checks, and callback cleanup."""
    parameters = _parameters(target)
    caller_parameters = _parameters(caller)
    require(caller.owner == target.owner and not caller.static and caller.ret == "V"
            and len(caller_parameters) == 3 and caller_parameters[0] == parameters[0]
            and caller_parameters[1].startswith("L") and caller_parameters[2] == STR,
            "MiTrust status caller input contract changed")
    require(CALLER_ANCHORS <= set(caller.strings),
            "MiTrust status caller protocol anchors changed")

    verify_pos = _invoke_positions(caller, CERT_VERIFY)
    get_pos = _invoke_positions(caller, CERT_GET)
    target_pos = _invoke_positions(caller, target.identity)
    require(len(verify_pos) == 1 and len(get_pos) == 2 and len(target_pos) == 2,
            "MiTrust MRM verify/get or remote/local predicate call multiplicity changed")
    require(verify_pos[0] < target_pos[0] < get_pos[0] < target_pos[1],
            "MiTrust MRM certificate-before-predicate ordering changed")

    # Callback interface must be a genuine AIDL IInterface with onResult(String, int, String)V.
    callback_calls = [
        c for c in caller.calls
        if c.endswith("->onResult(Ljava/lang/String;ILjava/lang/String;)V")
    ]
    require(len(callback_calls) == 1, "MiTrust status callback invocation missing or ambiguous")
    cb_owner = callback_calls[0].split("->", 1)[0]
    if cb_owner in tree.classes:
        cb_text = tree.files[tree.classes[cb_owner][0]]
        require(".implements Landroid/os/IInterface;" in cb_text,
                "MiTrust status callback is no longer an AIDL IInterface")

    # Caller must share the exact request ArrayMap and failure-reason field with target.
    require({MAP_CONTAINS, MAP_GET, MAP_REMOVE} <= caller.calls,
            "MiTrust caller ArrayMap lifecycle operations changed")
    require(map_field in caller.body and reason_field in caller.body and req_cls in caller.body,
            "MiTrust caller no longer shares request-state map/reason field with predicate")

    # Verify MRM binder initialization helper on the same owner remains intact.
    mrm_inits = tree.find(
        owner=target.owner, params="", ret="Z", static=False,
        strings=(MRM_SERVICE_NAME,), calls=(MRM_AS_INTERFACE,))
    require(len(mrm_inits) == 1 and mrm_inits[0].identity in caller.calls,
            "MiTrust MRM hardware binder initialization helper changed")


def _locate_ingress(tree, caller):
    callers = list(tree.callers_of.get(caller.identity, ()))
    require(len(callers) == 1, f"MiTrust channel ingress caller set changed: {len(callers)}")
    ingress = callers[0]
    params = _parameters(ingress)
    require(not ingress.static and ingress.ret == "V" and len(params) == 2
            and all(p.startswith("L") and p.endswith(";") for p in params),
            "MiTrust channel ingress prototype changed")
    require(any(c.endswith("->getDeviceId()Ljava/lang/String;") for c in ingress.calls),
            "MiTrust channel ingress no longer extracts channel deviceId")
    return ingress


def build(tree):
    plan = Plan(tree)
    candidates = [method for method in tree.find(ret="I", strings=ANCHORS)
                  if len(_parameters(method)) == 3]
    require(len(candidates) == 1,
            "trust_environment: expected exactly one int/3-parameter/five-anchor "
            f"method, found {len(candidates)}")
    target = candidates[0]
    parameters = _parameters(target)
    require(not target.static and parameters[0].startswith("L")
            and parameters[0].endswith(";") and parameters[1:] == [STR, "Z"],
            "MiTrust environment input contract changed")

    map_field, req_cls, reason_field = _verify_target_semantics(target)

    callers = list(tree.callers_of.get(target.identity, ()))
    require(len(callers) == 1, "MiTrust environment caller set changed")
    caller = callers[0]
    _verify_caller_and_mrm(tree, target, caller, map_field, req_cls, reason_field)
    ingress = _locate_ingress(tree, caller)

    replacement = (f".method {target.head}\n    .locals 1\n\n"
                   + annotations(target.body)
                   + "    const/4 v0, 0x4\n\n    return v0\n.end method")
    plan.add("trust_environment", target, replacement, "normalize-environment-result-4")
    plan.witnesses = [_witness(caller), _witness(ingress)]
    plan.notes.extend([
        "Explicitly authorized behavior change: the dedicated MiTrust environment "
        "predicate returns its original normal-branch value 4 without reading "
        "unlock/root/SELinux fields or writing request failure reasons.",
        "Certificate verification, native status acquisition, remote/local request "
        "selection, callbacks and request cleanup are preserved in exact caller "
        "witnesses. A certificate verification failure still bypasses this "
        "predicate and follows the original failure path.",
        "This is environment-result normalization, not proof of blocked cloud "
        "uploads or stopped native status acquisition. SDK reporting is a "
        "separate profile concern. No APK signing or signature-verifier bypass "
        "is introduced; runtime behavior remains to be tested.",
    ])
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong package for MiTrust environment")
    state_path = decoded / STATE
    require(not state_path.is_symlink(), "MiTrust state cannot be a symlink")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if state_path.exists():
        from fresh_evidence import _remap_state, _generic_replay
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as error:
            raise PatchError(f"Invalid MiTrust state: {error}") from error
        require(isinstance(state, dict) and state.get("version") == VERSION
                and state.get("profile") == PROFILE and state.get("package") == PACKAGE,
                "MiTrust state identity mismatch")
        require(set(state) == {"version", "profile", "package", "changes", "notes", "witnesses"},
                "Unexpected MiTrust state fields")
        require(isinstance(state.get("changes"), list) and len(state["changes"]) == 1,
                "Expected exactly one MiTrust state change")
        require(isinstance(state.get("witnesses"), list) and len(state["witnesses"]) == 2,
                "Expected two MiTrust witness records")
        return _generic_replay(tree, sys.modules[__name__], "build", _remap_state(state, tree))

    plan = build(tree)
    change = plan.changes[0]
    method = tree.by_id[change["identity"]]
    require(not method.path.is_symlink(), "MiTrust target cannot be a symlink")
    original = tree.files[method.path]
    updated = original[:method.start] + change["after"] + original[method.end:]
    method.path.write_text(updated, encoding="utf-8", newline="\n")
    if not own_tree:
        tree.update_file(method.path, updated)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "notes": plan.notes, "witnesses": plan.witnesses}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8", newline="\n")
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
