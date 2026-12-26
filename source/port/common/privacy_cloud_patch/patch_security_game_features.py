"""Reviewed game and sensor eligibility changes; never fake hardware support.

Names and multidex placement are discovered from invariant literals and call
relationships. Contracts use R8-invariant and resource-ID-invariant semantic
anchors while preserving register geometry and native capability checks.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from fresh_evidence import canonical
from patch_profiles import Plan, PatchError, Tree, require, _manifest_package, _result

VERSION = 1
PROFILE = "security-game-features"
PACKAGE = "com.miui.securitycenter"
STATE = ".security-game-features-state.json"
TARGET_COUNT = 10
MIN_WITNESS_COUNT = 25
CONTRACT_VERSION = 2
CONTRACT = Path(__file__).with_name("security_game_features_reviewed_contract.json")
STR = "Ljava/lang/String;"
CTX = "Landroid/content/Context;"
FP = "Lmiui/util/FeatureParser;->getBoolean(Ljava/lang/String;Z)Z"

BOOT_PREFIXES = (
    "Landroid/", "Ljava/", "Ljavax/", "Ldalvik/", "Lorg/json/", "Lorg/xml/",
    "Lmiui/os/Build;", "Lmiui/util/FeatureParser;", "Lvendor/",
    "Lcom/xiaomi/joyose/", "Lcom/xiaomi/onetrack/",
)
ANDROIDX_MIUIX_PREFIXES = ("Landroidx/", "Lmiuix/")
R8_SHORT_RE = re.compile(r"^[a-zA-Z]{1,2}\d*$")
RES_HEX_RE = re.compile(r"\b0x7f[0-9a-fA-F]{6}\b")
MEMBER = re.compile(r"(L[^;\s]+;)->([^\s(:]+)(\([^\s]*?\)[^\s,]+|:[^\s,]+)")
FIELD = re.compile(r"(L[^;\s]+;->[^\s(:]+:[^\s,]+)")
REFERENCE = re.compile(r"(L[^;\s]+;)->([^\s(:]+)(\([^\s]*?\)[^\s,]+|:[^\s,]+)|L[^;\s]+;")

DIRECT_SKELETON_PREFIXES = (
    "callee:",
    "property_helper:",
    "gun_runtime:",
    "gun_runtime_callee:",
    "car_user_controls:",
    "speed_reset_runnable:",
)
DIRECT_SKELETON_EXACT = frozenset({
    "gun_state",
    "car_cloud",
    "motion_publication",
    "speed_dispatcher",
})


def one(items, label):
    require(len(items) == 1, f"{label}: expected one candidate, found {len(items)}")
    return items[0]


def _is_stable_class(cls):
    if cls.startswith(BOOT_PREFIXES):
        return True
    if not cls.startswith(ANDROIDX_MIUIX_PREFIXES):
        return False
    simple = cls[1:-1].split("/")[-1]
    return all(not R8_SHORT_RE.fullmatch(part) for part in simple.split("$"))


def _is_stable_member(cls, name):
    if name in ("<init>", "<clinit>"):
        return True
    if cls.startswith(BOOT_PREFIXES):
        return True
    if not _is_stable_class(cls):
        return False
    return not R8_SHORT_RE.fullmatch(name)


def outside_literals(line, transform):
    parts = re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', line)
    for index in range(0, len(parts), 2):
        parts[index] = transform(parts[index])
    return "".join(parts)


def shape(m):
    """Name-free ordering key, invariant to R8 names and 0x7f resource IDs."""
    lines = canonical(m.text)
    lines[0] = re.sub(r"[^\s(]+(?=\()", "method", lines[0], count=1)

    def normal(value):
        value = RES_HEX_RE.sub("0x7f_RES", value)
        value = MEMBER.sub(
            lambda x: x[0] if _is_stable_member(x[1], x[2]) else x[1] + "->member" + x[3],
            value,
        )
        return re.sub(r"L[^;\s]+;", lambda x: x[0] if _is_stable_class(x[0]) else "Lshape/Private;", value)

    return "\n".join(outside_literals(line, normal) for line in lines)


def ordered(items, label, bindings=None, strict_unique=True):
    bindings = bindings or {}
    pairs = [((shape(m), tuple(bindings.get(x[0], "") for x in MEMBER.finditer(m.body))), m) for m in items]
    if strict_unique:
        require(len({key for key, _ in pairs}) == len(pairs),
                label + ": ambiguous evidence roles; explicit review required: " + ", ".join(m.identity for m in items))
    return [m for _, m in sorted(pairs, key=lambda item: (item[0], item[1].identity))]


def locate(tree):
    targets, witnesses = {}, {}
    for role, marker, params, ret in (
        ("speed_support", "debug.game.video.support", "", "Z"),
        ("speed_switch", "debug.game.video.speed", "Z", "V"),
        ("speed_boot", "debug.game.video.boot", "Z", "V"),
        ("gun_device", "support_game_gunsight", "", "Z"),
    ):
        targets[role] = tree.one(role, strings=(marker,), params=params, ret=ret, static=True)
    require(len({targets[r].owner for r in ("speed_support", "speed_switch", "speed_boot", "gun_device")}) == 1,
            "Game feature reader/setter owner relationship changed")

    witnesses["gun_state"] = tree.one("gun state", strings=("gb_game_collimator_status",), params="", ret="Z")
    targets["gun_eligibility"] = tree.one(
        "gun eligibility", owner=witnesses["gun_state"].owner,
        params=STR, ret="Z", calls=(targets["gun_device"].identity,))
    witnesses["motion_publication"] = tree.one("motion publication", strings=("car_sickness_is_support",))
    targets["motion_eligibility"] = tree.one(
        "motion sensor eligibility", owner=witnesses["motion_publication"].owner,
        params=CTX, ret="Z", strings=("sensor",))
    witnesses["car_cloud"] = tree.one(
        "car cloud eligibility", strings=("key_cloud_support_car_accident_detect",),
        params="", ret="Z")
    targets["car_eligibility"] = tree.one(
        "car sensor eligibility", owner=witnesses["car_cloud"].owner,
        params=CTX, ret="Z", strings=("sensor",),
        calls=(witnesses["car_cloud"].identity,))
    hdr = tree.find(strings=("support_displayfeature_gamemode_HDR",), ret="Z")
    require(len(hdr) == 3, "HDR eligibility family changed")
    targets["hdr_performance"] = one([m for m in hdr if m.params == "Z" and not m.static], "HDR performance")
    targets["hdr_menu"] = one([m for m in hdr if m.params == "" and m.static and m.calls == {
        FP, "Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;)I"}], "HDR menu")
    targets["hdr_runtime"] = one([m for m in hdr if m not in targets.values()], "HDR runtime")
    require(targets["hdr_runtime"].owner == targets["hdr_menu"].owner, "HDR sibling owner changed")

    dispatcher = tree.one(
        "speed lifecycle dispatcher", params="Z", ret="V",
        strings=("setStartSpeedLaunchWhenSupport(speed: %s)",),
        calls=(targets["speed_support"].identity, targets["speed_boot"].identity))
    witnesses["speed_dispatcher"] = dispatcher

    present = {m.identity for m in targets.values()} | {m.identity for m in witnesses.values()}
    bindings = {m.identity: role for role, m in targets.items()}
    bindings.update({m.identity: "witness:" + role for role, m in witnesses.items()})

    def add_group(role, items, strict_unique=True):
        items = [m for m in items if m.identity not in present]
        for index, m in enumerate(ordered(items, role, bindings, strict_unique=strict_unique)):
            witnesses[f"{role}:{index}"] = m
            bindings[m.identity] = "witness:" + f"{role}:{index}"
            present.add(m.identity)

    def local_calls(m):
        return [tree.by_id[identity] for identity in m.calls if identity in tree.by_id
                and not _is_stable_class(identity.split("->", 1)[0])]

    for role, m in sorted(targets.items()):
        add_group("callee:" + role, local_calls(m), strict_unique=True)

    writer_calls = [tree.by_id[c] for c in targets["speed_switch"].calls
                    if c in tree.by_id and tree.by_id[c].params == STR + STR and tree.by_id[c].ret == "V"]
    writer = one(writer_calls, "speed property writer")
    require(writer.identity in targets["speed_boot"].calls, "Speed setters no longer share the property writer")
    require("android.os.SystemProperties" in writer.strings and "set" in writer.strings,
            "Speed setter no longer writes the real system property")
    reader = one([tree.by_id[c] for c in targets["speed_support"].calls if c in tree.by_id], "speed property reader")
    require("android.os.SystemProperties" in reader.strings and "getBoolean" in reader.strings,
            "Speed support no longer reads the real system property")
    for m in (writer, reader):
        add_group("property_helper:" + ("write" if m is writer else "read"), local_calls(m), strict_unique=True)

    for role, m in sorted(targets.items()):
        add_group("caller:" + role, list(tree.callers_of.get(m.identity, ())), strict_unique=False)

    lifecycle = list(tree.callers_of.get(dispatcher.identity, ()))
    add_group("speed_lifecycle", lifecycle, strict_unique=False)
    for m in lifecycle:
        if "synthetic" in m.head:
            add_group("speed_reset_runnable", list(tree.callers_of.get(m.identity, ())), strict_unique=True)

    gun_runtime = ordered(
        [m for m in tree.by_owner.get(targets["gun_eligibility"].owner, ())
         if any(c.startswith("Lcom/xiaomi/joyose/securitycenter/IGunSightInterface;->") for c in m.calls)],
        "gun runtime", strict_unique=True)
    require(len(gun_runtime) >= 3, "Crosshair runtime service path missing")
    add_group("gun_runtime", gun_runtime, strict_unique=True)
    for m in gun_runtime:
        add_group("gun_runtime_callee:" + str(gun_runtime.index(m)),
                  [n for n in local_calls(m) if n.owner == m.owner], strict_unique=True)

    car_controls = [m for m in tree.by_owner.get(targets["car_eligibility"].owner, ())
                    if any(key in m.strings for key in ("key_warnning_car_accident_enable",
                                                         "key_warnning_car_accident_is_agree_to_privacy"))]
    require(len(car_controls) == 4, "Car crash opt-in getters/setters changed")
    add_group("car_user_controls", car_controls, strict_unique=True)

    fields = {}
    perf_fields = FIELD.findall(targets["hdr_performance"].body)
    fields["hdr_performance_mode"] = one(
        [f for f in perf_fields if f.startswith(targets["hdr_performance"].owner + "->")],
        "performance engine mode field")
    hdr_boolean_callees = [m for m in local_calls(targets["hdr_runtime"])
                           if m.params == "" and m.ret == "Z" and not m.static]
    require(len(hdr_boolean_callees) == 2, "HDR engine capability getter family changed")
    for m in hdr_boolean_callees:
        field = one(FIELD.findall(m.body), "HDR native capability field")
        key = "hdr_engine_mode" if "sget-boolean" in m.body else "hdr_engine_support"
        require(key not in fields, "HDR capability field roles overlap")
        fields[key] = field
    for role, field in sorted(fields.items()):
        bindings[field] = "field:" + role
        # Keep fast `if field in m.body:` guard before regex extraction.
        consumers = [m for m in tree.methods if field in m.body and field in FIELD.findall(m.body)]
        add_group("field_dependencies:" + role,
                  list({n.identity: n for m in consumers for n in local_calls(m)
                        if n.owner == field.split("->")[0]}.values()),
                  strict_unique=False)
        add_group("field:" + role, consumers, strict_unique=False)
    require(len({m.identity for m in targets.values()}) == TARGET_COUNT, "Overlapping feature targets")
    require(not ({m.identity for m in targets.values()} & {m.identity for m in witnesses.values()}),
            "Target/witness overlap")
    return targets, witnesses, fields, writer


def _is_direct_witness(role):
    return role in DIRECT_SKELETON_EXACT or role.startswith(DIRECT_SKELETON_PREFIXES)


def _normalize_skeleton(method, owners, role_methods, field_names):
    local_classes = {}
    local_members = {}

    def map_class(cls):
        if cls in owners:
            return owners[cls]
        if _is_stable_class(cls):
            return cls
        if cls not in local_classes:
            local_classes[cls] = f"Lapp/C{len(local_classes)};"
        return local_classes[cls]

    def map_types(desc):
        return re.sub(r"L[^;\s]+;", lambda m: map_class(m[0]), desc)

    def map_token(match):
        full = match[0]
        if match[1] is None:
            return map_class(full)
        cls, name, suffix = match[1], match[2], match[3]
        mapped_cls = map_class(cls)
        mapped_suffix = map_types(suffix)
        if full in role_methods:
            return f"{mapped_cls}->{role_methods[full]}{mapped_suffix}"
        if full in field_names:
            return f"{mapped_cls}->{field_names[full]}{mapped_suffix}"
        if _is_stable_member(cls, name):
            return f"{mapped_cls}->{name}{mapped_suffix}"
        kind = "m" if suffix.startswith("(") else "f"
        key = (kind, cls, name, mapped_suffix)
        if key not in local_members:
            local_members[key] = f"{kind}{len(local_members)}"
        return f"{mapped_cls}->{local_members[key]}{mapped_suffix}"

    lines = canonical(method.text)
    out = []
    for idx, line in enumerate(lines):
        if idx == 0 and line.startswith(".method "):
            mods = " ".join(method.head.split()[:-1])
            mname = role_methods.get(method.identity, "self")
            out.append(f".method {mods} {mname}({map_types(method.params)}){map_types(method.ret)}")
            continue
        out.append(outside_literals(line, lambda s: REFERENCE.sub(map_token, RES_HEX_RE.sub("0x7f_RES", s))))
    return "\n".join(out)


def semantic_contract(tree, targets, witnesses, fields):
    """Build R8-invariant & resource-ID-invariant contract for targets, direct witnesses, fields & topology."""
    direct_rows = [(role, targets[role]) for role in sorted(targets)]
    direct_rows += [("witness:" + role, witnesses[role])
                    for role in sorted(witnesses) if _is_direct_witness(role)]

    owners = {}
    role_methods = {}
    for role, m in direct_rows:
        if not _is_stable_class(m.owner) and m.owner not in owners:
            owners[m.owner] = f"Lreviewed/C{len(owners)};"
        if not _is_stable_class(m.owner) and not m.name.startswith("<"):
            role_methods[m.identity] = f"role_{role.replace(':', '_')}"
    field_names = {field: "field_" + role for role, field in sorted(fields.items())}

    methods_out = {}
    for role, m in direct_rows:
        super_cls = owners.get(m.super, m.super if _is_stable_class(m.super) else "Lapp/Super;")
        methods_out[role] = {
            "owner": owners.get(m.owner, m.owner),
            "super": super_cls,
            "code": _normalize_skeleton(m, owners, role_methods, field_names),
        }

    crit_fields = {}
    for role, field in sorted(fields.items()):
        owner, signature = field.split("->")
        require(owner in tree.classes, "Critical field owner missing")
        declaration = one(
            [line.strip() for line in tree.files[tree.classes[owner][0]].splitlines()
             if line.startswith(".field ") and line.split(" = ")[0].split()[-1] == signature],
            "critical field declaration " + role)
        ftype = signature.split(":", 1)[1]
        mapped_type = owners.get(ftype, ftype if (not ftype.startswith("L") or _is_stable_class(ftype)) else "Lapp/FieldType;")
        declaration = declaration.replace(signature, field_names[field] + ":" + mapped_type, 1)
        crit_fields[role] = declaration

    # Verify group-level semantic invariants on dynamic caller/lifecycle/engine witness groups
    caller_roles_with_callers = sorted(
        role for role in targets
        if tree.callers_of.get(targets[role].identity)
    )
    lifecycle_methods = [m for k, m in witnesses.items() if k.startswith("speed_lifecycle:")]
    reset_runnables = [m for k, m in witnesses.items() if k.startswith("speed_reset_runnable:")]
    disp_owner_methods = tree.by_owner.get(witnesses["speed_dispatcher"].owner, ())
    has_5000ms_post_delayed = any(
        "0x1388L" in m.body and "Landroid/os/Handler;->postDelayed(Ljava/lang/Runnable;J)Z" in m.calls
        for m in disp_owner_methods
    )
    gun_rt_calls = sorted({
        c for k, m in witnesses.items() if k.startswith("gun_runtime:")
        for c in m.calls if c.startswith("Lcom/xiaomi/joyose/securitycenter/IGunSightInterface;->")
    })
    mode_consumers = [m for m in tree.methods if fields["hdr_engine_mode"] in m.body]
    support_consumers = [m for m in tree.methods if fields["hdr_engine_support"] in m.body]
    perf_consumers = [m for m in tree.methods if fields["hdr_performance_mode"] in m.body]

    mode_props = sorted({
        p for m in mode_consumers for p in m.strings
        if p in ("ro.vendor.display.hyperos.miDualDPU_support",
                 "ro.vendor.gpp.frc.support",
                 "ro.vendor.display.iris_x7.support")
    })
    support_writes_from_joyose = any(
        "iput-boolean" in m.body and any(
            c.startswith("Lcom/xiaomi/joyose/securitycenter/IGPUTunerInterface;->") for c in m.calls)
        for m in support_consumers
    )
    perf_writes_from_joyose = any(
        "iput-boolean" in m.body and any(
            c.startswith("Lcom/xiaomi/joyose/securitycenter/IGPUTunerInterface;->") for c in m.calls)
        for m in perf_consumers
    )

    group_invariants = {
        "targets_with_callers": caller_roles_with_callers,
        "speed_lifecycle_min_callers": len(lifecycle_methods) >= 2,
        "speed_reset_runnable_present": len(reset_runnables) >= 1 and has_5000ms_post_delayed,
        "gun_joyose_calls": gun_rt_calls,
        "hdr_engine_mode_vendor_props": mode_props,
        "hdr_engine_support_joyose_backed": support_writes_from_joyose,
        "hdr_performance_mode_joyose_backed": perf_writes_from_joyose,
    }
    return {
        "methods": methods_out,
        "critical_fields": crit_fields,
        "group_invariants": group_invariants,
    }


def render(lines):
    return "\n".join(line if line.startswith((".method ", ".end method")) else "    " + line for line in lines)


def replace_sequence(lines, old, new, role):
    matches = [index for index in range(len(lines) - len(old) + 1) if lines[index:index + len(old)] == old]
    index = one(matches, role + " exact reviewed instruction sequence")
    return lines[:index] + new + lines[index + len(old):]


def make_plan(tree, targets, witnesses, fields, writer):
    # Preserve exact witness ordering excluding internal helper alias if it was already in witnesses:
    # Note: speed_dispatcher was added as an explicit witness role, which is deterministic on every tree.
    plan = Plan(tree)
    plan.witnesses = [{"class": m.owner, "signature": m.signature, "exact": m.text}
                      for _, m in sorted(witnesses.items())]
    for role, m in sorted(targets.items()):
        lines = canonical(m.text)
        original_alloc = one([line for line in lines if line.startswith(".locals ")], role + " allocation")
        if role == "speed_support":
            lines = replace_sequence(
                lines,
                ['const-string v0, "debug.game.video.support"'],
                ['const-string v0, "debug.game.video.support"', 'const-string v1, "true"',
                 f"invoke-static {{v0, v1}}, {writer.identity}"],
                role)
            action = "write-real-support-property-and-read-back"
        elif role in ("speed_switch", "speed_boot"):
            lines = replace_sequence(lines, ["const/4 p0, 0x0"], [], role)
            action = "forward-user-and-lifecycle-boolean"
        elif role == "gun_device":
            invoke = one([line for line in lines if line.startswith("invoke-static {v0, v2, v1}, ")], role)
            lines = replace_sequence(lines, [invoke, "move-result v0"], ["const/4 v0, 0x1"], role)
            action = "remove-model-feature-gate-preserve-primary-user"
        elif role == "gun_eligibility":
            call = one([line for line in lines if targets["gun_device"].identity in line], role)
            lines = [lines[0], original_alloc, call, "move-result v0", "return v0", ".end method"]
            action = "remove-package-and-fold-eligibility-preserve-device-user-check"
        elif role in ("hdr_performance", "hdr_menu", "hdr_runtime"):
            register = "v0" if role == "hdr_menu" else "v1"
            lines = replace_sequence(
                lines,
                [f"invoke-static {{v1, v0}}, {FP}", f"move-result {register}"],
                [f"const/4 {register}, 0x1"],
                role)
            action = "remove-featureparser-eligibility-preserve-native-engine-capability"
        elif role in ("motion_eligibility", "car_eligibility"):
            begin = one([i for i, line in enumerate(lines) if line == 'const-string v0, "sensor"'], role)
            lines = [lines[0], original_alloc, "const/4 v1, 0x0"] + lines[begin:]
            if role == "car_eligibility":
                cloud = witnesses["car_cloud"]
                lines = replace_sequence(
                    lines,
                    [f"invoke-static {{}}, {cloud.identity}", "move-result p0"],
                    ["const/4 p0, 0x1"],
                    role)
            action = "remove-region-model-cloud-gates-preserve-required-sensors"
        else:
            raise PatchError("Unreviewed feature target " + role)
        require(one([line for line in lines if line.startswith(".locals ")], role + " output allocation") == original_alloc,
                "Feature patch changed register allocation")
        plan.add(role, m, render(lines), action)
    plan.notes = [
        "Game speed writes the actual support property and preserves user off/exit/reset; native 5000ms reset unchanged.",
        "Three-second Honor of Kings launch is an unmeasured requested outcome; no invented delay or speed guarantee.",
        "Crosshair requires the primary user and the real Joyose bound service.",
        "HDR keeps real Joyose/package or vendor display-engine capability checks.",
        "Motion relief still requires sensors 10 and 4; car crash still requires sensor 0x1fa28a7 and user consent.",
        "No hardware, thermal, permission, signature, emergency-call, XSOF, or privacy-cutoff changes in this stage.",
    ]
    return plan


def build(tree):
    targets, witnesses, fields, writer = locate(tree)
    reviewed = json.loads(CONTRACT.read_text(encoding="utf-8"))
    require(reviewed.get("version") == CONTRACT_VERSION and reviewed.get("profile") == PROFILE,
            "Feature contract identity changed")
    require(semantic_contract(tree, targets, witnesses, fields) == reviewed.get("contract"),
            "Reviewed feature instructions, direct witnesses, fields or capability topology changed; review current APK")
    return make_plan(tree, targets, witnesses, fields, writer)


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong package for game feature stage")
    state_path = decoded / STATE
    require(not state_path.is_symlink(), "Feature state cannot be a symlink")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if state_path.exists():
        from fresh_evidence import _remap_state, _generic_replay
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PatchError("Invalid feature state: " + str(exc)) from exc
        require(isinstance(state, dict) and state.get("version") == VERSION
                and state.get("profile") == PROFILE and state.get("package") == PACKAGE,
                "Feature state identity mismatch")
        require(set(state) == {"version", "profile", "package", "changes", "witnesses", "notes"},
                "Unexpected feature state fields")
        require(isinstance(state.get("changes"), list) and len(state["changes"]) == TARGET_COUNT
                and all(isinstance(item, dict) and set(item) == {"rule", "identity", "file", "action", "before", "after"}
                        and all(isinstance(value, str) for value in item.values()) for item in state["changes"]),
                "Invalid feature change records")
        require(isinstance(state.get("witnesses"), list) and len(state["witnesses"]) >= MIN_WITNESS_COUNT
                and all(isinstance(item, dict) and set(item) == {"class", "signature", "exact"}
                        and all(isinstance(value, str) for value in item.values()) for item in state["witnesses"]),
                "Invalid feature witness records")
        require(isinstance(state.get("notes"), list) and all(isinstance(item, str) for item in state["notes"]),
                "Invalid feature notes")
        return _generic_replay(tree, sys.modules[__name__], "build", _remap_state(state, tree))
    plan = build(tree)
    require(len(plan.changes) == TARGET_COUNT and len(plan.witnesses) >= MIN_WITNESS_COUNT,
            "Incomplete feature plan")
    outputs = {}
    for change in plan.changes:
        method = tree.by_id[change["identity"]]
        require(not method.path.is_symlink(), "Feature target cannot be a symlink")
        outputs.setdefault(method.path, []).append((method.start, method.end, change["after"]))
    for path, edits in outputs.items():
        content = tree.files[path]
        for start, end, after in sorted(edits, reverse=True):
            content = content[:start] + after + content[end:]
        path.write_text(content, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, content)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "witnesses": plan.witnesses, "notes": plan.notes}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return _result(PROFILE, plan.changes, plan.notes, "patched")


if __name__ == "__main__":
    require(len(sys.argv) == 2, "Usage: patch_security_game_features.py DECODED")
    print(json.dumps(apply(sys.argv[1]), ensure_ascii=False, indent=2))
